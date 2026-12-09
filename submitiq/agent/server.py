"""HTTP front door for the agent (the `agent` service in docker-compose).

    POST /runs   {"submission_id": "SUB-0087"} or {"package_path": "/data/pkg"}  -> run the graph, write, report
    GET  /graph  the graph as Mermaid
    GET  /health agent up + order-service reachable
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, model_validator

from .graph import SubmitIQAgent
from .orders_client import OrderServiceClient

DATA = Path(os.environ.get("SUBMITIQ_DATA", Path(__file__).resolve().parents[2] / "data" / "submissions"))
app = FastAPI(title="SubmitIQ agent")
_agent: SubmitIQAgent | None = None


def agent() -> SubmitIQAgent:
    global _agent
    if _agent is None:
        _agent = SubmitIQAgent(os.environ.get("SUBMITIQ_BACKEND", "replay"))
    return _agent


class RunRequest(BaseModel):
    submission_id: Optional[str] = None
    package_path: Optional[str] = None

    @model_validator(mode="after")
    def _one(self) -> "RunRequest":
        if bool(self.submission_id) == bool(self.package_path):
            raise ValueError("give exactly one of submission_id or package_path")
        return self


def _package(req: RunRequest) -> Path:
    if req.package_path:
        p = Path(req.package_path)
    else:
        sid = req.submission_id or ""
        if not sid.replace("-", "").isalnum():
            raise HTTPException(400, "bad submission_id")
        p = next((DATA / s / sid for s in ("test", "dev") if (DATA / s / sid).is_dir()), Path("/nonexistent"))
    if not p.is_dir():
        raise HTTPException(404, f"no package at {p}")
    return p


@app.post("/runs")
def run(req: RunRequest) -> dict:
    res = agent().run(_package(req))
    write = (res.agent or {}).get("write") or {}
    return {
        "submission_id": res.submission_id, "decision": res.decision.outcome,
        "decision_reasons": [h.message for h in res.decision.reasons],
        "needs_review": res.needs_review, "review_reasons": res.review_reasons,
        "degraded_reasons": res.degraded_reasons,
        "route": (res.agent or {}).get("route"), "plan": (res.agent or {}).get("plan"),
        "order_service": {k: write.get(k) for k in ("policy_id", "status", "review_task_id", "verified", "mismatches",
                                                     "http_attempts", "fallback_used")},
        "summary": res.summary, "cost_usd": round(sum(c.cost_usd for c in res.llm_calls), 5),
        "llm_calls": [{"task": c.task, "source": c.source, "model": c.model} for c in res.llm_calls],
        "trace_id": (res.agent or {}).get("trace_id"),
    }


@app.get("/graph")
def graph() -> dict:
    return {"mermaid": agent().mermaid()}


@app.get("/health")
def health() -> dict:
    c = OrderServiceClient()
    try:
        return {"agent": "ok", "order_service": "ok" if c.health() else "unreachable"}
    finally:
        c.close()
