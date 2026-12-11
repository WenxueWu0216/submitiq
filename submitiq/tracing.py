"""Langfuse tracing for agent runs. Off unless LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY are set.

One trace per agent run (named `submitiq-agent`, tagged with the submission id):
  - a span per graph node, from Langfuse's LangGraph callback handler
  - a generation per model call (task, model, tokens, USD cost, replay source), from TracedLLM
  - a tool observation per order-service call, from the write step

Self-hosted Langfuse: `docker compose --profile tracing up` (see docker-compose.yml), then
LANGFUSE_BASE_URL=http://localhost:3000 with the keys from docker-compose.yml. Langfuse Cloud's
free tier works the same with its own keys. SUBMITIQ_TRACING=0 turns tracing off even with keys set.
"""
from __future__ import annotations

import contextlib
import logging
import os
from typing import Any, Iterator

from .llm.base import LLMClient, LLMRequest, LLMResponse
from .llm.pricing import cost_usd

log = logging.getLogger(__name__)


class _Noop:
    def update(self, **_: Any) -> "_Noop":
        return self

    def score(self, **_: Any) -> None:
        return None


class Tracer:
    def __init__(self) -> None:
        self.client = None
        keys = os.environ.get("LANGFUSE_PUBLIC_KEY") and os.environ.get("LANGFUSE_SECRET_KEY")
        if keys and os.environ.get("SUBMITIQ_TRACING", "1") != "0":
            try:
                from langfuse import get_client
                self.client = get_client()
            except Exception as exc:  # tracing must never break a run
                log.warning("Langfuse unavailable, tracing off: %s", exc)

    @property
    def enabled(self) -> bool:
        return self.client is not None

    @contextlib.contextmanager
    def run(self, name: str, submission_id: str, metadata: dict[str, Any] | None = None) -> Iterator[Any]:
        """Root observation of one agent run; every span and generation inside nests under it."""
        if not self.client:
            yield _Noop()
            return
        from langfuse import propagate_attributes
        with self.client.start_as_current_observation(as_type="agent", name=name,
                                                      input={"submission_id": submission_id}) as root:
            with propagate_attributes(trace_name=name, session_id=submission_id, tags=["submitiq"],
                                      metadata={k: str(v) for k, v in (metadata or {}).items()}):
                yield root

    @contextlib.contextmanager
    def observe(self, name: str, as_type: str = "span", **kw: Any) -> Iterator[Any]:
        if not self.client:
            yield _Noop()
            return
        with self.client.start_as_current_observation(as_type=as_type, name=name, **kw) as obs:  # type: ignore[call-overload]
            yield obs

    def graph_callbacks(self) -> list[Any]:
        """LangChain-style callbacks that turn each LangGraph node into a span."""
        if not self.client:
            return []
        try:
            from langfuse.langchain import CallbackHandler
            return [CallbackHandler()]
        except Exception as exc:
            log.warning("Langfuse LangGraph handler unavailable: %s", exc)
            return []

    def trace_id(self) -> str | None:
        return self.client.get_current_trace_id() if self.client else None

    def flush(self) -> None:
        if self.client:
            self.client.flush()


_TRACER: Tracer | None = None


def tracer() -> Tracer:
    global _TRACER
    if _TRACER is None:
        _TRACER = Tracer()
    return _TRACER


class TracedLLM:
    """Wraps an LLMClient so every call is a Langfuse generation under the current span."""

    def __init__(self, inner: LLMClient):
        self.inner = inner
        self.model = getattr(inner, "model", None)

    def complete(self, req: LLMRequest) -> LLMResponse:
        t = tracer()
        if not t.enabled:
            return self.inner.complete(req)
        with t.observe(req.task, as_type="generation", model=self.model,
                       input={"system": req.system, "user": req.user[:4000]},
                       metadata={"prompt_version": req.prompt_version, "cache_key": req.cache_key()}) as gen:
            resp = self.inner.complete(req)
            gen.update(model=resp.model or self.model,
                       output=resp.tool_input if resp.tool_input is not None else resp.text,
                       usage_details={"input": resp.input_tokens, "output": resp.output_tokens},
                       cost_details={"total": cost_usd(resp.model, resp.input_tokens, resp.output_tokens)},
                       metadata={"source": resp.source, "error": resp.error},
                       level="WARNING" if resp.error else "DEFAULT")
            return resp
