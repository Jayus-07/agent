"""外部 MCP 工具目录分页与元数据预算测试。"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from backend.infra import mcp_client


class _FakeSession:
    def __init__(self, pages):
        self.pages = pages
        self.requested_cursors = []

    async def list_tools(self, cursor=None):
        self.requested_cursors.append(cursor)
        try:
            tools, next_cursor = self.pages[cursor]
        except KeyError as exc:
            raise AssertionError(f"unexpected cursor: {cursor}") from exc
        return SimpleNamespace(tools=tools, nextCursor=next_cursor)


def _tool(
    name="lookup",
    *,
    description="Find a record.",
    schema=None,
    output_schema=None,
):
    return SimpleNamespace(
        name=name,
        description=description,
        inputSchema=schema or {"properties": {"query": {"type": "string"}}},
        outputSchema=output_schema,
    )


def test_tool_discovery_follows_all_mcp_pages():
    session = _FakeSession({
        None: ([_tool("first")], "page-2"),
        "page-2": ([_tool("second")], None),
    })

    tools = asyncio.run(mcp_client._collect_discovered_tools(session, 1.0))

    assert session.requested_cursors == [None, "page-2"]
    assert [tool["name"] for tool in tools] == ["first", "second"]
    assert all(tool["input_schema"]["additionalProperties"] is False
               for tool in tools)


def test_tool_discovery_rejects_repeated_page_cursor():
    session = _FakeSession({
        None: ([_tool()], "repeat"),
        "repeat": ([_tool("second")], "repeat"),
    })

    with pytest.raises(mcp_client.McpClientError, match="游标重复"):
        asyncio.run(mcp_client._collect_discovered_tools(session, 1.0))

    assert session.requested_cursors == [None, "repeat"]


def test_tool_discovery_rejects_catalog_over_tool_limit(monkeypatch):
    monkeypatch.setattr(mcp_client, "MAX_DISCOVERY_TOOLS", 1)
    session = _FakeSession({
        None: ([_tool("first"), _tool("second")], None),
    })

    with pytest.raises(mcp_client.McpClientError, match="工具上限"):
        asyncio.run(mcp_client._collect_discovered_tools(session, 1.0))


def test_tool_discovery_rejects_duplicate_tool_names():
    session = _FakeSession({
        None: ([_tool(" duplicate"), _tool("duplicate ")], None),
    })

    with pytest.raises(mcp_client.McpClientError, match="重复名称"):
        asyncio.run(mcp_client._collect_discovered_tools(session, 1.0))


def test_tool_discovery_rejects_name_over_platform_limit():
    session = _FakeSession({
        None: ([_tool("x" * (mcp_client.MAX_DISCOVERY_TOOL_NAME_CHARS + 1))], None),
    })

    with pytest.raises(mcp_client.McpClientError, match="名称超过"):
        asyncio.run(mcp_client._collect_discovered_tools(session, 1.0))


def test_tool_discovery_rejects_oversized_description():
    from backend.infra.mcp_registry.specs import (
        MAX_UPSTREAM_DESCRIPTION_CHARS,
    )

    session = _FakeSession({
        None: ([
            _tool(description="x" * (MAX_UPSTREAM_DESCRIPTION_CHARS + 1)),
        ], None),
    })

    with pytest.raises(mcp_client.McpClientError, match="描述超过"):
        asyncio.run(mcp_client._collect_discovered_tools(session, 1.0))


def test_tool_discovery_rejects_catalog_over_metadata_budget(monkeypatch):
    monkeypatch.setattr(mcp_client, "MAX_DISCOVERY_METADATA_BYTES", 1)
    session = _FakeSession({None: ([_tool()], None)})

    with pytest.raises(mcp_client.McpClientError, match="元数据"):
        asyncio.run(mcp_client._collect_discovered_tools(session, 1.0))


def test_tool_discovery_rejects_oversized_schema_without_partial_catalog():
    from backend.infra.mcp_registry.specs import MAX_SCHEMA_BYTES

    session = _FakeSession({
        None: ([
            _tool("valid"),
            _tool("oversized", schema={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "x" * MAX_SCHEMA_BYTES},
                },
            }),
        ], None),
    })

    with pytest.raises(mcp_client.McpClientError, match="Schema"):
        asyncio.run(mcp_client._collect_discovered_tools(session, 1.0))


@pytest.mark.parametrize("auth_type", ["static_bearer", "oauth_on_behalf_of"])
def test_authenticated_mcp_connection_requires_https_in_production(
    monkeypatch: pytest.MonkeyPatch,
    auth_type: str,
) -> None:
    from backend.config.mcp import validate_mcp_authenticated_transport

    monkeypatch.setenv("ENVIRONMENT", "production")

    with pytest.raises(ValueError, match="必须使用 HTTPS"):
        validate_mcp_authenticated_transport(
            "http://mcp.example.test/mcp",
            authenticated=auth_type in {
                "static_bearer", "oauth_on_behalf_of",
            },
        )

    validate_mcp_authenticated_transport(
        "https://mcp.example.test/mcp", authenticated=True,
    )


def test_mcp_client_rejects_http_credentials_before_network_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setattr(
        mcp_client,
        "run_async",
        lambda *_args, **_kwargs: pytest.fail("不应发起出站请求"),
    )

    with pytest.raises(mcp_client.McpClientError, match="必须使用 HTTPS"):
        mcp_client.call_tool(
            "http://mcp.example.test/mcp",
            "lookup",
            {},
            headers={"Authorization": "Bearer test-token"},
            ttl=0,
        )


def test_mcp_auth_transport_allows_local_http_and_unauthenticated_http(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.config.mcp import validate_mcp_authenticated_transport

    monkeypatch.setenv("ENVIRONMENT", "development")
    validate_mcp_authenticated_transport(
        "http://127.0.0.1:18000/mcp", authenticated=True,
    )

    monkeypatch.setenv("ENVIRONMENT", "production")
    validate_mcp_authenticated_transport(
        "http://mcp.example.test/mcp", authenticated=False,
    )


def test_dynamic_legacy_http_credentials_rejected_before_secret_resolution(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.infra.mcp_registry import store as mcp_store
    from backend.skills.mcp_dynamic.skill import _McpDynamicToolAdapter

    monkeypatch.setenv("ENVIRONMENT", "production")
    connection = SimpleNamespace(
        base_url="http://legacy.example.test/mcp",
        auth_type="static_bearer",
    )
    runtime = SimpleNamespace(
        connection_id="conn-legacy-http",
        spec=SimpleNamespace(
            effective_operation=lambda _params: SimpleNamespace(value="read"),
        ),
    )
    monkeypatch.setattr(mcp_store, "get_runtime", lambda _capability: runtime)
    monkeypatch.setattr(
        mcp_store,
        "snapshot",
        lambda: SimpleNamespace(connections={"conn-legacy-http": connection}),
    )
    monkeypatch.setattr(
        mcp_store,
        "resolve_headers",
        lambda *_args, **_kwargs: pytest.fail("不得解析或交换凭据"),
    )

    with pytest.raises(mcp_client.McpClientError, match="必须使用 HTTPS"):
        _McpDynamicToolAdapter("mcp.legacy.lookup").invoke({})


def test_tool_discovery_rejects_oversized_output_schema():
    from backend.infra.mcp_registry.specs import MAX_SCHEMA_BYTES

    session = _FakeSession({
        None: ([
            _tool(output_schema={"description": "x" * MAX_SCHEMA_BYTES}),
        ], None),
    })

    with pytest.raises(mcp_client.McpClientError, match="Schema"):
        asyncio.run(mcp_client._collect_discovered_tools(session, 1.0))
