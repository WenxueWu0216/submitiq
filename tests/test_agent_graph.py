"""The LangGraph agent: identical to the fixed pipeline under the policy planner, plan repair, routing."""
import json
from pathlib import Path

import pytest

from submitiq.agent.graph import SubmitIQAgent
from submitiq.agent.planner import DocInventory, ExtractionPlan, PlanStep, make_plan, policy_plan, repair
from submitiq.llm.base import LLMResponse
from submitiq.pipeline import build_pipeline

DATA = Path(__file__).resolve().parents[1] / "data" / "submissions" / "test"


def _view(res):
    d = json.loads(res.model_dump_json(exclude={"pipeline", "timings_ms", "agent"}))
    d["llm_calls"] = [(c["task"], c["source"]) for c in d["llm_calls"]]
    return d


@pytest.mark.parametrize("pkg", sorted(DATA.iterdir())[:3], ids=lambda p: p.name)
def test_policy_planner_reproduces_the_fixed_pipeline(pkg, monkeypatch):
    monkeypatch.setenv("SUBMITIQ_PLANNER", "policy")
    assert _view(build_pipeline("final").run(pkg)) == _view(build_pipeline("langgraph").run(pkg))


def test_graph_path_and_route():
    agent = SubmitIQAgent("replay", planner="policy")
    res = agent.run(sorted(DATA.iterdir())[0])
    assert res.agent["path"][:7] == ["plan", "classify", "extract", "validate", "decide", "summarize", "route"]
    assert res.agent["path"][-1] in ("auto_approve", "human_review")
    assert res.agent["route"]["route"] == ("auto_approve" if res.agent["path"][-1] == "auto_approve" else "human_review")


ITEMS = [
    DocInventory(name="app.pdf", ext=".pdf", pages=3, scanned=False, text_chars=5000, guessed_type="application",
                 guess_confidence=0.99),
    DocInventory(name="sov.xlsx", ext=".xlsx", pages=1, scanned=False, text_chars=900, guessed_type="sov",
                 guess_confidence=0.7),
]


def test_repair_drops_bad_steps_and_fills_gaps():
    plan = ExtractionPlan(source="llm", steps=[
        PlanStep(doc="app.pdf", tool="parse_sov_table"),            # wrong type
        PlanStep(doc="ghost.pdf", tool="parse_application_form"),   # unknown document
        PlanStep(doc="sov.xlsx", tool="extract_sov_llm", when="if_parser_fails"),  # no parser planned
    ])
    out = repair(plan, ITEMS, classify=True)
    tools = {(s.doc, s.tool, s.when) for s in out.steps}
    assert ("sov.xlsx", "extract_sov_llm", "always") in tools
    assert ("app.pdf", "parse_application_form", "always") in tools and ("app.pdf", "extract_application_llm", "always") in tools
    assert out.source == "llm+repaired" and len(out.notes) == 4


class _FakeLLM:
    def __init__(self, tool_input):
        self.tool_input = tool_input

    def complete(self, req):
        return LLMResponse(tool_input=self.tool_input, model="claude-haiku-5-5", input_tokens=10, output_tokens=5)


def test_model_plan_is_used_when_valid_and_policy_when_not():
    good = {"rationale": "cheap", "steps": [
        {"doc": "app.pdf", "tool": "parse_application_form", "when": "always", "reason": ""},
        {"doc": "app.pdf", "tool": "extract_application_llm", "when": "if_parser_fails", "reason": "save cost"},
        {"doc": "sov.xlsx", "tool": "classify_llm", "when": "always", "reason": "unsure"},
        {"doc": "sov.xlsx", "tool": "parse_sov_table", "when": "always", "reason": ""}]}
    calls = []
    plan = make_plan(ITEMS, _FakeLLM(good), calls, mode="llm")
    assert plan.source == "llm" and len(plan.steps) == 4 and calls[0].task == "plan"
    bad = make_plan(ITEMS, _FakeLLM({"steps": [{"doc": "app.pdf", "tool": "rm_rf"}]}), [], mode="llm")
    assert bad.source == "policy" and "schema validation" in bad.notes[0]
    assert policy_plan(ITEMS).classify_docs() == {"sov.xlsx"}
