"""MemoryService — 统一记忆服务入口"""
import asyncio
import hashlib
import json
import math
import time

from langchain_core.messages import SystemMessage
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import IntegrityError

from backend.config import HISTORY_TOKEN_BUDGET, MEMORY_ORIGIN_INFERRED, PREVIOUS_OUTPUTS_MAX_TOKENS
from backend.context_budget import context_budget
from backend.memory.database import AsyncSessionLocal, get_session
from backend.memory.decay import MemoryDecayService
from backend.memory.importance import ImportanceScorer
from backend.memory.long_term import LongTermMemory, MemoryFact
from backend.memory.pii_filter import scan_and_sanitize
from backend.memory.repository.memory_repo import MemoryRepository
from backend.memory.repository.session_repo import SessionOwnerMismatch, SessionRepository
from backend.memory.retriever import HybridRetriever
from backend.memory.session import SessionMemory
from backend.memory.short_term import ShortTermBuffer
from backend.memory.token_budget import (
    count_message_tokens,
    count_tokens,
    trim_messages_to_budget,
)
from backend.memory.trigger import MemoryWorthinessClassifier
from backend.observability.metrics import (
    degradation_alerts_total,
    memory_access_mark_failure_total,
    memory_access_mark_total,
    memory_conflict_total,
    memory_explicit_total,
    memory_extraction_candidate_total,
    memory_extraction_rejected_total,
    memory_inferred_total,
    memory_retrieval_failure_total,
    memory_retrieval_latency_seconds,
    memory_retrieval_total,
    memory_store_outcome_total,
    memory_supersede_total,
)
from backend.shared.logger import logger


def _resolve_memory_identity(
    user_id: str, tenant_id: str, product: str = "",
) -> tuple[str, str, str]:
    """入口唯一身份归一（ADR-0012 第 1 期，审计 #68）。

    - tenant 经 normalize_tenant_id；product 经 normalize_product（缺省
      agent——存量调用方语义），**不消费 ContextVar 兜底**：本服务协程
      运行在 memory 后台 loop，请求级 ContextVar 不可靠，product 必须
      由调用方显式传入。
    - 兼容旧调用方传入 memory_user_id 前缀编码（"customer_service::u"）：
      已知前缀优先反解（前缀即权威产品），返回拆裸 user_id。
    Returns:
        (bare_user_id, tenant_id, product)
    """
    from backend.memory.keying import (
        normalize_product, normalize_tenant_id, unscoped_memory_user_id,
    )

    tenant_id = normalize_tenant_id(tenant_id)
    known_prefixes = ("customer_service::",)
    value = str(user_id or "").strip()
    if value.startswith(known_prefixes):
        prefix_product, bare = unscoped_memory_user_id(value)
        return bare, tenant_id, normalize_product(prefix_product)
    return value, tenant_id, normalize_product(product or "agent")


def _metric_safe(fn, **labels) -> None:
    """metric 埋点兜底：观测面异常绝不反噬业务链路。"""
    try:
        fn(**labels)
    except Exception:  # pragma: no cover - 观测面异常不外泄
        pass


_HISTORY_SQL_MAX_SETS = 3
_HISTORY_SQL_MAX_COLUMNS = 12
_HISTORY_SQL_MAX_ROWS = 20
_HISTORY_SQL_MAX_CELL_CHARS = 160
_HISTORY_SQL_MAX_PAYLOAD_BYTES = 48 * 1024
_JS_MAX_SAFE_INTEGER = 9_007_199_254_740_991


def _history_sql_cell(value):
    """把历史 SQL 单元格限制为有限的 JSON 标量。"""
    if value is None or isinstance(value, (str, bool)):
        safe_value = value
    elif isinstance(value, int):
        safe_value = str(value) if abs(value) > _JS_MAX_SAFE_INTEGER else value
    elif isinstance(value, float):
        safe_value = value if math.isfinite(value) else str(value)
    else:
        # 新结果卡只存标量；嵌套/未知对象视为损坏单元格，不外带对象内容。
        return None, True

    if isinstance(safe_value, str) and len(safe_value) > _HISTORY_SQL_MAX_CELL_CHARS:
        return safe_value[:_HISTORY_SQL_MAX_CELL_CHARS - 1] + "…", True
    return safe_value, False


def _safe_history_sql_results(value) -> list[dict]:
    """历史记录中的 SQL 结果按 SSE 卡片契约白名单化、裁剪和限容。"""
    if not isinstance(value, list):
        return []

    results = []
    for raw_result in value[:_HISTORY_SQL_MAX_SETS * 4]:
        if len(results) >= _HISTORY_SQL_MAX_SETS:
            break
        if not isinstance(raw_result, dict):
            continue
        raw_columns = raw_result.get("columns")
        if not isinstance(raw_columns, list):
            continue
        columns = [column.strip()[:80] for column in raw_columns
                   if isinstance(column, str) and column.strip()][:_HISTORY_SQL_MAX_COLUMNS]
        if not columns:
            continue

        raw_rows = raw_result.get("rows")
        if not isinstance(raw_rows, list):
            raw_rows = []
        rows = []
        truncated_cells = bool(raw_result.get("truncated_cells"))
        for raw_row in raw_rows[:_HISTORY_SQL_MAX_ROWS]:
            if isinstance(raw_row, dict):
                values = [raw_row.get(column) for column in columns]
                if any(column not in raw_row for column in columns):
                    truncated_cells = True
            elif isinstance(raw_row, (list, tuple)):
                values = list(raw_row[:len(columns)])
                if len(raw_row) > len(columns):
                    truncated_cells = True
                if len(raw_row) < len(columns):
                    truncated_cells = True
            else:
                continue
            safe_row = []
            for cell in values:
                safe_cell, was_truncated = _history_sql_cell(cell)
                safe_row.append(safe_cell)
                truncated_cells = truncated_cells or was_truncated
            safe_row.extend([None] * (len(columns) - len(safe_row)))
            rows.append(safe_row)

        raw_total = raw_result.get("total_rows")
        if (not isinstance(raw_total, int) or isinstance(raw_total, bool)
                or raw_total < 0):
            raw_total = raw_result.get("total")
        has_reported_total = (
            isinstance(raw_total, int) and not isinstance(raw_total, bool)
            and raw_total >= 0
        )
        total_rows = (
            max(raw_total, len(raw_rows))
            if has_reported_total else len(raw_rows)
        )
        total_rows_known = (
            raw_result.get("total_rows_known") is True
            and has_reported_total
            and raw_total >= len(raw_rows)
        )
        omitted_columns = raw_result.get("omitted_columns")
        if (not isinstance(omitted_columns, int) or isinstance(omitted_columns, bool)
                or omitted_columns < 0):
            omitted_columns = 0
        omitted_columns = max(omitted_columns, len(raw_columns) - len(columns))
        safe_result = {
            "title": str(raw_result.get("title") or "查询结果").strip()[:120] or "查询结果",
            "columns": columns,
            "rows": rows,
            "total_rows": total_rows,
            "total_rows_known": total_rows_known,
            "omitted_columns": omitted_columns,
        }
        if truncated_cells:
            safe_result["truncated_cells"] = True
        if raw_result.get("payload_truncated") is True:
            safe_result["payload_truncated"] = True
        results.append(safe_result)

    while results and len(json.dumps(results, ensure_ascii=False).encode("utf-8")) \
            > _HISTORY_SQL_MAX_PAYLOAD_BYTES:
        last_with_rows = next((item for item in reversed(results) if item["rows"]), None)
        if last_with_rows:
            last_with_rows["rows"].pop()
            last_with_rows["payload_truncated"] = True
        else:
            results.pop()
    return results


def _history_message_payload(message) -> dict:
    """历史 API 只透出受控的答案展示元数据，不暴露其他消息元数据。"""
    payload = {
        "id": message.id,
        "role": message.role,
        "content": message.content,
        "created_at": message.created_at.isoformat(),
    }
    metadata = getattr(message, "message_metadata", None)
    response_metadata = metadata.get("response_metadata") if isinstance(metadata, dict) else None
    if message.role != "assistant" or not isinstance(response_metadata, dict):
        return payload

    sql_results = response_metadata.get("sql_results")
    safe_sql_results = _safe_history_sql_results(sql_results)
    if safe_sql_results:
        payload["sql_results"] = safe_sql_results

    sources = response_metadata.get("sources")
    safe_sources = []
    if isinstance(sources, list):
        for source in sources[:20]:
            if not isinstance(source, dict):
                continue
            filename = source.get("filename")
            if not isinstance(filename, str) or not filename.strip():
                continue
            doc_type = source.get("doc_type")
            type_label = source.get("type_label")
            safe_source = {
                "filename": filename.strip()[:256],
                "doc_type": doc_type[:64] if isinstance(doc_type, str) else "general",
                "type_label": type_label[:64] if isinstance(type_label, str) else "general",
                "score": None,
            }
            index = source.get("index")
            if isinstance(index, int) and not isinstance(index, bool) and index > 0:
                safe_source["index"] = index
            score = source.get("score")
            if (isinstance(score, (int, float)) and not isinstance(score, bool)
                    and 0 <= score <= 1 and math.isfinite(float(score))):
                safe_source["score"] = float(score)
            for field, max_length in (("department", 80), ("section", 500), ("doc_id", 128)):
                value = source.get(field)
                if isinstance(value, str) and value.strip():
                    safe_source[field] = value.strip()[:max_length]
            for field, max_length in (
                ("version_id", 128),
                ("effective_from", 64),
                ("effective_to", 64),
            ):
                value = source.get(field)
                if isinstance(value, str) and value.strip():
                    safe_source[field] = value.strip()[:max_length]
            pages = source.get("pages")
            if isinstance(pages, list):
                safe_pages = [page for page in pages[:20]
                              if isinstance(page, int) and not isinstance(page, bool)
                              and page > 0]
                if safe_pages:
                    safe_source["pages"] = safe_pages
            safe_sources.append(safe_source)
    if safe_sources:
        payload["sources"] = safe_sources

    answer_status = response_metadata.get("answer_status")
    if isinstance(answer_status, str) and answer_status in {
        "rag_no_evidence", "rag_permission_denied", "rag_hallucination",
        "rag_retrieval_degraded",
    }:
        payload["answer_status"] = answer_status
    confidence = response_metadata.get("confidence")
    if (isinstance(confidence, (int, float)) and not isinstance(confidence, bool)
            and 0 <= confidence <= 1 and math.isfinite(float(confidence))):
        payload["confidence"] = float(confidence)
    reply_source = response_metadata.get("reply_source")
    if isinstance(reply_source, str) and reply_source in {
        "knowledge_base", "data_analysis", "realtime_query", "system_notice",
    }:
        payload["reply_source"] = reply_source
    return payload


class MemoryTurnIdempotencyConflict(ValueError):
    """幂等键已绑定到不同问题；拒绝把冲突请求写入 L2。"""


async def _embed_query_off_loop(
    embedding, query: str, *, user_id: str, tenant_id: str,
):
    """在线程池中执行同步 embedding，并绑定可信用量归属。"""
    from backend.core.request_context import scoped_tool_identity

    with scoped_tool_identity(user_id=user_id, tenant_id=tenant_id):
        return await asyncio.to_thread(embedding.embed_query, query)


class MemoryService:
    """统一记忆服务。Agent 只能通过此接口访问记忆。"""

    def __init__(self):
        self._sessions: dict[str, SessionMemory] = {}
        self._trigger = None  # lazy init with LLM model
        self._importance = None  # lazy init
        self._decay_service = None  # lazy init with repo

    def _get_trigger(self):
        if self._trigger is None:
            self._trigger = MemoryWorthinessClassifier()
        return self._trigger

    def _get_importance(self):
        if self._importance is None:
            self._importance = ImportanceScorer()
        return self._importance

    # ============================================================
    # Session lifecycle
    # ============================================================

    async def start_session(
        self, session_id: str, user_id: str = "default", query: str = "",
        tenant_id: str = "", domain: str | None = None,
        event_scope=None, product: str = "",
    ) -> ShortTermBuffer:
        from backend.memory.keying import normalize_memory_domain, normalize_tenant_id
        user_id, tenant_id, product = _resolve_memory_identity(
            user_id, tenant_id, product)
        domain = normalize_memory_domain(domain)
        async with AsyncSessionLocal() as db_session:
            try:
                srepo = SessionRepository(db_session)

                # Ensure chat_sessions row exists (FK target for chat_messages)
                # STOP C（C4 属主隔离）：session 被其他用户占用时派生隔离
                # 存储键——该用户的所有读写落到自己的键下，互不可见
                try:
                    srow = await srepo.get_or_create(
                        session_id, user_id, tenant_id, product=product,
                    )
                except SessionOwnerMismatch:
                    original = session_id
                    session_id = await self._scoped_session_id_for_owner(
                        srepo, session_id, user_id, tenant_id,
                        product=product,
                    )
                    logger.warning(
                        "[MemoryService] session %s 租户/属主不匹配（跨域收养拦截），"
                        "隔离至派生键", original)
                    srow = await srepo.get_or_create(
                        session_id, user_id, tenant_id, product=product,
                    )

                # L2 → L1（只取最近 SHORT_TERM_MAX_MESSAGES*2 条：
                #  ① 查询层限量，避免长会话全量拉取；② 多取一倍给去重留余量）
                from backend.config import SHORT_TERM_MAX_MESSAGES
                l2 = await SessionMemory.create(session_id, srepo, user_id, product=product)
                self._sessions[session_id] = l2

                l1 = ShortTermBuffer()
                history = await l2.load_messages(limit=SHORT_TERM_MAX_MESSAGES * 2)
                # L1 按持久消息 ID 去重；相同正文但 ID 不同可能是用户真实重复发送，
                # 必须保留为独立消息，不能按 (role, content) 合并。
                for msg in history:
                    l1.add(msg)

                # L2 摘要注入：超过短消息窗口的更早上下文由会话摘要补足 ——
                # 否则摘要落库后从未参与 prompt，长会话的早期信息完全丢失。
                # 002 迁移后 title/summary 已分字段，summary 即纯 L2 摘要；
                # 保留短文本守卫仅为兼容未回填的旧库（summary 里可能残留旧重命名标题）
                # 角色安全（2026-09-23 P0-2）：摘要源自用户历史，属 untrusted
                # data——只进 AIMessage <historical_context> 数据块，不进
                # SystemMessage（SystemMessage 承载固定 policy 声明）。
                # import 必须无条件（L3 段也用 build_memory_context，
                # 放在 L2 条件分支内会在无摘要时 UnboundLocalError）
                from backend.context_budget.role_safety import (
                    build_historical_context,
                    build_memory_context,
                )
                # L2 数据块长度：L3 注入位置依赖它（顺序 §84：L2 摘要在前、
                # L3 记忆随后、再往后是最近对话）
                l2_block_len = 0
                if srow.summary and len(srow.summary) >= 30:
                    for _i, _m in enumerate(
                            build_historical_context(srow.summary)):
                        l1._messages.insert(_i, _m)
                    l2_block_len = 2
                    logger.info(f"[MemoryService] 注入 L2 会话摘要 (session={session_id}, {len(srow.summary)} 字)")

                # L3 → L1（独立数据库会话 + 显式降级：pgvector/检索异常
                # 只降级不阻断主聊天链 —— 主事务不被 L3 失败污染）
                # STOP D：candidate → SQL eligibility（scope/active/not expired）
                # → relevance gate → rank → merge → max-K → 安全数据上下文
                # （policy SystemMessage + <memory_context> AIMessage 数据块，
                # 记忆原文绝不进 SystemMessage）→ 仅注入条 mark_accessed。
                l3_started = time.perf_counter()
                # STOP G observability：memory.retrieve span 贯穿。无 active
                # trace 时 trace_collector 返回 noop span（软失败不阻断）；
                # span 属性只有 count/threshold 枚举——严禁写入记忆原文/
                # PII/租户标识（§七 trace 红线）。
                from backend.observability.tracer import trace_collector
                retrieve_span = trace_collector.start_span(
                    "memory.retrieve.async", name="长期记忆异步检索", type="retrieval")
                try:
                    async with AsyncSessionLocal() as l3_db:
                        l3_repo = MemoryRepository(l3_db)
                        retriever = HybridRetriever(l3_repo)
                        l3 = LongTermMemory(l3_repo)
                        # L3 语义 query：用当前用户问题检索长期记忆（此前误用 session_id，
                        # 召回与当前问题语义无关）；空 query 兜底回退 session_id 保持旧行为
                        l3_query = query or session_id
                        # type=embedding 而非 llm_call：向量化是 embedding
                        # 调用，不是 LLM 对话调用。标成 llm_call 会被
                        # trace.summary.llm_calls 与"LLM 调用明细"计入，
                        # 导致概览数字与真实 LLM 次数不一致。
                        embedding_span = trace_collector.start_span(
                            "memory.embedding_query", name="记忆检索向量化", type="embedding")
                        embedding_started = time.perf_counter()
                        emb = None
                        try:
                            emb = await asyncio.wait_for(
                                _embed_query_off_loop(
                                    l3.embedding, l3_query,
                                    user_id=user_id, tenant_id=tenant_id,
                                ),
                                timeout=float(os.getenv("MEMORY_L3_EMBED_TIMEOUT", "0.8")),
                            )
                        except (asyncio.TimeoutError, TimeoutError):
                            trace_collector.end_span(
                                embedding_span,
                                status="cancelled",
                                metrics={
                                    "elapsed_ms": round(
                                        (time.perf_counter() - embedding_started) * 1000, 1,
                                    ),
                                    "error_type": "TimeoutError",
                                },
                            )
                            logger.info("[MemoryService] L3 记忆向量化耗时超过 0.8s，快速降级跳过 L3")
                        except BaseException as exc:
                            trace_collector.end_span(
                                embedding_span,
                                status="cancelled" if isinstance(exc, asyncio.CancelledError) else "error",
                                metrics={
                                    "elapsed_ms": round(
                                        (time.perf_counter() - embedding_started) * 1000, 1,
                                    ),
                                    "error_type": type(exc).__name__,
                                },
                            )
                            raise
                        else:
                            trace_collector.end_span(
                                embedding_span,
                                metrics={"elapsed_ms": round(
                                    (time.perf_counter() - embedding_started) * 1000, 1,
                                )},
                            )

                        retrieved = []
                        if emb is not None:
                            candidates_span = trace_collector.start_span(
                                "memory.retrieve_candidates", name="记忆候选检索", type="retrieval")
                            candidates_started = time.perf_counter()
                            try:
                                retrieved = await retriever.retrieve(
                                    l3_query, emb, user_id, tenant_id=tenant_id,
                                    domain=domain, product=product,
                                )
                            except BaseException as exc:
                                trace_collector.end_span(
                                    candidates_span,
                                    status="cancelled" if isinstance(exc, asyncio.CancelledError) else "error",
                                    metrics={
                                        "elapsed_ms": round(
                                            (time.perf_counter() - candidates_started) * 1000, 1,
                                        ),
                                        "error_type": type(exc).__name__,
                                    },
                                )
                                raise
                            else:
                                trace_collector.end_span(
                                    candidates_span,
                                    metrics={
                                        "elapsed_ms": round(
                                            (time.perf_counter() - candidates_started) * 1000, 1,
                                        ),
                                        **dict(retriever.last_stage_counts),
                                    },
                                )
                    try:
                        trace_collector.end_span(
                            retrieve_span, metrics=dict(retriever.last_stage_counts))
                    except Exception:  # pragma: no cover - 观测面异常不外泄
                        pass
                    # 阶段计数随缓冲带回：span 由持有 ambient trace 的
                    # runner 侧创建（本协程跑在 memory 后台 loop，无 trace
                    # 上下文，此处创建的 span 是 noop）
                    l1.retrieval_stats = dict(retriever.last_stage_counts)
                    if retrieved:
                        records = [m.record for m in retrieved]
                        # 白名单字段（§34）：不带 tenant/user/UUID/embedding 分数/
                        # source_message_id——模型不需要内部标识
                        entries = [
                            {
                                "memory_type": r.memory_type,
                                "memory_key": r.memory_key or "",
                                "origin": r.origin,
                                "confidence": round(float(r.confidence_score), 2),
                                "content": r.content,
                            }
                            for r in records
                        ]
                        policy_msg, data_msg = build_memory_context(entries)[0:2]
                        # 顺序（§84）：紧跟 L2 摘要块（无摘要时在头部），
                        # 之后才是最近对话
                        _base = l2_block_len
                        l1._messages.insert(_base, policy_msg)
                        l1._messages.insert(_base + 1, data_msg)
                        # mark_accessed（§25/§26/§29）：只有真正注入的记忆才计访问，
                        # 独立短事务 + fail-open（失败不阻断主聊天，仅 metric+log）
                        try:
                            async with AsyncSessionLocal() as mark_db:
                                await MemoryRepository(mark_db).mark_accessed(
                                    [str(r.id) for r in records],
                                    tenant_id=tenant_id, user_id=user_id,
                                    product=product)
                                await mark_db.commit()
                            _metric_safe(memory_access_mark_total.inc)
                        except Exception as mark_exc:
                            _metric_safe(memory_access_mark_failure_total.inc)
                            logger.warning(
                                f"[MemoryService] mark_accessed 失败（fail-open）"
                                f"(session={session_id}): {mark_exc}")
                        logger.info(
                            f"[MemoryService] 注入 {len(records)} 条长期记忆 "
                            f"(session={session_id}, sources="
                            f"{[m.source for m in retrieved]})")
                    _metric_safe(
                        memory_retrieval_total.labels(
                            status="success", operation="retrieve").inc)
                except asyncio.CancelledError:
                    # MemoryManager 的同步桥接到时会取消该任务。确保 L3 span
                    # 收口并把取消传回 concurrent Future，避免 Trace 悬挂。
                    try:
                        trace_collector.end_span(
                            retrieve_span,
                            status="cancelled",
                            metrics={
                                "elapsed_ms": round(
                                    (time.perf_counter() - l3_started) * 1000, 1,
                                ),
                                "cancelled": True,
                            },
                        )
                    except Exception:  # pragma: no cover - 观测面异常不外泄
                        pass
                    raise
                except Exception as l3_exc:
                    # 降级：记录日志 + metric，主流程继续（不允许 L3 失败打挂聊天）
                    logger.error(
                        f"[MemoryService] L3 检索失败，降级继续 (session={session_id}): {l3_exc}")
                    try:
                        trace_collector.end_span(
                            retrieve_span, status="error",
                            metrics={"error": str(l3_exc)[:100]})
                    except Exception:  # pragma: no cover - 观测面异常不外泄
                        pass
                    _metric_safe(
                        memory_retrieval_total.labels(
                            status="degraded", operation="retrieve").inc)
                    _metric_safe(
                        memory_retrieval_failure_total.labels(
                            operation="retrieve").inc)
                    _metric_safe(
                        degradation_alerts_total.labels(
                            code="MEMORY_L3_RETRIEVAL_FAILED", level="warn").inc)
                finally:
                    try:
                        memory_retrieval_latency_seconds.labels(
                            operation="retrieve"
                        ).observe(time.perf_counter() - l3_started)
                    except Exception:  # pragma: no cover
                        pass

                # Token 预算裁剪（P3）：L1 条数上限（20 条）挡不住单条超长消息，
                # 注入摘要/长期记忆后按 token 整体裁剪，防止挤爆 LLM_CONTEXT_LENGTH
                # 动态预算（2026-09-22，ContextBudgetManager 统一管理）：
                # HISTORY_TOKEN_BUDGET 只是上限，实际预算 = input_budget
                # 减去 System 消息 / 当前问题 / previous_outputs 预留后按剩余
                # 空间动态收缩。只裁 active context，PG 原始消息不受影响。
                _system_tokens = sum(
                    count_message_tokens(m)
                    for m in l1._messages
                    if type(m).__name__ == "SystemMessage"
                )
                _history_budget = context_budget.history_budget(
                    system_tokens=_system_tokens,
                    current_query_tokens=count_tokens(query) if query else 0,
                    reserved_tokens=PREVIOUS_OUTPUTS_MAX_TOKENS,
                )
                _pre_trim = list(l1._messages)
                kept, dropped = trim_messages_to_budget(
                    l1._messages, _history_budget)
                if dropped:
                    l1._messages = kept
                    logger.info(
                        f"[MemoryService] 历史 token 预算裁剪: 丢弃 {dropped} 条旧消息 "
                        f"(budget={_history_budget}, 上限={HISTORY_TOKEN_BUDGET})")
                    # L2 观测闭环（2026-09-22 Phase 2）：metric + SSE context
                    # 事件。本协程跑在 MemoryManager 后台 loop 线程（无 sink），
                    # 事件经进程级缓冲由 runner flush 到 SSE。
                    try:
                        from backend.context_budget.metrics import (
                            emit_context_event,
                            record_compaction,
                        )
                        _before = sum(count_message_tokens(m) for m in _pre_trim)
                        _after = sum(count_message_tokens(m) for m in kept)
                        record_compaction(level="L2", action="history_trim",
                                          before_tokens=_before,
                                          after_tokens=_after)
                        emit_context_event(level="L2", action="history_trim",
                                           before_tokens=_before,
                                           after_tokens=_after,
                                           session_id=session_id,
                                           event_scope=event_scope)
                    except Exception:
                        logger.debug("L2 观测留痕失败", exc_info=True)

                await db_session.commit()
                return l1
            except Exception as e:
                await db_session.rollback()
                logger.error(f"[MemoryService] start_session 失败: {e}")
                raise

    async def record_failed_attempt(
        self, session_id: str, *, user_id: str, tenant_id: str, product: str,
        request_id: str, trace_id: str, error_code: str,
    ) -> None:
        if product != "agent":
            return
        from backend.memory.failure_history import add_failure
        from backend.memory.keying import normalize_tenant_id
        from backend.memory.models.session import ChatSession

        user_id, tenant_id, product = _resolve_memory_identity(user_id, tenant_id, product)
        if product != "agent" or not user_id:
            return
        tenant_id = normalize_tenant_id(tenant_id)
        async with AsyncSessionLocal() as db:
            result = await db.execute(select(
                ChatSession.id, ChatSession.failed_attempt_history,
            ).where(
                ChatSession.session_id == session_id,
                ChatSession.product == product,
                ChatSession.tenant_id == tenant_id,
                ChatSession.user_id == user_id,
            ).with_for_update())
            row = result.one_or_none()
            # Never create or revive a deleted/mismatched session on a late error.
            if row is None:
                return
            history = add_failure(row.failed_attempt_history, request_id, trace_id, error_code)
            if history is None:
                return
            await db.execute(update(ChatSession).where(
                ChatSession.id == row.id,
            ).values(failed_attempt_history=history))
            await db.commit()

    async def end_turn(self, session_id: str, question: str, answer: str,
                       user_id: str = "default", tenant_id: str = "",
                       idempotency_key: str = "", product: str = "",
                       trace_id: str = "",
                       answer_metadata: dict | None = None) -> None:
        # L2 消息、请求收据与 L3 outbox 在同一事务提交；source id 来自本轮用户消息。
        from backend.memory.models.memory import (
            MemoryExtractionJob,
            MemoryTurnReceipt,
        )
        from backend.memory.models.session import ChatMessage
        from backend.memory.keying import normalize_tenant_id

        user_id, tenant_id, product = _resolve_memory_identity(
            user_id, tenant_id, product)
        tenant_id = normalize_tenant_id(tenant_id)
        idempotency_key = (idempotency_key or "").strip()
        key_hash = (
            hashlib.sha256(idempotency_key.encode("utf-8")).hexdigest()
            if idempotency_key else ""
        )
        question_hash = hashlib.sha256(question.encode("utf-8")).hexdigest()
        job_id: str | None = None
        async with AsyncSessionLocal() as db_session:
            try:
                srepo = SessionRepository(db_session)

                # Ensure chat_sessions row exists (may not if start_session was never called)
                # STOP C（C4 属主隔离）：与 start_session 同口径派生隔离键
                try:
                    await srepo.get_or_create(session_id, user_id, tenant_id,
                                              product=product)
                except SessionOwnerMismatch:
                    session_id = await self._scoped_session_id_for_owner(
                        srepo, session_id, user_id, tenant_id,
                        product=product,
                    )
                    await srepo.get_or_create(session_id, user_id, tenant_id,
                                              product=product)

                receipt = None
                if key_hash:
                    # 对相同逻辑轮次串行化查询与写入；唯一约束是跨进程的最终防线。
                    lock_scope = json.dumps(
                        [tenant_id, user_id, session_id, key_hash],
                        ensure_ascii=False, separators=(",", ":"),
                    )
                    await db_session.execute(
                        text("SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
                        {"lock_key": f"memory-turn:{lock_scope}"},
                    )
                    receipt_result = await db_session.execute(
                        select(MemoryTurnReceipt).where(
                            MemoryTurnReceipt.tenant_id == tenant_id,
                            MemoryTurnReceipt.user_id == user_id,
                            MemoryTurnReceipt.session_id == session_id,
                            MemoryTurnReceipt.idempotency_key_hash == key_hash,
                        )
                    )
                    receipt = receipt_result.scalar_one_or_none()

                if receipt is not None:
                    if receipt.question_hash != question_hash:
                        raise MemoryTurnIdempotencyConflict(
                            "幂等键已绑定到另一条用户问题"
                        )
                    q_msg = await db_session.get(ChatMessage, receipt.user_message_id)
                    a_msg = await db_session.get(
                        ChatMessage, receipt.assistant_message_id,
                    )
                    if (q_msg is None or a_msg is None
                            or q_msg.session_id != session_id
                            or a_msg.session_id != session_id
                            or q_msg.role != "user" or a_msg.role != "assistant"):
                        raise RuntimeError("记忆轮次收据引用的消息不完整")
                else:
                    # 不允许后台任务回查“最新用户消息”；并发 turn 必须绑定本轮 ID。
                    save_turn_kwargs = {"product": product}
                    if answer_metadata:
                        save_turn_kwargs["assistant_metadata"] = answer_metadata
                    q_msg, a_msg = await srepo.save_turn(
                        session_id, question, answer, **save_turn_kwargs)
                    if key_hash and q_msg.id is not None and a_msg.id is not None:
                        db_session.add(MemoryTurnReceipt(
                            tenant_id=tenant_id,
                            product=product,
                            user_id=user_id,
                            session_id=session_id,
                            idempotency_key_hash=key_hash,
                            question_hash=question_hash,
                            user_message_id=q_msg.id,
                            assistant_message_id=a_msg.id,
                        ))
                        await db_session.flush()

                if q_msg is not None and q_msg.id is not None:
                    job = None
                    if receipt is not None:
                        job_result = await db_session.execute(
                            select(MemoryExtractionJob).where(
                                MemoryExtractionJob.tenant_id == tenant_id,
                                MemoryExtractionJob.product == product,
                                MemoryExtractionJob.user_id == user_id,
                                MemoryExtractionJob.source_message_id == q_msg.id,
                            )
                        )
                        job = job_result.scalar_one_or_none()
                    if job is None:
                        job = MemoryExtractionJob(
                            tenant_id=tenant_id,
                            product=product,
                            user_id=user_id,
                            session_id=session_id,
                            source_message_id=q_msg.id,
                            assistant_message_id=a_msg.id if a_msg is not None else None,
                            status="PENDING",
                            # D9：来源请求 trace，记忆条目可回溯产生它的对话
                            source_trace_id=(trace_id or "").strip() or None,
                        )
                        db_session.add(job)
                        await db_session.flush()
                    if job.status == "PENDING":
                        job_id = str(job.id)

                await db_session.commit()
            except MemoryTurnIdempotencyConflict:
                await db_session.rollback()
                raise
            except Exception as e:
                await db_session.rollback()
                logger.error(f"[MemoryService] end_turn 失败: {e}")

        # L2 摘要后台化（STOP E E2/E8）：摘要触发的 LLM 调用（秒级）不得在
        # 请求关闭路径同步等待——稳态长会话会把每次流关闭阻塞至多 5s
        # （MemoryManager._MEMORY_TIMEOUT），超时还会误报 memory_op_failed。
        # save_turn 已提交，摘要读独立会话；失败安全回退（旧摘要保留）。
        # 持引用防 GC 静默丢摘要任务（ensure_future 仅弱引用）。
        from backend.infra.async_utils import spawn_background_task

        spawn_background_task(
            self._summarize_if_needed(session_id, product=product),
            name=f"l2-summary-{session_id}",
        )

        # Broker 只收到 job UUID；投递失败留给 durable recovery 扫描器恢复。
        if job_id:
            async def dispatch_committed_job():
                try:
                    from backend.tasks.memory_extraction_tasks import dispatch_memory_extraction

                    await dispatch_memory_extraction(job_id)
                except Exception as exc:  # 已提交的 outbox 保证稍后可恢复
                    logger.warning(
                        "[MemoryService] L3 任务投递失败，将由扫描器恢复 (job=%s, error=%s)",
                        job_id, type(exc).__name__,
                    )

            spawn_background_task(dispatch_committed_job(),
                                  name=f"l3-dispatch-{job_id}")

    async def _summarize_if_needed(self, session_id: str,
                                   product: str = "agent") -> None:
        """L2 摘要后台任务（STOP E）。

        触发（既有口径不变）：message_count >= SESSION_MAX_MESSAGES（条数制）。
        滞后门（E2 新增）：水位线之后可摘要增量 >=
        CONTEXT_L2_SUMMARY_MIN_DELTA_MESSAGES 才调 LLM——条数制触发在稳态
        （每轮 +2 条）下每轮都成立，增量又恰好达到 L5 的 MIN_DELTA=2，
        原实现稳态每轮一次摘要 LLM 调用（每轮重复 summary）。

        失败安全回退：任何异常仅 metric+log，旧摘要与水位线保留，
        绝不影响主聊天链（E-I8）。
        """
        try:
            async with AsyncSessionLocal() as db_session:
                try:
                    srepo = SessionRepository(db_session)
                    from backend.config import (
                        CONTEXT_L2_SUMMARY_TRIGGER_TOKENS,
                        CONTEXT_L2_SUMMARY_MIN_DELTA_MESSAGES,
                        CONTEXT_L4_KEEP_RECENT_TURNS,
                        CONTEXT_L5_MAX_DELTA_MESSAGES,
                        SESSION_MAX_MESSAGES,
                    )
                    state = await srepo.get_summary_state(
                        session_id, product=product)
                    through = int(state.get("through_id") or 0)
                    boundary = await srepo.summarizable_before_id(
                        session_id, CONTEXT_L4_KEEP_RECENT_TURNS,
                        product=product)
                    if not boundary or boundary <= through:
                        return
                    rows = await srepo.load_messages_since(
                        session_id, through, boundary,
                        limit=CONTEXT_L5_MAX_DELTA_MESSAGES,
                        product=product)
                    if not rows:
                        return

                    # L2 以模型感知 Token 数作为主触发条件；消息数仍为历史
                    # 长度硬上限。达到 Token 线的长消息增量可绕过小批量门。
                    from backend.memory.message_codec import restore_message
                    delta_tokens = sum(
                        count_message_tokens(restore_message(row))
                        for row in rows
                    )
                    token_triggered = (
                        CONTEXT_L2_SUMMARY_TRIGGER_TOKENS > 0
                        and delta_tokens >= CONTEXT_L2_SUMMARY_TRIGGER_TOKENS
                    )
                    message_cap_reached = await srepo.needs_summarization(
                        session_id, max_messages=SESSION_MAX_MESSAGES,
                        product=product,
                    )
                    if not token_triggered and not message_cap_reached:
                        return
                    if (not token_triggered
                            and len(rows) < CONTEXT_L2_SUMMARY_MIN_DELTA_MESSAGES):
                        return  # 小增量攒批；达到 Token 线时无需等满消息数
                    l2 = await SessionMemory.create(
                        session_id, srepo, product=product)
                    summary = await l2.summarize()
                    if summary is None:
                        # 摘要失败：保留旧摘要并留痕（静默丢失上下文最难排查）
                        try:
                            from backend.observability.metrics import degradation_alerts_total
                            degradation_alerts_total.labels(
                                code="memory_summary_failed", level="warn",
                            ).inc()
                        except Exception:
                            pass
                    elif not getattr(l2, "summary_persisted", False):
                        # 仅 fallback 全量路径需要二次落库（STOP B 2026-10-01）：
                        # 增量路径已随水位线 CAS 原子落库，这里的非 CAS
                        # update_summary 只写正文，并发下会让摘要正文与
                        # 水位线错配——禁止对已持久化结果重复写
                        await srepo.update_summary(session_id, summary)
                    await db_session.commit()
                except Exception as e:
                    await db_session.rollback()
                    logger.error(
                        f"[MemoryService] L2 摘要失败（后台，旧摘要保留）"
                        f"(session={session_id}): {e}")
                    _metric_safe(degradation_alerts_total.labels(
                        code="memory_summary_failed", level="warn").inc())
        except Exception as e:
            # 会话工厂/连接层失败：与 L3 同级降级，不允许反噬主链
            logger.error(
                f"[MemoryService] L2 摘要任务无法打开会话 (session={session_id}): {e}")

    # ============================================================
    # Retrieval
    # ============================================================

    async def search(self, query: str, session_id: str, user_id: str = "default",
                     top_k: int = 5, tenant_id: str = "",
                     domain: str | None = None, product: str = "",
                     ) -> list[MemoryFact]:
        from backend.memory.keying import normalize_memory_domain, normalize_tenant_id
        user_id, tenant_id, product = _resolve_memory_identity(
            user_id, tenant_id, product)
        domain = normalize_memory_domain(domain)
        async with AsyncSessionLocal() as db_session:
            try:
                mrepo = MemoryRepository(db_session)
                l3 = LongTermMemory(mrepo)
                retriever = HybridRetriever(mrepo)
                emb = await _embed_query_off_loop(
                    l3.embedding, query,
                    user_id=user_id, tenant_id=tenant_id,
                )
                # 工具显式搜索（§70/§71）：宽松 gate（enforce_gate=False），
                # 但 SQL eligibility（scope/active/not expired）同样生效；
                # 仅真正返回给 Agent 的记忆 mark_accessed（§31，带 scope）
                retrieved = await retriever.retrieve(query, emb, user_id, top_k=top_k,
                                                     tenant_id=tenant_id,
                                                     domain=domain,
                                                     enforce_gate=False,
                                                     product=product)
                records = [m.record for m in retrieved]

                if records:
                    await mrepo.mark_accessed([str(r.id) for r in records],
                                              tenant_id=tenant_id, user_id=user_id,
                                              product=product)
                    await db_session.commit()

                return [
                    MemoryFact(
                        fact_type=r.memory_type,
                        content=r.content,
                        session_id=r.session_id,
                        created_at=str(r.created_at),
                        importance_score=r.importance_score,
                        memory_key=r.memory_key,
                        structured_value=r.structured_value,
                        memory_id=str(r.id),
                    )
                    for r in records
                ]
            except Exception as e:
                await db_session.rollback()
                logger.error(f"[MemoryService] search 失败: {e}")
                return []

    # ============================================================
    # Async store pipeline (background)
    # ============================================================

    async def store(self, question: str, answer: str, session_id: str, user_id: str = "default",
                    source_message_id: int | None = None, tenant_id: str = "",
                    job_id: str | None = None, job_attempt: int | None = None,
                    product: str = "") -> dict:
        """后台管线: extract → evidence gate → PII → classify → score → conflict resolution → write

        provenance 契约（STOP B）：
          - origin 由本方法强制赋值 inferred（写入通道决定，不信任模型输出）
          - source_message_id 由 end_turn 在 save_turn 时确定后透传，
            本方法禁止回查"最新用户消息"（并发 turn 会串轮）
        版本管理契约（STOP C）：
          - keyed 事实走 conflict 裁决（同 key 同值 reaffirm / 新值 supersede
            或 explicit-blocked）；unkeyed 走语义去重（只判 duplicate）
          - 首建竞态由 partial unique index 兜底，IntegrityError rollback
            后独立事务重试一次（有界，§40）
        注意：本协程运行在 MemoryManager 的后台 event loop 上，
        LLM 同步调用（提取/分类）必须放到线程池，否则会阻塞整个 loop，
        导致同期其他记忆操作（会话持久化等）超时降级。
        """
        from uuid import UUID

        from backend.memory.keying import normalize_tenant_id
        from backend.memory.models.memory import MemoryExtractionJob

        job_uuid = UUID(str(job_id)) if job_id is not None else None
        user_id, tenant_id, product = _resolve_memory_identity(
            user_id, tenant_id, product)
        async with AsyncSessionLocal() as db_session:
            write_started = time.perf_counter()
            try:
                mrepo = MemoryRepository(db_session)
                l3 = LongTermMemory(mrepo)

                # 1. Extract（LLM 同步调用 → 线程池）；rejections = 证据防线拒绝原因
                facts, rejections = await asyncio.to_thread(l3.extract_facts, question, answer)
                for reason in rejections:
                    _metric_safe(memory_extraction_rejected_total.labels(reason=reason).inc)
                if not facts:
                    extraction_failed = "error" in rejections
                    return {
                        "status": "failed" if extraction_failed else "succeeded",
                        "error_code": "EXTRACTION_ERROR" if extraction_failed else None,
                        "facts": 0,
                        "stored": 0,
                    }

                stored = 0
                for fact in facts:
                    if job_uuid and job_attempt is not None:
                        lease = await db_session.execute(select(MemoryExtractionJob.id).where(
                            MemoryExtractionJob.id == job_uuid,
                            MemoryExtractionJob.status == "RUNNING",
                            MemoryExtractionJob.attempts == job_attempt,
                        ))
                        if lease.scalar_one_or_none() is None:
                            await db_session.rollback()
                            return {"status": "cancelled", "facts": len(facts), "stored": stored}
                    # 2. Provenance 强制赋值（代码层，非模型层）
                    fact.origin = MEMORY_ORIGIN_INFERRED
                    fact.source_message_id = source_message_id
                    fact.session_id = session_id
                    _metric_safe(memory_extraction_candidate_total.inc)
                    # 3. Classify（可能触发 LLM 同步调用 → 线程池）
                    verdict = await asyncio.to_thread(
                        self._get_trigger().classify, fact.content, fact.fact_type
                    )
                    if verdict == "IGNORE":
                        _metric_safe(memory_extraction_rejected_total.labels(reason="not_worthy").inc)
                        continue
                    # 4. Score
                    fact.importance_score = self._get_importance().score(fact.fact_type, fact.content)
                    if not self._get_importance().should_store(fact.importance_score):
                        _metric_safe(memory_extraction_rejected_total.labels(reason="low_importance").inc)
                        continue
                    if job_uuid and job_attempt is not None:
                        lease = await db_session.execute(select(MemoryExtractionJob.id).where(
                            MemoryExtractionJob.id == job_uuid,
                            MemoryExtractionJob.status == "RUNNING",
                            MemoryExtractionJob.attempts == job_attempt,
                        ))
                        if lease.scalar_one_or_none() is None:
                            await db_session.rollback()
                            return {"status": "cancelled", "facts": len(facts), "stored": stored}
                    # 5. Conflict resolution + write（per-fact 事务：一个 fact 失败不丢同批其他）
                    try:
                        result = await l3.store_with_resolution(
                            fact, user_id, session_id, tenant_id, product=product)
                        await db_session.commit()
                    except IntegrityError:
                        # 同 key 首建竞态：unique index 兜底 → rollback 后独立事务重试一次
                        await db_session.rollback()
                        logger.info("[MemoryService] keyed 首建竞态，重试一次 "
                                    f"(user={user_id}, key 已由并发事务创建)")
                        async with AsyncSessionLocal() as retry_db:
                            retry_l3 = LongTermMemory(MemoryRepository(retry_db))
                            result = await retry_l3.store_with_resolution(
                                fact, user_id, session_id, tenant_id,
                                product=product)
                            await retry_db.commit()
                    _metric_safe(memory_store_outcome_total.labels(
                        outcome=result.outcome.value).inc)
                    if result.outcome.value == "SUPERSEDED":
                        _metric_safe(memory_supersede_total.inc)
                        _metric_safe(memory_conflict_total.inc)
                    elif result.outcome.value == "CONFLICT_BLOCKED_EXPLICIT":
                        _metric_safe(memory_conflict_total.inc)
                        logger.info(
                            "[MemoryService] inferred 与 active explicit 冲突被阻断 "
                            f"(user={user_id}, source_message_id={source_message_id})")
                    if result.stored:
                        stored += 1
                        _metric_safe(memory_inferred_total.inc)
                    else:
                        rejection_reason = (
                            "deleted" if result.outcome.value == "BLOCKED_BY_DELETE"
                            else "stale" if result.outcome.value == "BLOCKED_STALE_EVENT"
                            else "duplicate"
                        )
                        _metric_safe(memory_extraction_rejected_total.labels(
                            reason=rejection_reason).inc)

                if stored:
                    logger.info(
                        f"[MemoryService] 后台写入 {stored}/{len(facts)} 条记忆 "
                        f"(origin=inferred, source_message_id={source_message_id}, "
                        f"rejected={len(rejections)})")
                _metric_safe(
                    memory_retrieval_total.labels(
                        status="success", operation="write").inc)
                return {"status": "succeeded", "facts": len(facts), "stored": stored}
            except Exception as e:
                await db_session.rollback()
                logger.error(f"[MemoryService] store 失败: {e}")
                _metric_safe(
                    memory_retrieval_total.labels(
                        status="failure", operation="write").inc)
                _metric_safe(
                    memory_retrieval_failure_total.labels(
                        operation="write").inc)
                _metric_safe(
                    memory_extraction_rejected_total.labels(reason="error").inc)
                return {"status": "failed", "error_code": "STORE_ERROR"}
            finally:
                try:
                    memory_retrieval_latency_seconds.labels(
                        operation="write"
                    ).observe(time.perf_counter() - write_started)
                except Exception:  # pragma: no cover
                    pass

    # ============================================================
    # Maintenance
    # ============================================================

    async def update(self, record_id: str, **fields) -> bool:
        async with AsyncSessionLocal() as db_session:
            try:
                mrepo = MemoryRepository(db_session)
                result = await mrepo.update_fields(record_id, **fields)
                await db_session.commit()
                return result
            except Exception as e:
                await db_session.rollback()
                logger.error(f"[MemoryService] update 失败: {e}")
                return False

    async def archive(self, record_id: str) -> bool:
        return await self.update(record_id, is_active=False)

    async def save_messages(
        self, session_id: str, messages: list[dict], user_id: str = "default",
        tenant_id: str = "", product: str = "",
    ) -> dict:
        """批量保存会话消息（供 chat API 调用）。"""
        from backend.memory.keying import normalize_tenant_id

        user_id, tenant_id, product = _resolve_memory_identity(
            user_id, tenant_id, product)
        tenant_id = normalize_tenant_id(tenant_id)
        if not session_id or not messages:
            return {"saved": 0}
        saved = 0
        try:
            async with AsyncSessionLocal() as db:
                repo = SessionRepository(db)
                # STOP C（C4 属主隔离）：与 start/end_turn 同口径
                try:
                    await repo.get_or_create(session_id, user_id, tenant_id,
                                             product=product)
                except SessionOwnerMismatch:
                    session_id = await self._scoped_session_id_for_owner(
                        repo, session_id, user_id, tenant_id,
                        product=product,
                    )
                    await repo.get_or_create(session_id, user_id, tenant_id,
                                             product=product)
                for m in messages:
                    await repo.save_message(
                        session_id, m.get("role", "user"),
                        m.get("content", ""), product=product)
                    saved += 1
                await db.commit()
        except Exception as e:
            logger.error(f"[MemoryService] save_messages 失败: {e}")
        return {"saved": saved}

    async def replace_session_messages(
        self, session_id: str, messages: list[dict[str, str]],
        user_id: str = "default", tenant_id: str | None = None,
        product: str = "",
    ) -> dict:
        """以单事务替换会话快照，供客户端按轮同步时保持幂等。"""
        if tenant_id is not None:
            from backend.memory.keying import normalize_tenant_id

            user_id, tenant_id, product = _resolve_memory_identity(
                user_id, tenant_id, product)
            tenant_id = normalize_tenant_id(tenant_id)
        else:
            _, _, product = _resolve_memory_identity(user_id, "", product)
        if not session_id or len(session_id) > 128:
            return {"saved": 0, "error": "会话标识无效"}
        try:
            async with AsyncSessionLocal() as db_session:
                repo = SessionRepository(db_session)
                try:
                    await repo.get_or_create(
                        session_id, user_id, tenant_id, product=product,
                    )
                except SessionOwnerMismatch:
                    await db_session.rollback()
                    return {"saved": 0, "error": "会话不存在"}
                saved = await repo.replace_messages(
                    session_id, messages, product=product)
                await db_session.commit()
                return {"saved": len(saved)}
        except Exception as e:
            logger.error(f"[MemoryService] replace_session_messages 失败: {e}")
            return {"saved": 0, "error": str(e)}


    @staticmethod
    def _scoped_session_id(
        session_id: str, user_id: str, tenant_id: str = "default",
        product: str = "agent",
    ) -> str:
        """跨用户/租户/产品收养拦截后的稳定隔离键，且不超过数据库列宽。"""
        import hashlib

        # 派生哈希保持升级前形态（不掺 product，评审修复 2026-11-10）：注释
        # 曾宣称"legacy 形态保持不带 product 不失联"，第 1 期实现却把 product
        # 掺入 digest——升级前已派生隔离会话的用户升级后同场景会派生出不同
        # 键，旧隔离会话从上下文失联。产品隔离由 uq_chat_sessions_product_session
        # 复合唯一键 + 消息读写按 (product, session_id) 过滤承担，派生键同串
        # 时两产品各建各的行，互不可见（test_l2_sessions_isolated_by_product）。
        if tenant_id == "default":
            digest = hashlib.sha1(str(user_id).encode("utf-8")).hexdigest()[:8]
            legacy = f"{session_id}::u:{digest}"
            if len(legacy) <= 128:
                return legacy
            digest = hashlib.sha1(
                f"{session_id}\0{user_id}".encode("utf-8")
            ).hexdigest()[:24]
            return f"{session_id[:100]}::u:{digest}"

        digest = hashlib.sha256(
            f"{session_id}\0{tenant_id}\0{user_id}".encode("utf-8")
        ).hexdigest()[:32]
        return f"{session_id[:92]}::t:{digest}"

    async def _scoped_session_id_for_owner(
        self, repo: SessionRepository, session_id: str,
        user_id: str, tenant_id: str, product: str = "agent",
    ) -> str:
        """复用归属可证明的旧 user-only 键，否则生成 tenant/user 新键。"""
        tenant_scoped = self._scoped_session_id(
            session_id, user_id, tenant_id, product=product)
        if tenant_id != "default":
            # C4 已上线过 user-only 派生键。仅当数据库中的真实 owner tuple
            # 与当前请求完全相同才复用；同 user 的其他租户仍转到新键。
            legacy = self._scoped_session_id(
                session_id, user_id, "default", product=product)
            if await repo.get_owner(legacy, product=product) == (
                    tenant_id, product, user_id):
                return legacy
        return tenant_scoped

    async def run_decay(self) -> dict:
        async with AsyncSessionLocal() as db_session:
            mrepo = MemoryRepository(db_session)
            decay = MemoryDecayService(mrepo)
            result = await decay.run()
            await db_session.commit()
            return result

    # ============================================================
    # Session CRUD（供 API 路由使用）
    # ============================================================

    @staticmethod
    async def _check_owner(
        repo, session_id: str, user_id: str | None,
        tenant_id: str | None = None, product: str = "agent",
    ) -> str | None:
        """路由面属主校验：检查已提供的用户/租户/产品，失败统一返回 404。

        返回 None 表示校验通过（user_id=None 为内部调用方直通）。tenant_id
        为空仅供把租户编码进 user_id 的内部适配器兼容使用；公开 API 必须传入
        服务端身份中的 tenant_id。
        404 而非 403：不向调用方泄露 session_id 是否真实存在。
        """
        if user_id is None:
            return None
        from backend.memory.keying import normalize_product

        product = normalize_product(product)
        owner = await repo.get_owner(session_id, product=product)
        if (owner is None or owner[2] != user_id
                or (tenant_id is not None and owner[0] != tenant_id)):
            return "会话不存在"
        return None

    async def list_sessions(self, user_id: str = "default",
                            limit: int = 50, before: str | None = None,
                            before_session_id: str | None = None,
                            tenant_id: str = "", product: str = "",
                            ) -> dict:
        """列出用户所有会话（支持分页）。

        Args:
            limit: 单次返回上限（50 / 100 / 200 等）
            before: 游标分页时间戳
            before_session_id: 时间相同时用于稳定分页的会话 ID
        """
        from backend.memory.keying import normalize_tenant_id

        user_id, tenant_id, product = _resolve_memory_identity(
            user_id, tenant_id, product)
        tenant_id = normalize_tenant_id(tenant_id)
        async with AsyncSessionLocal() as db_session:
            try:
                repo = SessionRepository(db_session)
                safe_limit = max(1, min(int(limit), 200))
                sessions = await repo.list_all(
                    user_id=user_id,
                    tenant_id=tenant_id,
                    limit=safe_limit + 1,
                    before=before,
                    before_session_id=before_session_id,
                    product=product,
                )
                has_more = len(sessions) > safe_limit
                sessions = sessions[:safe_limit]
                # 第一页返回精确总数供旧调用方使用；后续页避免重复 COUNT。
                # 是否有下一页由 limit + 1 的前瞻查询判断。
                total: int | None = None
                if before is None:
                    total = await repo.count_sessions(
                        user_id=user_id, tenant_id=tenant_id,
                        product=product,
                    )
                await db_session.commit()
                return {
                    "sessions": sessions,
                    "total": total if total is not None else len(sessions),
                    "has_more": has_more,
                }
            except Exception as e:
                await db_session.rollback()
                logger.error(f"[MemoryService] list_sessions 失败: {e}")
                return {"sessions": [], "total": 0, "error": str(e)}

    async def get_profile(self, user_id: str, tenant_id: str = "",
                          limit: int = 50, product: str = "") -> dict:
        """用户画像：全部 eligible active 长期记忆（设置页只读展示）。

        与 Agent 检索（search_hybrid）走同一 eligibility 口径（is_active +
        (tenant, user) 双维度 + 未过期），但不做语义召回、不更新 access_count
        ——展示读不得污染召回排序的 recency 信号。
        """
        user_id, tenant_id, product = _resolve_memory_identity(
            user_id, tenant_id, product)
        async with AsyncSessionLocal() as db_session:
            try:
                repo = MemoryRepository(db_session)
                all_records = await repo.list_active_profile(
                    user_id=user_id, tenant_id=tenant_id, limit=None,
                    product=product,
                )
                from backend.memory.profile import build_profile_projection

                safe_limit = max(1, min(int(limit), 200))
                records = all_records[:safe_limit]
                await db_session.commit()
                return {
                    "records": [
                        {
                            "id": str(r.id),
                            "memory_type": r.memory_type,
                            "content": r.content,
                            "memory_key": r.memory_key,
                            "structured_value": r.structured_value,
                            "scope": r.scope,
                            "domain": r.domain,
                            "version": int(r.version or 1),
                            "origin": r.origin,
                            "verification_status": r.verification_status,
                            "importance_score": float(r.importance_score or 0),
                            "confidence_score": float(r.confidence_score or 0),
                            "created_at": r.created_at.isoformat() if r.created_at else None,
                            "last_access_at": (
                                r.last_access_at.isoformat() if r.last_access_at else None
                            ),
                        }
                        for r in records
                    ],
                    "total": len(all_records),
                    "has_more": len(all_records) > len(records),
                    "profile": build_profile_projection(all_records),
                }
            except Exception as e:
                await db_session.rollback()
                logger.error(f"[MemoryService] get_profile 失败: {e}")
                return {"records": [], "total": 0, "error": str(e)}

    async def get_pending_profile(self, user_id: str, tenant_id: str = "",
                                  limit: int = 100, product: str = "",
                                  ) -> dict:
        """返回需用户确认的自动推断候选；不将候选混入有效画像。"""
        user_id, tenant_id, product = _resolve_memory_identity(
            user_id, tenant_id, product)
        async with AsyncSessionLocal() as db_session:
            try:
                records = await MemoryRepository(db_session).list_pending_profile(
                    user_id=user_id, tenant_id=tenant_id, limit=limit,
                    product=product,
                )
                await db_session.commit()
                return {
                    "records": [{
                        "id": str(r.id),
                        "memory_type": r.memory_type,
                        "content": r.content,
                        "memory_key": r.memory_key,
                        "structured_value": r.structured_value,
                        "domain": r.domain,
                        "version": int(r.version or 1),
                        "verification_status": r.verification_status,
                        "created_at": r.created_at.isoformat() if r.created_at else None,
                    } for r in records],
                    "total": len(records),
                }
            except Exception as e:
                await db_session.rollback()
                logger.error("[MemoryService] get_pending_profile 失败: %s", e)
                return {"records": [], "total": 0, "error": str(e)}

    async def list_extraction_jobs(
        self, session_id: str, user_id: str, tenant_id: str = "",
        limit: int = 100, product: str = "",
    ) -> dict:
        """返回会话内 L3 提取状态，不返回对话正文或异常原文。"""
        from backend.memory.keying import normalize_tenant_id
        from backend.memory.models.memory import MemoryExtractionJob

        user_id, tenant_id, product = _resolve_memory_identity(
            user_id, tenant_id, product)
        tenant_id = normalize_tenant_id(tenant_id)
        async with AsyncSessionLocal() as db_session:
            try:
                denied = await self._check_owner(
                    SessionRepository(db_session), session_id, user_id,
                    tenant_id, product=product,
                )
                if denied:
                    return {"jobs": [], "total": 0, "error": denied}
                filters = (
                    MemoryExtractionJob.tenant_id == tenant_id,
                    MemoryExtractionJob.product == product,
                    MemoryExtractionJob.user_id == user_id,
                    MemoryExtractionJob.session_id == session_id,
                )
                safe_limit = max(1, min(int(limit), 200))
                rows = (await db_session.execute(
                    select(MemoryExtractionJob)
                    .where(*filters)
                    .order_by(MemoryExtractionJob.created_at.desc())
                    .limit(safe_limit)
                )).scalars().all()
                count = await db_session.scalar(
                    select(func.count()).select_from(MemoryExtractionJob).where(*filters)
                )
                total = int(count or 0)
                await db_session.commit()
                return {
                    "jobs": [{
                        "job_id": str(row.id),
                        "status": row.status.lower(),
                        "attempts": row.attempts,
                        "error_code": row.last_error_code,
                        "created_at": row.created_at.isoformat() if row.created_at else None,
                        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
                    } for row in rows],
                    "total": total,
                    "has_more": total > len(rows),
                }
            except Exception as e:
                await db_session.rollback()
                logger.error("[MemoryService] list_extraction_jobs 失败: %s", e)
                return {"jobs": [], "total": 0, "error": str(e)}

    async def verify_profile_memory(
        self, user_id: str, tenant_id: str, memory_id: str,
        product: str = "",
    ) -> dict:
        """用户明确确认候选后才允许其进入检索和画像。"""
        user_id, tenant_id, product = _resolve_memory_identity(
            user_id, tenant_id, product)
        async with AsyncSessionLocal() as db_session:
            try:
                changed = await MemoryRepository(db_session).verify_pending_memory(
                    user_id=user_id, tenant_id=tenant_id, record_id=memory_id,
                    product=product,
                )
                if not changed:
                    await db_session.rollback()
                    return {"ok": False, "error": "记忆不存在"}
                await db_session.commit()
                return {"ok": True, "memory_id": memory_id,
                        "verification_status": "verified"}
            except Exception as e:
                await db_session.rollback()
                logger.error("[MemoryService] verify_profile_memory 失败: %s", e)
                return {"ok": False, "error": str(e)}

    async def delete_profile_memory(
        self, user_id: str, tenant_id: str = "", *,
        memory_id: str | None = None, memory_key: str | None = None,
        product: str = "",
    ) -> dict:
        """删除当前用户的长期记忆；正文/向量物理清除，最小 tombstone 防旧任务复活。"""
        from backend.memory.keying import normalize_tenant_id

        user_id, tenant_id, product = _resolve_memory_identity(
            user_id, tenant_id, product)
        tenant_id = normalize_tenant_id(tenant_id)
        async with AsyncSessionLocal() as db_session:
            try:
                result = await MemoryRepository(db_session).delete_profile_memory(
                    user_id=user_id,
                    tenant_id=tenant_id,
                    record_id=memory_id,
                    memory_key=memory_key,
                    product=product,
                )
                if result is None:
                    await db_session.rollback()
                    return {"ok": False, "error": "记忆不存在"}
                await db_session.commit()
                return {"ok": True, **result}
            except Exception as e:
                await db_session.rollback()
                logger.error("[MemoryService] delete_profile_memory 失败: %s", e)
                return {"ok": False, "error": str(e)}

    async def get_session_messages(
        self, session_id: str, user_id: str | None = None,
        tenant_id: str | None = None, product: str = "",
        *, include_failed_attempts: bool = False,
    ) -> dict:
        """获取会话消息列表。"""
        _, tenant_id, product = _resolve_memory_identity(
            user_id or "default", tenant_id or "", product)
        if tenant_id is not None:
            from backend.memory.keying import normalize_tenant_id

            tenant_id = normalize_tenant_id(tenant_id)
        async with AsyncSessionLocal() as db_session:
            try:
                repo = SessionRepository(db_session)
                denied = await self._check_owner(
                    repo, session_id, user_id, tenant_id,
                    product=product,
                )
                if denied:
                    return {"session_id": session_id, "messages": [], "error": denied}
                msgs = await repo.load_messages(session_id, product=product)
                payload = [_history_message_payload(message) for message in msgs]
                if include_failed_attempts and product == "agent" and user_id and tenant_id:
                    from backend.memory.failure_history import history_time_key, public_failures
                    from backend.memory.models.session import ChatSession

                    result = await db_session.execute(select(ChatSession.failed_attempt_history).where(
                        ChatSession.session_id == session_id,
                        ChatSession.product == product,
                        ChatSession.tenant_id == tenant_id,
                        ChatSession.user_id == user_id,
                    ))
                    failures = public_failures(result.scalar_one_or_none())
                    if failures:
                        payload = sorted([*payload, *failures], key=history_time_key)
                await db_session.commit()
                return {"session_id": session_id, "messages": payload}
            except Exception as e:
                await db_session.rollback()
                logger.error(f"[MemoryService] get_session_messages 失败: {e}")
                return {"session_id": session_id, "messages": [], "error": str(e)}

    async def list_profile_memories(self, user_id: str = "default",
                                    limit: int = 50, tenant_id: str = "",
                                    product: str = "",
                                    ) -> dict:
        """列出当前用户的画像记忆（memory_records active 行，设置页只读展示）。

        与 /memory/sessions（会话记忆）互补：这里只出长期记忆四类
        （user_fact / preference / decision / knowledge），按最近访问排序。
        只读，不触发 access_count 更新（避免展示行为污染记忆衰减信号）。
        """
        from sqlalchemy import select

        from backend.memory.keying import normalize_tenant_id
        from backend.memory.models.memory import MemoryRecord

        user_id, tenant_id, product = _resolve_memory_identity(
            user_id, tenant_id, product)
        tenant_id = normalize_tenant_id(tenant_id)
        async with AsyncSessionLocal() as db_session:
            try:
                stmt = (
                    select(MemoryRecord)
                    .where(
                        MemoryRecord.user_id == user_id,
                        MemoryRecord.tenant_id == tenant_id,
                        MemoryRecord.product == product,
                        MemoryRecord.is_active.is_(True),
                    )
                    .order_by(
                        MemoryRecord.last_access_at.desc(),
                        MemoryRecord.created_at.desc(),
                    )
                    .limit(max(1, min(limit, 200)))
                )
                rows = (await db_session.execute(stmt)).scalars().all()
                await db_session.commit()
                return {
                    "records": [
                        {
                            "memory_type": r.memory_type,
                            "content": r.content,
                            "created_at": r.created_at.isoformat() if r.created_at else None,
                        }
                        for r in rows
                    ],
                }
            except Exception as e:
                await db_session.rollback()
                logger.error(f"[MemoryService] list_profile_memories 失败: {e}")
                return {"records": [], "error": str(e)}

    async def get_session_context(
        self, session_id: str, user_id: str | None = None,
        tenant_id: str = "", product: str = "",
    ) -> dict:
        """获取会话 Agent 工作上下文。"""
        from backend.memory.keying import normalize_tenant_id

        _, tenant_id, product = _resolve_memory_identity(
            user_id or "default", tenant_id, product)
        tenant_id = normalize_tenant_id(tenant_id)
        async with AsyncSessionLocal() as db_session:
            try:
                repo = SessionRepository(db_session)
                denied = await self._check_owner(
                    repo, session_id, user_id, tenant_id,
                    product=product,
                )
                if denied:
                    return {"session_id": session_id, "context": None, "error": denied}
                ctx = await repo.get_context(session_id, product=product)
                await db_session.commit()
                if ctx:
                    import json as _json
                    try:
                        return {"session_id": session_id, "context": _json.loads(ctx)}
                    except (_json.JSONDecodeError, TypeError, ValueError) as e:
                        logger.debug("会话上下文 JSON 解析失败，回退为 raw: %s", e)
                        return {"session_id": session_id, "context": {"raw": ctx}}
                return {"session_id": session_id, "context": None}
            except Exception as e:
                await db_session.rollback()
                return {"session_id": session_id, "context": None, "error": str(e)}

    async def delete_session(
        self, session_id: str, user_id: str | None = None,
        tenant_id: str = "", product: str = "",
    ) -> dict:
        """删除会话及消息。"""
        from backend.memory.keying import normalize_tenant_id

        _, tenant_id, product = _resolve_memory_identity(
            user_id or "default", tenant_id, product)
        tenant_id = normalize_tenant_id(tenant_id)
        async with AsyncSessionLocal() as db_session:
            try:
                repo = SessionRepository(db_session)
                denied = await self._check_owner(
                    repo, session_id, user_id, tenant_id,
                    product=product,
                )
                if denied:
                    return {"ok": False, "error": denied}
                from backend.memory.models.memory import MemoryExtractionJob

                cancel_jobs = update(MemoryExtractionJob).where(
                    MemoryExtractionJob.session_id == session_id,
                    MemoryExtractionJob.product == product,
                    MemoryExtractionJob.status.in_(("PENDING", "RUNNING")),
                )
                if user_id is not None:
                    cancel_jobs = cancel_jobs.where(
                        MemoryExtractionJob.user_id == user_id,
                    )
                cancel_jobs = cancel_jobs.where(
                    MemoryExtractionJob.tenant_id == tenant_id,
                )
                await db_session.execute(cancel_jobs.values(
                    status="CANCELLED",
                    last_error_code="SESSION_DELETED",
                    updated_at=func.now(),
                ))
                ok = await repo.delete(session_id, product=product)
                await db_session.commit()
                if ok:
                    logger.info(f"[MemoryService] 已删除会话: {session_id}")
                    return {"ok": True, "session_id": session_id}
                return {"ok": False, "error": "会话不存在"}
            except Exception as e:
                await db_session.rollback()
                logger.error(f"[MemoryService] delete_session 失败: {e}")
                return {"ok": False, "error": str(e)}

    async def rename_session(
        self, session_id: str, title: str, user_id: str | None = None,
        tenant_id: str = "", product: str = "",
    ) -> dict:
        """重命名会话。"""
        from backend.memory.keying import normalize_tenant_id

        _, tenant_id, product = _resolve_memory_identity(
            user_id or "default", tenant_id, product)
        tenant_id = normalize_tenant_id(tenant_id)
        async with AsyncSessionLocal() as db_session:
            try:
                repo = SessionRepository(db_session)
                denied = await self._check_owner(
                    repo, session_id, user_id, tenant_id,
                    product=product,
                )
                if denied:
                    return {"ok": False, "error": denied}
                ok = await repo.rename(session_id, title, product=product)
                await db_session.commit()
                if ok:
                    logger.info(f"[MemoryService] 已重命名: {session_id} → {title}")
                    return {"ok": True, "session_id": session_id, "title": title}
                return {"ok": False, "error": "会话不存在"}
            except Exception as e:
                await db_session.rollback()
                logger.error(f"[MemoryService] rename_session 失败: {e}")
                return {"ok": False, "error": str(e)}
