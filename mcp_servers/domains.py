"""MCP 业务域名称与公开端点约定。"""
from __future__ import annotations

DEFAULT_MCP_DOMAIN = "all"
MCP_DOMAIN_NAMES = ("knowledge", "data", "results")


def normalize_mcp_domain(value: str | None) -> str:
    """标准化 MCP 服务域；未知域在启动期失败，避免误注册全部工具。"""
    domain = str(value or "").strip().lower() or DEFAULT_MCP_DOMAIN
    if domain != DEFAULT_MCP_DOMAIN and domain not in MCP_DOMAIN_NAMES:
        allowed = ", ".join((DEFAULT_MCP_DOMAIN, *MCP_DOMAIN_NAMES))
        raise ValueError(f"MCP_SERVER_DOMAIN 必须是以下值之一：{allowed}")
    return domain


def public_mcp_path(value: str | None) -> str:
    """返回该服务域在 Gateway 上的公开 OAuth resource/MCP 路径。"""
    domain = normalize_mcp_domain(value)
    return "/mcp" if domain == DEFAULT_MCP_DOMAIN else f"/mcp/domains/{domain}"


__all__ = [
    "DEFAULT_MCP_DOMAIN",
    "MCP_DOMAIN_NAMES",
    "normalize_mcp_domain",
    "public_mcp_path",
]
