from __future__ import annotations

import json
from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from starlette.requests import Request


def _request(*, path: str, headers: dict[str, str], body: dict | None = None) -> Request:
    encoded_headers = [(key.lower().encode(), value.encode()) for key, value in headers.items()]
    raw_body = json.dumps(body or {}).encode()
    scope = {
        "type": "http",
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": encoded_headers,
        "server": ("test", 80),
        "client": ("test", 1),
    }

    async def receive():
        return {"type": "http.request", "body": raw_body, "more_body": False}

    return Request(scope, receive)


def _patch_chat_identity(monkeypatch, chat):
    ident = SimpleNamespace(
        tenant_id="tenant-chat-confirm",
        department="",
        permissions=None,
        roles=(),
    )
    monkeypatch.setattr(chat, "_product_for_chat_route", lambda _request: chat.PUBLIC_PRODUCT)
    monkeypatch.setattr(chat, "_chat_identity", lambda *_args: (ident, "user-chat-confirm"))
    monkeypatch.setattr(chat, "llm_attribution_scope", lambda **_kwargs: nullcontext())


@pytest.mark.asyncio
async def test_non_stream_chat_scopes_confirmation_header_to_one_request(monkeypatch):
    from backend.app.api.routes import chat
    from backend.app.api.schemas import ChatRequest
    from backend.core.request_context import get_tool_confirmation_id

    _patch_chat_identity(monkeypatch, chat)
    observed = []

    class Agent:
        def ask_result(self, *_args, **_kwargs):
            observed.append(get_tool_confirmation_id())
            return SimpleNamespace(answer="ok", sources=[])

    monkeypatch.setattr(chat, "get_multi_agent", lambda: Agent())
    for confirmation_id in ("confirm-chat-1", ""):
        request = _request(
            path="/chat",
            headers=(
                {"X-Tool-Confirmation-ID": confirmation_id}
                if confirmation_id else {}
            ),
        )
        await chat.chat(ChatRequest(question="执行工单更新"), request, _rate=None)

    assert observed == ["confirm-chat-1", ""]


@pytest.mark.asyncio
async def test_stream_chat_scopes_confirmation_header_to_producer(monkeypatch):
    from backend.app.api.routes import chat
    from backend.core.request_context import get_tool_confirmation_id

    _patch_chat_identity(monkeypatch, chat)
    observed = []

    class Agent:
        def stream_events(self, *_args, **_kwargs):
            observed.append(get_tool_confirmation_id())
            yield {"event": "delta", "data": {"content": "ok"}}
            yield {"event": "done", "data": {"elapsed": 0.0}}

    monkeypatch.setattr(chat, "get_multi_agent", lambda: Agent())
    request = _request(
        path="/chat/stream",
        headers={"X-Tool-Confirmation-ID": "confirm-stream-1"},
        body={"question": "执行工单更新", "request_id": "confirm-stream-test"},
    )
    response = await chat.chat_stream(request, _rate=None)
    frames = [frame async for frame in response.body_iterator]

    assert any("event: done" in frame for frame in frames)
    assert observed == ["confirm-stream-1"]
