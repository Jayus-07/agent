"""infra.mcp_client — 外部 MCP server 的同步薄客户端（Tool 数据源方向）

2026-10-02 拍板的新方向：外部 MCP server 作为 Tool 的数据源。本模块是
唯一的接入点，消费方（tools/…）只面对一个同步函数 :func:`call_tool`，
不接触 MCP 协议细节。

设计约束：

1. **同步桥接**。LangChain Tool 是同步函数，而官方 mcp SDK 是 asyncio
   生态。此处每次调用经 ``infra/async_utils.run_async`` 起一个短命事件
   循环 + 短命会话（initialize → call_tool → 关闭）：调用线程无 loop 时
   直接 asyncio.run；已在运行中 loop 内被调时显式跳独立线程执行——
   两条路径都**绝不在运行中的 loop 上嵌套起 loop**（2026-10-06 实测事故：
   治理同步适配器的 loop 内联调用本层导致 12306/知乎全挂）。代价是每次
   多一轮握手 RTT——对本机容器内毫秒级往返的低频查询可接受；**不要**在
   高频路径上用它，届时应改长驻会话。
2. **失败必须显式**。连接失败 / 协议错误 / 工具报错 / 超时统一映射为
   :class:`McpClientError`，由调用方转成「查不了」封套——绝不能把
   异常吞成空结果，否则限流会被当成「没有车票」。
3. **上游无 SLA**（12306 非官方聚合），调用方必须自带降级路径与开关
   （config/mcp.py 的 TRAIN_MCP_*）。
"""
from __future__ import annotations

import asyncio
import json
import threading
import time
from collections import OrderedDict
from datetime import timedelta
from typing import Any

from backend.config import mcp
from backend.infra.async_utils import run_async
from backend.shared.logger import logger


class McpClientError(Exception):
    """外部 MCP server 调用失败（连接 / 协议 / 工具报错 / 超时）。"""


class McpClientOutcomeUnknownError(McpClientError):
    """写工具请求已发出但没有确定响应；调用方必须阻止盲目重试。"""


class McpResponseTooLargeError(McpClientError):
    """外部 MCP 响应超过平台字节上限。"""


MAX_DISCOVERY_TOOLS = 500
MAX_DISCOVERY_METADATA_BYTES = 2 * 1024 * 1024
MAX_DISCOVERY_HTTP_RESPONSE_BYTES = 3 * 1024 * 1024
MAX_DISCOVERY_TOOL_NAME_CHARS = 255
_RESPONSE_READ_CHUNK_BYTES = 64 * 1024


def _response_limit_transport(max_response_bytes: int, inner_transport=None):
    """包装 HTTPX 流，按解压后字节数限流，且在读取 Content-Length 前置拒绝。"""
    import httpx

    if max_response_bytes <= 0:
        raise ValueError("MCP 响应大小上限必须大于 0")

    class _LimitedResponse(httpx.Response):
        def __init__(self, *args, response_limit: int, **kwargs):
            super().__init__(*args, **kwargs)
            self._response_limit = response_limit

        async def aiter_bytes(self, chunk_size: int | None = None):
            effective_chunk_size = (
                _RESPONSE_READ_CHUNK_BYTES
                if chunk_size is None
                else min(chunk_size, _RESPONSE_READ_CHUNK_BYTES)
            )
            total_bytes = 0
            async for chunk in super().aiter_bytes(
                chunk_size=effective_chunk_size,
            ):
                total_bytes += len(chunk)
                if total_bytes > self._response_limit:
                    await self.aclose()
                    raise McpResponseTooLargeError(
                        "外部 MCP 响应超过平台大小上限；完整响应已拒绝读取"
                    )
                yield chunk

    class _LimitedTransport(httpx.AsyncBaseTransport):
        def __init__(self, response_limit: int, transport):
            self.max_response_bytes = response_limit
            self._transport = transport or httpx.AsyncHTTPTransport(
                trust_env=False,
            )

        async def handle_async_request(self, request):
            response = await self._transport.handle_async_request(request)
            content_length = response.headers.get("content-length", "")
            try:
                declared_bytes = int(content_length)
            except (TypeError, ValueError):
                declared_bytes = 0
            if declared_bytes > self.max_response_bytes:
                await response.aclose()
                raise McpResponseTooLargeError(
                    "外部 MCP 响应超过平台大小上限；完整响应已拒绝读取"
                )
            return _LimitedResponse(
                status_code=response.status_code,
                headers=response.headers,
                stream=response.stream,
                request=request,
                extensions=response.extensions,
                response_limit=self.max_response_bytes,
            )

        async def aclose(self):
            await self._transport.aclose()

    return _LimitedTransport(max_response_bytes, inner_transport)


def _unwrap_exception_group(exc: BaseException) -> BaseException:
    """TaskGroup/anyio 的 ExceptionGroup → 首个子异常（3.11 前后形态兼容）。"""
    if exc.__class__.__name__ not in ("BaseExceptionGroup", "ExceptionGroup"):
        return exc
    subs = getattr(exc, "exceptions", None) or ()
    return subs[0] if subs else exc


# ── 节流 + TTL 缓存：外部源怕突发，同参短窗内直接复用 ──
# 节流按 base_url 分桶（12306 与知乎官方接口的限流策略不同，互不拖累）
_throttle_lock = threading.Lock()
_last_call_at: dict[str, float] = {}
_cache: "OrderedDict[str, tuple[float, Any]]" = OrderedDict()
_cache_lock = threading.Lock()


def _throttle(key: str, min_interval: float) -> None:
    if min_interval <= 0:
        return
    with _throttle_lock:
        wait = min_interval - (time.time() - _last_call_at.get(key, 0.0))
        if wait > 0:
            time.sleep(wait)
        _last_call_at[key] = time.time()


def _cache_key(base_url: str, tool_name: str, arguments: dict) -> str:
    return f"{base_url}|{tool_name}|{json.dumps(arguments, sort_keys=True, ensure_ascii=False)}"


def _cache_get(key: str) -> Any | None:
    with _cache_lock:
        item = _cache.get(key)
        if item is None:
            return None
        expire_at, value = item
        if expire_at < time.time():
            _cache.pop(key, None)
            return None
        _cache.move_to_end(key)
        return value


def _cache_put(key: str, value: Any, ttl: float) -> None:
    if ttl <= 0:
        return
    with _cache_lock:
        _cache[key] = (time.time() + ttl, value)
        _cache.move_to_end(key)
        while len(_cache) > mcp.TRAIN_MCP_CACHE_MAXSIZE:
            _cache.popitem(last=False)


def clear_cache() -> int:
    """清空缓存，返回被清除条目数（测试与运维用）。"""
    with _cache_lock:
        n = len(_cache)
        _cache.clear()
    return n


def _extract_payload(result) -> Any:
    """把 CallToolResult 归一为 Python 对象。

    优先 structuredContent（协议侧结构化输出），否则拼接 TextContent
    尝试 JSON 解析，再不行透传原文。上游（12306 聚合）两种形态都出现过，
    不能只认其中一种。
    """
    structured = getattr(result, "structuredContent", None)
    if isinstance(structured, dict):
        return structured

    texts = []
    for block in (getattr(result, "content", None) or []):
        text = getattr(block, "text", None)
        if text is not None:
            texts.append(text)
    joined = "\n".join(texts).strip()
    if not joined:
        return None
    try:
        return json.loads(joined)
    except ValueError:
        return joined


def _direct_client_factory(
    *,
    max_response_bytes: int | None = None,
    pinned_host: str | None = None,
    pinned_addresses: tuple[str, ...] | None = None,
    allow_private: bool = False,
    **kwargs,
):
    """httpx client 工厂：禁用环境/系统代理，MCP 调用永远直连目标。

    Windows/CI 常配系统代理（如 127.0.0.1:7897），httpx trust_env 默认
    会走代理——这既破坏内网服务名直连，也架空 url_guard 的逐 IP SSRF
    校验（校验的是 DNS 解析结果，实际连接却由代理转发）。
    """
    import httpx

    kwargs.setdefault("trust_env", False)
    kwargs.setdefault("follow_redirects", False)
    inner_transport = kwargs.pop("transport", None)
    if (pinned_host is None) != (pinned_addresses is None):
        raise ValueError("MCP 固定目标必须同时提供 Host 和已校验 IP")
    if pinned_addresses is not None:
        if inner_transport is not None:
            raise ValueError("MCP 固定目标不能与自定义 Transport 混用")
        from backend.infra.mcp_pinned_transport import (
            create_pinned_async_transport,
        )

        inner_transport = create_pinned_async_transport(
            pinned_host or "", pinned_addresses,
            allow_private=allow_private,
        )
    response_limit = (
        mcp.MCP_UPSTREAM_MAX_RESPONSE_BYTES
        if max_response_bytes is None else max_response_bytes
    )
    kwargs["transport"] = _response_limit_transport(
        response_limit, inner_transport,
    )
    return httpx.AsyncClient(**kwargs)


def _discovery_client_factory(
    *, pinned_host: str | None = None,
    pinned_addresses: tuple[str, ...] | None = None,
    allow_private: bool = False,
    **kwargs,
):
    """目录发现按单页 3 MiB 限制；累计元数据另受 2 MiB 限制。"""
    return _direct_client_factory(
        max_response_bytes=MAX_DISCOVERY_HTTP_RESPONSE_BYTES,
        pinned_host=pinned_host,
        pinned_addresses=pinned_addresses,
        allow_private=allow_private,
        **kwargs,
    )


async def _call_async(base_url: str, tool_name: str, arguments: dict,
                      timeout_s: float,
                      headers: dict | None = None,
                      *, side_effect: bool = False,
                      idempotency_key: str = "",
                      pinned_addresses: tuple[str, ...] | None = None,
                      allow_private: bool = False) -> Any:
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client

    timeout = timedelta(seconds=timeout_s)
    request_headers = dict(headers or {})
    if idempotency_key:
        request_headers = {
            key: value for key, value in request_headers.items()
            if key.lower() != "idempotency-key"
        }
        request_headers["Idempotency-Key"] = idempotency_key
    client_factory = _direct_client_factory
    if pinned_addresses is not None:
        from urllib.parse import urlparse

        host = urlparse(base_url).hostname
        if not host:
            raise McpClientError("MCP 固定目标 URL 缺少 Host")

        def client_factory(**kwargs):
            return _direct_client_factory(
                pinned_host=host,
                pinned_addresses=pinned_addresses,
                allow_private=allow_private,
                **kwargs,
            )

    async with streamablehttp_client(
        base_url, timeout=timeout, headers=request_headers or None,
        httpx_client_factory=client_factory,
    ) as (read, write, _):
        async with ClientSession(read, write, read_timeout_seconds=timeout) as session:
            init = await asyncio.wait_for(session.initialize(), timeout_s)
            if init is None:
                raise McpClientError(f"MCP 握手失败（无响应）: {base_url}")
            try:
                result = await asyncio.wait_for(
                    session.call_tool(tool_name, arguments), timeout_s,
                )
            except Exception:
                if side_effect:
                    raise McpClientOutcomeUnknownError(
                        "MCP 上游写操作结果不确定，已阻止盲目重试"
                    ) from None
                raise
            if getattr(result, "isError", False):
                # 工具侧报错：内容里通常带可读原因，透传给调用方
                payload = _extract_payload(result)
                detail = payload if isinstance(payload, str) else json.dumps(
                    payload, ensure_ascii=False)
                if side_effect:
                    raise McpClientOutcomeUnknownError(
                        "MCP 上游写操作返回错误，执行结果需要核对"
                    ) from None
                raise McpClientError(f"MCP 工具报错 {tool_name}: {detail}")
            return _extract_payload(result)


async def _list_tools_async(base_url: str, timeout_s: float,
                            headers: dict | None = None,
                            pinned_addresses: tuple[str, ...] | None = None,
                            allow_private: bool = False,
                            ) -> list[dict[str, Any]]:
    """短命会话执行 tools/list，返回上游工具元数据的原始 dict 列表。

    返回内容全部是不可信输入（名称/描述/Schema 由外部 server 声明），
    调用方必须经 content_hash 与人工审核后才能进入平台治理面。
    """
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client

    timeout = timedelta(seconds=timeout_s)
    client_factory = _discovery_client_factory
    if pinned_addresses is not None:
        from urllib.parse import urlparse

        host = urlparse(base_url).hostname
        if not host:
            raise McpClientError("MCP 固定目标 URL 缺少 Host")

        def client_factory(**kwargs):
            return _discovery_client_factory(
                pinned_host=host,
                pinned_addresses=pinned_addresses,
                allow_private=allow_private,
                **kwargs,
            )

    async with streamablehttp_client(
        base_url, timeout=timeout, headers=headers,
        httpx_client_factory=client_factory,
    ) as (read, write, _):
        async with ClientSession(read, write, read_timeout_seconds=timeout) as session:
            init = await asyncio.wait_for(session.initialize(), timeout_s)
            if init is None:
                raise McpClientError(f"MCP 握手失败（无响应）: {base_url}")
            return await _collect_discovered_tools(session, timeout_s)


async def _collect_discovered_tools(
    session: Any,
    timeout_s: float,
) -> list[dict[str, Any]]:
    """按 MCP cursor 完整发现工具，并对不可信目录施加硬上限。

    超限时整次发现失败；调用方不会收到部分清单，也不会因此把未见工具
    错误退役。Schema 和描述长度均在写入注册表前受限。
    """
    from backend.infra.mcp_registry.specs import (
        MAX_UPSTREAM_DESCRIPTION_CHARS,
        SpecDeriveError,
        normalize_input_schema,
        validate_schema_budget,
    )

    tools: list[dict[str, Any]] = []
    seen_cursors: set[str] = set()
    seen_names: set[str] = set()
    cursor: str | None = None
    metadata_bytes = 0

    while True:
        request = (
            session.list_tools(cursor=cursor)
            if cursor is not None else session.list_tools()
        )
        listed = await asyncio.wait_for(request, timeout_s)
        page = getattr(listed, "tools", None) or []
        if not isinstance(page, (list, tuple)):
            raise McpClientError("MCP tools/list 返回的工具页格式无效")
        if len(tools) + len(page) > MAX_DISCOVERY_TOOLS:
            raise McpClientError(
                f"MCP 工具目录超过 {MAX_DISCOVERY_TOOLS} 个工具上限"
            )

        for item in page:
            name = str(getattr(item, "name", "") or "").strip()
            description = str(getattr(item, "description", "") or "")
            if len(name) > MAX_DISCOVERY_TOOL_NAME_CHARS:
                raise McpClientError("MCP 工具名称超过平台长度上限")
            if name and name in seen_names:
                raise McpClientError("MCP 工具目录包含重复名称，拒绝发现")
            if name:
                seen_names.add(name)
            if len(description) > MAX_UPSTREAM_DESCRIPTION_CHARS:
                raise McpClientError("MCP 工具描述超过平台长度上限")

            raw_schema = getattr(item, "inputSchema", None)
            if not isinstance(raw_schema, dict):
                raw_schema = {"type": "object", "properties": {}}
            raw_output = getattr(item, "outputSchema", None)
            output_schema = dict(raw_output) if isinstance(raw_output, dict) else None
            try:
                schema = normalize_input_schema(raw_schema)
                if output_schema is not None:
                    validate_schema_budget(
                        output_schema, field_name="outputSchema",
                    )
            except SpecDeriveError:
                raise McpClientError(
                    "MCP 工具 Schema 超出平台大小或复杂度限制"
                ) from None

            item_metadata = {
                "name": name,
                "description": description,
                "input_schema": schema,
                "output_schema": output_schema,
            }
            try:
                metadata_bytes += len(json.dumps(
                    item_metadata,
                    ensure_ascii=False,
                    separators=(",", ":"),
                ).encode("utf-8"))
            except (TypeError, ValueError, UnicodeEncodeError):
                raise McpClientError(
                    "MCP 工具目录包含无法安全编码的元数据"
                ) from None
            if metadata_bytes > MAX_DISCOVERY_METADATA_BYTES:
                raise McpClientError(
                    "MCP 工具目录元数据超过 2 MiB 上限"
                )
            tools.append(item_metadata)

        next_cursor = getattr(listed, "nextCursor", None)
        if next_cursor in (None, ""):
            break
        if not isinstance(next_cursor, str):
            raise McpClientError("MCP tools/list 返回了无效分页游标")
        if next_cursor in seen_cursors:
            raise McpClientError("MCP tools/list 分页游标重复，拒绝继续发现")
        seen_cursors.add(next_cursor)
        cursor = next_cursor

    return tools


def list_tools(base_url: str, *, timeout: float | None = None,
               headers: dict | None = None,
               allow_private: bool = False) -> list[dict[str, Any]]:
    """同步发现外部 MCP server 的工具列表（tools/list）。

    返回 [{name, description, input_schema}]；name 为空或 Schema 非 object
    的条目已在协议层归一。上游声明不可信——调用方负责快照、hash 与审核。

    Raises:
        McpClientError: 连接失败 / 超时 / 握手失败 / 协议错误。
    """
    timeout_s = float(mcp.TRAIN_MCP_TIMEOUT if timeout is None else timeout)
    from backend.config.mcp import (
        validate_mcp_authenticated_transport,
        validate_mcp_egress_url,
    )
    from backend.tools.url_guard import assert_url_allowed_and_resolve

    try:
        validate_mcp_authenticated_transport(
            base_url, authenticated=bool(headers),
        )
        validate_mcp_egress_url(base_url)
        base_url, pinned_addresses = assert_url_allowed_and_resolve(
            base_url,
            allow_private=allow_private,
            allow_trusted_hosts=False,
        )
    except ValueError:
        raise McpClientError(
            "MCP 发现目标未通过企业白名单或 SSRF 地址校验"
        ) from None
    started = time.perf_counter()
    try:
        tools = run_async(_list_tools_async(
            base_url, timeout_s, headers, pinned_addresses, allow_private,
        ))
    except McpClientError:
        raise
    except asyncio.TimeoutError as e:
        raise McpClientError(
            f"MCP 工具发现超时（>{timeout_s}s）: {base_url}") from e
    except Exception as e:  # noqa: BLE001 — 连接/协议层异常统一收口
        root = _unwrap_exception_group(e)
        if root is not e and isinstance(root, McpClientError):
            raise root
        detail = f"{type(root).__name__}: {root}" if root is not e else f"{type(e).__name__}: {e}"
        raise McpClientError(f"MCP 工具发现失败: {base_url} — {detail}") from e
    logger.info("[McpClient] %s tools/list ok: %d tools (%.0fms)",
                base_url, len(tools), (time.perf_counter() - started) * 1000)
    return tools


def call_tool(base_url: str, tool_name: str, arguments: dict, *,
              timeout: float | None = None,
              ttl: float | None = None,
              headers: dict | None = None,
              min_interval: float | None = None,
              side_effect: bool = False,
              idempotency_key: str = "",
              pinned_addresses: tuple[str, ...] | None = None,
              allow_private: bool | None = None,
              on_upstream_call=None) -> Any:
    """同步调用外部 MCP server 的 tool，返回归一后的 payload。

    Args:
        base_url: MCP 端点，如 ``http://127.0.0.1:18000/mcp``
        tool_name: 上游 tool 名，如 ``query-tickets``
        arguments: 工具参数（dict）
        timeout: 总超时秒数；默认取 ``TRAIN_MCP_TIMEOUT``
        ttl: 结果缓存秒数；默认取 ``TRAIN_MCP_CACHE_TTL``，0 不缓存
        headers: 附加请求头（如知乎官方 MCP 的
            ``{"Authorization": "Bearer <secret>"}``）；默认无
        min_interval: 该源的最小调用间隔秒数（按 base_url 分桶节流）；
            默认取 ``TRAIN_MCP_MIN_INTERVAL``
        side_effect: True 表示写操作；请求已发出后没有成功响应时按结果未知处理。
        idempotency_key: 写操作键，仅通过 `Idempotency-Key` 请求头传给上游。
        pinned_addresses: 调用方已校验的目标地址；HTTP 连接只会拨号到这些 IP。
        allow_private: 内网目标必须由静态配置或已审核的 `network_scope`
            显式设为 True；省略时按公网规则检查。若没传 `pinned_addresses`，
            客户端每次都会重新校验 DNS 并将结果固定到该次连接。
        on_upstream_call: 仅在**真实上游调用**成功后回调（缓存命中不触发）。
            配额计量用——上游按真实调用计费/计额，缓存命中不消耗额度。
            回调异常静默吞掉，绝不影响业务结果。

    Raises:
        McpClientError: 连接失败 / 超时 / 握手失败 / 工具侧报错。
    """
    timeout_s = float(mcp.TRAIN_MCP_TIMEOUT if timeout is None else timeout)
    effective_ttl = (mcp.TRAIN_MCP_CACHE_TTL if ttl is None else ttl)
    interval_s = (mcp.TRAIN_MCP_MIN_INTERVAL if min_interval is None
                  else min_interval)

    from backend.config.mcp import validate_mcp_authenticated_transport

    try:
        validate_mcp_authenticated_transport(
            base_url, authenticated=bool(headers),
        )
    except ValueError as exc:
        raise McpClientError(str(exc)) from None

    if pinned_addresses is None:
        from backend.tools.url_guard import assert_url_allowed_and_resolve

        try:
            base_url, pinned_addresses = assert_url_allowed_and_resolve(
                base_url,
                allow_private=bool(allow_private),
                allow_trusted_hosts=False,
            )
        except ValueError:
            raise McpClientError(
                "MCP 目标未通过 SSRF 地址校验"
            ) from None

    ck = _cache_key(base_url, tool_name, arguments)
    cached = _cache_get(ck) if effective_ttl > 0 else None
    if cached is not None:
        return cached

    _throttle(base_url, interval_s)
    started = time.perf_counter()
    try:
        # run_async 是本模块与 asyncio 生态的**显式 sync/async 边界**：
        # 调用线程无事件循环 → 直接 asyncio.run；已在运行中的 loop 内被调
        # （如异步节点直接 invoke 本工具）→ 携协程跳到独立线程起 loop，
        # 绝不在运行中的 loop 上嵌套 asyncio.run（RuntimeError）。
        # 异常语义不变：超时/连接/协议错误仍映射 McpClientError。
        call_options = {}
        if side_effect:
            call_options["side_effect"] = True
        if idempotency_key:
            call_options["idempotency_key"] = idempotency_key
        call_options["pinned_addresses"] = pinned_addresses
        if allow_private:
            call_options["allow_private"] = True
        payload = run_async(_call_async(
            base_url,
            tool_name,
            dict(arguments),
            timeout_s,
            headers,
            **call_options,
        ))
    except McpResponseTooLargeError:
        if side_effect:
            raise McpClientOutcomeUnknownError(
                "MCP 上游写操作响应超过平台上限，执行状态需要核对"
            ) from None
        raise
    except McpClientError:
        raise
    except asyncio.TimeoutError as e:
        raise McpClientError(
            f"MCP 调用超时（>{timeout_s}s）: {base_url}.{tool_name}") from e
    except Exception as e:  # noqa: BLE001 — 连接/协议层异常统一收口
        # anyio TaskGroup 把真实根因包在 ExceptionGroup 里（3.11+ 内建 /
        # 更早版本 anyio 自带 backport）。诊断口径要求「为什么失败」一眼
        # 可见：解出首个子异常按原路径重抛。
        root = _unwrap_exception_group(e)
        if root is not e:
            if isinstance(root, McpResponseTooLargeError) and side_effect:
                raise McpClientOutcomeUnknownError(
                    "MCP 上游写操作响应超过平台上限，执行状态需要核对"
                ) from None
            if isinstance(root, McpClientError):
                raise root
            if isinstance(root, asyncio.TimeoutError):
                raise McpClientError(
                    f"MCP 调用超时（>{timeout_s}s）: {base_url}.{tool_name}"
                ) from root
            raise McpClientError(
                f"MCP 调用失败: {base_url}.{tool_name} — "
                f"{type(root).__name__}: {root}") from root
        raise McpClientError(f"MCP 调用失败: {base_url}.{tool_name} — "
                             f"{type(e).__name__}: {e}") from e

    logger.info("[McpClient] %s.%s ok (%.0fms)",
                base_url, tool_name, (time.perf_counter() - started) * 1000)
    _cache_put(ck, payload, effective_ttl)
    if on_upstream_call is not None:
        try:
            on_upstream_call()
        except Exception:  # noqa: BLE001 — 配额回调软失败，不影响业务结果
            pass
    return payload
