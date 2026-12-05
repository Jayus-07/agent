"""
customer_service/reporter.py — CS Reporter 节点

CS Graph 内部的最终回复生成器。
职责: 组装 Expert 结构化输出 → 安全审查 → 格式化用户回复。
不做: 不执行业务逻辑、不操作 DB、不决策。

设计参考: docs/domains/customer-service.md §12.1
"""
from __future__ import annotations

import re
from typing import Any

from backend.shared.logger import logger


def cs_reporter_node(state: dict[str, Any]) -> dict[str, Any]:
    """CS Reporter 节点函数

    从 Expert 的结构化输出组装最终回复，统一执行 OutputGuard。
    """
    # STOP CS-A P0-3（F2）：Reporter 前取消检查 —— 中止后不再产出"正常回复"
    from backend.core.request_context import raise_if_cancelled

    raise_if_cancelled("cs_reporter")

    decision = state.get("supervisor_decision", {})
    expert_result = state.get("last_expert_result", {})
    handoff_state = state.get("handoff_state", "ai_active")
    _tag_reporter_trace(state)

    answer = _assemble_answer(decision, expert_result, handoff_state, state)

    # Response Composer（2026-10-08 LLM 收口改造）：按 Expert 策略生成
    # 自然回复（query/complaint=LLM 转写、knowledge=直通、action/handoff=
    # 模板）。分诊直出话术不进 composer——寒暄人设回复已是 LLM 产物、
    # 出域固定话术零 LLM 是验收口径。OutputGuard 仍在其后（P0-20）。
    if not decision.get("direct_reply"):
        try:
            from backend.customer_service.response.composer import compose_reply

            answer, _response_source = compose_reply(
                str(expert_result.get("expert") or ""),
                answer, expert_result,
                state.get("cs_route") or {}, state,
            )
        except Exception:
            logger.warning("[CS Reporter] Response Composer 失败，用模板初稿",
                           exc_info=True)

    answer = _run_output_guard(answer, state)

    logger.debug("[CS Reporter] final_answer length=%d", len(answer))

    return {
        "final_answer": answer,
        "cs_context": _build_cs_context_snapshot(state),
    }


def _assemble_answer(
    decision: dict,
    expert_result: dict,
    handoff_state: str,
    state: dict,
) -> str:
    """按优先级组装最终回复"""
    next_action = decision.get("next_action", "")

    # T6（2026-10-04 对话体验改造）：分诊直出话术（出域固定话术/寒暄人设
    # 回复）——FINISH 终态且 supervisor_decision 带 direct_reply 时直出，
    # 不与 handoff/pending 竞争（那两类 action 不携带 direct_reply）。
    if next_action == "finish" and decision.get("direct_reply"):
        return decision["direct_reply"]

    if next_action == "handoff" and handoff_state != "ai_active":
        return _handoff_intercept_reply(state)

    if next_action == "pending":
        return _pending_confirmation_reply(state, expert_result)

    response_draft = expert_result.get("response_draft")
    if response_draft:
        evidence = expert_result.get("evidence")
        if expert_result.get("expert") == "knowledge":
            response_draft, embedded_sources = _clean_knowledge_answer(
                str(response_draft),
            )
            return _format_with_evidence(
                response_draft,
                evidence or [],
                fallback_sources=embedded_sources,
            )
        if evidence:
            return _format_with_evidence(response_draft, evidence)
        return response_draft

    action_result = expert_result.get("action_result")
    if action_result:
        return _format_action_result(action_result)

    # 专家执行失败：把 error 映射成可操作的提示（2026-09-15 修复）
    # 此前直接落到 _summarize_expert_results 的泛化占位语（"正在处理中，
    # 请稍候。"），用户既不知道失败原因也无从下手——实测匿名用户请求退款时
    # 得到的就是这句话。
    if expert_result.get("status") == "failed" or expert_result.get("error"):
        return _failed_expert_reply(expert_result)

    return _summarize_expert_results(state)


def _failed_expert_reply(expert_result: dict) -> str:
    """把专家失败原因映射为用户可读、可操作的话术（不泄漏技术细节）。"""
    raw = str(expert_result.get("error") or "")
    low = raw.lower()

    if "authentication" in low or "user_id missing" in low or "anonymous" in low:
        return (
            "这项操作需要先确认您的身份，暂时无法为您执行。\n\n"
            "- 请登录后重试（登录后可自助办理）\n"
            "- 或回复「转人工」，由客服协助处理"
        )
    if "permission" in low or "forbidden" in low or "无权限" in raw:
        return "我暂时没有权限为您执行这项操作，已记录您的问题。回复「转人工」可由客服人工处理。"
    if "timeout" in low or "timed out" in low:
        return "系统当前响应较慢，这次没能完成处理。请稍后重试，或回复「转人工」由客服协助。"
    if expert_result.get("status") == "failed":
        return "抱歉，处理您的请求时遇到了问题。请稍后重试，或回复「转人工」由客服协助处理。"
    # 有 error 字段但状态非 failed：给一句可操作的通用兜底（不再用占位语）
    return "抱歉，我暂时没能完成这项处理。可以补充更多信息后重试，或回复「转人工」由客服协助。"


def _handoff_intercept_reply(state: dict) -> str:
    """handoff 拦截场景的固定话术"""
    handoff_state = state.get("handoff_state", "")
    if handoff_state == "human_active":
        return "您好，当前已有客服人员正在处理您的问题，请耐心等待。"
    if handoff_state == "waiting_human":
        return "您好，已为您转接人工客服，正在排队中，请稍候。"
    return "您好，正在为您转接人工客服，请稍候。"


def _pending_confirmation_reply(
    state: dict, expert_result: dict | None = None,
) -> str:
    """等待用户确认的回复"""
    pending_action = state.get("pending_action")
    if pending_action and pending_action.get("proposal_text"):
        return pending_action["proposal_text"]
    # 缺陷6.3（2026-09-23）：need_info（缺槽位追问中，尚无 proposal_text）
    # 优先采用专家本轮生成的回复（追问话术 / 「订单不存在」反馈），
    # 不再被通用确认问句覆盖；专家无输出时退回通用问句兜底。
    draft = (expert_result or {}).get("response_draft")
    if draft:
        return draft
    return "请确认是否继续执行此操作？回复「确认」继续，或「取消」放弃。"


def _clean_knowledge_answer(answer: str) -> tuple[str, list[str]]:
    """去掉 RAG 机器尾注，保留回答正文和可读的资料文件名。"""
    from backend.customer_service.knowledge.answer_decision import CAUTIOUS_SUFFIX

    caution_suffix = ""
    if answer.endswith(CAUTIOUS_SUFFIX):
        caution_suffix = CAUTIOUS_SUFFIX
        answer = answer[:-len(CAUTIOUS_SUFFIX)]

    reference_header = re.compile(
        r"(?im)^\s*(?:#{1,6}\s*)?参考(?:文献|来源)\s*[:：]?\s*$",
    )
    match = reference_header.search(answer)
    fallback_sources: list[str] = []
    if match:
        reference_text = answer[match.start():]
        fallback_sources = [
            name.strip()
            for name in re.findall(
                r"(?m)^\s*\d+\.\s+\*\*([^*]+)\*\*",
                reference_text,
            )
            if name.strip()
        ]
        answer = answer[:match.start()]

    # RAG 引用编号没有配套的前端卡片，移除编号后把相邻编号项拆成列表。
    answer = re.sub(r"\[E\d+\]", "", answer, flags=re.IGNORECASE)
    answer = re.sub(r"(?<=[：:])\s*(?=\d{1,2}[.、](?!\d))", "\n", answer)
    answer = re.sub(r"(?<=[。！？])\s*(?=\d{1,2}[.、](?!\d))", "\n", answer)
    answer = re.sub(r"(?<=[。！？])\s*(?=[\u4e00-\u9fff]{2,10}[：:])", "\n\n", answer)
    answer = re.sub(r"(?m)^(\s*\d{1,2})[.、](?!\d)(?=\S)", r"\1. ", answer)
    answer = re.sub(
        r"(?m)^([\u4e00-\u9fff]{2,10}[：:])",
        r"**\1** ",
        answer,
    )
    answer = re.sub(r"(?:\n\s*---\s*)+$", "", answer)
    answer = re.sub(r"\n{3,}", "\n\n", answer).strip()
    answer = f"{answer}{caution_suffix}"
    return answer, fallback_sources


def _visible_source_name(value: Any) -> str:
    """只返回可读文件名，绝不把内部文档 ID 当作来源展示。"""
    if not isinstance(value, str):
        return ""
    name = value.strip().replace("\\", "/").rsplit("/", 1)[-1]
    if not name or re.fullmatch(
        r"(?i)(?:[0-9a-f]{10,64}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})",
        name,
    ):
        return ""
    if name.lower() in {"unknown", "unknown source", "未知来源"}:
        return ""
    return name


def _format_with_evidence(
    draft: str,
    evidence: list[dict],
    *,
    fallback_sources: list[str] | None = None,
) -> str:
    """知识问答场景只附加简洁的可读资料名，不显示分数或内部 ID。"""
    sources: list[str] = []
    for item in evidence:
        if not isinstance(item, dict):
            continue
        label = _visible_source_name(
            item.get("source_file") or item.get("filename") or item.get("source"),
        )
        if label and label not in sources:
            sources.append(label)

    # 有些旧 RAG 结果只有引用尾注中的文件名；使用其标题兜底，不带尾注元数据。
    if not sources:
        for value in fallback_sources or []:
            label = _visible_source_name(value)
            if label and label not in sources:
                sources.append(label)

    if not sources:
        return draft
    lines = [draft, "", "**参考资料**", ""]
    lines.extend(f"- {source}" for source in sources[:5])
    return "\n".join(lines)


def _format_action_result(action: dict) -> str:
    """业务动作场景: 格式化执行结果"""
    status = action.get("status", "unknown")
    detail = action.get("detail", "")

    if status == "success":
        prefix = "操作已成功执行。"
    elif status == "pending_confirmation":
        prefix = "请确认以下操作:"
    elif status == "failed":
        prefix = "操作执行失败。"
    else:
        prefix = "操作状态未知。"

    if detail:
        return f"{prefix}\n{detail}"
    return prefix


def _summarize_expert_results(state: dict) -> str:
    """降级: 基于可用信息生成总结"""
    cs_route = state.get("cs_route", {})
    domain = cs_route.get("domain", "")
    user_message = state.get("user_message", "")

    expert_result = state.get("last_expert_result", {})
    data = expert_result.get("data")
    if data and isinstance(data, dict):
        summary = data.get("summary", "")
        if summary:
            return summary

    if domain == "KNOWLEDGE":
        return "抱歉，暂时无法找到相关信息。建议您转接人工客服获取更详细的帮助。"

    return f"已收到您的问题: \"{user_message[:50]}\"。正在处理中，请稍候。"


def _run_output_guard(answer: str, state: dict) -> str:
    """执行 OutputGuard 安全审查"""
    try:
        from backend.customer_service.security.output_guard import get_output_guard
        result = get_output_guard().check(answer, state.get("cs_context"))
        if result.filtered:
            # cs_response_guard_result 终值：OutputGuard 过滤是回复链最后
            # 一道守卫，其结果优先于 composer 守卫 tag（软失败）
            try:
                from backend.observability.tracer import trace_collector
                tracer = trace_collector.current()
                if tracer is not None:
                    tracer.tags["cs_response_guard_result"] = (
                        "filtered:" + ",".join(result.reasons[:3])
                    )
            except Exception:
                pass
        else:
            try:
                from backend.observability.tracer import trace_collector
                tracer = trace_collector.current()
                if tracer is not None and tracer.tags.get(
                    "cs_response_guard_result",
                ) not in {
                    "rejected_unverified_facts", "rejected_new_facts",
                }:
                    tracer.tags["cs_response_guard_result"] = "passed"
            except Exception:
                pass
        return result.text
    except Exception:
        logger.warning("[CS Reporter] OutputGuard failed, returning safe template")
        try:
            from backend.observability.tracer import trace_collector

            tracer = trace_collector.current()
            if tracer is not None:
                tracer.tags.update({
                    "cs_response_source": "template",
                    "cs_response_guard_result": "failed_closed",
                    "cs_response_fallback_reason": "output_guard_error",
                })
        except Exception:
            pass
        return "抱歉，当前无法安全核实这条回复，请稍后重试或转人工客服。"


def _tag_reporter_trace(state: dict) -> None:
    """记录本轮计划、任务状态与 Pending 分流；不写入业务实体值。"""
    try:
        from backend.observability.tracer import trace_collector

        tracer = trace_collector.current()
        if tracer is None:
            return
        plan = state.get("task_plan") or {}
        route = state.get("cs_route") or {}
        metadata = route.get("metadata") or {} if isinstance(route, dict) else {}
        tasks = plan.get("tasks", []) if isinstance(plan, dict) else []
        results = state.get("task_results") or []
        statuses = [
            str(item.get("status")) for item in results[:3]
            if isinstance(item, dict)
            and item.get("status") in {
                "success", "needs_clarification", "skipped", "failed",
            }
        ]
        pending_kind = state.get("pending_turn_decision") or "none"
        pending_kind = getattr(pending_kind, "value", pending_kind)
        tracer.tags.update({
            "cs_understanding_source": str(
                tracer.tags.get("cs_understanding_source")
                or metadata.get("understanding_source") or "unchanged"
            ),
            "cs_task_plan_source": str(state.get("task_plan_source") or "none"),
            "cs_task_count": len(tasks),
            "cs_task_status": ",".join(statuses) or "none",
            "cs_pending_turn_kind": str(pending_kind),
        })
    except Exception:
        pass


def _build_cs_context_snapshot(state: dict) -> dict:
    """构建 CS 上下文快照，回传给 Main Graph"""
    inner_ctx = state.get("cs_context", {}) or {}
    return {
        "conversation_id": state.get("conversation_id", ""),
        "handoff_state": state.get("handoff_state", ""),
        "confirmation_state": state.get("confirmation_state", ""),
        "cs_route": state.get("cs_route", {}),
        "expert_history": state.get("expert_history", []),
        "supervisor_decision": state.get("supervisor_decision", {}),
        # 投诉工单幂等标记（complaint 专家防重入）
        "complaint_ticket_id": inner_ctx.get("complaint_ticket_id", ""),
        "complaint_severity": inner_ctx.get("complaint_severity", ""),
    }
