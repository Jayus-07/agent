"""客服图节点 Trace 辅助。

客服图的四个编排节点返回值并不都符合主图 ``TraceMiddleware`` 的 dict
约束（待处理器与调度器返回 LangGraph ``Command``），因此这里使用独立的
轻量包装器。专家节点继续由 ``CsExpertHooks`` 负责，避免重复产生 Span。
"""
from __future__ import annotations

import functools
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from backend.observability.tracer import (
    SpanKind,
    TraceRecord,
    WorkflowKind,
    trace_collector,
)
from backend.shared.logger import logger

_NODE_LABELS = {
    "cs_state_loader": "客服状态加载",
    "cs_pending_handler": "客服待处理",
    "cs_supervisor": "客服调度",
    "cs_reporter": "客服汇总",
}

_NODE_KINDS = {
    "cs_state_loader": SpanKind.CS_STATE_LOADER.value,
    "cs_pending_handler": SpanKind.CS_CONFIRMATION.value,
    "cs_supervisor": SpanKind.CS_SUPERVISOR.value,
    "cs_reporter": SpanKind.CS_REPORTER.value,
}

_ACTION_LABELS = {
    "handoff_request": "用户请求人工服务",
    "agent_claim": "坐席认领会话",
    "agent_reply": "坐席发送回复",
    "offer_accept": "坐席接受派单",
    "supervisor_reassign": "主管定向派单",
    "agent_transfer": "坐席转接会话",
}

_SAFE_ACTION_FIELDS = frozenset({
    "handoff_id",
    "message_id",
    "assignment_version",
    "handoff_state",
    "reused",
    "already_claimed",
})


class CustomerServiceActionTrace:
    """一次客服人工操作使用的 Trace/Span 句柄，不保存对话内容。"""

    def __init__(
        self,
        record: TraceRecord,
        span: Any,
        *,
        owns_trace: bool,
    ) -> None:
        self.record = record
        self.span = span
        self.owns_trace = owns_trace
        self.trace_id = record.id
        self.output: dict[str, Any] = {"outcome": "success"}
        self._finished = False

    def set_session_id(self, session_id: str | None) -> None:
        """将操作关联到稳定会话 ID；不覆盖外层 Trace 的已有会话。"""
        value = (session_id or "").strip()
        if not value:
            return
        if (
            self.owns_trace
            or not self.record.session_id
            or self.record.session_id == value
        ):
            self.record.session_id = value
            return
        session_ids = self.record.tags.setdefault(
            "customer_service_session_ids", [],
        )
        if value not in session_ids:
            session_ids.append(value)

    def set_output(self, **fields: Any) -> None:
        """只把有限的业务标识和终态写入 Span，绝不记录消息原文。"""
        for key, value in fields.items():
            if key not in _SAFE_ACTION_FIELDS:
                continue
            if isinstance(value, (str, int, bool)):
                self.output[key] = value

    def finish(self, *, status: str, error: BaseException | None = None) -> None:
        """结束操作 Span；错误只记录类型和业务终态，不记异常正文。"""
        if self._finished:
            return
        self._finished = True
        output = dict(self.output)
        metrics = {"action": self.span.span_id.split(":", 2)[1]}
        if error is not None:
            output = {"outcome": status, "error_type": type(error).__name__}
            metrics["error_type"] = type(error).__name__
        try:
            trace_collector.end_span(
                self.span,
                output=output,
                metrics=metrics,
                status=status,
            )
        except Exception:
            logger.warning("[CS Trace] 操作 Span 收口失败", exc_info=True)


@contextmanager
def trace_customer_service_action(
    action: str,
    *,
    session_id: str = "",
    input_fields: dict[str, Any] | None = None,
    rejected_exceptions: tuple[type[BaseException], ...] = (),
) -> Iterator[CustomerServiceActionTrace]:
    """为客服写操作复用当前 Trace，或创建并收口一个服务端 Trace。

    Trace 的问题文本保持为空；Span 只收录动作名和有限业务 ID。跨请求的
    生命周期以 conversation/session ID、handoff ID 等业务标识对账，不把
    网关请求号伪装成 Trace ID。
    """
    current = trace_collector.current()
    owns_trace = current is None
    record = current or trace_collector.start(
        question="",
        session_id=session_id,
        workflow_name="customer_service_action",
        workflow_kind=WorkflowKind.OTHER.value,
    )
    safe_input = {"domain": "customer_service", "action": action}
    for key, value in (input_fields or {}).items():
        if (
            key in _SAFE_ACTION_FIELDS
            and isinstance(value, (str, int, bool))
        ):
            safe_input[key] = value
    span = trace_collector.start_span(
        f"cs_action:{action}:{uuid.uuid4().hex[:8]}",
        name=_ACTION_LABELS.get(action, "客服人工操作"),
        type="tool_call",
        kind=SpanKind.TOOL.value,
        input=safe_input,
    )
    operation = CustomerServiceActionTrace(
        record,
        span,
        owns_trace=owns_trace,
    )
    operation.set_session_id(session_id)
    started = time.monotonic()
    try:
        yield operation
    except BaseException as exc:
        status_code = getattr(exc, "status_code", None)
        rejected = (
            isinstance(exc, rejected_exceptions)
            or isinstance(status_code, int) and 400 <= status_code < 500
        )
        operation.finish(
            status="rejected" if rejected else "error",
            error=exc,
        )
        raise
    else:
        operation.finish(status="success")
    finally:
        if owns_trace:
            try:
                trace_collector.finish(
                    record,
                    answer="",
                    total_ms=max(1, round((time.monotonic() - started) * 1000)),
                    model="",
                )
            except Exception:
                logger.warning("[CS Trace] 操作 Trace 收口失败", exc_info=True)


def _enum_value(value: Any) -> str:
    """把路由枚举或字符串转换为稳定的低基数字段。"""
    if value is None:
        return ""
    raw = getattr(value, "value", value)
    return str(raw or "")


def _route_fields(state: dict[str, Any], node_name: str) -> dict[str, str]:
    """提取客服节点公共字段，不把用户消息或业务实体写进 Span。"""
    route = state.get("cs_route") or {}
    if not isinstance(route, dict):
        route = {}
    return {
        "domain": "customer_service",
        "node": node_name,
        "intent": _enum_value(route.get("intent")),
        "route_path": _enum_value(route.get("route_path")),
    }


def _summarize_output(result: Any) -> dict[str, Any]:
    """仅保留编排结果，明确排除 final_answer、user_message 等内容。"""
    if not isinstance(result, dict):
        return {"result_type": type(result).__name__}

    summary: dict[str, Any] = {}
    decision = result.get("supervisor_decision")
    if isinstance(decision, dict):
        if decision.get("next_action"):
            summary["decision_action"] = _enum_value(decision["next_action"])
        if decision.get("next_expert"):
            summary["decision_expert"] = _enum_value(decision["next_expert"])
    for key in ("current_expert", "handoff_state", "confirmation_state"):
        value = result.get(key)
        if value:
            summary[key] = _enum_value(value)
    return summary


def wrap_cs_node(
    node_name: str,
    node_fn: Callable[[dict[str, Any]], Any],
) -> Callable[[dict[str, Any]], Any]:
    """为客服图核心节点添加统一 Span，保持节点返回值完全不变。"""
    label = _NODE_LABELS.get(node_name, node_name)
    kind = _NODE_KINDS.get(node_name, SpanKind.AGENT.value)

    @functools.wraps(node_fn)
    def wrapper(state: dict[str, Any]):
        fields = _route_fields(state, node_name)
        span = trace_collector.start_span(
            f"cs_node:{node_name}",
            name=label,
            type=SpanKind.AGENT.value,
            kind=kind,
            input=fields,
        )
        started = time.monotonic()
        try:
            result = node_fn(state)
            elapsed_ms = (time.monotonic() - started) * 1000
            trace_collector.end_span(
                span,
                output=_summarize_output(result),
                metrics={
                    **fields,
                    "elapsed_ms": round(elapsed_ms, 1),
                },
                status="success",
            )
            return result
        except Exception as exc:
            elapsed_ms = (time.monotonic() - started) * 1000
            trace_collector.end_span(
                span,
                metrics={
                    **fields,
                    "elapsed_ms": round(elapsed_ms, 1),
                    "error_type": type(exc).__name__,
                },
                status="error",
            )
            raise

    return wrapper


__all__ = ["wrap_cs_node"]
