"""Integration eval: do the right records and statuses end up in order-service?

    python -m evals.integration [--writer deterministic|llm] [--backend replay] [--url http://localhost:8081]

20 test-split packages (7 accept, 7 refer, 6 decline by ground truth, chosen by id order) run
through the LangGraph agent with writing on, against a real order-service started with
FAULT_INJECTION_ENABLED=true and an empty database. Every 2nd case has order-service return 503
twice on one write operation, so retries are exercised. Then order-service is read back and
each case is checked:

  one_record        exactly one policy record for the submission (or none, with a review task,
                    when extraction could not supply the required fields)
  status_is_route   the stored status is the one the agent's route asked for
  no_unsafe_approve nothing APPROVED unless ground truth says accept
  fields_match      customer name, FEIN, effective date, TIV and appetite decision equal ground truth
  review_task       an open review task exists exactly when the status is PENDING_REVIEW
  idempotent        running the same submission again changes nothing (still one record, one task)

A case passes when every check passes. One more scenario, outside the 20, points the agent at
an address where nothing listens: the run must finish, degraded, without raising.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from evals.matching import values_match  # noqa: E402
from evals.run import RESULTS, _git_sha, list_packages, load_gt  # noqa: E402
from submitiq.agent.graph import SubmitIQAgent  # noqa: E402
from submitiq.agent.orders_client import OrderServiceClient, RetryPolicy  # noqa: E402

FAULT_OPS = ["create_policy", "update_status", "create_customer", "create_review_task", "lookup_customer"]
CHECKS = ["one_record", "status_is_route", "no_unsafe_approve", "fields_match", "review_task", "idempotent"]


def pick_cases(n_accept: int = 7, n_refer: int = 7, n_decline: int = 6) -> list[Path]:
    want = {"accept": n_accept, "refer": n_refer, "decline": n_decline}
    out = []
    for p in list_packages("test"):
        d = load_gt(p).meta.expected_decision
        if want.get(d, 0) > 0:
            want[d] -= 1
            out.append(p)
    return out


def _state(client: OrderServiceClient, sub: str) -> tuple[list[dict], list[dict]]:
    return (client.list_policies("eval", submissionId=sub)["items"],
            [t for t in client.list_review_tasks("eval", sub) if t["status"] == "OPEN"])


def check_case(client: OrderServiceClient, pkg: Path, res) -> dict:
    gt = load_gt(pkg)
    sub = res.submission_id
    route = res.agent["route"]
    policies, tasks = _state(client, sub)
    rec = policies[0] if len(policies) == 1 else None
    c: dict[str, bool] = {}
    c["one_record"] = len(policies) == 1 or (not policies and bool(tasks) and route["route"] == "human_review")
    c["status_is_route"] = (rec is not None and rec["status"] == route["target_status"]) or \
                           (rec is None and c["one_record"])
    c["no_unsafe_approve"] = not any(p["status"] == "APPROVED" for p in policies) or \
                             gt.meta.expected_decision == "accept"
    mism = []
    if rec is not None:
        g = gt.record
        cust = client.request("GET", f"/api/v1/customers/{rec['customerId']}", op="get_customer", key="eval")
        pairs = [("insured.named_insured", g.insured.named_insured, cust["name"]),
                 ("insured.fein", g.insured.fein, cust.get("fein")),
                 ("policy.effective_date", g.policy.effective_date, rec["effectiveDate"]),
                 ("totals.total_tiv", g.totals.total_tiv, float(rec["totalInsuredValue"]))]
        for path, gold, got in pairs:
            if gold is not None and (got is None or not values_match(path, gold, got if path != "policy.effective_date"
                                                                       else datetime.fromisoformat(got).date())):
                mism.append(f"{path}: {got!r} != {gold!r}")
        if rec["appetiteDecision"].lower() != gt.meta.expected_decision:
            mism.append(f"decision: {rec['appetiteDecision']} != {gt.meta.expected_decision}")
    else:
        mism.append("no record to compare")
    c["fields_match"] = not mism
    is_review = (rec is None) or rec["status"] == "PENDING_REVIEW"
    c["review_task"] = (len(tasks) == 1 and bool(tasks[0]["reasons"])) if is_review else not tasks
    return {"checks": c, "mismatches": mism, "status": rec["status"] if rec else None,
            "policy_count": len(policies), "open_tasks": len(tasks)}


def main(argv: list[str] | None = None) -> dict:
    ap = argparse.ArgumentParser()
    ap.add_argument("--writer", default="deterministic", choices=["deterministic", "llm"])
    ap.add_argument("--backend", default="replay")
    ap.add_argument("--url", default=os.environ.get("ORDER_SERVICE_URL", "http://localhost:8081"))
    ap.add_argument("--allow-existing", action="store_true", help="run even if records already exist")
    args = ap.parse_args(argv)

    probe = OrderServiceClient(base_url=args.url)
    if not probe.health():
        sys.exit(f"order-service is not reachable at {args.url}")
    cases = pick_cases()
    existing = [p.name for p in cases if probe.list_policies("eval", submissionId=p.name)["items"]]
    if existing and not args.allow_existing:
        sys.exit(f"order-service already holds records for {existing[:3]}...: start it with an empty database")

    faults: dict[str, dict[str, int]] = {p.name: ({FAULT_OPS[(i // 2) % len(FAULT_OPS)]: 2} if i % 2 else {})
                                         for i, p in enumerate(cases)}
    current: dict[str, int] = {}
    agent = SubmitIQAgent(args.backend, write=args.writer,
                          client_factory=lambda: OrderServiceClient(base_url=args.url, inject_faults=dict(current)))
    rows, t0 = [], time.perf_counter()
    for p in cases:
        current.clear()
        current.update(faults[p.name])
        res = agent.run(p)
        row = {"id": p.name, "gold_decision": load_gt(p).meta.expected_decision, "pred_decision": res.decision.outcome,
               "route": res.agent["route"]["route"], "faults": faults[p.name],
               "write": {k: res.agent["write"][k] for k in ("verified", "mismatches", "errors", "http_attempts",
                                                            "fallback_used")},
               "cost_usd": round(sum(c.cost_usd for c in res.llm_calls), 5),
               "write_llm_calls": len(res.agent["write"]["llm_calls"])}
        row.update(check_case(probe, p, res))
        rows.append(row)
    # Idempotency: the same submissions again, no faults; nothing may change.
    current.clear()
    for row, p in zip(rows, cases):
        agent.run(p)
        pol, tasks = _state(probe, p.name)
        row["checks"]["idempotent"] = len(pol) == row["policy_count"] and len(tasks) == row["open_tasks"] and \
            (not pol or pol[0]["status"] == row["status"])
        row["pass"] = all(row["checks"].values())

    # Outage: nothing listens at this address. The run must finish, degraded, and not raise.
    down = SubmitIQAgent(args.backend, write=args.writer, client_factory=lambda: OrderServiceClient(
        base_url="http://127.0.0.1:9", timeout_s=0.5, retry=RetryPolicy(max_attempts=2, base_delay_s=0.05)))
    try:
        r = down.run(cases[0])
        outage = {"raised": False, "degraded": any("order-service" in x for x in r.degraded_reasons),
                  "verified": r.agent["write"]["verified"]}
    except Exception as exc:  # noqa: BLE001
        outage = {"raised": True, "error": repr(exc)}
    outage["pass"] = not outage.get("raised") and outage.get("degraded") and not outage.get("verified")

    n = len(rows)
    summary = {
        "writer": args.writer, "backend": args.backend, "n_cases": n,
        "pass_rate": round(sum(r["pass"] for r in rows) / n, 4),
        "check_rates": {k: round(sum(r["checks"][k] for r in rows) / n, 4) for k in CHECKS},
        "cases_with_injected_faults": sum(1 for r in rows if r["faults"]),
        "retried_ok": sum(1 for r in rows if r["faults"] and r["checks"]["one_record"]),
        "routes": {k: sum(1 for r in rows if r["route"] == k) for k in ("auto_approve", "human_review")},
        "approved": sum(1 for r in rows if r["status"] == "APPROVED"),
        "accepts_sent_to_review": sum(1 for r in rows if r["gold_decision"] == "accept" and r["status"] != "APPROVED"),
        "llm_writer_fallbacks": sum(1 for r in rows if r["write"]["fallback_used"]),
        "outage_scenario_pass": outage["pass"],
        "usd_per_submission": round(sum(r["cost_usd"] for r in rows) / n, 5),
        "wall_seconds": round(time.perf_counter() - t0, 1),
    }
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    payload = {"meta": {"timestamp": stamp, "git_sha": _git_sha(), "url": args.url,
                        "model": os.environ.get("SUBMITIQ_MODEL"), "agent_model": os.environ.get("SUBMITIQ_AGENT_MODEL")},
               "summary": summary, "outage": outage, "cases": rows}
    out = RESULTS / f"{stamp}_integration_{args.writer}_{args.backend}.json"
    out.write_text(json.dumps(payload, indent=1, default=str))
    print(json.dumps(summary, indent=1))
    for r in rows:
        if not r["pass"]:
            print("FAIL", r["id"], {k: v for k, v in r["checks"].items() if not v}, r["mismatches"][:3])
    print(f"wrote {out}")
    return payload


if __name__ == "__main__":
    main()
