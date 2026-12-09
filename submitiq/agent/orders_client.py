"""HTTP client for order-service with retries that are safe to repeat.

Retried: connection errors, timeouts, 429/502/503/504, and any error body marked retryable
(e.g. CONCURRENT_MODIFICATION). Never retried: 4xx validation / not-found / conflict errors,
which are returned to the caller as a typed OrderServiceError so it can decide what to do.

Every request carries an Idempotency-Key derived from (submission, operation). Creates are
idempotent on the server too (one policy per submissionId, one open review task per
submission), so a retry after a lost response never creates a second record.
"""
from __future__ import annotations

import logging
import os
import random
import time
from dataclasses import dataclass, field
from typing import Any, Optional

import httpx

log = logging.getLogger(__name__)
RETRY_STATUS = {429, 502, 503, 504}


class OrderServiceError(Exception):
    def __init__(self, status: int, code: str, message: str, retryable: bool = False,
                 violations: list | None = None, context: dict | None = None, attempts: int = 1):
        super().__init__(f"{status} {code}: {message}")
        self.status, self.code, self.message = status, code, message
        self.retryable, self.violations, self.context = retryable, violations or [], context or {}
        self.attempts = attempts

    def as_dict(self) -> dict[str, Any]:
        return {"status": self.status, "code": self.code, "message": self.message, "retryable": self.retryable,
                "violations": self.violations, "context": self.context, "attempts": self.attempts}


@dataclass
class RetryPolicy:
    max_attempts: int = 4
    base_delay_s: float = 0.2
    max_delay_s: float = 3.0
    jitter: float = 0.25

    def delay(self, attempt: int, retry_after: Optional[str]) -> float:
        if retry_after is not None:
            try:
                return min(self.max_delay_s, max(0.0, float(retry_after)))
            except ValueError:
                pass
        d = min(self.max_delay_s, self.base_delay_s * (2 ** (attempt - 1)))
        return d * (1 + random.uniform(-self.jitter, self.jitter))


@dataclass
class CallLog:
    method: str
    path: str
    status: int
    attempts: int
    latency_ms: float
    code: Optional[str] = None


@dataclass
class OrderServiceClient:
    base_url: str = field(default_factory=lambda: os.environ.get("ORDER_SERVICE_URL", "http://localhost:8081"))
    timeout_s: float = 5.0
    retry: RetryPolicy = field(default_factory=RetryPolicy)
    # Integration eval only: {operation: n} makes order-service fail that operation n times (fault injection).
    inject_faults: dict[str, int] = field(default_factory=dict)
    calls: list[CallLog] = field(default_factory=list)
    transport: Optional[httpx.BaseTransport] = None   # tests: httpx.MockTransport

    def __post_init__(self) -> None:
        self._http = httpx.Client(base_url=self.base_url.rstrip("/"), timeout=self.timeout_s, transport=self.transport)

    def close(self) -> None:
        self._http.close()

    # ------------------------------------------------------------------ transport
    def request(self, method: str, path: str, *, op: str, key: str, json: Any = None,
                params: dict | None = None) -> Any:
        headers = {"Idempotency-Key": f"{key}:{op}"}
        if self.inject_faults.get(op):
            headers["X-Fault-Inject"] = str(self.inject_faults[op])
        t0 = time.perf_counter()
        last: OrderServiceError | None = None
        for attempt in range(1, self.retry.max_attempts + 1):
            retry_after = None
            try:
                r = self._http.request(method, path, json=json, params=params, headers=headers)
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last = OrderServiceError(0, "UNREACHABLE", f"{type(exc).__name__}: {exc}", retryable=True,
                                         attempts=attempt)
            else:
                if r.status_code < 400:
                    self.calls.append(CallLog(method, path, r.status_code, attempt, (time.perf_counter() - t0) * 1000))
                    return r.json() if r.content else None
                last = self._error(r, attempt)
                retry_after = r.headers.get("Retry-After")
                if not (last.retryable or r.status_code in RETRY_STATUS):
                    break
            if attempt < self.retry.max_attempts:
                delay = self.retry.delay(attempt, retry_after)
                log.info("order-service %s %s failed (%s), retry %d in %.2fs", method, path, last, attempt, delay)
                time.sleep(delay)
        assert last is not None
        self.calls.append(CallLog(method, path, last.status, last.attempts, (time.perf_counter() - t0) * 1000, last.code))
        raise last

    @staticmethod
    def _error(r: httpx.Response, attempt: int) -> OrderServiceError:
        try:
            body = r.json()
        except ValueError:
            body = {}
        return OrderServiceError(r.status_code, body.get("code", f"HTTP_{r.status_code}"),
                                 body.get("message", r.text[:200]),
                                 retryable=bool(body.get("retryable", r.status_code in RETRY_STATUS)),
                                 violations=body.get("violations"), context=body.get("context"), attempts=attempt)

    # ------------------------------------------------------------------ operations
    def health(self) -> bool:
        try:
            return self._http.get("/actuator/health").status_code == 200
        except httpx.HTTPError:
            return False

    def lookup_customer(self, key: str, fein: str | None = None, name: str | None = None) -> list[dict]:
        params = {k: v for k, v in (("fein", fein), ("name", name)) if v}
        return self.request("GET", "/api/v1/customers/lookup", op="lookup_customer", key=key, params=params)

    def create_customer(self, key: str, body: dict) -> dict:
        return self.request("POST", "/api/v1/customers", op="create_customer", key=key, json=body)

    def create_policy(self, key: str, body: dict) -> dict:
        return self.request("POST", "/api/v1/policies", op="create_policy", key=key, json=body)

    def get_policy(self, key: str, policy_id: int) -> dict:
        return self.request("GET", f"/api/v1/policies/{policy_id}", op="get_policy", key=key)

    def update_status(self, key: str, policy_id: int, body: dict) -> dict:
        return self.request("PATCH", f"/api/v1/policies/{policy_id}/status", op="update_status", key=key, json=body)

    def list_policies(self, key: str, **params: Any) -> dict:
        return self.request("GET", "/api/v1/policies", op="list_policies", key=key,
                            params={k: v for k, v in params.items() if v is not None})

    def create_review_task(self, key: str, body: dict) -> dict:
        return self.request("POST", "/api/v1/review-tasks", op="create_review_task", key=key, json=body)

    def list_review_tasks(self, key: str, submission_id: str) -> list[dict]:
        return self.request("GET", "/api/v1/review-tasks", op="list_review_tasks", key=key,
                            params={"submissionId": submission_id})
