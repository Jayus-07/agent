"""LangChain BaseDocumentCompressor 高层重排编排器。"""
from __future__ import annotations

import threading
import time

from langchain_core.documents.compressor import BaseDocumentCompressor

from backend.config import RERANK_SCORE_THRESHOLD, RERANK_TOP_K
from backend.rag.reranker_modules.compat import get_reranker_attr
from backend.rag.reranker_modules.config import (
    _backend_rerank_text,
    _budget_allows_extra_query,
    _budget_deadline_at,
    _reranker_runtime_signature,
)
from backend.rag.reranker_modules.dashscope_backend import DashScopeReranker
from backend.rag.reranker_modules.factory import get_reranker_backend
from backend.rag.reranker_modules.fallback_backend import FallbackRerankBackend
from backend.rag.reranker_modules.scoring import (
    _query_scorer,
    _read_runtime_queries,
    _supports_full_scoring,
    aggregate_multi_query_scores,
    validate_rerank_scores,
)
from backend.shared.logger import logger


class RerankCompressor(BaseDocumentCompressor):
    """将全局重排序包装为 LangChain DocumentCompressor，在 MultiQuery 合并结果后统一执行一次。"""

    top_k: int = RERANK_TOP_K
    threshold: float = RERANK_SCORE_THRESHOLD

    def __init__(self):
        super().__init__()
        self.__dict__['backend'] = None
        self.__dict__['_backend_type'] = "unknown"
        self.__dict__['_backend_signature'] = None

    def _ensure_backend(self):
        """懒加载后端实例（线程安全）。"""
        sig_fn = get_reranker_attr("_reranker_runtime_signature", _reranker_runtime_signature)
        factory_fn = get_reranker_attr("get_reranker_backend", get_reranker_backend)
        fallback_cls = get_reranker_attr("FallbackRerankBackend", FallbackRerankBackend)
        dash_cls = get_reranker_attr("DashScopeReranker", DashScopeReranker)

        signature = sig_fn()
        if self.backend is not None and self._backend_signature is None:
            self.__dict__['_backend_signature'] = signature
            return
        if self.backend is None or self._backend_signature != signature:
            if not hasattr(self, '_ensure_lock'):
                self.__dict__['_ensure_lock'] = threading.Lock()
            with self._ensure_lock:
                if self.backend is None or self._backend_signature != signature:
                    self.__dict__['backend'] = factory_fn()
                    self.__dict__['_backend_signature'] = signature
                    if isinstance(self.backend, fallback_cls):
                        self.__dict__['_backend_type'] = self.backend.backend_label
                    elif isinstance(self.backend, dash_cls):
                        self.__dict__['_backend_type'] = "dashscope"
                    else:
                        self.__dict__['_backend_type'] = "local"

    def _log_evictions(self, documents, result_docs, span) -> None:
        """驱逐明细（治理 A）：记录哪些文档被 rerank 淘汰及原因。"""
        from backend.observability.tracer import trace_collector

        def _sig(d):
            m = d.metadata or {}
            name = m.get("source") or m.get("source_file") or m.get("doc_id") or "?"
            return (name, (d.page_content or "")[:40])

        try:
            survived = {_sig(d) for d in result_docs}
            evicted = [
                {"doc": _sig(d)[0], "content_head": _sig(d)[1][:30]}
                for d in documents if _sig(d) not in survived
            ]
            if evicted:
                trace_collector.add_event(
                    span, "rerank_eviction", "info",
                    f"Rerank 淘汰 {len(evicted)}/{len(documents)} 篇 "
                    f"(低于阈值 {self.threshold} 或超出 top_k={self.top_k})",
                    data={"evicted": evicted[:10], "evicted_count": len(evicted)})
                logger.info(
                    f"[Rerank] 淘汰 {len(evicted)}/{len(documents)} 篇: "
                    f"{[e['doc'] for e in evicted[:5]]}{'...' if len(evicted) > 5 else ''}"
                )
        except Exception:
            pass

    def _compress_multi_query(self, documents, queries, span, record_stage):
        """对同一批候选按原问题 + 有效改写分别全候选评分，取最大值。"""
        from backend.observability.tracer import trace_collector

        backend_text_fn = get_reranker_attr("_backend_rerank_text", _backend_rerank_text)
        deadline_fn = get_reranker_attr("_budget_deadline_at", _budget_deadline_at)
        allows_extra_fn = get_reranker_attr("_budget_allows_extra_query", _budget_allows_extra_query)
        scorer_ctx = get_reranker_attr("_query_scorer", _query_scorer)
        validate_fn = get_reranker_attr("validate_rerank_scores", validate_rerank_scores)
        aggregate_fn = get_reranker_attr("aggregate_multi_query_scores", aggregate_multi_query_scores)

        candidate_count = len(documents)
        texts = [backend_text_fn(self.backend, doc) for doc in documents]
        span.input = {"queries": [q[:80] for q in queries], "candidate_count": candidate_count}
        deadline_at = deadline_fn()
        started = time.monotonic()

        per_query: dict[str, list[tuple[int, float]]] = {}
        query_rows: list[dict] = []
        calls = 0

        with scorer_ctx(
            self.backend, queries, texts, deadline_at, span.span_id,
        ) as (score_query, parallel):
            for position, q in enumerate(queries):
                if not parallel and position > 0 and not allows_extra_fn(deadline_at):
                    query_rows.append({
                        "query": q[:80], "status": "skipped_budget",
                        "scored": 0, "invalid": 0, "duplicate": 0, "missing": candidate_count,
                    })
                    trace_collector.add_event(
                        span, "rerank_query_skipped", "info",
                        f"剩余检索预算不足，跳过第 {position + 1} 条查询的评分",
                        data={"query": q[:80]},
                    )
                    logger.info(
                        f"[Rerank] 剩余预算不足，跳过第 {position + 1} 条查询评分"
                    )
                    continue

                try:
                    raw = score_query(position, q)
                    if raw is None:
                        query_rows.append({
                            "query": q[:80], "status": "skipped_budget",
                            "scored": 0, "invalid": 0, "duplicate": 0,
                            "missing": candidate_count,
                        })
                        continue
                    calls += 1
                    valid, invalid, duplicate = validate_fn(raw, candidate_count)
                except Exception as exc:  # noqa: BLE001
                    query_rows.append({
                        "query": q[:80], "status": "error",
                        "scored": 0, "invalid": 0, "duplicate": 0,
                        "missing": candidate_count, "error": type(exc).__name__,
                    })
                    trace_collector.add_event(
                        span, "rerank_query_failed", "error",
                        f"查询「{q[:80]}」评分失败：{type(exc).__name__}",
                        data={"query": q[:80], "error": type(exc).__name__},
                    )
                    if position == 0:
                        raise
                    continue

                if not valid:
                    query_rows.append({
                        "query": q[:80], "status": "error",
                        "scored": 0, "invalid": invalid, "duplicate": duplicate,
                        "missing": candidate_count, "error": "no_valid_score",
                    })
                    if position == 0:
                        raise RuntimeError("原问题评分没有有效分数")
                    continue

                per_query[q] = valid
                top_candidates = []
                for idx, score in sorted(valid, key=lambda row: (-row[1], row[0]))[:10]:
                    meta = documents[idx].metadata or {}
                    source = str(meta.get("source") or meta.get("source_file") or "")
                    if "://" in source:
                        from urllib.parse import urlsplit

                        source = urlsplit(source).path
                    source = source.replace("\\", "/").rsplit("/", 1)[-1]
                    top_candidates.append({
                        "index": idx,
                        "chunk_id": str(meta.get("chunk_id") or "")[:160],
                        "doc_id": str(meta.get("doc_id") or "")[:160],
                        "source": source[:160],
                        "score": round(score, 6),
                    })
                query_rows.append({
                    "query": q[:80],
                    "status": (
                        "success" if not invalid and not duplicate
                        and len(valid) == candidate_count else "partial"
                    ),
                    "scored": len(valid), "invalid": invalid, "duplicate": duplicate,
                    "missing": candidate_count - len(valid),
                    "candidate_count": candidate_count,
                    "top_candidates": top_candidates,
                })

        ranked = aggregate_fn(queries, per_query)
        for row in query_rows:
            row.setdefault("candidate_count", candidate_count)
        selected = [row for row in ranked if row[1] > self.threshold][: self.top_k]
        for idx, score, winner in selected:
            doc = documents[idx]
            doc.metadata["rerank_score"] = round(float(score), 4)
            doc.metadata["rerank_winner_query"] = winner

        scored_queries = [
            row for row in query_rows if row["status"] in ("success", "partial")
        ]
        skipped = [row for row in query_rows if row["status"] == "skipped_budget"]
        overall = (
            "success" if all(row["status"] == "success" for row in query_rows)
            else "partial" if scored_queries else "degraded"
        )
        for idx, _score, _winner in selected:
            documents[idx].metadata["rerank_status"] = overall

        metrics = {
            "input_docs": candidate_count,
            "output_docs": len(selected),
            "threshold": self.threshold,
            "backend_type": self._backend_type,
            "rerank_mode": "multi_query",
            "scoring_strategy": "bounded_parallel" if parallel else "serial",
            "rerank_status": overall,
            "query_count": len(queries),
            "scored_query_count": len(scored_queries),
            "candidate_count": candidate_count,
            "scored_candidates": len(ranked),
            "missing_candidates": candidate_count - len(ranked),
            "rerank_calls": calls,
            "rerank_ms": round((time.monotonic() - started) * 1000, 1),
            "winning_query": selected[0][2] if selected else "",
            "top_k_scores": [round(float(row[1]), 4) for row in selected],
            "query_status": query_rows,
        }
        if skipped:
            metrics["degrade"] = "budget_insufficient"
        elif overall != "success":
            metrics["degrade"] = "query_scoring_incomplete"

        result_docs = [documents[idx] for idx, _score, _winner in selected]
        result_docs = self._rescue_exact_code_docs(
            documents, result_docs, queries[0] if queries else "",
        )
        result_docs = self._rescue_high_lexical_on_empty(
            documents, result_docs, queries[0] if queries else "",
        )
        trace_collector.add_event(
            span, "multi_query_rerank", "info" if overall == "success" else "warn",
            f"多查询评分 {len(scored_queries)}/{len(queries)} 条查询，"
            f"{candidate_count} 候选 → {len(selected)} 入选",
            data={
                "query_status": query_rows,
                "top_k_scores": metrics["top_k_scores"],
                "winning_query": metrics["winning_query"],
                "degrade": metrics.get("degrade", ""),
            },
        )
        self._log_evictions(documents, result_docs, span)
        trace_collector.end_span(
            span, metrics=metrics,
            status="success" if overall == "success" else "partial",
        )
        record_stage()
        logger.info(
            f"[Rerank] 多查询评分 {len(scored_queries)}/{len(queries)} 条查询 / "
            f"{candidate_count} 候选 → {len(selected)} 入选"
            + (f"（{metrics['degrade']}）" if skipped else "")
        )
        return result_docs

    def _rescue_exact_code_docs(self, documents, result_docs, query: str) -> list:
        """精确编号/季度编码（如 SL-0031、ZC-2021-118、2026Q2）保底保留。

        短表格切片仅含紧凑 KV 字段时，Cross-Encoder 可能打分低于 threshold=0.3
        而被全数误杀为空召回；若原查询含复合编号且候选正文精确匹配该编号，
        优先保留同时覆盖查询描述词的候选，再按 leaf 优先和原顺序稳定排序。
        """
        import re

        from backend.rag.retrieval.pg_fulltext_retriever import (
            _tokenize_for_pg_tsquery,
            extract_exact_codes,
        )

        codes = extract_exact_codes(query)
        if not codes or not documents:
            return result_docs
        code_lows = [c.lower() for c in codes]
        code_patterns = [
            re.compile(
                rf"(?<![A-Za-z0-9]){re.escape(code)}(?![A-Za-z0-9])",
                re.IGNORECASE,
            )
            for code in codes
        ]

        def _has_exact_code(text: str) -> bool:
            return any(pattern.search(text or "") for pattern in code_patterns)

        existing_ids = {
            id(d) for d in result_docs
        } | {
            (d.metadata or {}).get("chunk_id")
            for d in result_docs
            if (d.metadata or {}).get("chunk_id")
        }
        already_matched = any(
            _has_exact_code(d.page_content or "")
            for d in result_docs
        )
        if already_matched:
            return result_docs

        extra_terms = [
            term.lower()
            for term in _tokenize_for_pg_tsquery(query)
            if len(term) >= 2 and term.lower() not in code_lows and not term.isdigit()
        ]

        def _extra_hits(doc) -> int:
            text = (doc.page_content or "").lower()
            source = str((doc.metadata or {}).get("source_file") or "").lower()
            return sum(1 for term in extra_terms if term in text or term in source)

        scored_candidates = []
        for index, doc in enumerate(documents):
            chunk_id = (doc.metadata or {}).get("chunk_id")
            if id(doc) in existing_ids or (chunk_id and chunk_id in existing_ids):
                continue
            text = (doc.page_content or "").lower()
            if _has_exact_code(text):
                is_leaf = 1 if (doc.metadata or {}).get("granularity") != "parent" else 0
                scored_candidates.append((_extra_hits(doc), is_leaf, index, doc))

        if not scored_candidates:
            return result_docs
        scored_candidates.sort(key=lambda row: (-row[0], -row[1], row[2]))
        rescued = []
        for _extra, _leaf, _index, doc in scored_candidates[:2]:
            doc.metadata["exact_code_rescue"] = True
            # 这些候选没有通过本轮重排阈值；旧分数也不能冒充本轮评分。
            doc.metadata.pop("rerank_score", None)
            doc.metadata.pop("support_score", None)
            rescued.append(doc)
        if not result_docs:
            return rescued
        keep_head = max(0, self.top_k - len(rescued))
        return list(result_docs[:keep_head]) + rescued

    def _rescue_high_lexical_on_empty(self, documents, result_docs, query: str) -> list:
        """当重排阈值淘汰全部候选时，保守保留核心词覆盖率较高的文档。"""
        if result_docs or not documents or not (query or "").strip():
            return result_docs

        import re

        import jieba

        stop_fillers = {
            "本周", "下周", "现在", "目前", "时候", "如果", "按照", "根据",
            "请问", "什么", "多少", "哪些", "哪个", "哪里", "怎么", "如何",
            "时间", "定在", "定的", "环境", "出差", "执行", "适用", "办法",
            "制度", "功能", "问题", "公司",
        }
        query_terms: list[str] = []
        seen_terms: set[str] = set()
        for word in jieba.cut(query):
            term = re.sub(r"[\s，。？！、；：“”‘’（）()]+", "", word).strip().lower()
            if len(term) < 2 or term.isdigit() or term in stop_fillers or term in seen_terms:
                continue
            seen_terms.add(term)
            query_terms.append(term)
        if len(query_terms) < 2:
            return result_docs

        min_hits = max(2, (len(query_terms) + 1) // 2)
        scored = []
        for idx, doc in enumerate(documents):
            text = (doc.page_content or "").lower()
            source = str((doc.metadata or {}).get("source_file") or "").lower()
            combined = f"{source}\n{text}"
            hits = sum(1 for term in query_terms if term in combined)
            if hits >= min_hits:
                is_leaf = 1 if (doc.metadata or {}).get("granularity") != "parent" else 0
                scored.append((hits, is_leaf, -idx, doc))
        if not scored:
            return result_docs

        scored.sort(key=lambda row: (-row[0], -row[1], -row[2]))
        rescued = []
        for _hits, _is_leaf, _index, doc in scored[:2]:
            doc.metadata["lexical_empty_rescue"] = True
            # 词覆盖只负责保留候选，不生成 CrossEncoder 分数或引用支持分。
            doc.metadata.pop("rerank_score", None)
            doc.metadata.pop("support_score", None)
            rescued.append(doc)
        return rescued

    def compress_documents(self, documents, query, **kwargs):
        from backend.observability.tracer import trace_collector

        try:
            self._ensure_backend()
        except Exception:
            pass

        span = trace_collector.start_span("rerank", name=self._backend_type.capitalize())

        def _record_stage() -> None:
            try:
                from backend.observability.metrics import record_rag_stage

                record_rag_stage("rerank", getattr(span, "duration_ms", 0) or 0)
            except Exception:  # noqa: BLE001
                pass

        if not documents:
            trace_collector.end_span(
                span,
                metrics={
                    "input_docs": 0, "output_docs": 0,
                    "threshold": self.threshold, "backend_type": self._backend_type,
                })
            _record_stage()
            return []

        read_queries_fn = get_reranker_attr("_read_runtime_queries", _read_runtime_queries)
        supports_full_fn = get_reranker_attr("_supports_full_scoring", _supports_full_scoring)

        queries = read_queries_fn(documents, query)
        if len(documents) <= 2 and not queries:
            for doc in documents:
                doc.metadata.setdefault("rerank_score", 1.0)
            trace_collector.end_span(
                span,
                metrics={
                    "input_docs": len(documents), "output_docs": len(documents),
                    "backend_type": self._backend_type, "skipped": "small_n",
                })
            _record_stage()
            return list(documents)

        in_count = len(documents)

        try:
            self._ensure_backend()

            if len(queries) > 1 and supports_full_fn(self.backend):
                return self._compress_multi_query(
                    documents, queries, span, _record_stage,
                )

            result_docs = self.backend.compress_documents(
                list(documents),
                query,
                top_k=self.top_k,
                threshold=self.threshold,
            )
            result_docs = self._rescue_exact_code_docs(documents, result_docs, query)
            result_docs = self._rescue_high_lexical_on_empty(documents, result_docs, query)
            self._log_evictions(documents, result_docs, span)

            trace_collector.end_span(
                span,
                metrics={
                    "input_docs": in_count,
                    "output_docs": len(result_docs),
                    "threshold": self.threshold,
                    "backend_type": self._backend_type,
                    "rerank_mode": "single_query",
                })
            _record_stage()
            return result_docs

        except Exception as e:
            trace_collector.end_span(
                span,
                metrics={
                    "input_docs": in_count,
                    "output_docs": min(in_count, self.top_k),
                    "threshold": self.threshold,
                    "backend_type": self._backend_type,
                    "fallback": "passthrough",
                    "degrade": "rerank_error",
                    "error": type(e).__name__,
                },
                status="error")
            _record_stage()
            logger.error("RerankCompressor 重排失败（%s），降级透传原文档", type(e).__name__)
            return list(documents)[: self.top_k]
