"""order-service endpoints as typed tools for function calling.

Each tool has a pydantic input model. Its JSON schema is what the model sees
(`anthropic_tools()`), and the same model validates the arguments before any HTTP
call, so a malformed call never reaches the system of record. It is answered with a
VALIDATION_FAILED tool error the model can correct.

`ToolExecutor` is the only way the write step touches order-service, whether the
caller is the model (tool-calling loop) or the deterministic writer. It also enforces
the route: on an auto-approve route the only allowed status is APPROVED and no
review task may be opened; on a review route APPROVED is refused. The model cannot
change the route, the submission it writes, or the appetite decision.
"""
from __future__ import annotations

import json
from datetime import date
from typing import Any, Callable, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from .orders_client import OrderServiceClient, OrderServiceError

SUBMISSION_ID = r"^[A-Za-z0-9_.-]{1,64}$"


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LookupCustomer(_Args):
    """Find an existing customer by FEIN (exact) or by name (normalized: case, punctuation, LLC/Inc ignored)."""
    fein: Optional[str] = Field(None, pattern=r"^\d{2}-?\d{7}$", description="9-digit FEIN, NN-NNNNNNN or NNNNNNNNN")
    name: Optional[str] = Field(None, min_length=1, max_length=200, description="Named insured")

    @model_validator(mode="after")
    def _one(self) -> "LookupCustomer":
        if not (self.fein or self.name):
            raise ValueError("give fein or name")
        return self


class CreateCustomer(_Args):
    """Create a customer. Fails with DUPLICATE_CUSTOMER (context.customerId) if the FEIN already exists."""
    name: str = Field(min_length=1, max_length=200)
    fein: Optional[str] = Field(None, pattern=r"^\d{2}-?\d{7}$")
    state: Optional[str] = Field(None, pattern=r"^[A-Z]{2}$", description="2-letter mailing state")
    naics_code: Optional[str] = Field(None, pattern=r"^\d{6}$")


class CreatePolicy(_Args):
    """Create the policy record for this submission in status SUBMITTED. Fails with DUPLICATE_SUBMISSION
    (context.policyId) if one already exists: then use that policy instead of creating another."""
    submission_id: str = Field(pattern=SUBMISSION_ID)
    customer_id: int = Field(ge=1)
    effective_date: date
    expiration_date: Optional[date] = None
    total_insured_value: float = Field(gt=0, le=10_000_000_000)
    location_count: Optional[int] = Field(None, ge=1, le=10_000)
    appetite_decision: Literal["ACCEPT", "REFER", "DECLINE"]
    extraction_confidence: Optional[float] = Field(None, ge=0, le=1)

    @model_validator(mode="after")
    def _dates(self) -> "CreatePolicy":
        if self.expiration_date and self.expiration_date <= self.effective_date:
            raise ValueError("expiration_date must be after effective_date")
        return self


class UpdatePolicyStatus(_Args):
    """Move a policy to a new status. Setting the current status again is a no-op."""
    policy_id: int = Field(ge=1)
    status: Literal["APPROVED", "PENDING_REVIEW", "DECLINED", "BOUND"]
    reason: str = Field(min_length=1, max_length=500)


class CreateReviewTask(_Args):
    """Open a human review task for this submission (idempotent: returns the open task if one exists)."""
    submission_id: str = Field(pattern=SUBMISSION_ID)
    policy_id: Optional[int] = Field(None, ge=1, description="The policy record, if one was created")
    reasons: list[str] = Field(min_length=1, max_length=50, description="Why a person must look at it")
    priority: Literal["LOW", "NORMAL", "HIGH"] = "NORMAL"


class ListPolicies(_Args):
    """List policy records, e.g. to check what exists for a submission."""
    submission_id: Optional[str] = Field(None, pattern=SUBMISSION_ID)
    status: Optional[Literal["SUBMITTED", "PENDING_REVIEW", "APPROVED", "DECLINED", "BOUND"]] = None


class Finish(_Args):
    """Call once the record and its status (and review task, if needed) are written, or if it cannot be done."""
    outcome: Literal["written", "failed"]
    summary: str = Field(max_length=1000)


def _create_policy(c: OrderServiceClient, key: str, a: CreatePolicy) -> Any:
    body = {"submissionId": a.submission_id, "customerId": a.customer_id, "effectiveDate": a.effective_date.isoformat(),
            "expirationDate": a.expiration_date.isoformat() if a.expiration_date else None,
            "totalInsuredValue": a.total_insured_value, "locationCount": a.location_count,
            "appetiteDecision": a.appetite_decision, "extractionConfidence": a.extraction_confidence}
    return c.create_policy(key, body)


def _create_review_task(c: OrderServiceClient, key: str, a: CreateReviewTask) -> Any:
    return c.create_review_task(key, {"submissionId": a.submission_id, "policyId": a.policy_id,
                                      "reasons": [r[:500] for r in a.reasons], "priority": a.priority})


HANDLERS: dict[str, tuple[type[_Args], Callable[[OrderServiceClient, str, Any], Any]]] = {
    "lookup_customer": (LookupCustomer, lambda c, k, a: c.lookup_customer(k, fein=a.fein, name=a.name)),
    "create_customer": (CreateCustomer, lambda c, k, a: c.create_customer(
        k, {"name": a.name, "fein": a.fein, "state": a.state, "naicsCode": a.naics_code})),
    "create_policy": (CreatePolicy, _create_policy),
    "update_policy_status": (UpdatePolicyStatus, lambda c, k, a: c.update_status(
        k, a.policy_id, {"status": a.status, "reason": a.reason})),
    "create_review_task": (CreateReviewTask, _create_review_task),
    "list_policies": (ListPolicies, lambda c, k, a: c.list_policies(k, submissionId=a.submission_id, status=a.status)),
    "finish": (Finish, lambda c, k, a: {"acknowledged": True}),
}


def anthropic_tools() -> list[dict[str, Any]]:
    out = []
    for name, (model, _) in HANDLERS.items():
        schema = model.model_json_schema()
        schema.pop("title", None)
        out.append({"name": name, "description": (model.__doc__ or "").strip(), "input_schema": schema})
    return out


Route = Literal["auto_approve", "human_review"]


class ToolResult(BaseModel):
    tool: str
    ok: bool
    data: Any = None
    error: Optional[dict[str, Any]] = None

    def for_model(self) -> str:
        """Compact JSON for the model: ids and statuses, no timestamps."""
        if not self.ok:
            return json.dumps({"error": self.error})
        return json.dumps({"result": _stable(self.data)}, default=str)


def _stable(v: Any) -> Any:
    if isinstance(v, dict):
        return {k: _stable(x) for k, x in v.items() if k not in ("createdAt", "updatedAt", "changedAt", "timestamp")}
    if isinstance(v, list):
        return [_stable(x) for x in v]
    return v


class ToolExecutor:
    """Validates, guards and runs tool calls for one submission on one route."""

    def __init__(self, client: OrderServiceClient, submission_id: str, route: Route, decision: str,
                 on_call: Callable[[str, dict, ToolResult], None] | None = None):
        self.client, self.submission_id, self.route, self.decision = client, submission_id, route, decision
        self.on_call = on_call
        self.history: list[ToolResult] = []

    def _guard(self, name: str, a: Any) -> str | None:
        sub = getattr(a, "submission_id", None)
        if sub is not None and sub != self.submission_id:
            return f"this run may only write submission {self.submission_id}"
        if name == "create_policy" and a.appetite_decision != self.decision:
            return f"appetite_decision must be {self.decision} (decided by the rules engine)"
        if name == "update_policy_status":
            allowed = {"auto_approve": {"APPROVED"}, "human_review": {"PENDING_REVIEW"}}[self.route]
            if a.status not in allowed:
                return f"on route {self.route} the only allowed status is {sorted(allowed)[0]}"
        if name == "create_review_task" and self.route == "auto_approve":
            return "an auto-approved submission gets no review task"
        return None

    def call(self, name: str, args: dict[str, Any]) -> ToolResult:
        if name not in HANDLERS:
            res = ToolResult(tool=name, ok=False, error={"code": "UNKNOWN_TOOL", "message": f"no tool {name!r}"})
        else:
            model, fn = HANDLERS[name]
            try:
                parsed = model.model_validate(args)
            except ValidationError as exc:
                res = ToolResult(tool=name, ok=False, error={
                    "code": "VALIDATION_FAILED", "message": "arguments do not match the tool schema",
                    "violations": [{"field": ".".join(map(str, e["loc"])), "message": e["msg"]} for e in exc.errors()]})
            else:
                refusal = self._guard(name, parsed)
                if refusal:
                    res = ToolResult(tool=name, ok=False, error={"code": "NOT_ALLOWED", "message": refusal})
                else:
                    try:
                        res = ToolResult(tool=name, ok=True, data=fn(self.client, self.submission_id, parsed))
                    except OrderServiceError as exc:
                        res = ToolResult(tool=name, ok=False, error=exc.as_dict())
        self.history.append(res)
        if self.on_call:
            self.on_call(name, args, res)
        return res
