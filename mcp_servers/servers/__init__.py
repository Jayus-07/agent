"""MCP Servers 包集合

注册入口在 backend.app.server 启动时调用 register_all()。
"""
import os

from mcp_servers.domains import normalize_mcp_domain
from mcp_servers.manager import manager
from mcp_servers.servers.rag import RAGMCPServer
from mcp_servers.servers.results import MCPResultServer
from mcp_servers.servers.sql import SQLMCPServer

_DOMAIN_SERVER_TYPES = {
    "knowledge": (RAGMCPServer,),
    "data": (SQLMCPServer,),
    "results": (MCPResultServer,),
}


def server_types_for_domain(domain: str | None = None):
    """返回指定业务域实际拥有的 Server 类型。"""
    selected = normalize_mcp_domain(
        domain if domain is not None else os.getenv("MCP_SERVER_DOMAIN")
    )
    if selected == "all":
        return tuple(
            server_type
            for domain_types in _DOMAIN_SERVER_TYPES.values()
            for server_type in domain_types
        )
    return _DOMAIN_SERVER_TYPES[selected]


def register_all(domain: str | None = None):
    """按部署域注册 MCP Server；默认 all 保持现有集成环境兼容。"""
    selected_domain = normalize_mcp_domain(
        domain if domain is not None else os.getenv("MCP_SERVER_DOMAIN")
    )
    server_types = server_types_for_domain(selected_domain)
    servers = [server_type() for server_type in server_types]
    tool_count = sum(len(server.list_tools()) for server in servers)
    if tool_count > 15:
        raise ValueError(
            f"MCP 业务域 {selected_domain} 有 {tool_count} 个工具，超过 15 个上限"
        )
    for server in servers:
        for tool in server.list_tools():
            audit = tool.get("audit") or {}
            if (
                audit.get("operation") != "read"
                or audit.get("risk") not in {"R0", "R1"}
                or audit.get("approval") != "none"
            ):
                raise ValueError(
                    f"标准 MCP Server {server.name}.{tool.get('name', '?')} "
                    "必须是显式声明的只读 R0/R1 工具；写操作需先接入统一治理/确认链"
                )

    registered = []
    for server in servers:
        manager.register(server)
        registered.append(server.name)
    return tuple(registered)


__all__ = [
    "RAGMCPServer",
    "SQLMCPServer",
    "MCPResultServer",
    "register_all",
    "server_types_for_domain",
]
