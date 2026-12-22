from __future__ import annotations

import pytest

from backend.core.tool_governance.budget import (
    RequestToolBudget,
    bind_tool_budget,
    reset_tool_budget,
)
from backend.core.tool_governance.guard import GovernanceRuntime, ToolCallRequest
from backend.core.tool_governance.rate_limiter import (
    RateLimitConfig,
    SlidingWindowRateLimiter,
)
from backend.core.tool_governance.registry import (
    all_tool_specs,
    validate_tool_spec_registry,
)
from backend.core.tool_governance.schema_validator import (
    SchemaValidationError,
    validate_json_schema,
)


@pytest.fixture(autouse=True)
def _reset_runtime_context() -> None:
    reset_tool_budget()
    yield
    reset_tool_budget()


def test_all_capabilities_have_complete_tool_specs() -> None:
    result = validate_tool_spec_registry()
    assert result["tool_registry_pass"] is True
    # capabilities.yaml 当前声明 17 个能力；此守卫用于发现清单意外增删。
    assert result["capability_spec_count"] == 17
    # 当前静态清单解析为 56 个 ToolSpec；动态 MCP 数量单独报告。
    assert result["tool_spec_count"] == 56
    assert all(
        spec.params_schema["additionalProperties"] is False
        for spec in all_tool_specs().values()
    )


def test_json_schema_enforces_nested_arrays_unknown_fields_and_bounds() -> None:
    schema = {
        "type": "object",
        "additionalProperties": False,
        "required": ["items"],
        "properties": {
            "items": {
                "type": "array",
                "minItems": 1,
                "maxItems": 2,
                "uniqueItems": True,
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["sku"],
                    "properties": {
                        "sku": {
                            "type": "string",
                            "minLength": 1,
                            "maxLength": 8,
                            "pattern": r"^[A-Z0-9_-]+$",
                        }
                    },
                },
            },
            "ratio": {
                "type": "number",
                "exclusiveMinimum": 0,
                "maximum": 1,
            },
        },
    }
    validate_json_schema({"items": [{"sku": "SKU_1"}], "ratio": 0.5}, schema)
    cases = [
        {"items": [{"sku": "bad value"}]},
        {"items": [{"sku": "A"}, {"sku": "A"}]},
        {"items": [{"sku": "A"}], "force": True},
        {"items": [{"sku": "A"}], "ratio": 0},
    ]
    for value in cases:
        with pytest.raises(SchemaValidationError):
            validate_json_schema(value, schema)


def test_selection_and_intent_guards_are_deterministic() -> None:
    runtime = GovernanceRuntime()
    request = ToolCallRequest(
        capability="sql.query",
        arguments={"question": "查订单"},
        candidate_capabilities=("rag.search",),
        domain="data",
        user_id="u1",
        tenant_id="t1",
    )
    assert runtime.prepare(request).code == "tool_not_candidate"
    mismatch = ToolCallRequest(
        capability="sql.query",
        arguments={"question": "查订单"},
        candidate_capabilities=("sql.query",),
        domain="data",
        intent_fit="no_match",
        user_id="u1",
        tenant_id="t1",
    )
    assert runtime.prepare(mismatch).code == "tool_intent_mismatch"
    unknown = ToolCallRequest(
        capability="sql.query",
        arguments={"question": "查订单", "force": True},
        user_id="u1",
        tenant_id="t1",
    )
    assert runtime.prepare(unknown).code == "invalid_param"


def test_rag_search_allows_customer_service_domain_with_kb_authorization() -> None:
    """客服对话可复用只读 RAG；文档可见性仍由 RAG 主体授权单独裁决。"""
    runtime = GovernanceRuntime()
    decision = runtime.prepare(ToolCallRequest(
        capability="rag.search",
        arguments={"question": "退款申请处理流程"},
        candidate_capabilities=("rag.search",),
        domain="customer_service",
    ))

    assert decision.allowed is True


def test_auto_arguments_must_be_runtime_injected() -> None:
    runtime = GovernanceRuntime()
    direct = ToolCallRequest(
        capability="business.analyze",
        arguments={"sql_result": {"rows": []}},
        user_id="u1",
        tenant_id="t1",
    )
    assert runtime.prepare(direct).code == "runtime_argument_supplied_by_llm"
    injected = ToolCallRequest(
        capability="business.analyze",
        arguments={},
        runtime_injected={"sql_result": {"rows": []}},
        user_id="u1",
        tenant_id="t1",
    )
    assert runtime.prepare(injected).allowed is True


def test_idempotency_key_is_bound_from_trusted_request_context() -> None:
    from backend.core.request_context import (
        set_tool_idempotency_key,
        set_tool_tenant_id,
        set_tool_user_id,
    )

    set_tool_user_id("u-context")
    set_tool_tenant_id("t-context")
    set_tool_idempotency_key("http-header-key")
    try:
        request = GovernanceRuntime()._request_context(ToolCallRequest(
            capability="sql.query",
            arguments={"question": "查订单"},
        ))
    finally:
        set_tool_idempotency_key("")
        set_tool_tenant_id("")
        set_tool_user_id("")

    assert request.user_id == "u-context"
    assert request.tenant_id == "t-context"
    assert request.idempotency_key == "http-header-key"


def test_high_risk_prepare_confirm_and_parameter_change_invalidates_confirmation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.security import tool_approval
    from backend.security.tool_approval import _MemoryApprovalStore

    monkeypatch.setattr(tool_approval, "TOOL_APPROVAL_MODE", "required")
    monkeypatch.setattr(tool_approval, "_store", _MemoryApprovalStore())
    monkeypatch.setattr(tool_approval, "_store_degraded", False)
    runtime = GovernanceRuntime()
    request = ToolCallRequest(
        capability="data.export",
        arguments={"question": "导出订单"},
        user_id="u1",
        tenant_id="t1",
    )
    prepared = runtime.prepare(request)
    assert prepared.code == "confirmation_required"
    assert prepared.preview is not None
    assert tool_approval.confirm_user_request(
        prepared.preview.confirmation_id,
        user_id="u1",
        tenant_id="t1",
    ) is not None
    changed = ToolCallRequest(
        capability="data.export",
        arguments={"question": "导出全部订单"},
        user_id="u1",
        tenant_id="t1",
        confirmation_id=prepared.preview.confirmation_id,
    )
    assert runtime.prepare(changed).code == "confirmation_invalid"
    confirmed = ToolCallRequest(
        capability="data.export",
        arguments={"question": "导出订单"},
        user_id="u1",
        tenant_id="t1",
        confirmation_id=prepared.preview.confirmation_id,
        idempotency_key="request-key-1",
    )
    assert runtime.prepare(confirmed).allowed is True
    result = runtime.execute_sync(
        confirmed,
        lambda: {"ok": True},
        normalize_output=False,
    )
    assert result.ok
    assert runtime.prepare(confirmed).code == "confirmation_invalid"


def test_high_risk_prepare_fails_closed_when_confirmation_storage_is_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.security import tool_approval

    monkeypatch.setattr(tool_approval, "TOOL_APPROVAL_MODE", "required")

    def _unavailable(*, require_durable=False):
        raise tool_approval.ApprovalStorageUnavailableError("db unavailable")

    monkeypatch.setattr(tool_approval, "get_store", _unavailable)
    decision = GovernanceRuntime().prepare(ToolCallRequest(
        capability="data.export",
        arguments={"question": "导出订单"},
        user_id="u1",
        tenant_id="t1",
    ))
    assert decision.allowed is False
    assert decision.code == "confirmation_store_unavailable"


def test_prepare_response_contains_confirmation_details_for_the_caller(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.security import tool_approval
    from backend.security.tool_approval import _MemoryApprovalStore

    monkeypatch.setattr(tool_approval, "TOOL_APPROVAL_MODE", "required")
    monkeypatch.setattr(tool_approval, "_store", _MemoryApprovalStore())
    monkeypatch.setattr(tool_approval, "_store_degraded", False)
    result = GovernanceRuntime().execute_sync(
        ToolCallRequest(
            capability="data.export",
            arguments={"question": "导出订单"},
            user_id="u1",
            tenant_id="t1",
        ),
        lambda: pytest.fail("确认前不得触发 Tool 副作用"),
    )

    assert result.error_code == "confirmation_required"
    assert result.data["confirmation_required"] is True
    assert result.data["confirmation"]["capability"] == "data.export"
    assert result.data["confirmation"]["confirmation_id"]


def test_dynamic_mcp_low_risk_write_does_not_require_confirmation() -> None:
    from backend.core.tool_governance.models import (
        ApprovalPolicy,
        Operation,
        RiskLevel,
        ToolSpec,
    )

    spec = ToolSpec(
        capability="mcp.dynamic.issue_tracker",
        version=2,
        domains=("engineering",),
        description="管理工单",
        params_schema={
            "type": "object",
            "properties": {"action": {"type": "string"}},
            "additionalProperties": False,
        },
        output_schema={},
        operation=Operation.READ,
        risk_level=RiskLevel.R1,
        confirmation_policy=ApprovalPolicy.NONE,
        operation_by={"list": Operation.READ, "delete": Operation.DELETE},
        risk_by={"delete": RiskLevel.R1},
    )

    assert not spec.requires_confirmation_for({"action": "list"})
    assert not spec.requires_confirmation_for({"action": "delete"})
    assert spec.requires_idempotency_for({"action": "delete"})
    assert spec.effective_risk({"action": "unknown"}) is RiskLevel.R3
    assert spec.requires_confirmation_for({"action": "unknown"})


def test_operation_fingerprint_changes_when_tool_contract_version_changes() -> None:
    from backend.core.tool_governance.fingerprint import operation_fingerprint

    v1 = operation_fingerprint(
        "mcp.dynamic.issue_tracker", "update", {"ticket": "T-123"},
        user_id="u1", tenant_id="t1", tool_spec_version=1,
    )
    v2 = operation_fingerprint(
        "mcp.dynamic.issue_tracker", "update", {"ticket": "T-123"},
        user_id="u1", tenant_id="t1", tool_spec_version=2,
    )
    assert v1 != v2


@pytest.mark.asyncio
async def test_execute_can_omit_arguments_from_trace_input(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """管理端只读测试允许复用治理链而不把请求参数写入 Trace。"""
    from backend.core.tool_governance import guard
    from backend.core.tool_governance.models import (
        ApprovalPolicy,
        Operation,
        RiskLevel,
        ToolSpec,
    )
    from backend.core.tool_runtime.models import ToolResult, ToolStatus
    from backend.core.tool_runtime import executor

    capability = "mcp.trace_test"
    spec = ToolSpec(
        capability=capability,
        version=2,
        domains=(),
        description="合成 Trace 测试工具",
        params_schema={
            "type": "object",
            "properties": {"question_id": {"type": "string"}},
            "additionalProperties": False,
        },
        output_schema={},
        operation=Operation.READ,
        risk_level=RiskLevel.R1,
        confirmation_policy=ApprovalPolicy.NONE,
    )
    runtime = GovernanceRuntime()
    decision = guard.GovernanceDecision(
        allowed=True,
        code="",
        reason="governance_pass",
        lifecycle=guard.ToolLifecycle.READY,
        capability=capability,
        arguments={"question_id": "synthetic-private-value"},
        fingerprint="synthetic-fingerprint",
    )
    executor_kwargs = {}

    async def fake_run(**kwargs):
        executor_kwargs.update(kwargs)
        return ToolResult(
            status=ToolStatus.SUCCESS,
            tool_name=capability,
            data={"ok": True},
        )

    monkeypatch.setattr(runtime, "evaluate", lambda _request: decision)
    monkeypatch.setattr(guard, "get_tool_spec", lambda _name: spec)
    monkeypatch.setattr(executor.safe_tool_executor, "run", fake_run)

    result = await runtime.execute(
        ToolCallRequest(
            capability=capability,
            arguments={"question_id": "synthetic-private-value"},
            user_id="synthetic-admin",
            tenant_id="synthetic-tenant",
        ),
        lambda: {"ok": True},
        trace_params={},
    )

    assert result.status is ToolStatus.SUCCESS
    assert executor_kwargs["trace_params"] == {}


def test_dynamic_operation_risk_requires_confirmation_only_for_write_action(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.core.tool_governance.models import (
        ApprovalPolicy,
        Operation,
        RiskLevel,
        ToolSpec,
    )
    from backend.security import tool_approval
    from backend.security.tool_approval import _MemoryApprovalStore

    monkeypatch.setattr(tool_approval, "TOOL_APPROVAL_MODE", "required")
    monkeypatch.setattr(tool_approval, "_store", _MemoryApprovalStore())
    monkeypatch.setattr(tool_approval, "_store_degraded", False)
    capability = "mcp.catalog_tools"
    spec = ToolSpec(
        capability=capability,
        version=1,
        domains=("catalog",),
        description="商品目录工具",
        params_schema={
            "type": "object",
            "required": ["action"],
            "properties": {
                "action": {"type": "string", "enum": ["list", "add"]},
                "url": {"type": "string"},
            },
            "additionalProperties": False,
        },
        output_schema={},
        operation=Operation.READ,
        risk_level=RiskLevel.R1,
        confirmation_policy=ApprovalPolicy.NONE,
        operation_by={"list": Operation.READ, "add": Operation.CREATE},
        risk_by={"add": RiskLevel.R2},
    )
    monkeypatch.setattr(
        "backend.core.tool_governance.guard.get_tool_spec",
        lambda name: spec if name == capability else None,
    )
    runtime = GovernanceRuntime()

    read = runtime.prepare(
        ToolCallRequest(
            capability=capability,
            arguments={"action": "list"},
            user_id="user-1",
            tenant_id="tenant-1",
        )
    )
    write = runtime.prepare(
        ToolCallRequest(
            capability=capability,
            arguments={"action": "add", "url": "https://example.com/item"},
            user_id="user-1",
            tenant_id="tenant-1",
        )
    )

    assert read.allowed is True
    assert write.code == "confirmation_required"


def test_budget_and_dedupe_keep_provider_call_count_controlled() -> None:
    reset_tool_budget()
    bind_tool_budget(RequestToolBudget(total_limit=2, per_capability_limit=2))
    runtime = GovernanceRuntime()
    calls = {"count": 0}

    def provider() -> dict:
        calls["count"] += 1
        return {"items": [{"id": 1}], "total": 1}

    request = ToolCallRequest(
        capability="sql.query",
        arguments={"question": "查订单"},
        user_id="u1",
        tenant_id="t1",
    )
    first = runtime.execute_sync(request, provider)
    second = runtime.execute_sync(request, provider)
    third = runtime.execute_sync(request, provider)
    assert first.ok and second.ok
    assert second.fallback_used == "dedupe_cache"
    assert calls["count"] == 1
    assert third.error_code == "tool_call_budget_exhausted"
    reset_tool_budget()


def test_empty_and_invalid_output_are_not_normal_success() -> None:
    runtime = GovernanceRuntime()
    request = ToolCallRequest(
        capability="sql.query",
        arguments={"question": "查订单"},
        user_id="u1",
        tenant_id="t1",
    )
    empty = runtime.execute_sync(request, lambda: [])
    assert empty.ok
    assert empty.data["status"] == "empty"
    invalid = runtime.execute_sync(
        ToolCallRequest(
            capability="sql.query",
            arguments={"question": "查订单"},
            user_id="u2",
            tenant_id="t1",
        ),
        lambda: "<html>502 Bad Gateway</html>",
    )
    assert invalid.error_code == "output_invalid"


def test_sliding_window_rate_limit_blocks_before_provider() -> None:
    limiter = SlidingWindowRateLimiter()
    config = RateLimitConfig(enabled=True, requests=1, window_seconds=60, scope="tenant")
    assert limiter.allow("tool:t1", config, now=1.0)
    assert not limiter.allow("tool:t1", config, now=2.0)
    assert limiter.allow("tool:t1", config, now=62.0)


def test_execute_sync_allows_sync_tool_with_inner_event_loop() -> None:
    """STOP A 回归（2026-10-07 12306 全挂事故）：同步适配器 loop 内的同步
    Tool 内部再起 asyncio.run（MCP 同步桥形态）必须成功。

    修复前：execute_sync 用 asyncio.run 起 loop，provider 在 loop 线程
    内联执行，内部 asyncio.run 撞「cannot be called from a running
    event loop」——12306/知乎所有真实调用（缓存未命中）全挂。
    修复后：SafeToolExecutor 把同步 call 挪到工作线程，嵌套 loop 不复现。
    """
    import asyncio
    import threading

    runtime = GovernanceRuntime()
    seen_threads: list[int] = []

    def provider() -> dict:
        seen_threads.append(threading.get_ident())
        asyncio.run(asyncio.sleep(0))  # 修复前此处抛 RuntimeError
        return {"items": [{"id": 1}], "total": 1}

    result = runtime.execute_sync(
        ToolCallRequest(
            capability="sql.query",
            arguments={"question": "查订单"},
            user_id="u-stop-a",
            tenant_id="t1",
        ),
        provider,
    )
    assert result.ok, f"预期成功封套，实际 {result.status}: {result.error_message}"
    assert seen_threads, "同步 Tool 未被执行"
