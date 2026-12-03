"""动态 MCP 写调用的子幂等键必须隔离逻辑步骤并支持稳定重放。"""

from backend.skills.mcp_dynamic.skill import derive_dynamic_call_idempotency_key


def test_same_logical_step_reuses_its_key_across_replay():
    first = derive_dynamic_call_idempotency_key(
        "request-123", "mcp.crm__create_ticket", "create", {"title": "故障 A"},
    )
    replay = derive_dynamic_call_idempotency_key(
        "request-123", "mcp.crm__create_ticket", "create", {"title": "故障 A"},
    )

    assert first == replay


def test_distinct_arguments_with_same_tool_get_distinct_keys():
    first = derive_dynamic_call_idempotency_key(
        "request-123", "mcp.crm__create_ticket", "create", {"title": "故障 A"},
    )
    second = derive_dynamic_call_idempotency_key(
        "request-123", "mcp.crm__create_ticket", "create", {"title": "故障 B"},
    )

    assert first != second


def test_argument_fallback_separates_distinct_writes_without_step_context():
    first = derive_dynamic_call_idempotency_key(
        "request-123", "mcp.crm__create_ticket", "create", {"title": "故障 A"},
    )
    second = derive_dynamic_call_idempotency_key(
        "request-123", "mcp.crm__create_ticket", "create", {"title": "故障 B"},
    )
    replay = derive_dynamic_call_idempotency_key(
        "request-123", "mcp.crm__create_ticket", "create", {"title": "故障 A"},
    )

    assert first != second
    assert first == replay


def test_missing_request_key_remains_fail_closed():
    assert derive_dynamic_call_idempotency_key(
        "", "mcp.crm__create_ticket", "create", {"title": "A"},
    ) == ""
