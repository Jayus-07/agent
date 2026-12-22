"""知识 MCP 把 Runtime 状态转成可读且安全的错误反馈。"""

import pytest

from backend.core.tool_runtime.models import ToolResult, ToolStatus
from mcp_servers.manager import MCPToolError
from mcp_servers.servers.rag import RAGMCPServer


class _FixedGovernanceRuntime:
    def __init__(self, result: ToolResult):
        self.result = result

    def execute_sync(self, *_args, **_kwargs) -> ToolResult:
        return self.result


def _call_search(monkeypatch, result: ToolResult):
    import backend.core.tool_governance.guard as guard

    monkeypatch.setattr(
        guard,
        "governance_runtime",
        _FixedGovernanceRuntime(result),
    )
    return RAGMCPServer().call_tool(
        "search_knowledge",
        {"question": "测试问题", "kb_id": "default"},
    )


@pytest.mark.parametrize(
    ("status", "retryable", "error_code", "next_step"),
    [
        (
            ToolStatus.TIMEOUT,
            False,
            "timeout",
            "只读查询",
        ),
        (
            ToolStatus.UNAVAILABLE,
            True,
            "service_unavailable",
            "稍后重试",
        ),
        (
            ToolStatus.RATE_LIMITED,
            False,
            "rate_limited",
            "限流窗口",
        ),
        (
            ToolStatus.INVALID_REQUEST,
            False,
            "invalid_arguments",
            "question 和 kb_id",
        ),
        (
            ToolStatus.UNAUTHORIZED,
            False,
            "permission_denied",
            "知识库权限",
        ),
        (
            ToolStatus.FAILED,
            False,
            "tool_failed",
            "trace_id",
        ),
    ],
)
def test_search_knowledge_returns_status_specific_repair_hint(
    monkeypatch, status, retryable, error_code, next_step,
):
    result = ToolResult(
        status=status,
        tool_name="search_knowledge_tool",
        error_code="internal-provider-detail",
        error_message="private upstream detail",
        retryable=retryable,
    )

    with pytest.raises(MCPToolError) as caught:
        _call_search(monkeypatch, result)

    error = caught.value
    assert error.code == error_code
    assert error.retryable is retryable
    assert next_step in error.next_step
    assert "private upstream detail" not in str(error)
    assert "internal-provider-detail" not in str(error)


def test_search_knowledge_budget_exhaustion_does_not_suggest_waiting_for_rate_limit(
    monkeypatch,
):
    result = ToolResult(
        status=ToolStatus.RATE_LIMITED,
        tool_name="search_knowledge_tool",
        error_code="tool_call_budget_exhausted",
        error_message="private budget details",
    )

    with pytest.raises(MCPToolError) as caught:
        _call_search(monkeypatch, result)

    error = caught.value
    assert error.code == "budget_exhausted"
    assert error.retryable is False
    assert "核对预算" in error.next_step
    assert "private budget details" not in str(error)
    assert "tool_call_budget_exhausted" not in str(error)


def test_search_knowledge_tool_rate_limit_requires_wait_before_retry(monkeypatch):
    result = ToolResult(
        status=ToolStatus.RATE_LIMITED,
        tool_name="search_knowledge_tool",
        error_code="tool_rate_limited",
        error_message="private rate-limit details",
    )

    with pytest.raises(MCPToolError) as caught:
        _call_search(monkeypatch, result)

    error = caught.value
    assert error.code == "rate_limited"
    assert error.retryable is False
    assert "等待本工具限流窗口" in error.next_step
    assert "private rate-limit details" not in str(error)


def test_search_knowledge_keeps_degraded_answer_and_warns_caller(monkeypatch):
    result = ToolResult(
        status=ToolStatus.DEGRADED,
        tool_name="search_knowledge_tool",
        data="部分检索结果",
        degraded=True,
    )

    response = _call_search(monkeypatch, result)

    assert response["answer"] == "部分检索结果"
    assert response["degraded"] is True
    assert response["warning"] == "服务部分降级，结果可能不完整"
