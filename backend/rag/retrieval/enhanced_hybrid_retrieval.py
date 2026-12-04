"""Enhanced Hybrid Retrieval - 三路召回 + 自适应阈值集成

替换原有的 hybrid.py::hybrid_retrieve 函数
"""

from typing import List, Tuple, Optional
import logging
import time

from backend.rag.retrieval_budget import (
    RetrievalDeadlineExceeded, await_retrieval, current_budget,
)

logger = logging.getLogger(__name__)


def _timed_retrieval(path_timings: dict, path: str, fn, *args, **kwargs):
    """记录并行召回分支自身耗时，不改变候选集或 Evidence Gate 输入。"""
    budget = current_budget()
    if budget is not None and budget.expired():
        raise RetrievalDeadlineExceeded("召回任务启动前预算耗尽")
    started = time.perf_counter()
    try:
        return fn(*args, **kwargs)
    finally:
        path_timings[path] = round((time.perf_counter() - started) * 1000, 1)


def enhanced_hybrid_retrieve(
    query: str, 
    vector_retriever, 
    bm25_retriever, 
    rule_retriever=None,
    k: int = 8, 
    doc_ids=None, 
    rrf_k: int = 60,
    metadata_filter=None,
    expanded_queries: List[str] = None,
    confidence_aggregator=None,
) -> Tuple[List, dict]:
    """
    增强版混合检索 - 三路召回 + 置信度评估（带 span 生命周期保障）
    
    Returns:
        (docs, {confidence_score, retrieval_strategy, metrics})
    """
    from backend.observability.tracer import trace_collector, SpanName

    span = trace_collector.start_span("enhanced_hybrid_retrieval", name=SpanName.ENHANCED_RETRIEVAL, parent_id=None)
    try:
        return _enhanced_hybrid_retrieve_impl(
            span, query, vector_retriever, bm25_retriever, rule_retriever,
            k, doc_ids, rrf_k, metadata_filter, expanded_queries,
            confidence_aggregator)
    except Exception:
        # P0-2: 旧实现异常路径漏调 end_span，trace 中出现 end_time='' 的
        # 假 success span；这里统一强制收尾并标 error。
        trace_collector.end_span(span, metrics={"status": "error_path"}, status="error")
        raise


def _enhanced_hybrid_retrieve_impl(
    span, query, vector_retriever, bm25_retriever, rule_retriever,
    k, doc_ids, rrf_k, metadata_filter, expanded_queries,
    confidence_aggregator,
) -> Tuple[List, dict]:
    """三路召回主体。span 由外层创建，本函数负责在各出口正常收尾。"""
    from backend.observability.tracer import trace_collector
    from backend.config.rag import (
        VEC_MIN_SCORE,
        ADAPTIVE_VEC_THRESHOLDS,
    )
    
    # Step 1: 查询复杂度分析 → 动态调整参数
    complexity = assess_query_complexity(query)
    base_threshold = complexity["threshold"]
    effective_k = int(k * complexity["k_multiplier"])

    # §7 查询类型路由（R4-P3）：5 类判定 + RRF 加权策略
    from backend.rag.retrieval.query_router import route as route_query
    qroute = route_query(query)
    from backend.rag.retrieval.hybrid import _classify_query_tier
    query_tier = _classify_query_tier(query)
    vw = qroute.get("vector_weight", 1.0)
    bw = qroute.get("bm25_weight", 1.0)

    logger.info(f"[EnhancedRetrieve] Query='{query[:50]}...', "
               f"complexity={complexity['level']}, "
               f"base_threshold={base_threshold:.2f} (VEC_MIN_SCORE={VEC_MIN_SCORE}), "
               f"k={effective_k}, query_type={qroute['query_type']}")

    path_results: list[tuple[list, float]] = []
    path_timings: dict[str, float] = {}
    metrics = {
        "rule_hits": 0,
        "dense_hits": 0,
        "sparse_hits": 0,
        "final_k": effective_k,
        "fallback_used": False,
        "query_tier": query_tier,
        "query_type": qroute["query_type"],
    }

    # Step 2: 三路并行召回（outer 池；Phase 3 统一经 submit_rag_task 出口）
    from backend.infra.thread_pools import submit_rag_task

    # P1（2026-10-24）：tier 短路对齐主路——vector_only（简单 FAQ/短问）跳过
    # sparse/rule 路，避免关键词噪声稀释语义信号与白付三路召回成本；
    # dense 失败/空召回时仍走既有 fallback（hybrid_retrieve 内含 BM25 兜底）。
    vector_only_tier = query_tier == "vector_only"

    # Path A: Rule-Based (仅当启用时)
    if rule_retriever and not vector_only_tier:
        rule_future = submit_rag_task(
            "outer", _timed_retrieval, path_timings, "rule",
            rule_retriever.retrieve, query, k=int(effective_k * 0.3),
        )
        metrics["rule_available"] = True
    else:
        rule_future = None
        metrics["rule_available"] = bool(rule_retriever) and not vector_only_tier

    # Path B: Dense Vector Search
    dense_future = submit_rag_task(
        "outer", _timed_retrieval, path_timings, "dense",
        vector_retriever.retrieve, query, k=effective_k, doc_ids=doc_ids,
        metadata_filter=metadata_filter, expanded_queries=expanded_queries,
    )
    metrics["dense_available"] = True

    # Path C: Sparse Search (BM25+TF-IDF)
    sparse_future = submit_rag_task(
        "outer", _timed_retrieval, path_timings, "sparse",
        bm25_retriever.invoke, query,
    ) if (bm25_retriever and not vector_only_tier) else None
    if sparse_future:
        metrics["sparse_available"] = True

    # Step 3: 收集结果（按路径分开，带权重；dense 权重最高因为 embedding 语义匹配更可靠）
    # P1（2026-10-24）：与主路同源同开关过滤独立 parent 命中——parent 仅经
    # attach_parent_context 扩展通道提供上下文，独立命中会挤占融合名额
    # （2026-10-19 faq_only.docx 实证问题的增强路径回归）。
    from backend.config.rag import RAG_FILTER_PARENT_RECALL
    from backend.rag.retrieval.hybrid import filter_redundant_parent_hits

    def _drop_parent_hits(docs: list) -> list:
        if not RAG_FILTER_PARENT_RECALL:
            return docs
        return filter_redundant_parent_hits(docs)

    try:
        if rule_future:
            rule_docs = _drop_parent_hits(await_retrieval(rule_future) or [])
            metrics["rule_hits"] = len(rule_docs)
            if rule_docs:
                path_results.append((rule_docs, 2.0))
    except Exception as e:
        metrics["rule_status"] = "timeout" if isinstance(e, RetrievalDeadlineExceeded) else "error"
        logger.warning(f"[EnhancedRetrieve] Rule retrieval failed: {e}", exc_info=True)

    try:
        dense_docs = _drop_parent_hits(await_retrieval(dense_future))
        metrics["dense_hits"] = len(dense_docs)
        if dense_docs:
            # §7 路由加权：dense 基础权重 3.0 × 策略 vector_weight
            path_results.append((dense_docs, 3.0 * vw))
    except Exception as e:
        metrics["dense_status"] = "timeout" if isinstance(e, RetrievalDeadlineExceeded) else "error"
        logger.warning(f"[EnhancedRetrieve] Dense retrieval failed: {e}", exc_info=True)
        dense_docs = []

    try:
        if sparse_future:
            sparse_docs = _drop_parent_hits(await_retrieval(sparse_future) or [])
            metrics["sparse_hits"] = len(sparse_docs)
            if doc_ids:
                sparse_docs = [d for d in sparse_docs if d.metadata.get("doc_id") in doc_ids]
            if metadata_filter:
                # 与原 hybrid 路径共用同一套 where 语义，避免增强路径对
                # person_names 数组和 $or 过滤产生不同结果。
                from backend.rag.retrieval.hybrid import _filter_by_metadata
                sparse_docs = _filter_by_metadata(sparse_docs, metadata_filter)
            if sparse_docs:
                # §7 路由加权：sparse 基础权重 1.0 × 策略 bm25_weight
                path_results.append((sparse_docs, 1.0 * bw))
    except Exception as e:
        metrics["sparse_status"] = "timeout" if isinstance(e, RetrievalDeadlineExceeded) else "error"
        logger.warning(f"[EnhancedRetrieve] Sparse retrieval failed: {e}", exc_info=True)

    # Step 4: Evidence Gate - 检查召回质量
    all_docs_flat = [d for path, _ in path_results for d in path]
    if not all_docs_flat:
        budget = current_budget()
        if budget is not None and budget.expired():
            raise RetrievalDeadlineExceeded("所有召回路径未在共享 deadline 内返回证据")
        logger.error("[EnhancedRetrieve] No results from any path - triggering fallback")
        # 降级策略：回到原始 hybrid_retrieve
        from backend.rag.retrieval.hybrid import hybrid_retrieve
        fallback_docs = hybrid_retrieve(query, vector_retriever, bm25_retriever, k=k, doc_ids=doc_ids, rrf_k=rrf_k, metadata_filter=metadata_filter, expanded_queries=expanded_queries)
        metrics["fallback_used"] = True
        metrics["retrieved_chunks"] = len(fallback_docs)
        metrics["path_elapsed_ms"] = dict(path_timings)
        trace_collector.end_span(span, metrics={"status": "fallback", **metrics})
        # 与正常出口保持同一 meta 形状；保留旧键以兼容早期调用方。
        return fallback_docs, {
            "confidence_score": 0.0,
            "retrieval_strategy": "fallback",
            "confidence": 0.0,
            "strategy": "fallback",
            "metrics": metrics,
        }
    
    # Step 5: RRF 融合（各路径独立计分，保留跨路径一致性信号）
    fusion_started = time.perf_counter()
    merged_docs = _ultimate_rrf_fusion(path_results, rrf_k, k, query=query)
    metrics["fusion_elapsed_ms"] = round((time.perf_counter() - fusion_started) * 1000, 1)

    # Step 5.5: 查询点名来源文件 → 只保留该文件候选（与 hybrid 主路同源同
    # 开关；冲突值出上下文，生成端不再在多来源数值间摇摆）。置信度聚合放在
    # 收口之后，反映最终交付的候选。
    from backend.config.rag import RAG_QUERY_FILE_SCOPE
    from backend.rag.retrieval.hybrid import scope_by_named_files

    if RAG_QUERY_FILE_SCOPE:
        _pre_scope = len(merged_docs)
        merged_docs = scope_by_named_files(merged_docs, query)
        if len(merged_docs) != _pre_scope:
            metrics["named_file_scope"] = f"{_pre_scope}->{len(merged_docs)}"
    
    # Step 6: 计算综合置信度
    # P1（2026-10-24）：向量分数在 metadata["similarity"]（Document 无 .score
    # 属性），旧 getattr(d, "score", 0) 恒 0 → 每请求必触发 Low confidence 误告警
    overall_confidence = 0.0
    if confidence_aggregator:
        overall_confidence = confidence_aggregator.aggregate(merged_docs, query)
    else:
        # 简易版：直接用平均向量相似度
        vector_scores = [
            float((d.metadata or {}).get("similarity") or 0)
            for d in merged_docs[:min(5, len(merged_docs))]
        ]
        overall_confidence = sum(vector_scores) / len(vector_scores) if vector_scores else 0.0
    
    # Step 7: 置信度门控检查
    if overall_confidence < base_threshold:
        logger.warning(f"[EnhancedRetrieve] Low confidence ({overall_confidence:.2f} < {base_threshold:.2f}), "
                      f"triggering query rewrite or扩大检索范围")
        # TODO: 触发 Query Rewrite 或扩大 k 值重试
        metrics["low_confidence_action"] = "expand_k_or_rewrite"
    
    # §7 路由可观测：query_route 事件（类型/信号/权重落 trace）
    trace_collector.add_event(span, "query_route", "info",
        f"query_type={qroute['query_type']} vw={vw} bw={bw}",
        data={"query_type": qroute["query_type"],
              "signals": qroute.get("signals", []),
              "vector_weight": vw, "bm25_weight": bw,
              "enabled": qroute.get("enabled", True)})

    trace_collector.end_span(span, metrics={
        **metrics,
        "path_elapsed_ms": dict(path_timings),
        "retrieved_chunks": len(merged_docs),
        "total_docs": len(merged_docs),
        "overall_confidence": round(overall_confidence, 4),
        "query_complexity": complexity["level"],
    })
    
    return merged_docs, {
        "confidence_score": overall_confidence,
        "retrieval_strategy": "multi_path_hybrid",
        "metrics": metrics,
    }


def _ultimate_rrf_fusion(path_results: list[tuple[list, float]], rrf_k: int, top_k: int,
                         query: str = None) -> List:
    """
    多路召回的加权 RRF 融合 — 各路径独立计分后按权重累加。

    每条路径独立编 rank（rank 从 1 开始），同一 chunk 在 N 条路径中
    出现就累加 N 次加权 RRF 分。权重反映路径可靠性：
    dense(3.0) > rule(2.0) > sparse(1.0)。

    Per-doc chunk 上限：防止单文档大量相似 chunks 挤占其他文档。
    """
    rank_map: dict[str, float] = {}
    docs_by_id: dict[str, object] = {}

    for path_docs, weight in path_results:
        seen_in_path: set[str] = set()
        rank = 0
        for doc in path_docs:
            cid = doc.metadata.get("chunk_id")
            if not cid:
                continue
            if cid in seen_in_path:
                continue
            seen_in_path.add(cid)
            rank += 1
            if cid not in docs_by_id:
                docs_by_id[cid] = doc
            rank_map[cid] = rank_map.get(cid, 0.0) + weight / (rrf_k + rank)

    # ── 标识符精确命中加权（2026-10-28，与 hybrid.py 同一修复）──
    # 查询含长标识符（SKU/单号/型号）时，仅被 BM25/稀疏路精确命中的候选
    # 会被多路径都出现的同模板相似行结构性埋没（dense 权重 3.0 更甚）。
    # 原文精确命中给等效「最强单路第 1 名」的加性奖励，交由重排终裁。
    # 2026-10-29 修正加成基准：原固定 1/rrf_k 在 dense 权重 3.0 下不足以
    # 越过 dense 填充线——exact_id 路由（dense 3.0×0.85/sparse 1.0×1.5）时
    # 仅稀疏路第 1 名合计 ≈0.0413，恰与 dense 第 1~2 名（0.0418/0.0411）
    # 同量级，随池深与候选构成微扰进出 top_k（UFQ-023 E0001 跨轮排序波动
    # 根因）。基准取实际参与融合的最重路径权重，保证精确行确定性地进入
    # 重排视野；重排负责终裁，不改变相似行之间的相对顺序。
    import os as _os
    import re as _re

    _id_tokens = {
        t.lower() for t in _re.findall(r"[0-9A-Za-z][0-9A-Za-z-]{3,}", str(query or ""))
        if not t.isalpha() or len(t) >= 6
    }
    _bonus_hits: list[str] = []
    if _id_tokens:
        _max_path_weight = max((w for _, w in path_results), default=1.0)
        _EXACT_TOKEN_BONUS = _max_path_weight / rrf_k
        for cid, doc in docs_by_id.items():
            text = str(getattr(doc, "page_content", "") or "").lower()
            if any(t in text for t in _id_tokens):
                rank_map[cid] = rank_map.get(cid, 0.0) + _EXACT_TOKEN_BONUS
                _bonus_hits.append(cid)

    sorted_cids = sorted(rank_map.items(), key=lambda x: x[1], reverse=True)

    if _os.getenv("EVAL_TRIGGER") == "prompt_publish" and _id_tokens:
        logger.info(
            "[FusionDebug] id_tokens=%s bonus=%s hits=%s top10=%s",
            sorted(_id_tokens), round(_EXACT_TOKEN_BONUS, 5), _bonus_hits[:10],
            [(c, round(s, 5)) for c, s in sorted_cids[:10]],
        )

    unique_doc_count = len({
        docs_by_id[cid].metadata.get("doc_id", "")
        for cid, _ in sorted_cids[:top_k * 3]
        if cid in docs_by_id and docs_by_id[cid].metadata.get("doc_id")
    })
    max_per_doc = max(3, (top_k + max(unique_doc_count, 1) - 1) // max(unique_doc_count, 1))

    result = []
    doc_counts: dict[str, int] = {}
    for cid, rrf_score in sorted_cids:
        if len(result) >= top_k:
            break
        did = docs_by_id[cid].metadata.get("doc_id", "")
        if did and doc_counts.get(did, 0) >= max_per_doc:
            continue
        doc_counts[did] = doc_counts.get(did, 0) + 1
        docs_by_id[cid].metadata["rrf_score"] = round(rrf_score, 4)
        result.append(docs_by_id[cid])

    return result


# =====================================================
# 辅助函数
# =====================================================

def assess_query_complexity(query: str) -> dict:
    """
    查询复杂度评估函数
    """
    import re
    
    query = query or ""
    char_count = len(query)

    # 业务类型阈值来自 config/rag.py 的单一事实源。复杂度阈值仍负责
    # k_multiplier，但高风险业务不得因问题短而降到通用 0.25 门槛以下。
    from backend.config.rag import (
        ADAPTIVE_VEC_THRESHOLDS,
        FINANCIAL_QUERY_THRESHOLD,
    )
    normalized = re.sub(r"\s+", "", query).lower()
    business_threshold = None
    if any(token in normalized for token in ("财务", "毛利率", "销售额", "财务指标")):
        business_threshold = FINANCIAL_QUERY_THRESHOLD
    elif any(token in normalized for token in ("退货政策", "售后faq", "常见问题")):
        business_threshold = ADAPTIVE_VEC_THRESHOLDS["faq"]
    elif any(token in normalized for token in ("报销", "制度", "合规")):
        business_threshold = ADAPTIVE_VEC_THRESHOLDS["policy"]
    
    # 实体数量统计
    entities = []
    if re.search(r'\d{4}-\d{2}-\d{2}', query):
        entities.append("date")
    if re.search(r'¥\d+(,\d{3})*', query):
        entities.append("amount")
    if re.findall(r'[A-Z]{2,}|[a-z]{4,}', query):
        entities.append("acronym")
    
    # FAQ/条款特征检测
    is_faq_like = bool(re.search(r'Q[:：].*?A[:：]|退货.*?(?:政策|范围|条件)|退款.*?时效', query, re.IGNORECASE))
    has_clause = bool(re.search(r'第 [一二三四五六七八九十\d]+条', query))
    
    # 复杂度判断
    if char_count < 15 and len(entities) <= 1 and not is_faq_like:
        threshold = max(0.25, business_threshold or 0.25)
        return {"level": "simple", "threshold": threshold, "k_multiplier": 1.0}
    elif char_count < 30 and len(entities) <= 2:
        threshold = max(0.30, business_threshold or 0.30)
        return {"level": "medium", "threshold": threshold, "k_multiplier": 1.2}
    else:
        threshold = max(0.35, business_threshold or 0.35)
        return {"level": "complex", "threshold": threshold, "k_multiplier": 1.5}


class ConfidenceAggregator:
    """多路召回结果的综合置信度评分"""
    
    def __init__(self):
        self.weights = {
            "vector_sim": 0.40,
            "bm25_score": 0.30,
            "doc_type_match": 0.20,
            "entity_coverage": 0.10,
        }
    
    def aggregate(self, docs: List, query: str) -> float:
        """计算整体置信度"""
        scores = {}
        
        # 1. 向量相似度平均分（metadata["similarity"]；Document 无 .score 属性）
        vector_scores = [
            float((d.metadata or {}).get("similarity") or 0) for d in docs[:5]
        ]
        scores["vector_sim"] = sum(vector_scores) / len(vector_scores) if vector_scores else 0
        
        # 2. BM25 分数
        bm25_scores = [d.metadata.get("bm25_score", 0) for d in docs[:5]]
        scores["bm25_score"] = sum(bm25_scores) / len(bm25_scores) if bm25_scores else 0
        
        # 3. 文档类型匹配度
        query_analysis = self._analyze_query_doc_types(query)
        doc_types_found = set(d.metadata.get("doc_type", "") for d in docs[:5])
        scores["doc_type_match"] = self._calc_doc_type_overlap(query_analysis, doc_types_found)
        
        # 4. 实体覆盖度
        query_entities = self._extract_entities(query)
        retrieved_entities = self._extract_retrieved_entities(docs)
        scores["entity_coverage"] = self._calc_entity_coverage(query_entities, retrieved_entities)
        
        # 加权总分
        total = sum(scores[k] * w for k, w in self.weights.items())
        
        return min(total, 1.0)
    
    def _analyze_query_doc_types(self, query: str) -> set:
        try:
            from backend.rag.retrieval.query_analyzer import QueryAnalyzer
            analysis = QueryAnalyzer().analyze(query)
            return set(analysis.doc_types)
        except Exception:
            return set()
    
    def _calc_doc_type_overlap(self, query_types: set, found_types: set) -> float:
        if not query_types:
            return 1.0
        overlap = len(query_types & found_types)
        return overlap / len(query_types)
    
    def _extract_entities(self, text: str) -> set:
        import re
        entities = set()
        numbers = re.findall(r'\d+', text)
        entities.update(numbers)
        acronyms = re.findall(r'[A-Z]{2,}', text)
        entities.update(acronyms)
        return entities
    
    def _extract_retrieved_entities(self, docs: List) -> set:
        all_text = " ".join([d.page_content for d in docs[:5]])
        return self._extract_entities(all_text)

    def _calc_entity_coverage(self, query_entities: set, retrieved_entities: set) -> float:
        if not query_entities:
            return 1.0
        overlap = len(query_entities & retrieved_entities)
        return overlap / len(query_entities)
