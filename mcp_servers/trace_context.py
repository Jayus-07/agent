"""MCP 请求级 Trace 上下文，在协议线程与输出处理间传播。"""
from contextvars import ContextVar, Token

_MCP_REQUEST_TRACE_ID: ContextVar[str] = ContextVar(
    "mcp_request_trace_id",
    default="",
)


def current_mcp_request_trace_id() -> str:
    """返回当前 MCP HTTP 请求的 Trace ID；无请求上下文时返回空串。"""
    return _MCP_REQUEST_TRACE_ID.get()


def set_mcp_request_trace_id(trace_id: str) -> Token:
    """绑定协议层生成的请求 Trace，供异步任务和线程池读取。"""
    return _MCP_REQUEST_TRACE_ID.set(trace_id)


def reset_mcp_request_trace_id(token: Token) -> None:
    """恢复请求前的 Trace，避免复用线程残留上一次请求编号。"""
    _MCP_REQUEST_TRACE_ID.reset(token)


__all__ = [
    "current_mcp_request_trace_id",
    "reset_mcp_request_trace_id",
    "set_mcp_request_trace_id",
]
