"""customer_service/experts/knowledge.py — KnowledgeExpert

知识问答 Expert：调用 CSKnowledgeService 执行 RAG 问答。
从 graph/nodes.py cs_knowledge_node 提取核心逻辑。

设计参考: docs/domains/customer-service.md §6.1
"""
from __future__ import annotations

from typing import Any

from backend.customer_service.experts.base import ExpertResult, ExpertStatus
from backend.shared.logger import logger


def execute_knowledge(
    user_message: str,
    cs_route: dict,
    session_id: str,
    user_id: str = "",
    tenant_id: str = "",
) -> ExpertResult:
    """KnowledgeExpert 核心逻辑。

    Args:
        user_message: 用户原始问题
        cs_route: CS Router 输出（含 intent + kb_ids）
        session_id: 会话 ID
        user_id: 认证客服用户 id（CSGraphState 平铺键，源自 cs_context）
        tenant_id: 租户 id

    Returns:
        ExpertResult — status=success 时含 response_draft + evidence
    """
    from backend.customer_service.pii import mask_pii, unmask_text
    from backend.observability.metrics import record_cs_rag_status

    kb_ids = cs_route.get("kb_ids", [])
    intent = cs_route.get("intent", "k_faq")
    from backend.customer_service.knowledge.evaluation_scope import (
        current_cs_knowledge_eval_scope,
    )

    eval_scope = current_cs_knowledge_eval_scope()

    # C11 PII 最小化（个保法）：手机号/地址/自报姓名等在进入 RAG prompt
    # 前掩码，回复回来按 vault 还原；日志也只落掩码文本
    masked_message, pii_vault = mask_pii(user_message)

    logger.info(
        "[KnowledgeExpert] intent=%s kb_ids=%s question=%s...",
        intent, kb_ids, masked_message[:60],
    )

    from backend.customer_service.knowledge import get_knowledge_service

    service = get_knowledge_service()
    result = service.answer(
        question=masked_message,
        kb_ids=kb_ids if kb_ids else None,
        session_id=session_id,
        user_id=user_id,
        tenant_id=tenant_id,
    )

    record_cs_rag_status("hit" if result.answer else "miss")

    evidence = []
    fact_ids: set[str] = set()
    if eval_scope is not None:
        raw_sources = result.citation_evidence
    else:
        raw_sources = getattr(result, "source_documents", None) or getattr(
            result, "sources", None
        ) or []
    evidence_sources = (
        raw_sources if eval_scope is not None else raw_sources[:5]
    )
    for doc in evidence_sources:
        if isinstance(doc, dict):
            source_name = (
                doc.get("source_file")
                or doc.get("filename")
                or doc.get("source")
            )
            item = {
                "source": source_name,
                "doc_id": doc.get("doc_id", ""),
                "score": doc.get("score", 0.0),
            }
            if eval_scope is not None:
                from backend.evaluation.cs_fixture_catalog import (
                    fact_ids_for_rag_source,
                )

                source_fact_ids = fact_ids_for_rag_source(
                    doc,
                    kb_id=eval_scope.kb_id,
                )
                item["fact_ids"] = source_fact_ids
                fact_ids.update(source_fact_ids)
            evidence.append(item)

    response_draft = result.answer
    if not response_draft:
        response_draft = "抱歉，暂时无法找到相关信息。建议您转接人工客服获取更详细的帮助。"
    # C11：回复含占位符则还原为用户原文（只还原本 vault 签发的占位符）
    response_draft = unmask_text(response_draft, pii_vault)

    logger.info(
        "[KnowledgeExpert] decision=%s conf=%.2f answer_len=%d",
        result.decision.value, result.confidence, len(response_draft),
    )

    data = {
        "decision": result.decision.value,
        "confidence": result.confidence,
        "kb_ids": result.kb_ids,
    }
    if eval_scope is not None:
        data["fact_ids"] = sorted(fact_ids)
        data["fact_ids_observable"] = True

    return ExpertResult(
        expert="knowledge",
        status=ExpertStatus.SUCCESS.value,
        response_draft=response_draft,
        evidence=evidence,
        data=data,
    )


def knowledge_expert_node(state: dict[str, Any]) -> dict[str, Any]:
    """CS Graph KnowledgeExpert 节点函数。

    从 CSGraphState 读取输入，调用 execute_knowledge，
    将结果写入 last_expert_result + expert_history。
    """
    from backend.config.customer_service import CS_EXPERT_TIMEOUT_S
    from backend.customer_service.experts.base import run_expert_safely

    user_message = state.get("user_message", "")
    cs_route = state.get("cs_route", {})
    session_id = state.get("session_id", "default")
    # E2（2026-09-23）：CSGraphState 平铺身份（源自 cs_context
    # authenticated_user_id/tenant_id）贯通到 knowledge → RAG → Memory
    user_id = state.get("user_id", "")
    tenant_id = state.get("tenant_id", "")

    result = run_expert_safely(
        expert_name="knowledge",
        fn=lambda _state: execute_knowledge(user_message, cs_route, session_id,
                                            user_id=user_id, tenant_id=tenant_id),
        state=state,
        timeout_s=CS_EXPERT_TIMEOUT_S,
    )

    expert_history = list(state.get("expert_history", []))
    expert_history.append({
        "expert": "knowledge",
        "status": result.get("status", "failed"),
        "duration_ms": result.get("duration_ms", 0),
    })

    return {
        "last_expert_result": dict(result),
        "expert_history": expert_history,
    }
