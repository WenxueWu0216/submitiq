"""Multi-turn tool calling (the write agent's loop), with the same record / replay story as LLMRequest.

A ChatRequest is the whole conversation so far plus the tool definitions; its cache key
hashes all of it, so a replayed turn is only reused for exactly the same conversation.
Tool results the agent sends back hold ids from order-service, which are deterministic
on a fresh database processed in order; on any other state a replay misses and abstains.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional, Protocol

from pydantic import BaseModel, Field

from .base import LLMRequest, replay_dir


class ChatRequest(BaseModel):
    task: str
    prompt_version: str
    system: str
    messages: list[dict[str, Any]]
    tools: list[dict[str, Any]]
    max_tokens: int = 4000

    def cache_key(self) -> str:
        raw = json.dumps({"task": self.task, "v": self.prompt_version, "system": self.system,
                          "messages": self.messages, "tools": self.tools}, sort_keys=True, default=str)
        return hashlib.sha256(raw.encode()).hexdigest()[:24]

    def as_llm_request(self) -> LLMRequest:
        """Bookkeeping view (call_record wants an LLMRequest for the token estimate)."""
        return LLMRequest(task=self.task, prompt_version=self.prompt_version, system=self.system,
                          user=json.dumps(self.messages, default=str), tool={"tools": self.tools},
                          key_material=self.cache_key())


class ChatResponse(BaseModel):
    content: list[dict[str, Any]] = Field(default_factory=list)   # text and tool_use blocks, API shape
    stop_reason: Optional[str] = None
    model: Optional[str] = None
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: float = 0.0
    source: str = "live"
    error: Optional[str] = None

    @property
    def ok(self) -> bool:
        return self.error is None

    @property
    def tool_uses(self) -> list[dict[str, Any]]:
        return [b for b in self.content if b.get("type") == "tool_use"]

    @property
    def text(self) -> str:
        return "".join(b.get("text", "") for b in self.content if b.get("type") == "text")


class ChatClient(Protocol):
    def complete(self, req: ChatRequest) -> ChatResponse: ...


class AnthropicChat:
    def __init__(self, model: str):
        import anthropic
        self.model = model
        self._anthropic = anthropic
        self.client = anthropic.Anthropic(max_retries=4)

    def complete(self, req: ChatRequest) -> ChatResponse:
        t0 = time.perf_counter()
        a = self._anthropic
        try:
            msg = self.client.messages.create(model=self.model, max_tokens=req.max_tokens, system=req.system,
                                              messages=req.messages, tools=req.tools)
        except (a.APIStatusError, a.APIConnectionError) as exc:
            return ChatResponse(error=f"api error: {exc}", latency_ms=(time.perf_counter() - t0) * 1000)
        blocks = []
        for b in msg.content:
            if b.type == "text":
                blocks.append({"type": "text", "text": b.text})
            elif b.type == "tool_use":
                blocks.append({"type": "tool_use", "id": b.id, "name": b.name, "input": dict(b.input)})
        err = "refusal" if msg.stop_reason == "refusal" else None
        return ChatResponse(content=blocks, stop_reason=msg.stop_reason, model=msg.model, error=err,
                            input_tokens=msg.usage.input_tokens, output_tokens=msg.usage.output_tokens,
                            latency_ms=(time.perf_counter() - t0) * 1000)


def _path(root: Path, req: ChatRequest) -> Path:
    return root / req.task / f"{req.cache_key()}.json"


class ReplayChat:
    def __init__(self, root: Path):
        self.root = root

    def complete(self, req: ChatRequest) -> ChatResponse:
        p = _path(self.root, req)
        if not p.exists():
            return ChatResponse(source="replay:miss", error="replay miss")
        data = json.loads(p.read_text())
        resp = ChatResponse.model_validate(data["response"])
        resp.source = f"replay:{data.get('source', 'recorded')}"
        return resp


class RecordingChat:
    def __init__(self, inner: ChatClient, root: Path):
        self.inner, self.root = inner, root
        self.model = getattr(inner, "model", None)

    def complete(self, req: ChatRequest) -> ChatResponse:
        p = _path(self.root, req)
        if p.exists():
            data = json.loads(p.read_text())
            recorded = data["response"].get("model") or ""
            if self.model is None or self.model in recorded or recorded in self.model:
                resp = ChatResponse.model_validate(data["response"])
                resp.source = "replay:recorded"
                return resp
        resp = self.inner.complete(req)
        if resp.ok:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps({"task": req.task, "prompt_version": req.prompt_version, "source": "recorded",
                                     "recorded_at": datetime.now(timezone.utc).isoformat(),
                                     "response": resp.model_dump(exclude={"source"})}, indent=1))
        return resp


def get_chat_client(backend: str | None, model: str) -> ChatClient:
    backend = backend or os.environ.get("SUBMITIQ_BACKEND", "replay")
    if backend == "replay":
        return ReplayChat(replay_dir())
    if backend != "anthropic":
        raise ValueError(f"tool-calling chat is implemented for the anthropic and replay backends, not {backend!r}")
    client: ChatClient = AnthropicChat(model)
    if os.environ.get("SUBMITIQ_RECORD") == "1":
        client = RecordingChat(client, replay_dir())
    return client
