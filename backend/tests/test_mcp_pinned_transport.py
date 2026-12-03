"""MCP 出站请求必须使用通过 SSRF 校验的 DNS 地址。"""
from __future__ import annotations

import asyncio
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

from backend.infra.mcp_pinned_transport import (
    create_pinned_sync_transport,
)
from backend.tools.url_guard import assert_url_allowed_and_resolve


class _HostCaptureHandler(BaseHTTPRequestHandler):
    hosts: list[str] = []

    def do_GET(self):
        type(self).hosts.append(self.headers.get("Host", ""))
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *_args):
        pass


def _start_server() -> ThreadingHTTPServer:
    _HostCaptureHandler.hosts = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _HostCaptureHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def _allow_loopback_test_fixture(monkeypatch):
    """传输集成测试用本地监听器；真实 URL 守卫的 loopback 拒绝另测。"""
    from backend.tools import url_guard

    original = url_guard._is_forbidden_ip
    monkeypatch.setattr(
        url_guard,
        "_is_forbidden_ip",
        lambda ip: original(ip) and not ip.is_loopback,
    )


@pytest.mark.parametrize("use_async", [False, True])
def test_dns_validation_pins_tcp_while_preserving_original_host(
    monkeypatch, use_async,
):
    _allow_loopback_test_fixture(monkeypatch)
    server = _start_server()
    alias = "pinned-target.mcp.invalid"
    port = server.server_address[1]
    url = f"http://{alias}:{port}/health"
    original_getaddrinfo = socket.getaddrinfo
    alias_resolutions = 0

    def controlled_getaddrinfo(host, *args, **kwargs):
        nonlocal alias_resolutions
        host_value = host.decode() if isinstance(host, bytes) else str(host)
        if host_value.rstrip(".").lower() == alias:
            alias_resolutions += 1
            if alias_resolutions > 1:
                raise AssertionError("HTTP 客户端再次解析了原始域名")
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0))]
        return original_getaddrinfo(host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", controlled_getaddrinfo)
    try:
        _, addresses = assert_url_allowed_and_resolve(
            url, allow_private=True, allow_trusted_hosts=False,
        )
        if use_async:
            async def request():
                from backend.infra.mcp_client import _direct_client_factory

                client = _direct_client_factory(
                    pinned_host=alias, pinned_addresses=addresses,
                    allow_private=True,
                )
                async with client:
                    response = await client.get(url)
                    return response.status_code, response.text

            result = asyncio.run(request())
        else:
            from backend.infra.http_tool_client import invoke_http_tool

            payload = invoke_http_tool(
                f"http://{alias}:{port}",
                {"method": "GET", "path": "/health"},
                {}, timeout_s=2.0, pinned_addresses=addresses,
                allow_private=True,
            )
            result = (200, payload)

        assert result == (200, "ok")
        assert alias_resolutions == 1
        assert _HostCaptureHandler.hosts == [f"{alias}:{port}"]
    finally:
        server.shutdown()
        server.server_close()


def test_pinned_transport_fails_closed_for_a_different_host(monkeypatch):
    _allow_loopback_test_fixture(monkeypatch)
    server = _start_server()
    port = server.server_address[1]
    transport = create_pinned_sync_transport(
        "approved.mcp.invalid", ("127.0.0.1",), allow_private=True,
    )
    try:
        with httpx.Client(transport=transport) as client:
            with pytest.raises(httpx.ConnectError, match="unapproved hostname"):
                client.get(f"http://other.mcp.invalid:{port}/")
        assert _HostCaptureHandler.hosts == []
    finally:
        server.shutdown()
        server.server_close()


def test_mcp_client_pins_explicitly_scoped_static_connections(monkeypatch):
    from backend.infra import mcp_client

    captured = {}
    monkeypatch.setattr(
        "backend.tools.url_guard.assert_url_allowed_and_resolve",
        lambda url, **_kwargs: (url, ("8.8.8.8",)),
    )
    monkeypatch.setattr(mcp_client, "_cache_get", lambda _key: None)
    monkeypatch.setattr(mcp_client, "_throttle", lambda *_args: None)

    async def fake_call(_url, _tool, _arguments, _timeout, _headers, **kwargs):
        captured.update(kwargs)
        return {"ok": True}

    monkeypatch.setattr(mcp_client, "_call_async", fake_call)
    monkeypatch.setattr(
        mcp_client, "run_async", lambda awaitable: asyncio.run(awaitable),
    )

    result = mcp_client.call_tool(
        "https://static.example/mcp", "lookup", {},
        ttl=0, min_interval=0, allow_private=False,
    )

    assert result == {"ok": True}
    assert captured["pinned_addresses"] == ("8.8.8.8",)
    assert captured.get("allow_private", False) is False


def test_pinned_transport_rejects_private_addresses_without_explicit_scope():
    from backend.infra.mcp_pinned_transport import (
        PinnedTransportConfigurationError,
        create_pinned_sync_transport,
    )

    with pytest.raises(PinnedTransportConfigurationError):
        create_pinned_sync_transport(
            "internal.example", ("127.0.0.1",),
        )


@pytest.mark.parametrize(
    ("host", "addresses"),
    [
        ("169.254.169.254", ("169.254.169.254",)),
        ("127.0.0.1", ("8.8.8.8",)),
    ],
)
def test_pinned_transport_rejects_metadata_and_mismatched_literal_ip(
    host, addresses,
):
    from backend.infra.mcp_pinned_transport import (
        PinnedTransportConfigurationError,
        create_pinned_sync_transport,
    )

    with pytest.raises(PinnedTransportConfigurationError):
        create_pinned_sync_transport(
            host, addresses, allow_private=True,
        )
