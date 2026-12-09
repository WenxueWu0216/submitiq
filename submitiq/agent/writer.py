"""Write a routed submission to order-service.

Two writers, both going through the same guarded ToolExecutor:

  deterministic  a fixed sequence of typed tool calls (the default, and the fallback)
  llm            a LangGraph tool-calling loop: the model reads the routed outcome and
                 the record, and calls the typed tools itself, recovering from tool errors

After either writer, `verify` reads order-service back and compares it with what the
route requires. With the llm writer, a failed check triggers the deterministic writer.
Every create is idempotent, so running both is safe. A mismatch that remains
(e.g. a wrong value the model already wrote) is reported, not hidden.
"""
from __future__ import annotations

import json
from datetime import date
from typing import Any, Literal, Optional, TypedDict

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field

from ..fields import spec
from ..llm.base import call_record
from ..llm.chat import ChatClient, ChatRequest
from ..result import LLMCallRecord, PipelineResult
from .orders_client import OrderServiceClient, OrderServiceError
from .tools import Route, ToolExecutor, ToolResult, anthropic_tools

WRITER_PROMPT_VERSION = "v1"
MAX_TURNS = 10


class RouteDecision(BaseModel):
    route: Route
    target_status: Literal["APPROVED", "PENDING_REVIEW"]
    priority: Literal["LOW", "NORMAL", "HIGH"] = "NORMAL"
    reasons: list[str] = Field(default_factory=list)


def decide_route(res: PipelineResult) -> RouteDecision:
    """Auto-approve only a clean accept: rules accept, nothing flagged for review, nothing degraded."""
    outcome = res.decision.outcome
    if outcome == "accept" and not res.needs_review and not res.degraded_reasons:
        return RouteDecision(route="auto_approve", target_status="APPROVED", priority="LOW")
    reasons = list(dict.fromkeys(res.review_reasons))
    reasons += [f"infrastructure: {x}" for x in res.degraded_reasons]
    if outcome in ("refer", "decline"):
        reasons += [f"appetite {outcome}: {h.message}" for h in res.decision.reasons if h.outcome == outcome]
    if outcome is None:
        reasons.append("no appetite decision")
    priority = "HIGH" if outcome == "decline" or res.degraded_reasons else "NORMAL"
    return RouteDecision(route="human_review", target_status="PENDING_REVIEW", priority=priority,
                         reasons=reasons[:50] or ["flagged for review"])


class PolicyDraft(BaseModel):
    """What the record in order-service should say, derived from the pipeline result."""
    submission_id: str
    customer_name: Optional[str] = None
    fein: Optional[str] = None
    state: Optional[str] = None
    naics_code: Optional[str] = None
    effective_date: Optional[date] = None
    expiration_date: Optional[date] = None
    total_insured_value: Optional[float] = None
    location_count: Optional[int] = None
    appetite_decision: Literal["ACCEPT", "REFER", "DECLINE"] = "REFER"
    extraction_confidence: Optional[float] = None

    @classmethod
    def from_result(cls, res: PipelineResult) -> "PolicyDraft":
        r = res.record
        fein = "".join(ch for ch in (r.insured.fein or "") if ch.isdigit()) or None
        crit = [fp.confidence for p, fp in res.provenance.items() if fp.confidence is not None and _critical(p)]
        expiry = r.policy.expiration_date
        if expiry and r.policy.effective_date and expiry <= r.policy.effective_date:
            expiry = None
        return cls(submission_id=res.submission_id, customer_name=r.insured.named_insured,
                   fein=fein if fein and len(fein) == 9 else None,
                   state=r.insured.mailing_address.state, naics_code=r.insured.naics_code,
                   effective_date=r.policy.effective_date, expiration_date=expiry,
                   total_insured_value=r.totals.total_tiv,
                   location_count=r.totals.location_count or (len(r.locations) or None),
                   # No decision (model and rules unavailable) is written as REFER: the safe direction.
                   appetite_decision=(res.decision.outcome or "refer").upper(),  # type: ignore[arg-type]
                   extraction_confidence=round(min(crit), 3) if crit else None)


def _critical(path: str) -> bool:
    try:
        return spec(path).critical
    except KeyError:
        return False


class WriteOutcome(BaseModel):
    mode: str
    ok: bool = False
    route: Route
    customer_id: Optional[int] = None
    policy_id: Optional[int] = None
    status: Optional[str] = None
    review_task_id: Optional[int] = None
    tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    http_attempts: int = 0
    errors: list[str] = Field(default_factory=list)
    verified: bool = False
    mismatches: list[str] = Field(default_factory=list)
    fallback_used: bool = False
    llm_calls: list[LLMCallRecord] = Field(default_factory=list)


# ------------------------------------------------------------------ deterministic writer
def _first_id(r: ToolResult) -> Optional[int]:
    if r.ok and isinstance(r.data, list) and r.data:
        return r.data[0]["id"]
    return None


def deterministic_write(ex: ToolExecutor, draft: PolicyDraft, route: RouteDecision, out: WriteOutcome) -> None:
    reasons = list(route.reasons)
    customer_id = None
    if draft.customer_name or draft.fein:
        found = ex.call("lookup_customer", {"fein": draft.fein, "name": draft.customer_name})
        customer_id = _first_id(found)
        if customer_id is None and found.error and found.error.get("code") not in ("CUSTOMER_NOT_FOUND",):
            out.errors.append(f"lookup_customer: {found.error.get('code')}")
        if customer_id is None and draft.customer_name:
            made = ex.call("create_customer", {"name": draft.customer_name[:200], "fein": draft.fein,
                                               "state": draft.state, "naics_code": draft.naics_code})
            if made.ok:
                customer_id = made.data["id"]
            elif made.error and made.error.get("code") == "DUPLICATE_CUSTOMER":
                customer_id = made.error["context"].get("customerId")
            else:
                reasons.append(f"customer could not be created: {_err(made)}")
    else:
        reasons.append("no insured name or FEIN extracted: customer not created")
    out.customer_id = customer_id

    policy_id = None
    if customer_id and draft.effective_date and draft.total_insured_value:
        made = ex.call("create_policy", {
            "submission_id": draft.submission_id, "customer_id": customer_id,
            "effective_date": draft.effective_date.isoformat(),
            "expiration_date": draft.expiration_date.isoformat() if draft.expiration_date else None,
            "total_insured_value": draft.total_insured_value, "location_count": draft.location_count,
            "appetite_decision": draft.appetite_decision, "extraction_confidence": draft.extraction_confidence})
        if made.ok:
            policy_id = made.data["id"]
        elif made.error and made.error.get("code") == "DUPLICATE_SUBMISSION":
            policy_id = made.error["context"].get("policyId")
        else:
            reasons.append(f"policy record rejected by order-service: {_err(made)}")
    elif customer_id:
        missing = [n for n, v in (("effective date", draft.effective_date), ("total insured value",
                                                                             draft.total_insured_value)) if not v]
        reasons.append(f"policy record not created, missing {', '.join(missing)}")
    out.policy_id = policy_id

    if route.route == "auto_approve" and policy_id is None:
        # Nothing to approve: degrade to a review task carrying the reasons (the guard would refuse it on
        # the auto route, so the outcome records the switch instead).
        out.errors.append("auto-approve route but no policy record could be written")
        return
    if policy_id is not None:
        upd = ex.call("update_policy_status", {"policy_id": policy_id, "status": route.target_status,
                                               "reason": _reason_line(route)})
        out.status = upd.data["status"] if upd.ok else None
        if not upd.ok:
            out.errors.append(f"update_policy_status: {_err(upd)}")
    if route.route == "human_review":
        task = ex.call("create_review_task", {"submission_id": draft.submission_id, "policy_id": policy_id,
                                              "reasons": [r[:500] for r in (reasons or ["flagged for review"])][:50],
                                              "priority": route.priority})
        out.review_task_id = task.data["id"] if task.ok else None
        if not task.ok:
            out.errors.append(f"create_review_task: {_err(task)}")


def _err(r: ToolResult) -> str:
    e = r.error or {}
    v = "; ".join(f"{x.get('field')}: {x.get('message')}" for x in (e.get("violations") or [])[:3])
    return f"{e.get('code')}{' (' + v + ')' if v else ''}"


def _reason_line(route: RouteDecision) -> str:
    if route.route == "auto_approve":
        return "auto-approved: rules engine accepts, no review flags"
    return ("; ".join(route.reasons) or "flagged for review")[:500]


# ------------------------------------------------------------------ model-driven writer (LangGraph loop)
SYSTEM = """You write insurance submissions into order-service, the system of record, using the tools provided.
The routing decision is already made and you must follow it exactly:
- route auto_approve: make sure the customer exists (lookup_customer, else create_customer), create the policy
  record (create_policy), then set its status to APPROVED with update_policy_status.
- route human_review: make sure the customer exists, create the policy record if the required fields are present,
  set its status to PENDING_REVIEW, then open a review task (create_review_task) listing the review reasons.
  If the record cannot be created (missing or rejected fields), still open the review task, with the reason.
Use the field values given to you; never invent values. If a tool returns an error, read its code:
DUPLICATE_SUBMISSION / DUPLICATE_CUSTOMER carry the existing id in error.context: use it. VALIDATION_FAILED lists
the fields: fix the call if the right value is given to you, otherwise record the problem in the review task.
Call finish when done."""


class WriteLoopState(TypedDict):
    messages: list[dict[str, Any]]
    turns: int
    finished: bool


def build_write_graph(chat: ChatClient, ex: ToolExecutor, out: WriteOutcome):
    tools = anthropic_tools()

    def call_model(state: WriteLoopState) -> dict:
        req = ChatRequest(task="write_agent", prompt_version=WRITER_PROMPT_VERSION, system=SYSTEM,
                          messages=state["messages"], tools=tools, max_tokens=2000)
        resp = chat.complete(req)
        out.llm_calls.append(call_record(req.as_llm_request(), resp))  # type: ignore[arg-type]
        if not resp.ok:
            out.errors.append(f"write agent model unavailable: {resp.error}")
            return {"finished": True, "turns": state["turns"] + 1}
        msgs = state["messages"] + [{"role": "assistant", "content": resp.content}]
        return {"messages": msgs, "turns": state["turns"] + 1, "finished": not resp.tool_uses}

    def run_tools(state: WriteLoopState) -> dict:
        results, finished = [], False
        for use in [b for b in state["messages"][-1]["content"] if b.get("type") == "tool_use"]:
            r = ex.call(use["name"], use.get("input") or {})
            finished = finished or (use["name"] == "finish")
            results.append({"type": "tool_result", "tool_use_id": use["id"], "content": r.for_model(),
                            "is_error": not r.ok})
        return {"messages": state["messages"] + [{"role": "user", "content": results}], "finished": finished}

    def next_step(state: WriteLoopState) -> str:
        if state["finished"] or state["turns"] >= MAX_TURNS:
            return END
        return "tools"

    g = StateGraph(WriteLoopState)
    g.add_node("model", call_model)
    g.add_node("tools", run_tools)
    g.add_edge(START, "model")
    g.add_conditional_edges("model", next_step, {"tools": "tools", END: END})
    g.add_conditional_edges("tools", lambda s: END if s["finished"] else "model", {"model": "model", END: END})
    return g.compile()


def llm_write(chat: ChatClient, ex: ToolExecutor, draft: PolicyDraft, route: RouteDecision, out: WriteOutcome) -> None:
    facts = draft.model_dump(mode="json", exclude_none=True)
    brief = {"route": route.route, "target_status": route.target_status, "review_priority": route.priority,
             "review_reasons": route.reasons[:20], "record": facts}
    first = {"role": "user", "content": "Write this submission to order-service.\n\n" + json.dumps(brief, indent=1)}
    build_write_graph(chat, ex, out).invoke({"messages": [first], "turns": 0, "finished": False},
                                            {"recursion_limit": 2 * MAX_TURNS + 4})


# ------------------------------------------------------------------ verification
def verify(client: OrderServiceClient, draft: PolicyDraft, route: RouteDecision, out: WriteOutcome) -> None:
    """Read order-service back and compare with what the route requires."""
    key = f"{draft.submission_id}:verify"
    mism: list[str] = []
    try:
        page = client.list_policies(key, submissionId=draft.submission_id)
        tasks = client.list_review_tasks(key, draft.submission_id)
    except OrderServiceError as exc:
        out.mismatches = [f"verification read failed: {exc}"]
        out.verified = False
        return
    items = page.get("items", [])
    if len(items) > 1:
        mism.append(f"{len(items)} policy records for one submission")
    rec = items[0] if items else None
    if rec is None and (route.route == "auto_approve" or (draft.effective_date and draft.total_insured_value)):
        mism.append("no policy record")
    if rec is not None:
        out.policy_id, out.status = rec["id"], rec["status"]
        if rec["status"] != route.target_status:
            mism.append(f"status {rec['status']} != {route.target_status}")
        if rec["appetiteDecision"] != draft.appetite_decision:
            mism.append(f"appetiteDecision {rec['appetiteDecision']} != {draft.appetite_decision}")
        if draft.effective_date and rec["effectiveDate"] != draft.effective_date.isoformat():
            mism.append(f"effectiveDate {rec['effectiveDate']} != {draft.effective_date}")
        if draft.total_insured_value and abs(float(rec["totalInsuredValue"]) - draft.total_insured_value) > 0.5:
            mism.append(f"totalInsuredValue {rec['totalInsuredValue']} != {draft.total_insured_value}")
    open_tasks = [t for t in tasks if t["status"] == "OPEN"]
    if route.route == "human_review" and not open_tasks:
        mism.append("no open review task")
    if route.route == "auto_approve" and open_tasks:
        mism.append("review task opened on an auto-approved submission")
    if open_tasks:
        out.review_task_id = open_tasks[0]["id"]
    out.mismatches = mism
    out.verified = not mism


def write_submission(res: PipelineResult, route: RouteDecision, client: OrderServiceClient, mode: str,
                     chat: ChatClient | None = None, on_call=None) -> WriteOutcome:
    draft = PolicyDraft.from_result(res)
    out = WriteOutcome(mode=mode, route=route.route)
    calls: list[dict[str, Any]] = []

    def record(name: str, args: dict, r: ToolResult) -> None:
        calls.append({"tool": name, "ok": r.ok, "code": (r.error or {}).get("code"),
                      "attempts": (r.error or {}).get("attempts")})
        if on_call:
            on_call(name, args, r)

    ex = ToolExecutor(client, res.submission_id, route.route, draft.appetite_decision, on_call=record)
    n0 = len(client.calls)
    if mode == "llm" and chat is not None:
        llm_write(chat, ex, draft, route, out)
        verify(client, draft, route, out)
        if not out.verified:
            out.errors.append("write agent result failed verification: " + "; ".join(out.mismatches))
            out.fallback_used = True
            deterministic_write(ex, draft, route, out)
            verify(client, draft, route, out)
    else:
        deterministic_write(ex, draft, route, out)
        verify(client, draft, route, out)
    out.tool_calls = calls
    out.http_attempts = sum(c.attempts for c in client.calls[n0:])
    out.ok = out.verified
    return out
