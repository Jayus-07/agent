"""HTTP API 动态工具的幂等、响应上限和脱敏边界。"""
from __future__ import annotations

import gzip

import pytest

from backend.infra import http_tool_client


class _Response:
    def __init__(self, status_code: int = 200, body: bytes = b'{"ok": true}'):
        self.status_code = status_code
        self.headers = {"content-type": "application/json"}
        self.encoding = "utf-8"
        self.body = body

    def iter_bytes(self, chunk_size: int):
        for offset in range(0, len(self.body), chunk_size):
            yield self.body[offset:offset + chunk_size]

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _Client:
    response = _Response()
    request_kwargs = None
    request_error = None

    def __init__(self, **kwargs):
        self.client_kwargs = kwargs

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def stream(self, method, url, **kwargs):
        type(self).request_kwargs = kwargs
        if type(self).request_error:
            raise type(self).request_error
        return type(self).response


def test_write_key_overrides_any_invocation_or_connection_header(monkeypatch):
    import httpx

    _Client.response = _Response(200)
    _Client.request_kwargs = None
    monkeypatch.setattr(httpx, "Client", _Client)

    result = http_tool_client.invoke_http_tool(
        "https://example.test",
        {
            "method": "POST",
            "path": "/orders",
            "headers": {"idempotency-key": "untrusted-template"},
        },
        {"order_id": "o-1"},
        timeout_s=2,
        headers={"IDEMPOTENCY-KEY": "connection-value"},
        side_effect=True,
        idempotency_key="trusted-request-key",
    )

    assert result == {"ok": True}
    sent_headers = _Client.request_kwargs["headers"]
    idem_headers = [
        (name, value) for name, value in sent_headers.items()
        if name.lower() == "idempotency-key"
    ]
    assert idem_headers == [("Idempotency-Key", "trusted-request-key")]


def test_write_timeout_is_reported_as_unknown_outcome(monkeypatch):
    import httpx

    _Client.request_error = httpx.ReadTimeout("read timeout")
    monkeypatch.setattr(httpx, "Client", _Client)
    try:
        with pytest.raises(http_tool_client.HttpToolOutcomeUnknownError):
            http_tool_client.invoke_http_tool(
                "https://example.test",
                {"method": "POST", "path": "/orders"},
                {"order_id": "o-1"},
                timeout_s=2,
                side_effect=True,
                idempotency_key="key-1",
            )
    finally:
        _Client.request_error = None


def test_write_redirect_or_error_response_is_not_reported_as_success(
    monkeypatch,
):
    import httpx

    monkeypatch.setattr(httpx, "Client", _Client)
    for status_code in (302, 503):
        _Client.response = _Response(status_code)
        with pytest.raises(http_tool_client.HttpToolOutcomeUnknownError):
            http_tool_client.invoke_http_tool(
                "https://example.test",
                {"method": "POST", "path": "/orders"},
                {"order_id": "o-1"},
                timeout_s=2,
                side_effect=True,
                idempotency_key="key-1",
            )


def test_template_failure_is_known_before_write_request(monkeypatch):
    import httpx

    _Client.request_kwargs = None
    monkeypatch.setattr(httpx, "Client", _Client)
    with pytest.raises(http_tool_client.HttpToolError) as exc:
        http_tool_client.invoke_http_tool(
            "https://example.test",
            {"method": "POST", "path": "/orders/{order_id}"},
            {},
            timeout_s=2,
            side_effect=True,
            idempotency_key="key-1",
        )
    assert not isinstance(exc.value, http_tool_client.HttpToolOutcomeUnknownError)
    assert _Client.request_kwargs is None


@pytest.mark.parametrize("side_effect", [False, True])
def test_response_limit_is_applied_to_decompressed_stream(monkeypatch, side_effect):
    import httpx

    _Client.response = _Response(body=b"x" * 1025)
    _Client.request_error = None
    monkeypatch.setattr(httpx, "Client", _Client)
    monkeypatch.setattr(
        "backend.config.mcp.MCP_UPSTREAM_MAX_RESPONSE_BYTES", 1024,
    )

    expected = (
        http_tool_client.HttpToolOutcomeUnknownError
        if side_effect else http_tool_client.HttpToolError
    )
    with pytest.raises(expected, match="大小上限"):
        http_tool_client.invoke_http_tool(
            "https://example.test",
            {"method": "POST" if side_effect else "GET", "path": "/records"},
            {},
            timeout_s=2,
            side_effect=side_effect,
            idempotency_key="key-1" if side_effect else "",
        )


def test_compressed_response_limit_counts_decompressed_bytes(monkeypatch):
    import httpx

    body = gzip.compress(b"x" * 1025)
    real_client = httpx.Client
    transport = httpx.MockTransport(lambda request: httpx.Response(
        200,
        headers={
            "content-type": "application/json",
            "content-encoding": "gzip",
        },
        content=body,
    ))
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **kwargs: real_client(transport=transport, **kwargs),
    )
    monkeypatch.setattr(
        "backend.config.mcp.MCP_UPSTREAM_MAX_RESPONSE_BYTES", 1024,
    )

    with pytest.raises(http_tool_client.HttpToolError, match="大小上限"):
        http_tool_client.invoke_http_tool(
            "https://example.test",
            {"method": "GET", "path": "/records"},
            {},
            timeout_s=2,
        )


def test_error_and_success_logs_do_not_include_rendered_url(monkeypatch):
    import httpx

    class AuditLogger:
        entries = []

        def info(self, message, *args):
            self.entries.append(message % args)

    audit = AuditLogger()
    monkeypatch.setattr(httpx, "Client", _Client)
    monkeypatch.setattr(http_tool_client, "logger", audit)
    _Client.response = _Response()
    _Client.request_error = None
    result = http_tool_client.invoke_http_tool(
        "https://example.test",
        {"method": "GET", "path": "/records/{record_id}"},
        {"record_id": "private-value"},
        timeout_s=2,
    )
    assert result == {"ok": True}
    assert audit.entries
    assert all("private-value" not in entry for entry in audit.entries)

    _Client.request_error = httpx.ConnectError(
        "failure for https://example.test/records/private-value",
    )
    try:
        with pytest.raises(http_tool_client.HttpToolError) as exc:
            http_tool_client.invoke_http_tool(
                "https://example.test",
                {"method": "GET", "path": "/records/{record_id}"},
                {"record_id": "private-value"},
                timeout_s=2,
            )
        assert "private-value" not in str(exc.value)
        assert "example.test" not in str(exc.value)
    finally:
        _Client.request_error = None
