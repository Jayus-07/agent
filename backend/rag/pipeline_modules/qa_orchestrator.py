"""RAG Pipeline 问答编排、会话管理与缓存调度。"""
from __future__ import annotations

import time
from collections.abc import Iterable
from typing import TYPE_CHECKING

from backend.config import ENABLE_RESOURCE_MONITOR
from backend.observability.resource import resource_monitor
from backend.rag.pipeline_modules.compat import (
    get_pipeline_answer_cache_enabled,
    get_pipeline_attr,
    get_pipeline_overall_timeout,
)
from backend.rag.pipeline_modules.models import AskOutcome
from backend.shared.logger import logger

if TYPE_CHECKING:
    from backend.rag.pipeline import RAGPipeline


def mark_session_seen(pipeline: RAGPipeline, session_id: str) -> None:
    """标记会话已见（LRU 有界，防止内存无界增长）。"""
    pipeline._seen_sessions[session_id] = None
    pipeline._seen_sessions.move_to_end(session_id)
    while len(pipeline._seen_sessions) > pipeline._SEEN_SESSIONS_MAX:
        pipeline._seen_sessions.popitem(last=False)


def session_has_history(
    pipeline: RAGPipeline, session_id: str, *, user_id: str = "", tenant_id: str = "",
) -> bool:
    """检查会话在记忆库中是否已有历史轮次。"""
    chain = getattr(pipeline, "lc_chain", None)
    memory = getattr(chain, "_memory", None) if chain is not None else None
    if memory is None or not session_id:
        return False
    try:
        from backend.core.request_context import get_current_product_id
        buf = memory.start_session(
            session_id, "", user_id=user_id, tenant_id=tenant_id,
            product=get_current_product_id(),
        )
        return bool(buf is not None and len(buf) > 0)
    except Exception:
        return False


def ask(
    pipeline: RAGPipeline,
    question: str,
    session_id: str = "default",
    kb_id: str = "default",
    kb_ids: list[str] | None = None,
    subject_type: str = "",
    department: str = "",
    permissions: Iterable[str] | None = None,
    user_id: str = "",
    tenant_id: str = "",
    roles: tuple[str, ...] = (),
    persist_memory: bool = True,
) -> str:
    """兼容出口：只取回答文本。"""
    return pipeline.ask_result(
        question, session_id, kb_id=kb_id, kb_ids=kb_ids,
        subject_type=subject_type, department=department,
        permissions=permissions,
        user_id=user_id, tenant_id=tenant_id, roles=roles,
        persist_memory=persist_memory).answer


def ask_result(
    pipeline: RAGPipeline,
    question: str,
    session_id: str = "default",
    kb_id: str = "default",
    kb_ids: list[str] | None = None,
    subject_type: str = "",
    department: str = "",
    permissions: Iterable[str] | None = None,
    user_id: str = "",
    tenant_id: str = "",
    roles: tuple[str, ...] = (),
    persist_memory: bool = True,
) -> AskOutcome:
    """提问入口（请求级返回）。"""
    answer, answer_meta = pipeline._ask_inner(
        question, session_id, kb_id=kb_id, kb_ids=kb_ids,
        subject_type=subject_type, department=department,
        permissions=permissions,
        user_id=user_id, tenant_id=tenant_id, roles=roles,
        persist_memory=persist_memory)
    meta = dict(answer_meta or {})
    citation_evidence = list(meta.pop("citation_evidence", []) or [])
    return AskOutcome(
        answer=answer,
        sources=list(meta.get("sources") or []),
        answer_meta=meta,
        citation_evidence=citation_evidence,
    )


def ask_inner(
    pipeline: RAGPipeline,
    question: str,
    session_id: str = "default",
    kb_id: str = "default",
    kb_ids: list[str] | None = None,
    subject_type: str = "",
    department: str = "",
    permissions: Iterable[str] | None = None,
    user_id: str = "",
    tenant_id: str = "",
    roles: tuple[str, ...] = (),
    persist_memory: bool = True,
) -> tuple[str, dict]:
    """执行主链，返回 (answer, answer_meta)。"""
    pipeline.last_answer_meta = {}
    logger.info(f"收到问题: {question[:80]} (session={session_id}, kb={kb_id})")
    pipeline.ensure_retrieval_index_fresh()
    pipeline._prepare_context(
        kb_id, question, kb_ids=kb_ids,
        subject_type=subject_type, department=department,
        permissions=permissions,
        user_id=user_id, tenant_id=tenant_id, roles=roles,
    )
    try:
        if not pipeline._check_resources():
            return "系统资源紧张，请稍后重试", {}

        is_first_turn = session_id not in pipeline._seen_sessions
        if is_first_turn and pipeline._session_has_history(
            session_id, user_id=user_id, tenant_id=tenant_id,
        ):
            is_first_turn = False

        if is_first_turn:
            cached = pipeline._check_answer_cache(question, kb_id)
            if cached is not None:
                pipeline._mark_session_seen(session_id)
                return str(cached.get("answer", "")), dict(cached.get("meta") or {})

        answer = pipeline._execute_chain(
            question, session_id, persist_memory=persist_memory,
        )
        pipeline._mark_session_seen(session_id)

        pipeline._snapshot_answer_meta()
        answer_meta = dict(pipeline.last_answer_meta or {})

        from backend.rag.evidence_gate.models import (
            ANSWER_STATUS_HALLUCINATION,
            ANSWER_STATUS_NO_EVIDENCE,
            ANSWER_STATUS_PERMISSION_DENIED,
            ANSWER_STATUS_RETRIEVAL_DEGRADED,
        )

        rejection_statuses = {
            ANSWER_STATUS_NO_EVIDENCE,
            ANSWER_STATUS_PERMISSION_DENIED,
            ANSWER_STATUS_HALLUCINATION,
            ANSWER_STATUS_RETRIEVAL_DEGRADED,
        }
        answer_status = str(answer_meta.get("answer_status") or "")
        if (
            is_first_turn
            and answer
            and answer_status not in rejection_statuses
            and not pipeline._is_rejection(answer)
        ):
            pipeline._write_answer_cache(question, kb_id, answer, meta=answer_meta)

        return answer, answer_meta
    finally:
        pipeline._cleanup()


def prepare_context(
    pipeline: RAGPipeline,
    kb_id: str,
    question: str,
    kb_ids: list[str] | None = None,
    subject_type: str = "",
    department: str = "",
    permissions: Iterable[str] | None = None,
    user_id: str = "",
    tenant_id: str = "",
    roles: tuple[str, ...] = (),
) -> None:
    """注入 kb_id + QueryAnalyzer metadata → contextvars metadata_filter。"""
    from backend.rag.context import RagRequestState, get_context, set_context
    from backend.rag.retrieval.kb_filter import build_kb_filter
    from backend.rag.retrieval.query_analyzer import QueryAnalyzer
    from backend.rag.routing.kb_router import KBRouter

    current_identity = get_context().identity
    if user_id:
        current_identity.user_id = user_id
    if tenant_id:
        current_identity.tenant_id = tenant_id
    effective_tenant_id = str(tenant_id or current_identity.tenant_id or "").strip()
    if roles:
        current_identity.roles = tuple(roles)
    effective_subject_type = (
        subject_type or getattr(current_identity, "subject_type", "")
    )
    effective_department = (
        department or getattr(current_identity, "department", "")
    )
    effective_permissions = (
        permissions
        if permissions is not None
        else getattr(current_identity, "permissions", None)
    )
    mf: dict = {}

    if kb_ids and len(kb_ids) > 1:
        mf["$or"] = [{"kb_id": kid} for kid in kb_ids]
    elif kb_ids and len(kb_ids) == 1:
        mf["kb_id"] = kb_ids[0]
    else:
        explicit_kb = bool(kb_id and kb_id not in ("*", "default"))
        if explicit_kb:
            mf["kb_id"] = kb_id
        else:
            try:
                router = KBRouter()
                kb_result = router.route(question)
                candidate_ids = [c["kb_id"] for c in kb_result.get("candidates", [])]
                kb_filter = build_kb_filter(candidate_ids)
                if kb_filter:
                    mf.update(kb_filter)
            except Exception:
                logger.debug("kb_filter 合并失败", exc_info=True)

    try:
        qa = QueryAnalyzer()
        pq = qa.analyze(question)
        qf = pq.to_metadata_filter()
        mf.update({k: v for k, v in qf.items() if v})
    except Exception:
        logger.debug("query_filter 合并失败", exc_info=True)

    mf["tenant_id"] = effective_tenant_id or "default"

    ctx = RagRequestState(
        metadata_filter=mf,
        intent_label=pq.intent if 'pq' in dir() else "",
        query=question,
        identity=get_context().identity,
    )
    ctx.identity.subject_type = effective_subject_type
    ctx.identity.department = effective_department
    ctx.identity.permissions = (
        None
        if effective_permissions is None
        else tuple(sorted(set(effective_permissions)))
    )
    set_context(ctx)
    logger.info(f"[RAG.ask] metadata_filter={mf}")


def check_resources() -> bool:
    """资源监控。返回 True=可继续，False=拒绝。"""
    if not get_pipeline_attr("ENABLE_RESOURCE_MONITOR", ENABLE_RESOURCE_MONITOR):
        return True
    monitor = get_pipeline_attr("resource_monitor", resource_monitor)
    monitor.increment_request()
    if not monitor.check_resources():
        logger.warning("系统资源紧张，请求被拒绝")
        return False
    monitor.log_status()
    return True


def execute_chain(
    pipeline: RAGPipeline, question: str, session_id: str,
    persist_memory: bool = True,
) -> str:
    """执行 chain 调用并记录耗时。"""
    start_time = time.time()
    try:
        result = pipeline.lc_chain.ask(
            question, session_id=session_id,
            persist_memory=persist_memory,
        )
        elapsed = time.time() - start_time
        logger.info(f"请求完成，耗时: {elapsed:.2f}s")
        timeout = get_pipeline_overall_timeout()
        if elapsed > timeout * 0.8:
            logger.warning(f"请求耗时较长: {elapsed:.2f}s")
        return result
    except Exception as e:
        elapsed = time.time() - start_time
        logger.error(f"请求失败 (耗时: {elapsed:.2f}s): {e}", exc_info=True)
        raise


def snapshot_answer_meta(pipeline: RAGPipeline) -> None:
    """从 chain 快照置信度/证据/来源信息。"""
    try:
        chain = pipeline.lc_chain
        meta = {}
        if hasattr(chain, "_last_meta") and isinstance(chain._last_meta, dict):
            meta.update(chain._last_meta)
        if hasattr(chain, "_last_sources"):
            sources = chain._last_sources or []
            meta["source_count"] = len(sources)
            meta["sources"] = sources[:8]
        if hasattr(chain, "_last_citation_evidence"):
            meta["citation_evidence"] = list(
                chain._last_citation_evidence or []
            )
        try:
            from backend.rag.context import is_vector_degraded
            if is_vector_degraded():
                meta["vector_degraded"] = True
        except Exception:
            pass
        try:
            from backend.rag.context import get_context
            context_meta = get_context().meta or {}
            ctx_status = context_meta.get("answer_status")
            if ctx_status:
                meta["answer_status"] = ctx_status
            trace_id = context_meta.get("trace_id")
            if trace_id:
                meta["trace_id"] = str(trace_id)
        except Exception:
            pass
        pipeline.last_answer_meta = meta
    except Exception:
        pipeline.last_answer_meta = {}


def check_answer_cache(pipeline: RAGPipeline, question: str, kb_id: str) -> dict | None:
    """首轮问答缓存查询。"""
    if not get_pipeline_answer_cache_enabled():
        return None
    try:
        from backend.config.llm import LLM_MODEL
        from backend.rag.answer_cache import get_answer_cache
        from backend.rag.context import get_context
        ctx = get_context()
        ident = ctx.identity
        scope = pipeline._authorization_scope(ident)
        cached = get_answer_cache().get(
            question, kb_id, ctx.metadata_filter, LLM_MODEL, scope=scope,
        )
        if cached is not None:
            logger.info(f"[RAG.ask] 缓存命中: {question[:60]}")
        return cached
    except Exception as e:
        logger.debug(f"[RAG.ask] 缓存查询失败（非致命）: {e}")
        return None


def write_answer_cache(
    pipeline: RAGPipeline, question: str, kb_id: str, answer: str,
    meta: dict | None = None,
) -> None:
    """首轮问答成功后写入缓存。"""
    if not get_pipeline_answer_cache_enabled():
        return
    try:
        from backend.config.llm import LLM_MODEL
        from backend.rag.answer_cache import get_answer_cache
        from backend.rag.context import get_context
        ctx = get_context()
        ident = ctx.identity
        scope = pipeline._authorization_scope(ident)
        cache_meta = dict(meta or {})
        cache_meta.pop("trace_id", None)
        get_answer_cache().put(
            question, kb_id, ctx.metadata_filter, LLM_MODEL, answer,
            scope=scope, meta=cache_meta,
        )
    except Exception as e:
        logger.debug(f"[RAG.ask] 缓存写入失败（非致命）: {e}")


def is_rejection(answer: str) -> bool:
    """判断答案是否为拒答。"""
    rejection_markers = (
        "知识库暂无相关资料",
        "知识库中未找到",
        "当前可访问的知识库",
        "不够相关，暂时不能据此回答",
        "资料类型不适合回答这个问题",
        "相关资料，但它们不足以确认答案",
        "无法确认它们能支持这个答案",
        "没有查看权限",
        "这次查询没有完成",
        "无法找到",
        "没有足够的信息",
        "无法回答",
        "资料不足",
        "未能获取任何有效数据",
    )
    return any(marker in answer for marker in rejection_markers)


def authorization_scope(identity) -> str:
    """生成包含主体、部门、文档权限和租户的缓存隔离键。"""
    permissions = getattr(identity, "permissions", None)
    permission_scope = (
        "-" if permissions is None else ",".join(sorted(set(permissions))) or "-"
    )
    tenant = str(getattr(identity, "tenant_id", "") or "").strip() or "default"
    return (
        f"{getattr(identity, 'subject_type', '') or '-'}:"
        f"{getattr(identity, 'department', '') or '-'}:"
        f"{permission_scope}:{tenant}"
    )
