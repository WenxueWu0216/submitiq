"""In-memory stand-in for order-service (same paths, codes and idempotency rules), for offline tests."""
from __future__ import annotations

import json
import re

import httpx

TRANSITIONS = {"SUBMITTED": {"APPROVED", "PENDING_REVIEW", "DECLINED"}, "PENDING_REVIEW": {"APPROVED", "DECLINED"},
               "APPROVED": {"BOUND", "PENDING_REVIEW"}, "DECLINED": set(), "BOUND": set()}


def _norm(name: str) -> str:
    s = re.sub(r"\s+", " ", re.sub(r"[^a-z0-9& ]", " ", name.lower())).strip()
    return re.sub(r"\b(llc|inc|corp|co|ltd)$", "", s).strip()


class FakeOrderService:
    def __init__(self, fail_first: dict[str, int] | None = None):
        self.customers: list[dict] = []
        self.policies: list[dict] = []
        self.tasks: list[dict] = []
        self.fail_first = dict(fail_first or {})   # "POST /api/v1/policies" -> n 503s
        self.requests: list[str] = []

    def _err(self, status: int, code: str, context: dict | None = None, violations: list | None = None,
             retryable: bool = False) -> httpx.Response:
        return httpx.Response(status, json={"code": code, "message": code.lower(), "retryable": retryable,
                                            "violations": violations or [], "context": context or {}})

    def handler(self, req: httpx.Request) -> httpx.Response:
        key = f"{req.method} {req.url.path}"
        self.requests.append(key)
        if self.fail_first.get(key, 0) > 0:
            self.fail_first[key] -= 1
            return self._err(503, "SERVICE_UNAVAILABLE", retryable=True)
        body = json.loads(req.content) if req.content else {}
        q = dict(req.url.params)
        path = req.url.path
        if key == "GET /api/v1/customers/lookup":
            fein = re.sub(r"\D", "", q.get("fein", "") or "")
            hits = [c for c in self.customers if fein and c["fein"] == fein]
            hits = hits or [c for c in self.customers if q.get("name") and c["norm"] == _norm(q["name"])]
            return httpx.Response(200, json=hits) if hits else self._err(404, "CUSTOMER_NOT_FOUND")
        if key == "POST /api/v1/customers":
            fein = re.sub(r"\D", "", body.get("fein") or "") or None
            dup = next((c for c in self.customers if fein and c["fein"] == fein), None)
            if dup:
                return self._err(409, "DUPLICATE_CUSTOMER", {"customerId": dup["id"]})
            c = {"id": len(self.customers) + 1, "name": body["name"], "fein": fein, "norm": _norm(body["name"])}
            self.customers.append(c)
            return httpx.Response(201, json=c)
        if key == "POST /api/v1/policies":
            dup = next((p for p in self.policies if p["submissionId"] == body["submissionId"]), None)
            if dup:
                return self._err(409, "DUPLICATE_SUBMISSION", {"policyId": dup["id"], "status": dup["status"]})
            if not any(c["id"] == body["customerId"] for c in self.customers):
                return self._err(404, "CUSTOMER_NOT_FOUND")
            p = {**body, "id": len(self.policies) + 1, "status": "SUBMITTED"}
            self.policies.append(p)
            return httpx.Response(201, json=p)
        if key == "GET /api/v1/policies":
            items = [p for p in self.policies if not q.get("submissionId") or p["submissionId"] == q["submissionId"]]
            return httpx.Response(200, json={"items": items, "totalItems": len(items)})
        m = re.fullmatch(r"/api/v1/policies/(\d+)/status", path)
        if m and req.method == "PATCH":
            p = next((p for p in self.policies if p["id"] == int(m.group(1))), None)
            if p is None:
                return self._err(404, "POLICY_NOT_FOUND")
            if body["status"] != p["status"] and body["status"] not in TRANSITIONS[p["status"]]:
                return self._err(409, "INVALID_STATUS_TRANSITION", {"currentStatus": p["status"]})
            p["status"] = body["status"]
            return httpx.Response(200, json=p)
        if key == "POST /api/v1/review-tasks":
            open_ = next((t for t in self.tasks if t["submissionId"] == body["submissionId"]), None)
            if open_:
                return httpx.Response(201, json=open_)
            t = {**body, "id": len(self.tasks) + 1, "status": "OPEN"}
            self.tasks.append(t)
            return httpx.Response(201, json=t)
        if key == "GET /api/v1/review-tasks":
            return httpx.Response(200, json=[t for t in self.tasks if t["submissionId"] == q.get("submissionId")])
        return self._err(404, "MALFORMED_REQUEST")

    def client(self, **kw):
        from submitiq.agent.orders_client import OrderServiceClient, RetryPolicy
        return OrderServiceClient(base_url="http://fake", transport=httpx.MockTransport(self.handler),
                                  retry=RetryPolicy(base_delay_s=0.0, max_delay_s=0.0), **kw)
