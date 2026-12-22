"""mcp_servers/protocol_app.py — 标准 MCP 协议端点（streamable HTTP，端口 8091）

把当前业务域选择的 MCPServer（knowledge/RAG、data/SQL、results）转为
标准 MCP 协议，供 Claude/Cursor 等标准 MCP client 经企业网关接入。
默认兼容域 `all`；高容量部署可按 MCP_SERVER_DOMAIN 分域。工具执行复用既有
MCPServer.call_tool 逻辑（单一事实来源），RAG 工具在本进程
RAG_MODE=remote 下经 backend/rag/client.py 代理转发 rag-service。

为什么独立成服务而不挂主 app：主 app 用 on_event 注册了大量启动钩子，
Starlette 中传入自定义 lifespan 会跳过全部 on_event 处理器，强行挂载
会破坏现有启动逻辑。独立服务与本项目的工具微服务路线（8081/8082/8090）一致。

鉴权：生产/预发由外部 OAuth 身份提供方签发短期令牌，本服务作为 OAuth
资源服务器经 RFC 7662 introspection 校验；本地开发可选 API_KEY。生产不接受
共享 API Key，也不伪装成 OAuth。

审计：工具调用记录 actor/tenant/client/domain、tool 与 Schema 指纹、风险/审批、
状态、输出尺寸、耗时和 trace ID；不记录访问令牌、工具参数或结果正文。

启动:
    python -m uvicorn mcp_servers.protocol_app:app --host 0.0.0.0 --port 8091

client 接入（以 Claude Desktop / Cursor 为例；OAuth 元数据由服务发布）:
    {"mcpServers": {"agent-platform": {
        "url": "https://<gateway-host>/mcp"}}}
分域入口示例：
    {"mcpServers": {"agent-knowledge": {
        "url": "https://<gateway-host>/mcp/domains/knowledge"}}}
"""
import hashlib
import inspect
import json
import os
import secrets
import time
from contextlib import asynccontextmanager
from contextvars import ContextVar
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from mcp.server.fastmcp import FastMCP

from backend.shared.logger import logger
from mcp_servers.trace_context import (
    reset_mcp_request_trace_id,
    set_mcp_request_trace_id,
)

_MCP_PATH = "/mcp"
_MCP_AUDIT_CONTEXT: ContextVar[dict[str, Any]] = ContextVar(
    "mcp_protocol_audit_context", default={},
)
_MCP_REQUEST_CONTROLS: ContextVar[dict[str, str]] = ContextVar(
    "mcp_protocol_request_controls", default={},
)

# JSON-RPC 请求里值得进审计日志的字段
_AUDIT_METHODS = ("tools/call", "tools/list", "initialize")


def _transport_security():
    """始终启用 Streamable HTTP 的 Host/Origin 校验。

    开发环境只放行本机；生产必须显式配置 MCP_ALLOWED_HOSTS。Origin 白名单
    独立配置，未放行的浏览器来源会被 SDK 在协议处理前拒绝。
    """
    from backend.config import ENVIRONMENT
    from backend.config.mcp import streamable_http_allowlists

    hosts, origins = streamable_http_allowlists(ENVIRONMENT)
    from mcp.server.transport_security import TransportSecuritySettings

    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=list(hosts),
        allowed_origins=list(origins),
    )


# ==================== 工具包装：MCPServer.call_tool → FastMCP ====================

def _input_schema_from_parameters(parameters: dict) -> dict[str, Any]:
    """把旧式参数表转换成完整 JSON Schema 对象。"""
    properties = {}
    required = []
    for name, definition in parameters.items():
        properties[name] = {
            key: value for key, value in definition.items()
            if key != "required"
        }
        if definition.get("required"):
            required.append(name)
    return {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }


def _make_input_validator(input_schema: dict[str, Any]):
    """校验 Schema 并返回运行时校验器，注册时就拒绝无效 Schema。"""
    from jsonschema import FormatChecker, validators

    validator_type = validators.validator_for(input_schema)
    validator_type.check_schema(input_schema)
    return validator_type(input_schema, format_checker=FormatChecker())


def _schema_error_message(error) -> str:
    """把 jsonschema 错误转成不包含用户参数值的可修复提示。"""
    path = [str(part) for part in error.absolute_path]
    if error.validator == "required" and isinstance(error.instance, dict):
        missing = [
            name for name in error.validator_value
            if name not in error.instance
        ]
        if missing:
            path.append(missing[0])
        reason = "缺少必填参数"
    elif error.validator in {"type", "enum", "const"}:
        reason = "参数类型或允许值不符合定义"
    else:
        reason = "参数结构或取值超出定义范围"
    location = ".".join(path) or "参数"
    return f"{reason}（{location}），请按工具参数定义修正后重试"


def _missing_required_parameters(error) -> list[str]:
    """返回 JSON Schema required 错误中缺少的字段名。"""
    if error.validator != "required" or not isinstance(error.instance, dict):
        return []
    return [
        name for name in error.validator_value
        if name not in error.instance
    ]


def _emit_tool_audit(
    *,
    tool_name: str,
    schema_fingerprint: str,
    audit_metadata: dict[str, str],
    status: str,
    error_code: str,
    output: Any,
    started: float,
    identity,
) -> None:
    """记录单次调用的身份、策略、Schema、结果尺寸和耗时，不记录参数/结果正文。"""
    from backend.core.request_context import get_tool_tenant_id, get_tool_user_id
    from mcp_servers.domains import normalize_mcp_domain

    audit_context = _MCP_AUDIT_CONTEXT.get()
    try:
        domain = normalize_mcp_domain(
            os.getenv("MCP_SERVER_DOMAIN", "all")
        )
    except ValueError:
        domain = "unknown"

    try:
        if isinstance(output, dict):
            rows = next((
                value for key in ("rows", "documents", "items", "results")
                if isinstance((value := output.get(key)), list)
            ), None)
            output_items = len(rows) if rows is not None else 1
        elif isinstance(output, list):
            output_items = len(output)
        else:
            output_items = 1 if output is not None else 0
        output_bytes = len(json.dumps(
            output, ensure_ascii=False, default=str,
        ).encode("utf-8")) if output is not None else 0
    except Exception:
        output_items, output_bytes = 0, 0

    trace_id = audit_context.get("trace_id", "")
    if not trace_id:
        from backend.observability.tracer import current_trace_context

        trace_id, _ = current_trace_context()
    actor_id = (
        identity.user_id if identity
        else get_tool_user_id() or "svc:mcp-protocol"
    )
    tenant_id = (
        identity.tenant_id if identity
        else get_tool_tenant_id() or ""
    )
    audit_record = {
        "event": "mcp_tool_call",
        "actor_id": actor_id,
        "tenant_id": tenant_id,
        "client_id": identity.client_id if identity else "api-key-client",
        "domain": domain,
        "tool": tool_name,
        "schema_fingerprint": schema_fingerprint,
        "operation": str(audit_metadata.get("operation", "unclassified")),
        "risk": str(audit_metadata.get("risk", "unclassified")),
        "approval_policy": str(audit_metadata.get("approval", "unclassified")),
        "approval_id_fingerprint": audit_context.get("approval_fp", ""),
        "idempotency_key_fingerprint": audit_context.get("idempotency_fp", ""),
        "call_depth": 1,
        "status": status,
        "error_code": error_code,
        "output_items": output_items if status == "succeeded" else 0,
        "output_bytes": output_bytes if status == "succeeded" else 0,
        "latency_ms": round((time.perf_counter() - started) * 1000, 2),
        "trace_id": trace_id,
    }
    logger.info(
        "[MCP-Audit-Tool] "
        + json.dumps(audit_record, ensure_ascii=False, separators=(",", ":"))
    )


def _safe_tool_name(value: Any) -> str:
    """Trace 与审计只保留单行、有限长度的工具名。"""
    return str(value or "-").replace("\n", " ").replace("\r", " ")[:100]


def _finish_mcp_tool_trace(
    audit_context: dict[str, Any],
    *,
    status: str,
    error_code: str = "",
    identity=None,
    started: float,
) -> None:
    """收口 MCP 工具 Span；仅记工具名、状态和稳定错误码，不存入参/结果。"""
    record = audit_context.get("trace_record")
    span = audit_context.get("trace_span")
    if record is None or span is None or span.end_time:
        return

    try:
        from backend.observability.tracer import trace_collector

        if identity is not None:
            record.tags.update({
                "user_id": str(identity.user_id),
                "tenant_id": str(identity.tenant_id),
            })

        span_status = "success"
        if status == "rejected":
            span_status = "rejected"
            record.metadata["rejection"] = {
                "rejected": True,
                "layer": "mcp_protocol",
                "reason": error_code or "tool_rejected",
            }
        elif status == "failed":
            span_status = "error"
            record.metadata["business_outcome"] = "failed"
            record.error = {
                "type": "mcp_tool_error",
                "error_code": error_code or "internal_error",
            }

        safe_output = {"status": status}
        if error_code:
            safe_output["error_code"] = error_code

        trace_collector.end_span(
            span,
            output=safe_output,
            metrics={"latency_ms": round((time.perf_counter() - started) * 1000, 2)},
            status=span_status,
        )
    except Exception as exc:
        # 观测失败不能改变工具结果；日志只记异常类型，不记异常原文。
        logger.warning("[MCP-Trace] 工具 Span 收口失败: %s", type(exc).__name__)


def _make_tool_fn(
    server,
    tool_name: str,
    parameters: dict,
    input_schema: dict[str, Any] | None = None,
    auth_mode: str = "api_key",
    audit_metadata: dict[str, str] | None = None,
):
    """按 list_tools 声明的参数表动态构造带类型签名的工具函数。

    FastMCP 的签名提供参数名称和可选性；完整 JSON Schema 由注册元数据
    覆盖回 tools/list，并在执行前用同一 Schema 校验，避免发现与执行不一致。
    """
    from mcp_servers.manager import MCPToolError

    input_schema = input_schema or _input_schema_from_parameters(parameters)
    validator = _make_input_validator(input_schema)
    audit_metadata = audit_metadata or {}
    schema_fingerprint = hashlib.sha256(
        json.dumps(input_schema, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()[:16]
    params = []
    for pname, pdef in parameters.items():
        # MCP tools/list 仍暴露下方的原始完整 Schema（含 required）；FastMCP
        # 内部签名先允许缺参进入统一 JSON Schema 校验器，否则 Pydantic 会在
        # 调用 _fn 前截断请求，丢失 invalid_arguments、修复建议和工具审计。
        default = None if pdef.get("required") else pdef.get("default")
        param = inspect.Parameter(
            pname, inspect.Parameter.POSITIONAL_OR_KEYWORD,
            default=default, annotation=Any,
        )
        params.append(param)

    async def _fn(**kwargs):
        started = time.perf_counter()
        audit_identity = None
        try:
            from mcp_servers.oauth import get_verified_identity

            audit_identity = get_verified_identity()
        except Exception:
            pass
        audit_state = {"logged": False}

        def emit_audit(status: str, error_code: str = "", output: Any = None):
            if audit_state["logged"]:
                return
            audit_state["logged"] = True
            _finish_mcp_tool_trace(
                _MCP_AUDIT_CONTEXT.get(),
                status=status,
                error_code=error_code,
                identity=audit_identity,
                started=started,
            )
            _emit_tool_audit(
                tool_name=tool_name,
                schema_fingerprint=schema_fingerprint,
                audit_metadata=audit_metadata,
                status=status,
                error_code=error_code,
                output=output,
                started=started,
                identity=audit_identity,
            )

        # Pydantic 会把“可选但未声明默认值”的省略参数映射为 None；
        # 对不允许 null 的字段还原成真正的省略状态后再按原始 Schema 校验。
        validation_arguments = dict(kwargs)
        schema_properties = input_schema.get("properties", {})
        for pname, pdef in parameters.items():
            prop_schema = schema_properties.get(pname, pdef)
            prop_type = prop_schema.get("type")
            allows_null = (
                prop_type == "null"
                or (isinstance(prop_type, list) and "null" in prop_type)
                or any(
                    isinstance(prop_schema.get(key), list)
                    and any(
                        item.get("type") == "null"
                        or (isinstance(item.get("type"), list)
                            and "null" in item["type"])
                        for item in prop_schema[key]
                        if isinstance(item, dict)
                    )
                    for key in ("anyOf", "oneOf")
                )
            )
            if (
                (
                    pdef.get("required")
                    or "default" not in pdef
                )
                and validation_arguments.get(pname) is None
                and not allows_null
            ):
                validation_arguments.pop(pname, None)
        try:
            validator.validate(validation_arguments)
        except Exception as error:
            from jsonschema.exceptions import ValidationError

            if isinstance(error, ValidationError):
                missing = _missing_required_parameters(error)
                tool_error = MCPToolError(
                    _schema_error_message(error),
                    "invalid_arguments",
                    next_step=(
                        f"补齐必填参数 {', '.join(missing)} 后重试"
                        if missing else "按参数 Schema 修正字段、类型或取值后重试"
                    ),
                )
                tool_error.trace_id = _MCP_AUDIT_CONTEXT.get().get("trace_id", "")
                emit_audit("rejected", tool_error.code)
                raise tool_error from None
            raise

        # 生产 OAuth 请求把已验证的真人身份传入既有治理链；开发 API Key
        # 模式绑定受限机器主体，绝不把共享 Key 当成人。
        # async + to_thread：FastMCP 在事件循环线程调用工具函数，同步
        # call_tool 内的治理链（governance_runtime.execute_sync 的
        # asyncio.run）会撞上运行中的 loop；挪到工作线程执行（ContextVar
        # 随 to_thread 复制传播，主体绑定不丢）。
        from backend.core.request_context import scoped_tool_request_controls
        from backend.security.service_identity import (
            bind_mcp_protocol_identity,
            bind_mcp_user_identity,
        )
        from mcp_servers.output import compact_mcp_output

        identity = audit_identity
        request_controls = dict(_MCP_REQUEST_CONTROLS.get())

        def _execute():
            def invoke():
                status = "succeeded"
                error_code = ""
                output = None
                try:
                    if identity is not None:
                        from mcp_servers.rate_limit import enforce_mcp_tenant_rate_limit

                        enforce_mcp_tenant_rate_limit(identity.tenant_id)
                    output = server.call_tool(tool_name, kwargs)
                    result = (
                        output if tool_name == "get_result_page"
                        else compact_mcp_output(output)
                    )
                    output = result
                    return result
                except Exception as exc:
                    status = (
                        "rejected" if isinstance(exc, MCPToolError) else "failed"
                    )
                    error_code = (
                        exc.code if isinstance(exc, MCPToolError) else "internal_error"
                    )
                    raise
                finally:
                    emit_audit(status, error_code, output)

            with scoped_tool_request_controls(
                idempotency_key=request_controls.get("idempotency_key", ""),
                confirmation_id=request_controls.get("confirmation_id", ""),
            ):
                if identity is not None:
                    with bind_mcp_user_identity(identity):
                        return invoke()
                if auth_mode == "oauth":
                    raise MCPToolError(
                        "未取得已验证的 OAuth 用户身份，工具调用已拒绝",
                        "unauthenticated",
                    )
                with bind_mcp_protocol_identity():
                    return invoke()

        import asyncio

        try:
            return await asyncio.to_thread(_execute)
        except Exception as e:
            # 异常防泄漏（复核修正）：异常类型不能保证 str(e) 无敏感数据。
            # 受控 MCPToolError 的 safe_message 构造时已声明安全，透传给
            # client（isError 语义）；其余异常一律转稳定错误码 + 通用文案，
            # 原文不出边界也不落日志，日志只留类型与位置。
            from mcp_servers.manager import _safe_error_location

            if isinstance(e, MCPToolError):
                from backend.observability.tracer import current_trace_context

                trace_id, _ = current_trace_context()
                if not trace_id:
                    trace_id = _MCP_AUDIT_CONTEXT.get().get("trace_id", "")
                if trace_id and not e.trace_id:
                    e.trace_id = trace_id
                emit_audit("rejected", e.code)
                raise
            emit_audit("failed", "internal_error")
            from backend.observability.tracer import current_trace_context

            trace_id, _ = current_trace_context()
            if not trace_id:
                trace_id = _MCP_AUDIT_CONTEXT.get().get("trace_id", "")
            logger.error(
                f"[MCP-Protocol] {tool_name} 执行失败 {type(e).__name__} "
                f"at {_safe_error_location(e)} trace={trace_id or '-'} "
                "（异常消息不出日志/边界）")
            raise MCPToolError(
                "工具执行失败（内部错误），请勿自动重试；"
                "请联系平台管理员排查",
                "internal_error",
                retryable=False,
                next_step=(
                    "不要自动重复执行；将此响应的 trace_id "
                    "提供给平台管理员排查"
                ),
                trace_id=trace_id,
            ) from None

    _fn.__signature__ = inspect.Signature(params)
    return _fn


def build_mcp(
    mgr,
    transport_security=None,
    *,
    token_verifier=None,
    mcp_auth_settings=None,
    auth_mode: str = "api_key",
) -> FastMCP:
    """从 manager 构建标准 MCP server（工具清单 = 全部注册 server 之和）。"""
    mcp = FastMCP(
        name="agent-platform",
        instructions="跨境电商 Agent 平台：知识库检索（rag）+ 自然语言 SQL（sql）",
        # 无状态 + 纯 JSON 响应：免会话握手粘性，运维/调试更简单，
        # 协议兼容（服务端 MAY 返回 application/json）
        stateless_http=True,
        json_response=True,
        transport_security=transport_security,
        token_verifier=token_verifier,
        auth=mcp_auth_settings,
    )
    seen: set[str] = set()
    for server in mgr.iter_servers():
        for meta in server.list_tools():
            tname = meta["name"]
            if tname in seen:
                raise ValueError(f"MCP 工具名冲突: {tname}（server={server.name}）")
            parameters = meta.get("parameters") or {}
            input_schema = meta.get("input_schema") or _input_schema_from_parameters(parameters)
            mcp.add_tool(
                _make_tool_fn(
                    server, tname, parameters, input_schema,
                    auth_mode=auth_mode,
                    audit_metadata=meta.get("audit") or {},
                ),
                name=tname,
                description=(meta.get("description") or "").strip(),
            )
            # FastMCP 从函数签名推导的 Schema 不包含 enum、范围、嵌套约束等。
            # MCP 协议响应必须暴露与运行期校验相同的单一 Schema。
            registered = next(
                tool for tool in mcp._tool_manager.list_tools()
                if tool.name == tname
            )
            registered.parameters = input_schema
            seen.add(tname)
    logger.info(f"[MCP-Protocol] 注册 {len(seen)} 个工具: {sorted(seen)}")
    return mcp


# ==================== 应用组装 ====================

def build_protocol_app(mgr=None, *, oauth_verifier=None) -> FastAPI:
    """构建完整 FastAPI 应用（鉴权 + 审计 + MCP 挂载）。

    独立成工厂方法供单测注入自定义 manager。
    """
    from mcp_servers.manager import manager as default_manager
    from mcp_servers.servers import register_all
    from backend.config import ENVIRONMENT
    from mcp_servers.oauth import (
        MCPAuthorizationUnavailableError,
        OAuthIntrospectionVerifier,
        auth_settings as build_auth_settings,
        load_oauth_config,
        protocol_auth_mode,
    )

    if mgr is None:
        register_all()  # 幂等（覆盖式注册）
        mgr = default_manager

    auth_mode = protocol_auth_mode(ENVIRONMENT)
    verifier = None
    mcp_auth_settings = None
    if auth_mode == "oauth":
        oauth_config = load_oauth_config(ENVIRONMENT)
        mcp_auth_settings = build_auth_settings(oauth_config)
        verifier = oauth_verifier or OAuthIntrospectionVerifier(oauth_config)
    mcp = build_mcp(
        mgr,
        transport_security=_transport_security(),
        token_verifier=verifier,
        mcp_auth_settings=mcp_auth_settings,
        auth_mode=auth_mode,
    )
    mcp_asgi = mcp.streamable_http_app()
    registered_tool_names = {
        tool.name for tool in mcp._tool_manager.list_tools()
    }

    @asynccontextmanager
    async def _lifespan(app: FastAPI):
        # 挂载的子应用 lifespan 不会被执行，session manager 须在父应用启动
        try:
            async with mcp.session_manager.run():
                yield
        finally:
            if verifier is not None:
                await verifier.aclose()

    app = FastAPI(
        title="Agent Platform MCP",
        description="标准 MCP 协议端点（streamable HTTP）",
        version="1.0.0",
        lifespan=_lifespan,
        docs_url=None,
        redoc_url=None,
    )
    app.state.protocol_auth_mode = auth_mode
    app.state.oauth_metadata_path = ""
    if mcp_auth_settings is not None:
        from urllib.parse import urlparse

        from mcp.server.auth.routes import build_resource_metadata_url

        app.state.oauth_metadata_path = urlparse(str(
            build_resource_metadata_url(mcp_auth_settings.resource_server_url)
        )).path

    @app.exception_handler(MCPAuthorizationUnavailableError)
    async def oauth_provider_unavailable(_request: Request, _exc):
        return JSONResponse(
            status_code=503,
            headers={"Retry-After": "3"},
            content={
                "error": "authorization_service_unavailable",
                "detail": "身份校验服务暂不可用，请稍后重试",
            },
        )

    @app.middleware("http")
    async def clear_request_identity(request: Request, call_next):
        from mcp_servers.oauth import clear_verified_identity

        clear_verified_identity()
        try:
            return await call_next(request)
        finally:
            clear_verified_identity()

    # ── 鉴权：OAuth SDK 资源服务器或开发期 API Key ──
    @app.middleware("http")
    async def api_key_middleware(request: Request, call_next):
        from backend.config import ALLOW_UNAUTHENTICATED, API_KEY, ENVIRONMENT

        if request.url.path == "/health":
            return await call_next(request)

        if app.state.protocol_auth_mode == "oauth":
            # MCP SDK 在协议入口验 Bearer；RFC 9728 元数据允许匿名发现。
            if request.url.path in {
                _MCP_PATH, app.state.oauth_metadata_path,
            }:
                return await call_next(request)
            return JSONResponse(status_code=404, content={"error": "NotFound"})

        if not API_KEY:
            if ALLOW_UNAUTHENTICATED:
                if ENVIRONMENT == "production":
                    logger.error("[MCP-Auth] 生产环境 + ALLOW_UNAUTHENTICATED → 拒绝")
                    return JSONResponse(status_code=503, content={"error": "ProductionAuthDenied"})
                return await call_next(request)
            return JSONResponse(
                status_code=503,
                content={
                    "error": "AuthNotConfigured",
                    "detail": "服务端未配置 API_KEY，已拒绝请求（fail-closed）",
                },
            )

        client_key = request.headers.get("X-API-Key", "")
        if not secrets.compare_digest(client_key.encode("utf-8"), API_KEY.encode("utf-8")):
            return JSONResponse(
                status_code=401,
                content={"error": "Unauthorized", "detail": "无效或缺失 X-API-Key"},
            )
        return await call_next(request)

    # ── 审计：MCP 调用留痕（key 指纹 / method / tool / 耗时）──
    @app.middleware("http")
    async def mcp_audit_middleware(request: Request, call_next):
        start = time.perf_counter()
        request_headers = request.headers
        rpc_method, tool = "", ""
        if request.method == "POST" and request.url.path.startswith(_MCP_PATH):
            try:
                body = (await request.body()).decode("utf-8", errors="replace")
                payload = json.loads(body) if body else {}
                rpc_method = payload.get("method", "")
                if rpc_method == "tools/call":
                    tool = (payload.get("params") or {}).get("name", "")
            except Exception:
                pass  # 非 JSON-RPC 体（如探测请求）不阻断，只少记字段

        # TraceCollector 的既有 ID 契约为 12 位十六进制。
        trace_id = (
            secrets.token_hex(6)
            if rpc_method == "tools/call" and tool
            else secrets.token_hex(16)
        )
        audit_context: dict[str, Any] = {
            "trace_id": trace_id,
            "approval_fp": "",
            "idempotency_fp": "",
        }

        def _fingerprint_header(value: str) -> str:
            if not value or len(value) > 256:
                return ""
            return hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]

        audit_context["approval_fp"] = _fingerprint_header(
            request_headers.get("X-Tool-Confirmation-ID", "")
        )
        audit_context["idempotency_fp"] = _fingerprint_header(
            request_headers.get("Idempotency-Key", "")
        )

        trace_collector_instance = None
        trace_record = None
        trace_span = None
        safe_tool = _safe_tool_name(tool)
        trace_tool = (
            _safe_tool_name(tool)
            if tool in registered_tool_names
            else "unregistered"
        )
        if rpc_method == "tools/call" and tool:
            try:
                from backend.observability.tracer import (
                    SpanKind,
                    WorkflowKind,
                    trace_collector,
                )

                trace_collector_instance = trace_collector
                parent = trace_collector.current()
                trace_record = trace_collector.start(
                    question="MCP tools/call",
                    session_id="mcp-protocol",
                    workflow_name="mcp_protocol",
                    workflow_kind=WorkflowKind.OTHER.value,
                    parent_trace_id=parent.id if parent else None,
                    trace_id=trace_id,
                )
                trace_record.metadata["entrypoint"] = "mcp_protocol"
                trace_record.metadata["tool_name"] = trace_tool
                trace_span = trace_collector.start_span(
                    span_id="mcp_tool_call",
                    parent_id=None,
                    name=f"MCP 工具调用：{trace_tool}",
                    type="tool_call",
                    kind=SpanKind.TOOL.value,
                    input={"tool_name": trace_tool},
                )
                audit_context.update(
                    trace_record=trace_record,
                    trace_span=trace_span,
                )
            except Exception as exc:
                # Trace 不可用不能影响 MCP 请求；只记录类型，不记录异常原文。
                logger.warning(
                    "[MCP-Trace] 请求 Trace 启动失败: %s", type(exc).__name__,
                )

        audit_token = _MCP_AUDIT_CONTEXT.set(audit_context)
        controls_token = _MCP_REQUEST_CONTROLS.set({
            "confirmation_id": request_headers.get(
                "X-Tool-Confirmation-ID", "",
            ).strip(),
            "idempotency_key": request_headers.get(
                "Idempotency-Key", "",
            ).strip(),
        })
        trace_token = set_mcp_request_trace_id(trace_id)
        response = None
        try:
            response = await call_next(request)
            response.headers["X-Trace-ID"] = trace_id
            if rpc_method in _AUDIT_METHODS:
                latency = (time.perf_counter() - start) * 1000
                if app.state.protocol_auth_mode == "oauth":
                    caller = "oauth"
                else:
                    from backend.config import API_KEY

                    caller = "none"
                    if API_KEY:
                        caller = hashlib.sha256(
                            request.headers.get("X-API-Key", "").encode()
                        ).hexdigest()[:8]
                logger.info(
                    f"[MCP-Audit-HTTP] caller={caller} method={rpc_method} "
                    f"tool={safe_tool} status={response.status_code} "
                    f"latency_ms={latency:.2f} trace_id={trace_id}"
                )
            return response
        finally:
            if trace_record is not None and trace_collector_instance is not None:
                if trace_span is not None and not trace_span.end_time:
                    if response is None or response.status_code >= 500:
                        outcome = "failed"
                        error_code = (
                            "authorization_service_unavailable"
                            if response is not None
                            and response.status_code == 503
                            else "internal_error"
                        )
                    else:
                        outcome = "rejected"
                        error_code = (
                            "unauthenticated"
                            if response.status_code == 401
                            else "permission_denied"
                            if response.status_code == 403
                            else "tool_not_executed"
                        )
                    _finish_mcp_tool_trace(
                        audit_context,
                        status=outcome,
                        error_code=error_code,
                        started=start,
                    )
                try:
                    trace_collector_instance.finish(
                        trace_record,
                        "",
                        int((time.perf_counter() - start) * 1000),
                        "",
                        "",
                    )
                except Exception as exc:
                    # 持久化不可用不能改变协议响应；不把异常原文写入日志。
                    logger.warning(
                        "[MCP-Trace] 请求 Trace 持久化失败: %s",
                        type(exc).__name__,
                    )
            reset_mcp_request_trace_id(trace_token)
            _MCP_REQUEST_CONTROLS.reset(controls_token)
            _MCP_AUDIT_CONTEXT.reset(audit_token)

    @app.get("/health")
    async def health():
        return {"status": "ok", "service": "mcp-protocol"}

    app.mount("/", mcp_asgi)
    return app


app = build_protocol_app()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8091)
