"""The AgentScope flow with a scripted model against the in-memory order-service."""
import asyncio
import json
from pathlib import Path

import pytest

pytest.importorskip("agentscope")

from agentscope.formatter import AnthropicChatFormatter  # noqa: E402
from agentscope.message import TextBlock, ToolCallBlock  # noqa: E402
from agentscope.model import AnthropicChatModel, ChatModelBase, ChatResponse  # noqa: E402

from agentscope_flow.flow import run_flow  # noqa: E402
from submitiq.pipeline import build_pipeline  # noqa: E402

from .fake_orders import FakeOrderService  # noqa: E402

PKG = sorted((Path(__file__).resolve().parents[1] / "data" / "submissions" / "test").iterdir())[0]


class Scripted(ChatModelBase):
    def __init__(self, turns):
        from agentscope.credential import AnthropicCredential
        super().__init__(credential=AnthropicCredential(api_key="unused"), model="scripted",
                         parameters=AnthropicChatModel.Parameters(), stream=False)
        self.formatter = AnthropicChatFormatter()
        self.turns = list(turns)
        self.tool_names: list[list[str]] = []

    async def _call_api(self, model_name, messages, tools=None, tool_choice=None, **kw):
        self.tool_names.append(sorted(t.get("name") or t.get("function", {}).get("name", "") for t in tools or []))
        return self.turns.pop(0) if self.turns else ChatResponse(content=[TextBlock(text="done")], is_last=True)


def _call(i, name, args):
    return ChatResponse(content=[ToolCallBlock(id=f"c{i}", name=name, input=json.dumps(args))], is_last=True)


def test_classify_then_write_through_agentscope_tools():
    res = build_pipeline("final").run(PKG)
    classes = {"documents": [{"doc": d, "doc_type": t} for d, t in res.doc_types.items()]}
    classifier = Scripted([_call(1, "GenerateStructuredOutput", classes)])
    r = res.record
    recorder = Scripted([
        _call(1, "lookup_customer", {"name": r.insured.named_insured}),
        _call(2, "create_customer", {"name": r.insured.named_insured}),
        _call(3, "create_policy", {"submission_id": res.submission_id, "customer_id": 1,
                                   "effective_date": r.policy.effective_date.isoformat(),
                                   "total_insured_value": r.totals.total_tiv,
                                   "appetite_decision": (res.decision.outcome or "refer").upper()}),
        _call(4, "update_policy_status", {"policy_id": 1, "status": "APPROVED", "reason": "try the wrong status"}),
        _call(5, "update_policy_status", {"policy_id": 1, "status": "PENDING_REVIEW", "reason": "flagged"}),
        _call(6, "create_review_task", {"submission_id": res.submission_id, "policy_id": 1,
                                        "reasons": ["refer"], "priority": "NORMAL"}),
        _call(7, "finish", {"outcome": "written", "summary": "ok"}),
    ])
    fake = FakeOrderService()
    out = asyncio.run(run_flow(PKG, res, fake.client(), classifier, recorder))
    assert out.classification_matches_pipeline
    assert out.route.route == "human_review"
    assert out.write.verified, out.write.mismatches
    codes = [c["code"] for c in out.write.tool_calls]
    assert "NOT_ALLOWED" in codes                    # the guard refused APPROVED on a review route
    assert "create_policy" in recorder.tool_names[0]  # the typed tools were offered to the model
    assert fake.policies[0]["status"] == "PENDING_REVIEW" and len(fake.tasks) == 1
