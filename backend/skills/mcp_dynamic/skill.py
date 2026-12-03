"""skills/mcp_dynamic — 外部 MCP 动态工具的统一执行 Skill（ADR-0011 D4）。

所有 `mcp.*` capability 共用本节点：启动时注册一次，运行时按 step 的
capability 从 mcp_registry 快照解析连接、凭据引用与上游工具名，经
BaseSkill.execute → governance_runtime.execute → SafeToolExecutor 的
既有治理全链调用外部 MCP server。不为每个动态工具注册 Skill 或重建图。
"""
from __future__ import annotations

import json
from hashlib import sha256
from typing import Any, ClassVar

from backend.infra.mcp_client import (
    McpClientError,
    McpClientOutcomeUnknownError,
    call_tool,
)
from backend.shared.logger import logger
from backend.skills.base import BaseSkill


def derive_dynamic_call_idempotency_key(
    request_key: str,
    capability: str,
    operation: str,
    arguments: dict[str, Any],
) -> str:
    """从请求键和调用参数派生子键，分开不同写入并稳定支持重放。"""
    if not request_key.strip():
        return ""
    payload = json.dumps(
        {
            "request_key": request_key,
            "capability": capability,
            "operation": operation,
            "arguments": arguments,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return "mcp-call-v1:" + sha256(payload.encode("utf-8")).hexdigest()


class _McpDynamicToolAdapter:
    """LangChain Tool 等效适配器：capability → 外部 MCP 调用（同步桥）。

    每次调用重新读快照——停用/漂移/撤权后的工具在这里拿不到 runtime，
    显式失败而不是静默继续。
    """

    def __init__(self, capability: str) -> None:
        self._capability = capability

    @property
    def name(self) -> str:
        return self._capability

    def invoke(self, params: dict) -> Any:
        from backend.config.mcp import (
            validate_mcp_authenticated_transport,
            validate_mcp_egress_url,
        )
        from backend.core.request_context import (
            get_current_product_id,
            get_tool_idempotency_key,
            get_tool_tenant_id,
            get_tool_user_id,
        )
        from backend.infra.mcp_registry import store as mcp_store
        from backend.tools.url_guard import (
            UrlBlockedError,
            assert_url_allowed_and_resolve,
        )

        runtime = mcp_store.get_runtime(self._capability)
        if runtime is None:
            raise McpClientError(
                f"MCP 工具未生效或已停用: {self._capability}")
        conn = mcp_store.snapshot().connections.get(runtime.connection_id)
        if conn is None:
            raise McpClientError(
                f"MCP 连接未启用: {runtime.connection_id}")
        try:
            validate_mcp_authenticated_transport(
                conn.base_url,
                authenticated=conn.auth_type in {
                    "static_bearer", "oauth_on_behalf_of",
                },
            )
        except ValueError:
            raise McpClientError(
                "携带凭据的 MCP 出站目标必须使用 HTTPS"
            ) from None
        operation = runtime.spec.effective_operation(dict(params or {}))
        is_write = operation.value != "read"
        upstream_arguments = dict(params or {})
        idempotency_key = ""
        if is_write:
            idempotency_key = derive_dynamic_call_idempotency_key(
                get_tool_idempotency_key(),
                self._capability,
                operation.value,
                upstream_arguments,
            )
            if not idempotency_key:
                raise McpClientError("MCP 写操作缺少可信幂等键")
        # 写操作出网前按事实源强一致复核（ADR-0011 D2 安全语义）：快照是
        # 15s 轮询的最终一致视图，撤权/停用/漂移在其他 worker 仍可能有旧
        # 授权——带副作用的调用不接受该窗口。internal（管理端治理验证）
        # 不依赖产品授权快照，跳过 grants 复核。
        if is_write:
            product_id = get_current_product_id() or "internal"
            if product_id != "internal":
                ok, reason = mcp_store.verify_write_authorization(
                    self._capability, product_id, get_tool_tenant_id())
                if not ok:
                    logger.warning(
                        "[mcp_dynamic] 写操作强一致拦截: capability=%s "
                        "product=%s 原因=%s",
                        self._capability, product_id, reason)
                    raise McpClientError(
                        f"写操作被拒绝（{reason}）: {self._capability}")
        # 出站白名单在每次调用复核，避免规则变更后旧连接继续出网；部署
        # 环境未配置白名单时 fail-closed。白名单仅管 Host，SSRF 仍单独校验。
        try:
            validate_mcp_egress_url(conn.base_url)
        except ValueError:
            raise McpClientError("MCP 出站目标未通过企业白名单校验") from None
        # SSRF 运行时兜底：每次调用重新解析 DNS 并检查全部 IP；只有连接
        # 登记时明确选为 private scope 才允许内网地址，可信后缀不跳过检查。
        try:
            _, pinned_addresses = assert_url_allowed_and_resolve(
                conn.base_url,
                allow_private=conn.network_scope == "private",
                allow_trusted_hosts=False,
            )
        except UrlBlockedError:
            raise McpClientError("MCP 出站目标未通过 SSRF 地址校验") from None
        try:
            headers = mcp_store.resolve_headers(
                self._capability,
                user_id=get_tool_user_id(),
                tenant_id=get_tool_tenant_id(),
            )
        except Exception as exc:
            from backend.infra.mcp_registry.oauth import McpOAuthExchangeError

            if isinstance(exc, McpOAuthExchangeError):
                logger.warning(
                    "[mcp_dynamic] 用户身份委托失败: capability=%s reason=%s",
                    self._capability, str(exc),
                )
                raise McpClientError(
                    "外部 MCP 用户身份委托失败；请检查用户登录状态、IdP 信任关系和连接配置"
                ) from None
            raise
        timeout_s = runtime.spec.timeout_ms / 1000.0
        if is_write and "idempotency_key" in (
            runtime.spec.params_schema.get("properties") or {}
        ):
            # 上游若将幂等键定义为参数，也只能收到服务端可信值。
            upstream_arguments["idempotency_key"] = idempotency_key

        def _invoke_upstream() -> Any:
            if conn.transport == "http_api":
                # HTTP API 工具：按审核过的调用定义出网（Batch 1）
                if not runtime.invocation:
                    raise McpClientError(
                        f"HTTP API 工具缺少调用定义: {self._capability}")
                from backend.infra.http_tool_client import (
                    HttpToolError,
                    HttpToolOutcomeUnknownError,
                    invoke_http_tool,
                )
                from backend.shared.idempotency import SideEffectOutcomeUnknown

                try:
                    return invoke_http_tool(
                        conn.base_url,
                        runtime.invocation,
                        upstream_arguments,
                        timeout_s=timeout_s,
                        headers=headers,
                        side_effect=is_write,
                        idempotency_key=idempotency_key if is_write else "",
                        pinned_addresses=pinned_addresses,
                        allow_private=conn.network_scope == "private",
                    )
                except HttpToolOutcomeUnknownError as exc:
                    raise SideEffectOutcomeUnknown(str(exc)) from exc
                except HttpToolError as exc:
                    raise McpClientError(str(exc)) from exc
            try:
                return call_tool(
                    conn.base_url,
                    runtime.upstream_tool_name,
                    upstream_arguments,
                    timeout=timeout_s,
                    ttl=0.0,  # 动态工具结果语义未知，一律不缓存
                    headers=headers,
                    min_interval=0.0,  # 节流/限流由治理层统一执行
                    side_effect=is_write,
                    idempotency_key=idempotency_key if is_write else "",
                    pinned_addresses=pinned_addresses,
                    allow_private=conn.network_scope == "private",
                )
            except McpClientOutcomeUnknownError as exc:
                from backend.shared.idempotency import SideEffectOutcomeUnknown

                raise SideEffectOutcomeUnknown(str(exc)) from exc

        if not is_write:
            return _wrap_payload(_invoke_upstream())

        from backend.shared.idempotency import run_idempotent_side_effect

        tenant_id = get_tool_tenant_id()
        actor_id = get_tool_user_id()
        operation_key = f"mcp.dynamic.{runtime.tool_id}.{operation.value}"
        request_fingerprint = {
            "capability": self._capability,
            "tool_id": runtime.tool_id,
            "connection_id": runtime.connection_id,
            "content_digest": runtime.content_digest,
            "operation": operation.value,
            "arguments": upstream_arguments,
        }
        result = run_idempotent_side_effect(
            operation_key,
            request_fingerprint,
            lambda: {"payload": _wrap_payload(_invoke_upstream())},
            tenant_id=tenant_id,
            actor_id=actor_id,
            client_key=idempotency_key,
        )
        return result.get("payload", {"status": "empty"})


def _wrap_payload(payload: Any) -> Any:
    """MCP 归一 payload → Skill 输出契约兼容形态。

    dict 原样（含上游封套语义，validate_semantics 识别失败封套）；
    list 包一层 {"data": ...}（结构化契约要求 dict）；None 视为空结果；
    str / 标量保真。
    """
    if payload is None:
        return {"status": "empty"}
    if isinstance(payload, (dict, str)):
        return payload
    return {"data": payload}


class DynamicMcpSkill(BaseSkill):
    """动态 MCP 工具的统一 Skill 壳。

    不参与 skills/registry 的静态实例注册（bind_manifest_metadata 要求
    manifest capability，动态面无此约束）；capability → 节点的映射由
    capability_registry.get_node 的 mcp.* 特判完成。
    """

    name: str = "mcp_dynamic"
    capabilities: ClassVar[list[str]] = []
    # MCP payload 以结构化 JSON 为主（上游 structuredContent / JSON 文本）
    output_type: ClassVar[str] = "structured"
    default_timeout: ClassVar[float] = 15.0
    default_max_retries: ClassVar[int] = 0

    @property
    def _tool_fn(self) -> Any:
        raise NotImplementedError(
            "DynamicMcpSkill 按 capability 动态分发，见 _select_tool")

    def _select_tool(self, capability: str, params: dict) -> tuple[Any, dict]:
        return _McpDynamicToolAdapter(capability), params

    def _normalize_invocation_params(
        self, state: dict, capability: str, params: dict,
    ) -> dict:
        if not capability.startswith("mcp."):
            return params
        from backend.core.request_context import get_tool_idempotency_key
        from backend.infra.mcp_registry import store as mcp_store

        runtime = mcp_store.get_runtime(capability)
        if runtime is None or "idempotency_key" not in (
            runtime.spec.params_schema.get("properties") or {}
        ):
            return params
        normalized = dict(params or {})
        # 该参数是运行时保留字段，不接受模型提供的值。
        normalized.pop("idempotency_key", None)
        trusted_key = get_tool_idempotency_key()
        if trusted_key:
            normalized["idempotency_key"] = trusted_key
        return normalized

    def _validate_params(self, params: dict, capability: str = "") -> str | None:
        """参数校验直接用治理快照的 ToolSpec（权威 Schema 在快照里）。"""
        from backend.core.tool_governance.schema_validator import (
            SchemaValidationError,
            validate_json_schema,
        )
        from backend.infra.mcp_registry import store as mcp_store

        runtime = mcp_store.get_runtime(capability)
        if runtime is None:
            return f"MCP 工具未生效或已停用: {capability}"
        try:
            validate_json_schema(dict(params or {}), runtime.spec.params_schema)
            return None
        except SchemaValidationError as exc:
            return str(exc)

    def _normalize_output(self, capability: str, output: Any) -> Any:
        # adapter 已归一（dict/str）；复用基类 structured 分支的封套解包
        return super()._normalize_output(capability, output)

    def _describe(self, capability: str) -> str:
        from backend.infra.mcp_registry import store as mcp_store

        runtime = mcp_store.get_runtime(capability)
        if runtime is None:
            return "（工具未生效）"
        spec = runtime.spec
        return json.dumps({
            "capability": capability,
            "operation": spec.operation.value,
            "operation_by": {
                key: value.value for key, value in spec.operation_by.items()
            },
            "risk": spec.risk_level.value,
            "risk_by": {
                key: value.value for key, value in spec.risk_by.items()
            },
            "confirmation_by": {
                key: value.value
                for key, value in spec.confirmation_by.items()
            },
            "tool_id": runtime.tool_id,
        }, ensure_ascii=False)


_skill = DynamicMcpSkill()


async def mcp_dynamic_skill_node(state: dict) -> dict:
    """LangGraph 节点：与静态 Skill 节点同签名（state → step_results）。"""
    logger.debug("[mcp_dynamic] node invoked")
    return await _skill.execute(state)


__all__ = [
    "DynamicMcpSkill",
    "derive_dynamic_call_idempotency_key",
    "mcp_dynamic_skill_node",
]
