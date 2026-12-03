"""http_tool_client — HTTP API Tool 的统一出网调用器（Batch 1，ADR-0011 扩展）。

外部 REST API 工具与 MCP 工具共用治理链（GovernanceRuntime → SafeToolExecutor），
本模块只负责"经审核的调用定义（invocation）→ 实际 HTTP 请求"这一层：
  - 参数渲染严格按 invocation 模板：path/query/headers 只允许 {name} 引用
    已声明参数；POST 的 JSON body 取 body_from 指定的参数整体；
  - 未在模板中引用的参数不进请求（防参数走私），缺模板参数显式报错；
  - httpx trust_env=False 直连（与 mcp_client 同模式，避免系统代理改变目标）；
    动态 MCP 调用传入运行时重新校验的 DNS 地址，并固定到实际 TCP 连接，
    目标域名仍用于 HTTP Host 与 TLS SNI。
"""
from __future__ import annotations

import json
import re
import time
from typing import Any
from urllib.parse import quote

from backend.shared.logger import logger

_TEMPLATE_RE = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")
_RESPONSE_READ_CHUNK_BYTES = 64 * 1024


class HttpToolError(RuntimeError):
    """HTTP API 工具调用失败（连接/超时/上游错误/映射错误统一收口）。"""


class HttpToolOutcomeUnknownError(HttpToolError):
    """HTTP 写请求已发出但没有明确成功结果；必须阻止盲目重试。"""


def _render_template(value: str, arguments: dict[str, Any]) -> str:
    """渲染 {name} 模板；缺失参数显式报错（不静默替换为空）。"""
    def _sub(match: "re.Match[str]") -> str:
        name = match.group(1)
        if name not in arguments or arguments[name] is None:
            raise HttpToolError(f"模板参数缺失: {{{name}}}")
        return str(arguments[name])

    return _TEMPLATE_RE.sub(_sub, str(value))


def _render_query(query: dict[str, str],
                  arguments: dict[str, Any]) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    for key, value in (query or {}).items():
        rendered = _render_template(value, arguments)
        if rendered == "":
            continue  # 显式空串 = 该 query 参数本次不发送
        pairs.append((_render_template(key, arguments), rendered))
    return pairs


def render_path(path: str, arguments: dict[str, Any]) -> str:
    """渲染 path 模板并逐段 URL 编码（防注入 / 保留 / 分隔符）。"""
    def _sub(match: "re.Match[str]") -> str:
        name = match.group(1)
        if name not in arguments or arguments[name] is None:
            raise HttpToolError(f"路径参数缺失: {{{name}}}")
        return quote(str(arguments[name]), safe="")

    return _TEMPLATE_RE.sub(_sub, path)


def invoke_http_tool(
    base_url: str,
    invocation: dict[str, Any],
    arguments: dict[str, Any],
    *,
    timeout_s: float,
    headers: dict[str, str] | None = None,
    side_effect: bool = False,
    idempotency_key: str = "",
    pinned_addresses: tuple[str, ...] | None = None,
    allow_private: bool = False,
) -> Any:
    """按审核过的 invocation 发起 HTTP 请求并返回归一结果。

    返回 JSON（dict/list）或文本。响应按解压后字节数限制，错误不暴露 URL。
    """
    import httpx

    from backend.config.mcp import MCP_UPSTREAM_MAX_RESPONSE_BYTES

    method = str((invocation or {}).get("method") or "").upper()
    if method not in {"GET", "POST", "PUT"}:
        raise HttpToolError(f"HTTP 工具方法非法: {method!r}")
    args = dict(arguments or {})
    path = render_path(str(invocation.get("path") or ""), args)
    url = f"{str(base_url or '').rstrip('/')}{path}"
    query = _render_query(invocation.get("query") or {}, args)
    req_headers = {
        _render_template(k, args): _render_template(v, args)
        for k, v in (invocation.get("headers") or {}).items()
    }
    for key, value in (headers or {}).items():
        req_headers[key] = value  # 凭据头最后注入，配置面不可覆盖
    if idempotency_key:
        req_headers = {
            key: value for key, value in req_headers.items()
            if key.lower() != "idempotency-key"
        }
        req_headers["Idempotency-Key"] = idempotency_key

    json_body = None
    body_from = str(invocation.get("body_from") or "")
    if method in ("POST", "PUT"):
        if body_from:
            if body_from not in args:
                raise HttpToolError(f"body 参数缺失: {body_from}")
            json_body = args[body_from]
        else:
            # 未声明 body_from 时，未被 path/query/headers 模板引用的参数整体入 body
            referenced = set(invocation.get("query") or {}) | set(
                invocation.get("headers") or {})
            referenced.update(
                m.group(1) for m in _TEMPLATE_RE.finditer(
                    str(invocation.get("path") or "")))
            json_body = {k: v for k, v in args.items() if k not in referenced}

    started = time.perf_counter()
    try:
        transport = None
        if pinned_addresses is not None:
            from urllib.parse import urlparse

            from backend.infra.mcp_pinned_transport import (
                create_pinned_sync_transport,
            )

            host = urlparse(url).hostname
            if not host:
                raise HttpToolError("HTTP 工具目标 URL 缺少 Host")
            transport = create_pinned_sync_transport(
                host, pinned_addresses, allow_private=allow_private,
            )
        client_options = {
            "trust_env": False,
            "timeout": timeout_s,
            "follow_redirects": False,
        }
        if transport is not None:
            client_options["transport"] = transport
        with httpx.Client(**client_options) as client:
            with client.stream(
                method, url, params=query or None,
                headers=req_headers or None, json=json_body,
            ) as response:
                if not 200 <= response.status_code < 300:
                    if side_effect:
                        raise HttpToolOutcomeUnknownError(
                            "HTTP 上游写操作未返回确定成功结果，执行状态需要核对"
                        )
                    raise HttpToolError(
                        f"HTTP 工具上游返回状态码 {response.status_code}；"
                        "请检查上游权限、参数和服务状态"
                    )

                content_length = response.headers.get("content-length", "")
                try:
                    declared_bytes = int(content_length)
                except (TypeError, ValueError):
                    declared_bytes = 0
                if declared_bytes > MCP_UPSTREAM_MAX_RESPONSE_BYTES:
                    if side_effect:
                        raise HttpToolOutcomeUnknownError(
                            "HTTP 上游已响应，但结果超过平台大小上限；"
                            "请核对执行结果，勿盲目重试"
                        )
                    raise HttpToolError(
                        "HTTP 工具响应超过平台大小上限；请添加分页、"
                        "字段裁剪或缩小数据范围后重试"
                    )

                body = bytearray()
                for chunk in response.iter_bytes(
                    chunk_size=_RESPONSE_READ_CHUNK_BYTES,
                ):
                    if len(body) + len(chunk) > MCP_UPSTREAM_MAX_RESPONSE_BYTES:
                        if side_effect:
                            raise HttpToolOutcomeUnknownError(
                                "HTTP 上游已响应，但结果超过平台大小上限；"
                                "请核对执行结果，勿盲目重试"
                            )
                        raise HttpToolError(
                            "HTTP 工具响应超过平台大小上限；请添加分页、"
                            "字段裁剪或缩小数据范围后重试"
                        )
                    body.extend(chunk)

                raw_body = bytes(body)
                content_type = response.headers.get("content-type", "").lower()
                try:
                    payload: Any = (
                        json.loads(raw_body)
                        if "json" in content_type
                        else raw_body.decode(
                            response.encoding or "utf-8", errors="replace",
                        )
                    )
                except (ValueError, UnicodeDecodeError):
                    payload = raw_body.decode(
                        response.encoding or "utf-8", errors="replace",
                    )
                status_code = response.status_code
    except httpx.TimeoutException:
        if side_effect:
            raise HttpToolOutcomeUnknownError(
                "HTTP 上游写操作结果不确定，已阻止盲目重试"
            ) from None
        raise HttpToolError(
            f"HTTP 工具超时（>{timeout_s}s）；请检查上游响应时间或调整工具超时配置"
        ) from None
    except Exception as exc:  # noqa: BLE001 — 连接层异常统一收口
        if isinstance(exc, HttpToolError):
            raise
        if side_effect:
            raise HttpToolOutcomeUnknownError(
                "HTTP 上游写操作结果不确定，已阻止盲目重试"
            ) from None
        raise HttpToolError(
            "HTTP 工具连接失败；请检查企业出口配置、DNS、TLS 和上游健康状态"
        ) from None

    elapsed = int((time.perf_counter() - started) * 1000)
    logger.info(
        "[HttpTool] method=%s status=%d response_bytes=%d elapsed_ms=%d",
        method, status_code, len(raw_body), elapsed,
    )
    return payload


__all__ = [
    "HttpToolError",
    "HttpToolOutcomeUnknownError",
    "invoke_http_tool",
    "render_path",
]
