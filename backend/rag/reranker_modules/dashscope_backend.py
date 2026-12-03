"""云端 Reranker HTTP 后端实现（兼容 dashscope / jina 双协议）。"""
from __future__ import annotations

import os
import re
import time
import uuid
from typing import Any

import requests
from langchain_core.documents.compressor import BaseDocumentCompressor

from backend.config import (
    RERANK_API_FORMAT,
    RERANK_SCORE_THRESHOLD,
    RERANK_TOP_K,
)
from backend.rag.reranker_modules.compat import get_reranker_attr
from backend.rag.reranker_modules.config import (
    _DASHSCOPE_RERANK_PATH,
    _JINA_RERANK_PATH,
    _RERANK_BATCH_SIZE,
    _RERANK_MIN_ATTEMPT_S,
    RerankLateResultDiscarded,
    _bounded_attempt_timeout,
    _budget_deadline_at,
    _configured_rerank_model,
    _primary_rerank_dispatch,
    _rerank_document_text,
    _rerank_query_index,
    _resolve_rerank_base,
)
from backend.shared.logger import logger


class DashScopeReranker(BaseDocumentCompressor):
    """云端 Reranker API 实现（直接 HTTP，无需 dashscope SDK）。"""

    def __init__(
        self,
        api_key: str,
        timeout: int = 5,
        *,
        model: str | None = None,
        api_format: str | None = None,
        base_url: str | None = None,
        provider_id: str | None = None,
        billing_model: str | None = None,
    ):
        if not api_key:
            raise RuntimeError("云端 Reranker 需要在管理端数据库配置供应商 API Key")

        cfg_format = get_reranker_attr("RERANK_API_FORMAT", RERANK_API_FORMAT)
        cfg_model_fn = get_reranker_attr("_configured_rerank_model", _configured_rerank_model)
        resolve_base_fn = get_reranker_attr("_resolve_rerank_base", _resolve_rerank_base)

        resolved_format = api_format or cfg_format
        resolved_model = model or cfg_model_fn()
        resolved_base_url = (base_url or resolve_base_fn()).rstrip("/")
        if not os.path.exists("/.dockerenv") and "host.docker.internal" in resolved_base_url:
            resolved_base_url = resolved_base_url.replace("host.docker.internal", "127.0.0.1")
        endpoint = resolved_base_url + (
            _DASHSCOPE_RERANK_PATH if resolved_format == "dashscope" else _JINA_RERANK_PATH
        )
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

        self.__dict__['api_key'] = api_key
        self.__dict__['timeout'] = timeout
        self.__dict__['_endpoint'] = endpoint
        self.__dict__['_headers'] = headers
        self.__dict__['_model'] = resolved_model
        self.__dict__['_provider_id'] = provider_id or "unknown"
        self.__dict__['_billing_model'] = billing_model or resolved_model
        self.__dict__['_api_format'] = resolved_format

        logger.info(
            f"初始化 Cloud Reranker HTTP "
            f"(format={resolved_format}, model={resolved_model}, endpoint={resolved_base_url}, timeout={timeout}s)"
        )

    def rank(
        self,
        query: str,
        documents: list[str],
        top_k: int = 8,
        *,
        timeout_s: float | None = None,
        deadline_at: float | None = None,
    ) -> list[tuple[int, float]]:
        """调用 DashScope/Jina Rerank REST API。"""
        if not documents or top_k <= 0:
            return []
        if deadline_at is None:
            deadline_at = get_reranker_attr("_budget_deadline_at", _budget_deadline_at)()
        if self._api_format == "jina":
            payload = {
                "model": self._model,
                "query": query,
                "documents": documents,
                "top_n": top_k,
            }
        else:
            payload = {
                "model": self._model,
                "input": {
                    "query": query,
                    "documents": documents,
                },
                "parameters": {
                    "top_n": top_k,
                    "return_documents": False,
                },
            }

        from backend.rag.context import get_context

        req_mod = get_reranker_attr("requests", requests)
        min_attempt = float(get_reranker_attr("_RERANK_MIN_ATTEMPT_S", _RERANK_MIN_ATTEMPT_S))

        request_state = get_context()
        provider_key = f"{self._provider_id}|{self._endpoint}|{self._model}"
        if provider_key in request_state.rerank_unavailable:
            raise req_mod.exceptions.Timeout("本请求的重排服务已超时，跳过重复投递")
        attempt_timeout = _bounded_attempt_timeout(
            self.timeout, timeout_s, deadline_at,
        )
        if attempt_timeout < min_attempt:
            raise req_mod.exceptions.Timeout("rerank 剩余检索预算不足，未发起 HTTP 尝试")
        try:
            return self._rank_once(
                payload, len(documents), "primary",
                timeout=attempt_timeout, deadline_at=deadline_at,
            )
        except (req_mod.exceptions.Timeout, req_mod.exceptions.ConnectionError):
            request_state.rerank_unavailable.add(provider_key)
            raise

    def rank_all(
        self,
        query: str,
        documents: list[str],
        *,
        deadline_at: float | None = None,
    ) -> list[tuple[int, float]]:
        """对全部候选评分（不裁剪），必要时按批切分。"""
        scored: list[tuple[int, float]] = []
        total = len(documents)
        batch_size = int(get_reranker_attr("_RERANK_BATCH_SIZE", _RERANK_BATCH_SIZE))
        for start in range(0, total, batch_size):
            batch = documents[start:start + batch_size]
            rows = self.rank(
                query, batch, top_k=len(batch), deadline_at=deadline_at,
            )
            for local_idx, score in rows:
                scored.append((start + local_idx, score))
        return scored

    def _rank_once(
        self, payload, doc_count: int, kind: str,
        timeout: float | None = None, deadline_at: float | None = None,
    ):
        """每次 HTTP 尝试独立预占、Trace 与记账；迟到分数不得回流业务。"""
        from backend.infra.llm.budget import (
            current_request_id,
            current_reservation_id,
            scoped_model_call,
        )
        from backend.observability.tracer import (
            current_trace_context,
            trace_collector,
        )

        req_mod = get_reranker_attr("requests", requests)
        min_attempt = float(get_reranker_attr("_RERANK_MIN_ATTEMPT_S", _RERANK_MIN_ATTEMPT_S))
        q_idx_var = get_reranker_attr("_rerank_query_index", _rerank_query_index)
        dispatch_var = get_reranker_attr("_primary_rerank_dispatch", _primary_rerank_dispatch)

        attempt_id = uuid.uuid4().hex
        trace_id, _ = current_trace_context()
        started = time.monotonic()
        metrics = {
            "internal_call_id": attempt_id,
            "provider_attempt_id": attempt_id,
            "role": "rerank",
            "query_index": q_idx_var.get(),
            "model": self._billing_model,
            "provider": self._provider_id,
            "request_id": current_request_id() or "",
            "trace_id": trace_id or "",
            "provider_ttfb_ms": "unavailable",
            "provider_call_started": False,
            "provider_completed": False,
            "provider_cancel_acknowledged": False,
            "usage_status": "pending",
            "settlement_status": "pending",
            "timeout_kind": "none",
        }
        response_received = False
        usage_recorded = False
        with scoped_model_call(self._billing_model, "rerank", kind=kind):
            timeout = _bounded_attempt_timeout(self.timeout, timeout, deadline_at)
            if timeout < min_attempt:
                from backend.infra.llm.budget import release_model_reservation

                release_model_reservation()
                raise req_mod.exceptions.Timeout("rerank 预占后预算不足，未发起HTTP")
            metrics["reservation_id"] = current_reservation_id() or ""
            metrics["reservation_kind"] = kind
            span = trace_collector.start_span(
                "rerank_provider_attempt",
                name="Rerank Provider 尝试",
                type="llm_call",
            )
            try:
                on_dispatch = dispatch_var.get()
                if on_dispatch is not None:
                    on_dispatch()
                metrics["provider_call_started"] = True
                provider_started = time.monotonic()
                is_local = any(h in self._endpoint for h in ("127.0.0.1", "localhost", "host.docker.internal"))
                post_kwargs: dict[str, Any] = {
                    "json": payload,
                    "headers": self._headers,
                    "timeout": self.timeout if timeout is None else timeout,
                }
                if is_local:
                    post_kwargs["proxies"] = {"http": None, "https": None}
                resp = req_mod.post(self._endpoint, **post_kwargs)
                provider_elapsed = (time.monotonic() - provider_started) * 1000
                metrics["provider_call_ms"] = round(provider_elapsed, 1)
                metrics["provider_response_ms"] = round(provider_elapsed, 1)
                metrics["provider_completed"] = True
                response_received = True
                try:
                    elapsed = resp.elapsed.total_seconds() * 1000
                    if elapsed >= 0:
                        metrics["provider_ttfb_ms"] = round(elapsed, 1)
                except (AttributeError, TypeError, ValueError):
                    metrics["provider_ttfb_ms"] = "unavailable"
                headers = getattr(resp, "headers", {}) or {}
                for header in ("x-request-id", "request-id", "x-dashscope-request-id"):
                    candidate = str(headers.get(header, "") or "")[:128]
                    if re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", candidate):
                        metrics["provider_request_id"] = candidate
                        break
                if resp.status_code != 200:
                    raise RuntimeError(
                        f"Rerank provider returned HTTP {resp.status_code}"
                    )
                data = resp.json()
                results = (
                    data.get("output", {}).get("results")
                    if self._api_format == "dashscope" else data.get("results")
                ) or []
                scored = [(row["index"], row["relevance_score"]) for row in results]
                raw_tokens = data.get("usage", {}).get("total_tokens", 0)
                try:
                    tokens = max(0, int(raw_tokens))
                except (ValueError, TypeError):
                    tokens = 0
                parse_ms = (time.monotonic() - provider_started) * 1000
                metrics["response_parse_ms"] = round(
                    max(parse_ms - provider_elapsed, 0), 1,
                )
                accounting = self._record_tokens(
                    doc_count, (time.monotonic() - started) * 1000,
                    total_tokens=tokens,
                )
                usage_recorded = True
                if isinstance(accounting, dict):
                    metrics.update(accounting)
                else:
                    metrics.update(
                        usage_status="received" if tokens > 0 else "unavailable",
                        settlement_status=(
                            "settlement_attempted" if tokens > 0 else "needs_review"
                        ),
                        usage_ledger_status="unavailable",
                    )
                if deadline_at is not None and time.monotonic() >= deadline_at:
                    metrics.update(
                        timeout_kind="total_deadline_expired",
                        provider_completed_late=True,
                        caller_outcome="timeout_or_degraded",
                        late_result_discarded=True,
                    )
                    metrics["attempt_total_ms"] = round(
                        (time.monotonic() - started) * 1000, 1,
                    )
                    trace_collector.end_span(
                        span, metrics=metrics, status="completed_late",
                    )
                    raise RerankLateResultDiscarded(
                        "Rerank response arrived after shared retrieval deadline"
                    )
                metrics["attempt_total_ms"] = round(
                    (time.monotonic() - started) * 1000, 1,
                )
                trace_collector.end_span(span, metrics=metrics, status="success")
                return scored
            except RerankLateResultDiscarded:
                raise
            except Exception as exc:
                if not usage_recorded:
                    accounting = self._record_tokens(
                        doc_count, (time.monotonic() - started) * 1000,
                        status="error",
                    )
                    if isinstance(accounting, dict):
                        metrics.update(accounting)
                    else:
                        metrics.update(
                            usage_status="unavailable",
                            settlement_status="needs_review",
                            usage_ledger_status="unavailable",
                        )
                timeout_error = (
                    isinstance(exc, req_mod.exceptions.Timeout)
                    or "timeout" in type(exc).__name__.lower()
                )
                if "provider_started" in locals() and not response_received:
                    metrics["provider_call_ms"] = round(
                        (time.monotonic() - provider_started) * 1000, 1,
                    )
                    metrics["provider_response_ms"] = "unavailable"
                metrics.update(
                    usage_status="unavailable",
                    settlement_status="needs_review",
                    provider_completion=(
                        "unknown" if not response_received else "response_received"
                    ),
                    provider_error_type=type(exc).__name__,
                    timeout_kind=(
                        "total_deadline_expired"
                        if deadline_at is not None and time.monotonic() >= deadline_at
                        else "provider_io_timeout" if timeout_error else "none"
                    ),
                    attempt_total_ms=round(
                        (time.monotonic() - started) * 1000, 1,
                    ),
                )
                trace_collector.end_span(span, metrics=metrics, status="error")
                raise

    def rerank_text(self, doc, limit: int = 2000) -> str:
        """单条候选的授权评分文本（文件名标题 + 正文），不含本机目录。"""
        return _rerank_document_text(doc, limit=limit)

    def compress_documents(self, documents, query, **kwargs):
        """BaseDocumentCompressor 接口实现。"""
        if not documents:
            return []

        cfg_top_k = get_reranker_attr("RERANK_TOP_K", RERANK_TOP_K)
        cfg_thresh = get_reranker_attr("RERANK_SCORE_THRESHOLD", RERANK_SCORE_THRESHOLD)

        try:
            texts = [self.rerank_text(doc) for doc in documents]
            ranked_results = self.rank(query, texts, top_k=kwargs.get("top_k", cfg_top_k))

            threshold = kwargs.get("threshold", cfg_thresh)
            top_k = kwargs.get("top_k", cfg_top_k)

            result = [
                (documents[idx], score)
                for idx, score in ranked_results
                if score > threshold
            ][:top_k]

            for doc, score in result:
                doc.metadata["rerank_score"] = round(float(score), 4)

            if os.getenv("EVAL_TRIGGER") == "prompt_publish":
                _cut = [
                    (documents[idx].metadata.get("chunk_id", "?"), round(float(s), 4))
                    for idx, s in ranked_results if s <= threshold
                ][:10]
                logger.info(
                    "[RerankDebug] q=%r in=%d kept=%d threshold=%s cut_top=%s",
                    str(query)[:40], len(documents), len(result),
                    threshold, _cut,
                )

            return [doc for doc, _ in result]

        except Exception as e:
            logger.error(f"DashScope API rerank 失败：{e}")
            raise

    def _record_tokens(self, doc_count, duration_ms, total_tokens=0, status="success"):
        """写入统一用量账本，并使用同一计费结果结算预算。"""
        billing = None
        ledger_written = False
        settlement_status = "unknown"
        usage_estimated = (total_tokens or 0) <= 0 and doc_count > 0
        if usage_estimated:
            total_tokens = doc_count * 150
        try:
            from backend.infra.llm.budget import current_call_decision
            from backend.observability.llm_usage_store import (
                current_usage_attribution,
                get_llm_usage_store,
            )
            from backend.observability.tracer import current_trace_context
            trace_id, session_id = current_trace_context()
            if (total_tokens or 0) > 0:
                try:
                    from backend.infra.llm.pricing import (
                        USAGE_SOURCE_ESTIMATED,
                        USAGE_SOURCE_PROVIDER,
                        NormalizedUsage,
                        price_usage,
                    )

                    billing = price_usage(
                        self._billing_model,
                        "rerank",
                        NormalizedUsage(input_tokens=total_tokens),
                        enforce=False,
                        usage_source=(
                            USAGE_SOURCE_ESTIMATED if usage_estimated
                            else USAGE_SOURCE_PROVIDER
                        ),
                    )
                except Exception as e:
                    logger.debug(
                        "[Reranker] 用量计费失败（保留 unpriced 状态）: %s", e,
                    )
            event = {
                "component": "rerank",
                "model": self._billing_model,
                "provider": self._provider_id,
                "prompt_tokens": total_tokens,
                "completion_tokens": 0,
                "total_tokens": total_tokens,
                "duration_ms": duration_ms,
                "trace_id": trace_id or "",
                "session_id": session_id or "",
                "finish_reason": status,
            }
            event.update(current_usage_attribution())
            event["decision"] = current_call_decision()
            if billing is not None:
                event.update({
                    "billing_schema_version": 2,
                    "native_cost": float(billing.native_cost),
                    "native_currency": billing.native_currency,
                    "billed_cost_cny": float(billing.billed_cost_cny),
                    "total_cost": float(billing.billed_cost_cny),
                    "fx_rate": (float(billing.fx_rate)
                                if billing.fx_rate is not None else None),
                    "price_version": billing.price_version or "",
                    "pricing_source": billing.pricing_source,
                    "usage_source": billing.usage_source,
                    "input_cost": float(billing.input_cost_cny),
                    "cost_status": billing.cost_status,
                    "cost_usd": (float(billing.native_cost)
                                 if billing.native_currency == "USD" else 0.0),
                    "currency": billing.native_currency,
                })
            else:
                event.update({
                    "billed_cost_cny": None,
                    "total_cost": None,
                    "cost_status": "unpriced",
                    "pricing_source": "unpriced",
                    "usage_source": "unavailable",
                })
            ledger_written = bool(get_llm_usage_store().record(event))
        except Exception:
            pass
        finally:
            from backend.infra.llm.budget import record_model_usage

            priced = billing is not None and billing.cost_status in {
                "exact", "estimated",
            }
            try:
                settlement_status = record_model_usage(
                    prompt_tokens=total_tokens,
                    total_tokens=total_tokens,
                    cost=billing.billed_cost_cny if priced else None,
                    review_reason=(
                        "" if status == "success" and total_tokens > 0 and priced
                        else "rerank_usage_or_price_unavailable"
                    ),
                )
            except Exception:
                settlement_status = "accounting_error"
                logger.warning(
                    "[Reranker] 预算结算状态记录失败", exc_info=True,
                )
        return {
            "usage_status": "received" if total_tokens > 0 else "unavailable",
            "settlement_status": settlement_status,
            "usage_ledger_status": "written" if ledger_written else "write_failed",
            "price_version": billing.price_version if billing is not None else "",
            "pricing_source": (
                billing.pricing_source if billing is not None else "unpriced"
            ),
            "cost_status": billing.cost_status if billing is not None else "unpriced",
        }
