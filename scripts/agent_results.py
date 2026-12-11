"""Write the agent results block of RESULTS.md from evals/results/ (no number is typed by hand).

    python scripts/agent_results.py

Fills the text between <!-- AGENT-RESULTS:START --> and <!-- AGENT-RESULTS:END --> in RESULTS.md.
Uses the newest result file of each kind; a kind with no file is reported as not run.
"""
from __future__ import annotations

import glob
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RES = ROOT / "evals" / "results"
START, END = "<!-- AGENT-RESULTS:START -->", "<!-- AGENT-RESULTS:END -->"


def newest(pattern: str) -> dict | None:
    files = sorted(glob.glob(str(RES / pattern)))
    return json.loads(Path(files[-1]).read_text()) | {"_file": Path(files[-1]).name} if files else None


def pct(x: float | None) -> str:
    return "n/a" if x is None else f"{100 * x:.1f}"


ROWS = [
    ("Field F1", lambda m: pct(m["fields"]["overall"]["f1"])),
    ("Critical-field F1", lambda m: pct(m["fields"]["critical"]["f1"])),
    ("Appetite decision accuracy", lambda m: pct(m["decision"]["accuracy"])),
    ("Declines predicted as accept", lambda m: str(m["decision"]["declines_predicted_accept"])),
    ("**Silent critical-error rate**", lambda m: pct(m["review"]["silent_critical_error_rate"])),
    ("Review-queue rate", lambda m: pct(m["review"]["review_rate"])),
    ("Degraded (model answer missing)", lambda m: pct(m["review"]["degraded_rate"])),
    ("Conflict detection P / R", lambda m: f"{pct(m['conflicts']['precision'])} / {pct(m['conflicts']['recall'])}"),
    ("**Cost per submission (USD)**", lambda m: f"{m['cost']['usd_per_submission']:.4f}"),
    ("Answered model calls per submission", lambda m: f"{sum(v for k, v in m['cost']['llm_calls_by_source'].items() if 'miss' not in k) / m['n_submissions']:.2f}"),
]


def table(cols: list[tuple[str, dict | None]]) -> list[str]:
    out = ["| | " + " | ".join(c for c, _ in cols) + " |", "|---|" + "---|" * len(cols)]
    for name, f in ROWS:
        out.append(f"| {name} | " + " | ".join(f(d["metrics"]) if d else "not run" for _, d in cols) + " |")
    out.append("| Result file | " + " | ".join(f"`{d['_file']}`" if d else "-" for _, d in cols) + " |")
    return out


def main() -> int:
    old_test = newest("*_final_test_anthropic.json")
    new_test = newest("*_langgraph_test_replay_agent.json")
    old_all, new_all = newest("*_final_all_replay_agent_baseline.json"), newest("*_langgraph_all_replay_agent.json")
    new_dev = newest("*_langgraph_dev_replay_agent.json")
    live_new, live_old = newest("*_langgraph_all_anthropic_prod.json"), newest("*_final_all_anthropic_prod.json")
    integ = newest("*_integration_deterministic_*.json")
    integ_llm = newest("*_integration_llm_*.json")

    L: list[str] = []
    L += ["### 1. Old pipeline vs LangGraph agent", ""]
    L += ["**Test split, 40 held-out submissions.** Old = the fixed pipeline's live run on the production model "
          f"(`{(old_test or {}).get('meta', {}).get('model', '?')}`). New = the LangGraph agent replaying those same "
          "recorded model answers.", ""]
    L += table([("Old: fixed pipeline, live", old_test), ("New: LangGraph agent", new_test)]) + [""]
    if new_test:
        a = new_test["metrics"]["agent"]
        routes = Counter((s["decision_gold"], s["agent"]["route"]) for s in new_test["submissions"])
        L += [f"Agent routing on test: {a['routes'].get('auto_approve', 0)} auto-approved, "
              f"{a['routes'].get('human_review', 0)} to human review. By ground truth: "
              f"{routes[('accept', 'auto_approve')]} of {routes[('accept', 'auto_approve')] + routes[('accept', 'human_review')]} "
              f"accepts auto-approved, {routes[('refer', 'auto_approve')] + routes[('decline', 'auto_approve')]} refers/declines "
              f"auto-approved. Plan source: " + ", ".join(f"{k} {v}" for k, v in a["plan_sources"].items()) + ".", ""]
    L += ["**All 120 submissions, replay backend.** Recorded production-model answers exist for the 40 test packages "
          "only, so on the 80 dev packages every model call abstains and those numbers measure the deterministic "
          "parts (parsers, checks, rules) and are marked degraded.", ""]
    L += table([("Old: fixed pipeline", old_all), ("New: LangGraph agent", new_all), ("New, dev split only", new_dev)])
    L += [""]
    L += ["**Live production-model run on all 120 (`make eval-agent-live`).**", ""]
    if live_new:
        L += table([("Old: fixed pipeline, live", live_old), ("New: LangGraph agent, live", live_new)]) + [""]
    else:
        L += ["Not run yet: the environment these results were produced in had no Anthropic API key. "
              "`make eval-agent-live` runs it once (agent on all 120 with the production model for extraction and "
              "the Haiku planner, recorded; then the fixed pipeline on the same recorded answers). "
              "Rerun this script afterwards to fill this table.", ""]
    L += ["### 2. Integration eval: records in order-service (20 cases)", ""]
    for name, d in (("deterministic writer", integ), ("model writer (typed tool calls, Haiku)", integ_llm)):
        if not d:
            L += [f"- **{name}**: not run yet (needs an API key; `make integration-eval-llm`).", ""]
            continue
        s = d["summary"]
        L += [f"- **{name}** (`{d['_file']}`): **{s['pass_rate'] * 100:.0f}% of cases pass** "
              f"({round(s['pass_rate'] * s['n_cases'])}/{s['n_cases']}). Checks: "
              + ", ".join(f"{k} {v * 100:.0f}%" for k, v in s["check_rates"].items())
              + f". {s['cases_with_injected_faults']} cases had two 503s injected on one write; "
              f"{s['retried_ok']} of them still ended with exactly one correct record. "
              f"Outage scenario (nothing listening): {'pass' if s['outage_scenario_pass'] else 'FAIL'}. "
              f"Routes: " + ", ".join(f"{k} {v}" for k, v in s["routes"].items()) + f"; {s['accepts_sent_to_review']} ground-truth accepts went to review.", ""]
    block = "\n".join(L).rstrip() + "\n"
    path = ROOT / "RESULTS.md"
    text = path.read_text()
    if START not in text:
        sys.exit("RESULTS.md has no AGENT-RESULTS markers")
    head, rest = text.split(START, 1)
    _, tail = rest.split(END, 1)
    path.write_text(head + START + "\n" + block + END + tail)
    print(block)
    return 0


if __name__ == "__main__":
    sys.exit(main())
