"""The SubmitIQ pipeline as a LangGraph state graph.

    plan ─▶ classify ─▶ extract ─▶ validate ─▶ decide ─▶ summarize ─▶ route ─┬▶ auto_approve ─▶ END
     ▲         │                                                              └▶ human_review ─▶ END
     └─────────┘  (re-plan once if the model reclassified a document)

plan        typed ExtractionPlan: which tool on which document (planner.py)
classify    keyword rules; the model only on documents the plan sends to classify_llm
extract     runs the planned tools in a fixed phase order; `if_parser_fails` steps run only
            when the parser could not vouch for its own output
validate    consistency checks, confidence scoring, review routing  (unchanged pipeline step)
decide      deterministic appetite rules engine                     (unchanged pipeline step)
summarize   cited triage summary, citation-validated                (unchanged pipeline step)
route       auto_approve only if the rules accept, nothing is flagged and nothing is degraded
write       order-service through typed tools (writer.py); off unless SUBMITIQ_WRITE is set

The existing extractors, prompts and tool schemas are reused as they are, so the same inputs
give the same model requests (and the same replay cache keys) as the fixed pipeline.
"""
from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any, Callable, Optional, TypedDict

from langgraph.graph import END, START, StateGraph

from ..assemble import assemble
from ..classify import classify_llm, classify_rules
from ..extract.application_form import extract_application_form
from ..extract.email_parser import extract_email_headers
from ..extract.llm_models import DocClassification
from ..extract.loss_run import extract_loss_run
from ..extract.sov import extract_sov
from ..extract.types import DocExtraction
from ..llm import LLMClient, get_client
from ..llm.base import agent_model
from ..llm.chat import ChatClient, get_chat_client
from ..pipeline import VARIANTS, Pipeline
from ..result import PipelineResult
from ..runstate import RunState
from ..tracing import TracedLLM, tracer
from .orders_client import OrderServiceClient
from .planner import DocInventory, ExtractionPlan, inventory, make_plan
from .writer import RouteDecision, WriteOutcome, write_submission

MAX_PLAN_ROUNDS = 2


class AgentState(TypedDict, total=False):
    run: RunState
    inventory: list[DocInventory]
    plan: ExtractionPlan
    plan_rounds: int
    classifications: list[DocClassification]
    types_changed: bool
    route: RouteDecision
    write: Optional[WriteOutcome]
    path: list[str]


def _timed(res: PipelineResult, key: str, t0: float) -> None:
    res.timings_ms[key] = res.timings_ms.get(key, 0.0) + (time.perf_counter() - t0) * 1000


class SubmitIQAgent:
    """Builds and runs the graph for one backend. `write` is none | deterministic | llm."""

    name = "langgraph"

    def __init__(self, backend: str = "replay", write: str | None = None, planner: str | None = None,
                 client_factory: Callable[[], OrderServiceClient] | None = None):
        self.backend = backend
        self.llm: LLMClient = TracedLLM(get_client(backend))
        # Planning and tool calls are cheap decisions: they run on the agent model (Haiku by default).
        self.agent_llm: LLMClient = TracedLLM(get_client(backend, model=agent_model()))
        self.write_mode = write or os.environ.get("SUBMITIQ_WRITE", "none")
        self.planner = planner or os.environ.get("SUBMITIQ_PLANNER", "llm")
        self.client_factory = client_factory or OrderServiceClient
        self._chat: ChatClient | None = None
        self.pipe = Pipeline(VARIANTS["final"], self.llm)
        self.graph = self._build()

    # ------------------------------------------------------------------ nodes
    def plan(self, st: AgentState) -> dict:
        run, t0 = st["run"], time.perf_counter()
        docs = self.pipe._docs(run)
        replanning = bool(st.get("classifications"))
        known = {c.doc: c.doc_type for c in st.get("classifications", [])} if replanning else None
        items = inventory(docs, known)
        plan = make_plan(items, self.agent_llm, run.res.llm_calls, classify=not replanning, mode=self.planner)
        _timed(run.res, "plan", t0)
        return {"inventory": items, "plan": plan, "plan_rounds": st.get("plan_rounds", 0) + 1,
                "path": st.get("path", []) + ["plan"]}

    def classify(self, st: AgentState) -> dict:
        run, plan = st["run"], st["plan"]
        res, docs = run.res, self.pipe._docs(run)
        res.timings_ms["text_extraction"] = sum(d.timings_ms.get("text", 0.0) for d in docs)
        res.timings_ms["ocr"] = sum(d.timings_ms.get("ocr", 0.0) for d in docs)
        t0 = time.perf_counter()
        guessed = {i.name: i.guessed_type for i in st["inventory"]}
        out: list[DocClassification] = []
        for d in docs:
            label, conf = classify_rules(d)
            method = "rules"
            if d.name in plan.classify_docs():
                label, conf, method = classify_llm(d, self.llm, res.llm_calls, (label, conf))
            d.doc_type = label
            res.doc_types[d.name] = label
            out.append(DocClassification(doc=d.name, doc_type=label, confidence=round(conf, 3), method=method))
        _timed(res, "classify", t0)
        changed = any(c.doc_type != guessed.get(c.doc) for c in out)
        return {"classifications": out, "types_changed": changed, "path": st["path"] + ["classify"]}

    def extract(self, st: AgentState) -> dict:
        run, plan = st["run"], st["plan"]
        res, docs = run.res, self.pipe._docs(run)
        by_name = {d.name: d for d in docs}
        mode = self.pipe.cfg.normalization
        t0 = time.perf_counter()
        out: list[DocExtraction] = []
        parsed: dict[tuple[str, str], DocExtraction] = {}
        for step in plan.ordered([d.name for d in docs]):
            d = by_name[step.doc]
            if step.tool == "parse_application_form":
                ex = extract_application_form(d, mode=mode)
                if not ex.ok:
                    res.review_reasons.append(f"{d.name}: {ex.note}")
            elif step.tool == "parse_email_headers":
                ex = extract_email_headers(d)
            elif step.tool == "parse_sov_table":
                ex = extract_sov(d, mode=mode)
            elif step.tool == "parse_loss_run_table":
                ex = extract_loss_run(d, mode=mode)
            else:  # a model extraction
                parser = {"extract_application_llm": "parse_application_form", "extract_email_llm": "parse_email_headers",
                          "extract_sov_llm": "parse_sov_table", "extract_loss_run_llm": "parse_loss_run_table"}[step.tool]
                if step.when == "if_parser_fails":
                    p = parsed.get((d.name, parser))
                    failed = p is None or not p.ok or any(not v.passed for v in p.validations)
                    if not failed:
                        continue
                out += self.pipe._llm(d, res)
                continue
            parsed[(d.name, step.tool)] = ex
            out.append(ex)
        res.record, res.provenance = assemble(res.submission_id, out)
        run.extractions = out
        _timed(res, "extract", t0)
        return {"path": st["path"] + ["extract"]}

    def validate(self, st: AgentState) -> dict:
        self.pipe.validate(st["run"])
        return {"path": st["path"] + ["validate"]}

    def decide(self, st: AgentState) -> dict:
        self.pipe.decide(st["run"])
        return {"path": st["path"] + ["decide"]}

    def summarize(self, st: AgentState) -> dict:
        self.pipe.summarize(st["run"])
        return {"path": st["path"] + ["summarize"]}

    def route(self, st: AgentState) -> dict:
        res = st["run"].res
        outcome = res.decision.outcome
        if outcome == "accept" and not res.needs_review and not res.degraded_reasons:
            r = RouteDecision(route="auto_approve", target_status="APPROVED", priority="LOW")
        else:
            reasons = list(dict.fromkeys(res.review_reasons))
            reasons += [f"infrastructure: {x}" for x in res.degraded_reasons]
            if outcome in ("refer", "decline"):
                reasons += [f"appetite {outcome}: {h.message}" for h in res.decision.reasons if h.outcome == outcome]
            if outcome is None:
                reasons.append("no appetite decision")
            priority = "HIGH" if outcome == "decline" or res.degraded_reasons else "NORMAL"
            r = RouteDecision(route="human_review", target_status="PENDING_REVIEW", priority=priority,
                              reasons=reasons[:50] or ["flagged for review"])
        return {"route": r, "path": st["path"] + ["route"]}

    def _write(self, st: AgentState, node: str) -> dict:
        run, route = st["run"], st["route"]
        res = run.res
        if self.write_mode == "none":
            return {"write": None, "path": st["path"] + [node]}
        t0 = time.perf_counter()
        client = self.client_factory()
        if self.write_mode == "llm" and self._chat is None:
            self._chat = get_chat_client(self.backend, agent_model())
        t = tracer()

        def on_call(name: str, args: dict, r: Any) -> None:
            with t.observe(f"tool:{name}", as_type="tool", input=args) as obs:
                obs.update(output=r.data if r.ok else r.error, level="DEFAULT" if r.ok else "WARNING")

        try:
            out = write_submission(res, route, client, self.write_mode, chat=self._chat, on_call=on_call)
        finally:
            client.close()
        res.llm_calls += out.llm_calls
        if not out.ok:
            res.degraded_reasons.append("order-service write not verified: " + "; ".join(out.mismatches + out.errors)[:300])
        _timed(res, "write", t0)
        return {"write": out, "path": st["path"] + [node]}

    def auto_approve(self, st: AgentState) -> dict:
        return self._write(st, "auto_approve")

    def human_review(self, st: AgentState) -> dict:
        return self._write(st, "human_review")

    # ------------------------------------------------------------------ graph
    def _build(self):
        g = StateGraph(AgentState)
        for name in ("plan", "classify", "extract", "validate", "decide", "summarize", "route",
                     "auto_approve", "human_review"):
            g.add_node(name, getattr(self, name))
        g.add_edge(START, "plan")
        # After a re-plan the types are final: go straight to extraction.
        g.add_conditional_edges("plan", lambda s: "extract" if s.get("classifications") else "classify",
                                {"classify": "classify", "extract": "extract"})
        g.add_conditional_edges(
            "classify",
            lambda s: "plan" if s.get("types_changed") and s.get("plan_rounds", 0) < MAX_PLAN_ROUNDS else "extract",
            {"plan": "plan", "extract": "extract"})
        g.add_edge("extract", "validate")
        g.add_edge("validate", "decide")
        g.add_edge("decide", "summarize")
        g.add_edge("summarize", "route")
        g.add_conditional_edges("route", lambda s: s["route"].route,
                                {"auto_approve": "auto_approve", "human_review": "human_review"})
        g.add_edge("auto_approve", END)
        g.add_edge("human_review", END)
        return g.compile()

    def mermaid(self) -> str:
        return self.graph.get_graph().draw_mermaid()

    def run(self, pkg: Path) -> PipelineResult:
        t = tracer()
        st = self.pipe.start(pkg)
        st.res.pipeline = self.name
        with t.run("submitiq-agent", pkg.name, {"backend": self.backend, "write": self.write_mode,
                                                "planner": self.planner}) as root:
            final: AgentState = self.graph.invoke({"run": st, "path": []},
                                                  {"callbacks": t.graph_callbacks(), "recursion_limit": 40,
                                                   "run_name": "submitiq-graph"})
            res = self.pipe.finish(final["run"])
            write = final.get("write")
            res.agent = {
                "plan": final["plan"].model_dump(),
                "plan_rounds": final.get("plan_rounds", 1),
                "classifications": [c.model_dump() for c in final.get("classifications", [])],
                "route": final["route"].model_dump(),
                "write": write.model_dump(mode="json") if write else None,
                "path": final.get("path", []),
                "trace_id": t.trace_id(),
            }
            root.update(output={"decision": res.decision.outcome, "route": final["route"].route,
                                "needs_review": res.needs_review,
                                "write": (write.status if write else None)},
                        metadata={"cost_usd": round(sum(c.cost_usd for c in res.llm_calls), 5)})
        t.flush()
        return res
