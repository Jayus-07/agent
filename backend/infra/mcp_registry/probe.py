"""probe.py — 连接探活原语（Batch 5-3，决策 #16）

管理端 `/test` 与后台健康巡检共用的非副作用探活实现：
  - http_api：HEAD base_url，验证网络/TLS 可达性（任何 HTTP 响应含
    404/405 都算可达——根路径不要求有路由）；
  - streamable_http：MCP initialize 握手 + tools/list（只读语义）。

admin_mcp._probe_http_api / _conn_headers 已改为本模块的委托别名；
健康巡检（health.py）直接消费本模块，不反向依赖路由层。
"""
from __future__ import annotations

import time
from typing import Any
from urllib.parse import urlparse

from backend.shared.logger import logger


def conn_headers(auth_type: str, secret: str) -> dict[str, str] | None:
    """连接出网鉴权头（static_bearer → Authorization；其余无头）。"""
    if auth_type == "static_bearer" and secret:
        return {"Authorization": f"Bearer {secret}"}
    return None


def probe_http_api(
    base_url: str, headers: dict[str, str] | None,
    *, allow_private: bool = False,
) -> tuple[int, bool, str]:
    """HTTP API 连接探活：HEAD base_url。返回 (elapsed_ms, ok, error)。

    不跟随重定向（S2 审计修复）：探活入口对配置 URL 已做 SSRF 校验，
    自动跟随跳转会绕过该校验把请求打进私网。3xx 响应本身仍按「可达」
    语义返回 ok——本探活只要求网络/TLS 可触达，不要求根路径有路由。
    """
    import httpx

    from backend.config.mcp import (
        validate_mcp_authenticated_transport,
        validate_mcp_egress_url,
    )
    from backend.infra.mcp_pinned_transport import create_pinned_sync_transport
    from backend.tools.url_guard import assert_url_allowed_and_resolve

    started = time.perf_counter()
    try:
        validate_mcp_authenticated_transport(
            base_url, authenticated=bool(headers),
        )
        validate_mcp_egress_url(base_url)
        validated_url, addresses = assert_url_allowed_and_resolve(
            str(base_url or ""), allow_private=allow_private,
            allow_trusted_hosts=False,
        )
        host = urlparse(validated_url).hostname
        if not host:
            raise ValueError("探活 URL 缺少 Host")
        transport = create_pinned_sync_transport(
            host, addresses, allow_private=allow_private,
        )
        with httpx.Client(
            transport=transport, trust_env=False, timeout=10.0,
        ) as client:
            client.head(validated_url, headers=headers or None,
                        follow_redirects=False)
        elapsed = int((time.perf_counter() - started) * 1000)
        return elapsed, True, ""
    except Exception as exc:  # noqa: BLE001 — 探活收口全部网络异常
        elapsed = int((time.perf_counter() - started) * 1000)
        return elapsed, False, f"{type(exc).__name__}: {exc}"


def probe_mcp_tools(
    base_url: str, timeout: float, headers: dict[str, str] | None,
    *, allow_private: bool = False,
) -> tuple[int, bool, str, int]:
    """MCP 连接探活：握手 + tools/list（只读）。返回 (elapsed_ms, ok, error, tool_count)。"""
    from backend.infra.mcp_client import list_tools as mcp_list_tools

    started = time.perf_counter()
    try:
        tools: list[dict[str, Any]] = mcp_list_tools(
            base_url, timeout=timeout, headers=headers,
            allow_private=allow_private,
        )
        elapsed = int((time.perf_counter() - started) * 1000)
        return elapsed, True, "", len(tools)
    except Exception as exc:  # noqa: BLE001 — 探活收口全部异常
        elapsed = int((time.perf_counter() - started) * 1000)
        logger.debug("[Probe] MCP 探活失败: %s", exc)
        return elapsed, False, f"{type(exc).__name__}: {exc}", 0


__all__ = ["conn_headers", "probe_http_api", "probe_mcp_tools"]
