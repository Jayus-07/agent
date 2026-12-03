"""多查询重排评分管线：并发调度、分数校验与 max 聚合排序。"""
from __future__ import annotations

import math
import threading
import time
from contextlib import contextmanager

import requests

from backend.rag.reranker_modules.compat import get_reranker_attr
from backend.rag.reranker_modules.config import (
    _RERANK_SCORE_EPS,
    _budget_allows_extra_query,
    _primary_rerank_dispatch,
    _rerank_query_index,
    full_candidate_scores,
)
from backend.rag.reranker_modules.dashscope_backend import DashScopeReranker


def _is_real_score(value) -> bool:
    """真实数值分数：排除 bool / str / NaN / Inf。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return math.isfinite(float(value))


def _is_valid_index(value, candidate_count: int) -> bool:
    return (
        isinstance(value, int)
        and not isinstance(value, bool)
        and 0 <= value < candidate_count
    )


def _read_runtime_queries(documents, query: str) -> list[str]:
    """读取 MultiQuery 交接的请求级查询列表；不满足契约时返回空列表。"""
    if not documents:
        return []
    from backend.rag.retrieval.multi_query import RUNTIME_MQ_QUERIES_KEY

    metadata = getattr(documents[0], "metadata", None) or {}
    raw = metadata.get(RUNTIME_MQ_QUERIES_KEY)
    if not isinstance(raw, (list, tuple)):
        return []
    original = (query or "").strip()
    queries: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            continue
        text = item.strip()
        if not text or text in queries:
            continue
        queries.append(text)
    if len(queries) < 2 or not original or queries[0] != original:
        return []
    return queries


@contextmanager
def _query_scorer(backend, queries, texts, deadline_at, parent_id):
    """云端三查询共享截止时间并发评分；仅调用方可把分数写回业务结果。"""
    dash_cls = get_reranker_attr("DashScopeReranker", DashScopeReranker)
    full_scores_fn = get_reranker_attr("full_candidate_scores", full_candidate_scores)
    allows_extra_fn = get_reranker_attr("_budget_allows_extra_query", _budget_allows_extra_query)
    req_mod = get_reranker_attr("requests", requests)
    dispatch_var = get_reranker_attr("_primary_rerank_dispatch", _primary_rerank_dispatch)
    q_idx_var = get_reranker_attr("_rerank_query_index", _rerank_query_index)

    parallel = isinstance(
        getattr(backend, "primary", backend), dash_cls,
    ) and len(queries) <= 3
    if not parallel or deadline_at is None:
        yield lambda position, query: full_scores_fn(
            backend, query, texts, deadline_at=deadline_at,
        ), False
        return

    from backend.infra.thread_pools import submit_rag_task
    from backend.observability.tracer import bind_graph_node, reset_graph_node

    primary_ready = threading.Event()
    primary_dispatched = threading.Event()

    def on_primary_dispatch():
        primary_dispatched.set()
        primary_ready.set()

    def invoke(position, query):
        if position > 0:
            primary_ready.wait(timeout=max(0.0, deadline_at - time.monotonic()))
            if not primary_dispatched.is_set():
                return None
        if position > 0 and not allows_extra_fn(deadline_at):
            return None
        if time.monotonic() >= deadline_at:
            raise req_mod.exceptions.Timeout("rerank 排队后共享deadline已过期")
        token = bind_graph_node(parent_id)
        dispatch_token = dispatch_var.set(
            on_primary_dispatch if position == 0 else None,
        )
        index_token = q_idx_var.set(position)
        try:
            return full_scores_fn(backend, query, texts, deadline_at)
        finally:
            if position == 0:
                primary_ready.set()
            dispatch_var.reset(dispatch_token)
            q_idx_var.reset(index_token)
            reset_graph_node(token)

    futures = {}
    try:
        for position, query in enumerate(queries):
            if position == 0 or allows_extra_fn(deadline_at):
                futures[position] = submit_rag_task("rerank", invoke, position, query)

        def result(position, query):
            future = futures.get(position)
            if future is None:
                return None
            return future.result(timeout=max(0.0, deadline_at - time.monotonic()))

        yield result, True
    finally:
        for future in futures.values():
            future.cancel()


def _supports_full_scoring(backend) -> bool:
    """后端是否具备全候选评分能力（否则退回单查询契约）。"""
    return (
        callable(getattr(backend, "rank_all", None))
        or callable(getattr(backend, "rank", None))
    )


def validate_rerank_scores(
    raw, candidate_count: int,
) -> tuple[list[tuple[int, float]], int, int]:
    """校验 Provider 返回的 (index, score)；返回 (有效项, 非法项数, 重复项数)。"""
    if raw is None or isinstance(raw, (str, bytes, dict)):
        raise ValueError(f"rerank 返回类型非法：{type(raw).__name__}")
    if not isinstance(raw, (list, tuple)):
        raise ValueError(f"rerank 返回类型非法：{type(raw).__name__}")

    score_eps = float(get_reranker_attr("_RERANK_SCORE_EPS", _RERANK_SCORE_EPS))
    valid: list[tuple[int, float]] = []
    seen: set[int] = set()
    invalid = duplicate = 0
    for row in raw:
        if isinstance(row, (str, bytes, dict)) or not isinstance(row, (list, tuple)):
            invalid += 1
            continue
        if len(row) != 2:
            invalid += 1
            continue
        idx, score = row
        if not _is_valid_index(idx, candidate_count):
            invalid += 1
            continue
        if idx in seen:
            duplicate += 1
            continue
        if not _is_real_score(score):
            invalid += 1
            continue
        value = float(score)
        if value < -score_eps or value > 1.0 + score_eps:
            invalid += 1
            continue
        value = min(1.0, max(0.0, value))
        seen.add(idx)
        valid.append((idx, value))
    return valid, invalid, duplicate


def aggregate_multi_query_scores(
    queries: list[str],
    per_query_scores: dict[str, list[tuple[int, float]]],
) -> list[tuple[int, float, str]]:
    """同一候选跨查询取最大有效分并稳定排序。"""
    best: dict[int, tuple[float, int]] = {}
    for query_index, query in enumerate(queries):
        for idx, score in per_query_scores.get(query) or []:
            previous = best.get(idx)
            if previous is None or score > previous[0]:
                best[idx] = (score, query_index)

    ranked = [
        (idx, score, queries[query_index])
        for idx, (score, query_index) in best.items()
    ]
    ranked.sort(key=lambda row: (-row[1], row[0]))
    return ranked
