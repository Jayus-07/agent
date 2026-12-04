"""外部 MCP HTTP 响应在进入 SDK 解析前受大小上限保护。"""
from __future__ import annotations

import asyncio
import gzip
import json

import httpx
import pytest

from backend.infra import mcp_client


class _AsyncChunks(httpx.AsyncByteStream):
    def __init__(self, chunks: list[bytes]):
        self.chunks = chunks
        self.read_chunks = 0
        self.closed = False

    async def __aiter__(self):
        for chunk in self.chunks:
            self.read_chunks += 1
            yield chunk

    async def aclose(self):
        self.closed = True


def test_content_length_over_limit_is_rejected_before_body_read():
    stream = _AsyncChunks([b"x" * 9])
    inner = httpx.MockTransport(
        lambda _request: httpx.Response(
            200,
            headers={"content-length": "9"},
            stream=stream,
        )
    )
    transport = mcp_client._response_limit_transport(8, inner)

    async def request():
        async with httpx.AsyncClient(transport=transport) as client:
            await client.get("https://mcp.example.test/mcp")

    with pytest.raises(mcp_client.McpResponseTooLargeError):
        asyncio.run(request())

    assert stream.read_chunks == 0
    assert stream.closed is True


def test_chunked_response_is_stopped_at_decoded_byte_limit():
    stream = _AsyncChunks([b"x" * 6, b"y" * 6])
    inner = httpx.MockTransport(
        lambda _request: httpx.Response(200, stream=stream)
    )
    transport = mcp_client._response_limit_transport(8, inner)

    async def request():
        async with httpx.AsyncClient(transport=transport) as client:
            await client.get("https://mcp.example.test/mcp")

    with pytest.raises(mcp_client.McpResponseTooLargeError):
        asyncio.run(request())

    assert stream.closed is True
    assert stream.read_chunks <= 2


def test_compressed_response_limit_counts_decompressed_bytes():
    stream = _AsyncChunks([gzip.compress(b"x" * 100_000)])
    inner = httpx.MockTransport(
        lambda _request: httpx.Response(
            200,
            headers={"content-encoding": "gzip"},
            stream=stream,
        )
    )
    transport = mcp_client._response_limit_transport(1024, inner)

    async def request():
        async with httpx.AsyncClient(transport=transport) as client:
            await client.get("https://mcp.example.test/mcp")

    with pytest.raises(mcp_client.McpResponseTooLargeError):
        asyncio.run(request())

    assert stream.closed is True


def test_discovery_factory_uses_bounded_catalog_page_size():
    client = mcp_client._discovery_client_factory(
        timeout=httpx.Timeout(1),
        headers={},
        auth=None,
    )
    try:
        assert client._transport.max_response_bytes == (
            mcp_client.MAX_DISCOVERY_HTTP_RESPONSE_BYTES
        )
    finally:
        asyncio.run(client.aclose())


def test_tool_call_factory_uses_configured_response_limit():
    from backend.config import mcp

    client = mcp_client._direct_client_factory(
        timeout=httpx.Timeout(1),
        headers={},
        auth=None,
    )
    try:
        assert client._transport.max_response_bytes == (
            mcp.MCP_UPSTREAM_MAX_RESPONSE_BYTES
        )
    finally:
        asyncio.run(client.aclose())


def test_oversized_write_response_becomes_unknown_outcome(monkeypatch):
    methods = []
    original_factory = mcp_client._direct_client_factory

    def client_factory(**kwargs):
        # 该用例只覆盖响应字节上限；固定目标传输由真实 socket 用例单独验收。
        kwargs.pop("pinned_host", None)
        kwargs.pop("pinned_addresses", None)
        def respond(request):
            rpc = json.loads(request.content)
            methods.append(rpc["method"])
            if "id" not in rpc:
                return httpx.Response(202)
            if rpc["method"] == "initialize":
                return httpx.Response(
                    200,
                    json={
                        "jsonrpc": "2.0",
                        "id": rpc["id"],
                        "result": {
                            "protocolVersion": "2025-11-25",
                            "capabilities": {"tools": {}},
                            "serverInfo": {"name": "fake", "version": "1"},
                        },
                    },
                )
            return httpx.Response(
                200,
                json={
                    "jsonrpc": "2.0",
                    "id": rpc["id"],
                    "result": {
                        "content": [{"type": "text", "text": "x" * 1000}],
                        "isError": False,
                    },
                },
            )

        kwargs["transport"] = httpx.MockTransport(respond)
        return original_factory(
            max_response_bytes=512,
            **kwargs,
        )

    monkeypatch.setattr(mcp_client, "_direct_client_factory", client_factory)

    with pytest.raises(mcp_client.McpClientOutcomeUnknownError):
        mcp_client.call_tool(
            "https://mcp.example.test/mcp",
            "create_record",
            {"name": "example"},
            timeout=1,
            ttl=0,
            min_interval=0,
            side_effect=True,
            idempotency_key="trusted-key",
            pinned_addresses=("8.8.8.8",),
        )

    assert methods == ["initialize", "notifications/initialized", "tools/call"]
