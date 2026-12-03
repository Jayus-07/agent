"""标准 MCP Server 的业务域部署选择与工具数量守卫。"""
from __future__ import annotations

from pathlib import Path

import pytest

from mcp_servers.domains import normalize_mcp_domain, public_mcp_path
from mcp_servers.servers import server_types_for_domain


@pytest.mark.parametrize(
    ("domain", "expected_names", "expected_path"),
    [
        ("all", {"rag", "sql", "results"}, "/mcp"),
        ("knowledge", {"rag"}, "/mcp/domains/knowledge"),
        ("data", {"sql"}, "/mcp/domains/data"),
        ("results", {"results"}, "/mcp/domains/results"),
    ],
)
def test_domain_selects_only_its_real_servers(domain, expected_names, expected_path):
    servers = [server_type() for server_type in server_types_for_domain(domain)]

    assert {server.name for server in servers} == expected_names
    assert public_mcp_path(domain) == expected_path
    assert all(len(server.list_tools()) <= 15 for server in servers)
    if domain in {"knowledge", "data"}:
        assert all(len(server.list_tools()) >= 5 for server in servers)
    elif domain == "results":
        # results 是跨业务域共用的结果引用基础服务，不属于业务工具目录。
        assert all(len(server.list_tools()) == 1 for server in servers)
    assert all(
        tool.get("audit") == {
            "operation": "read",
            "risk": "R1",
            "approval": "none",
        }
        for server in servers
        for tool in server.list_tools()
    )


def test_domain_selection_rejects_unknown_values():
    with pytest.raises(ValueError, match="MCP_SERVER_DOMAIN"):
        normalize_mcp_domain("everything")


def test_internal_travel_product_is_not_accidentally_exposed_as_mcp_domain():
    """Travel 仍走内部 Skill/Tool；外部域准入需先补齐独立治理与消费场景。"""
    with pytest.raises(ValueError, match="MCP_SERVER_DOMAIN"):
        normalize_mcp_domain("travel")


def test_static_tool_descriptions_state_usage_and_boundaries():
    usage_markers = ("适用于", "仅在", "用于")
    object_markers = {
        "knowledge": ("知识库", "文档", "片段", "来源", "统计"),
        "data": ("SQL", "查询", "业务表", "字段", "数据"),
        "results": ("结果", "result_ref", "页"),
    }
    boundary_markers = (
        "不用于", "不返回", "不能", "不得", "只允许", "仅管理员", "仅本用户",
        "本用户",
    )
    action_markers = ("检索", "浏览", "读取", "查询", "列出", "查找", "预检")

    tools_by_domain = {
        domain: [
            tool
            for server_type in server_types_for_domain(domain)
            for tool in server_type().list_tools()
        ]
        for domain in ("knowledge", "data", "results")
    }
    assert {domain: len(tools) for domain, tools in tools_by_domain.items()} == {
        "knowledge": 5,
        "data": 5,
        "results": 1,
    }

    for domain, domain_tools in tools_by_domain.items():
        for tool in domain_tools:
            description = str(tool.get("description") or "").strip()
            assert 0 < len(description) <= 500
            assert any(marker in description for marker in action_markers)
            assert any(marker in description for marker in object_markers[domain])
            assert any(marker in description for marker in usage_markers)
            assert any(marker in description for marker in boundary_markers)


def test_deployment_guide_tool_counts_match_registered_servers():
    guide = (
        Path(__file__).resolve().parents[2] / "部署" / "prod-4c8g" / "README.md"
    ).read_text(encoding="utf-8")
    section = guide.split("### MCP 按业务域部署", maxsplit=1)[1].split(
        "\n### ", maxsplit=1
    )[0]
    documented_counts = {}
    for line in section.splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) >= 4 and cells[0] in {"knowledge", "data", "results"}:
            documented_counts[cells[0]] = int(cells[-1])

    actual_counts = {
        domain: sum(
            len(server_type().list_tools())
            for server_type in server_types_for_domain(domain)
        )
        for domain in ("knowledge", "data", "results")
    }
    assert documented_counts == actual_counts


def test_static_mcp_registration_rejects_write_tools(monkeypatch):
    import mcp_servers.servers as servers

    class WriteServer:
        name = "write-server"

        def list_tools(self):
            return [{
                "name": "create_record",
                "audit": {
                    "operation": "write",
                    "risk": "R1",
                    "approval": "none",
                },
            }]

    monkeypatch.setattr(servers, "_DOMAIN_SERVER_TYPES", {
        "knowledge": (WriteServer,),
        "data": (),
        "results": (),
    })

    with pytest.raises(ValueError, match="只读"):
        servers.register_all("knowledge")
