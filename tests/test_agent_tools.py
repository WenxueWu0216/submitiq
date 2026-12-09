"""Typed tools, retries, guards and both writers, against an in-memory order-service."""
from datetime import date

import httpx
import pytest

from submitiq.agent.orders_client import OrderServiceClient, OrderServiceError, RetryPolicy
from submitiq.agent.tools import ToolExecutor, anthropic_tools
from submitiq.agent.writer import PolicyDraft, RouteDecision, WriteOutcome, deterministic_write, verify, write_submission
from submitiq.llm.chat import ChatResponse
from submitiq.result import PipelineResult
from submitiq.schema import Submission

from .fake_orders import FakeOrderService


def _result(sub="SUB-T1", decision="accept") -> PipelineResult:
    rec = Submission(submission_id=sub)
    rec.insured.named_insured = "Lone Star Storage, LLC"
    rec.insured.fein = "74-1234567"
    rec.insured.mailing_address.state = "TX"
    rec.policy.effective_date = date(2026, 7, 1)
    rec.policy.expiration_date = date(2027, 7, 1)
    rec.totals.total_tiv = 4_250_000.0
    rec.totals.location_count = 2
    res = PipelineResult(submission_id=sub, pipeline="langgraph", record=rec)
    res.decision.outcome = decision
    return res


APPROVE = RouteDecision(route="auto_approve", target_status="APPROVED")
REVIEW = RouteDecision(route="human_review", target_status="PENDING_REVIEW", reasons=["conflict: insured.fein"])


def test_tool_schemas_are_typed():
    tools = {t["name"]: t for t in anthropic_tools()}
    assert {"lookup_customer", "create_customer", "create_policy", "update_policy_status",
            "create_review_task", "list_policies", "finish"} <= set(tools)
    cp = tools["create_policy"]["input_schema"]
    assert cp["properties"]["appetite_decision"]["enum"] == ["ACCEPT", "REFER", "DECLINE"]
    assert set(cp["required"]) >= {"submission_id", "customer_id", "effective_date", "total_insured_value"}


def test_retries_transient_errors_then_succeeds():
    fake = FakeOrderService(fail_first={"POST /api/v1/customers": 2})
    c = fake.client()
    out = c.create_customer("k", {"name": "Flaky Co"})
    assert out["id"] == 1 and fake.requests.count("POST /api/v1/customers") == 3
    assert c.calls[-1].attempts == 3


def test_gives_up_after_max_attempts_and_never_retries_4xx():
    fake = FakeOrderService(fail_first={"POST /api/v1/customers": 9})
    c = fake.client()
    with pytest.raises(OrderServiceError) as e:
        c.create_customer("k", {"name": "Down Co"})
    assert e.value.code == "SERVICE_UNAVAILABLE" and e.value.attempts == 4
    fake2 = FakeOrderService()
    c2 = fake2.client()
    with pytest.raises(OrderServiceError) as e2:
        c2.create_policy("k", {"submissionId": "S", "customerId": 99})
    assert e2.value.code == "CUSTOMER_NOT_FOUND" and fake2.requests.count("POST /api/v1/policies") == 1


def test_unreachable_service_is_a_typed_error():
    def boom(req):
        raise httpx.ConnectError("refused")
    c = OrderServiceClient(base_url="http://x", transport=httpx.MockTransport(boom),
                           retry=RetryPolicy(max_attempts=2, base_delay_s=0, max_delay_s=0))
    with pytest.raises(OrderServiceError) as e:
        c.list_policies("k")
    assert e.value.code == "UNREACHABLE" and e.value.attempts == 2


def test_executor_validates_before_calling_and_enforces_the_route():
    fake = FakeOrderService()
    ex = ToolExecutor(fake.client(), "SUB-T1", "human_review", "REFER")
    bad = ex.call("create_policy", {"submission_id": "SUB-T1", "customer_id": 1, "effective_date": "2026-07-01",
                                    "total_insured_value": -5, "appetite_decision": "REFER"})
    assert not bad.ok and bad.error["code"] == "VALIDATION_FAILED" and fake.requests == []
    assert ex.call("update_policy_status", {"policy_id": 1, "status": "APPROVED", "reason": "x"}).error["code"] == "NOT_ALLOWED"
    other = ex.call("create_review_task", {"submission_id": "SUB-OTHER", "reasons": ["x"]})
    assert other.error["code"] == "NOT_ALLOWED"
    wrong = ex.call("create_policy", {"submission_id": "SUB-T1", "customer_id": 1, "effective_date": "2026-07-01",
                                      "total_insured_value": 5, "appetite_decision": "ACCEPT"})
    assert wrong.error["code"] == "NOT_ALLOWED" and fake.requests == []


def test_deterministic_writer_approve_and_review():
    fake = FakeOrderService(fail_first={"POST /api/v1/policies": 1})
    out = write_submission(_result("SUB-A"), APPROVE, fake.client(), "deterministic")
    assert out.ok and out.status == "APPROVED" and len(fake.policies) == 1 and fake.tasks == []
    out2 = write_submission(_result("SUB-B", "refer"), REVIEW, fake.client(), "deterministic")
    assert out2.ok and out2.status == "PENDING_REVIEW" and fake.tasks[0]["reasons"] == ["conflict: insured.fein"]
    assert len(fake.customers) == 1          # same FEIN: the customer was looked up, not duplicated
    again = write_submission(_result("SUB-B", "refer"), REVIEW, fake.client(), "deterministic")
    assert again.ok and len(fake.policies) == 2 and len(fake.tasks) == 1   # idempotent


def test_missing_required_field_goes_to_a_review_task_without_a_record():
    res = _result("SUB-C", "refer")
    res.record.policy.effective_date = None
    fake = FakeOrderService()
    out = write_submission(res, REVIEW, fake.client(), "deterministic")
    assert out.ok and fake.policies == [] and "missing effective date" in fake.tasks[0]["reasons"][-1]


class ScriptedChat:
    """Plays back a fixed sequence of model turns; records what it was sent."""

    def __init__(self, turns):
        self.turns, self.seen = list(turns), []

    def complete(self, req):
        self.seen.append(req)
        if not self.turns:
            return ChatResponse(error="script exhausted")
        return ChatResponse(content=self.turns.pop(0), model="claude-haiku-5-5", input_tokens=100, output_tokens=20)


def _use(i, name, args):
    return [{"type": "tool_use", "id": f"t{i}", "name": name, "input": args}]


def test_llm_writer_recovers_from_a_tool_error():
    script = [
        _use(1, "lookup_customer", {"fein": "74-1234567"}),
        _use(2, "create_customer", {"name": "Lone Star Storage, LLC", "fein": "74-1234567", "state": "TX"}),
        # wrong decision first: the guard refuses it and the model corrects itself
        _use(3, "create_policy", {"submission_id": "SUB-L", "customer_id": 1, "effective_date": "2026-07-01",
                                  "total_insured_value": 4250000, "appetite_decision": "REFER"}),
        _use(4, "create_policy", {"submission_id": "SUB-L", "customer_id": 1, "effective_date": "2026-07-01",
                                  "expiration_date": "2027-07-01", "total_insured_value": 4250000,
                                  "location_count": 2, "appetite_decision": "ACCEPT"}),
        _use(5, "update_policy_status", {"policy_id": 1, "status": "APPROVED", "reason": "auto-approved"}),
        _use(6, "finish", {"outcome": "written", "summary": "done"}),
    ]
    chat, fake = ScriptedChat(script), FakeOrderService()
    out = write_submission(_result("SUB-L"), APPROVE, fake.client(), "llm", chat=chat)
    assert out.ok and not out.fallback_used and out.status == "APPROVED"
    assert [c["code"] for c in out.tool_calls][:4] == ["CUSTOMER_NOT_FOUND", None, "NOT_ALLOWED", None]
    assert len(out.llm_calls) == 6 and out.llm_calls[0].task == "write_agent"
    last = chat.seen[3].messages[-1]["content"][0]
    assert last["is_error"] and "NOT_ALLOWED" in last["content"]


def test_llm_writer_falls_back_when_the_model_stops_early():
    chat, fake = ScriptedChat([_use(1, "finish", {"outcome": "failed", "summary": "gave up"})]), FakeOrderService()
    out = write_submission(_result("SUB-F", "refer"), REVIEW, fake.client(), "llm", chat=chat)
    assert out.fallback_used and out.ok and fake.tasks and fake.policies[0]["status"] == "PENDING_REVIEW"


def test_verify_catches_a_duplicate_or_wrong_status():
    fake = FakeOrderService()
    c = fake.client()
    draft = PolicyDraft.from_result(_result("SUB-V"))
    out = WriteOutcome(mode="x", route="auto_approve")
    ex = ToolExecutor(c, "SUB-V", "human_review", "ACCEPT")
    deterministic_write(ex, draft, REVIEW, out)
    verify(c, draft, APPROVE, out)
    assert not out.verified and any("status PENDING_REVIEW" in m for m in out.mismatches)
