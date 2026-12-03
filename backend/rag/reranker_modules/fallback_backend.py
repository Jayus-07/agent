"""rerank 主备降级与熔断隔离后端包装。"""
from __future__ import annotations

from langchain_core.documents.compressor import BaseDocumentCompressor

from backend.rag.reranker_modules.compat import get_reranker_attr
from backend.rag.reranker_modules.config import (
    _RERANK_BATCH_SIZE,
    RerankLateResultDiscarded,
)
from backend.shared.logger import logger


class FallbackRerankBackend(BaseDocumentCompressor):
    """rerank 主备后端：主失败自动降级备，主备全挂统一标记降级。"""

    def __init__(
        self,
        primary: BaseDocumentCompressor,
        fallback: BaseDocumentCompressor | None,
        *,
        primary_provider_key: str = "",
        fallback_provider_key: str = "",
    ):
        self.__dict__["primary"] = primary
        self.__dict__["fallback"] = fallback
        self.__dict__["_primary_provider_key"] = primary_provider_key
        self.__dict__["_fallback_provider_key"] = fallback_provider_key
        self.__dict__["backend_label"] = (
            f"fallback(primary={getattr(primary, '_provider_id', 'unknown')}"
            + (
                f",fallback={getattr(fallback, '_provider_id', 'unknown')}"
                if fallback is not None
                else ""
            )
            + ")"
        )

    @staticmethod
    def _provider_breaker(backend):
        from backend.infra.circuit_breaker import get_specialized_circuit_breaker

        return get_specialized_circuit_breaker(
            "rerank",
            str(getattr(backend, "_provider_id", "") or "unknown"),
            str(getattr(backend, "_billing_model", "")
                or getattr(backend, "_model", "") or "unknown"),
        )

    @staticmethod
    def _unavailable_keys(backend) -> str:
        return (
            f"{getattr(backend, '_provider_id', 'unknown')}|"
            f"{getattr(backend, '_endpoint', '')}|{getattr(backend, '_model', '')}"
        )

    def _mark_primary_recovered(self) -> None:
        """备成功后清除主失败写入的请求级不可用标记。"""
        if not self._primary_provider_key:
            return
        try:
            from backend.rag.context import get_context

            get_context().rerank_unavailable.discard(self._primary_provider_key)
        except Exception:  # noqa: BLE001
            pass

    def _mark_all_unavailable(self) -> None:
        """主备全挂：统一写入请求级不可用标记。"""
        try:
            from backend.rag.context import get_context

            unavailable = get_context().rerank_unavailable
            for key in (self._primary_provider_key, self._fallback_provider_key):
                if key:
                    unavailable.add(key)
        except Exception:  # noqa: BLE001
            pass

    def _call_with_breaker(self, backend, invoke):
        """按后端专属熔断器调用；OPEN 与失败均由调用方决定是否降级。"""
        breaker = self._provider_breaker(backend)
        return breaker.call(invoke, ignore=(RerankLateResultDiscarded,))

    def _score_via(self, backend, query, documents, top_k, timeout_s, deadline_at):
        """经熔断器对单个后端发起评分；成功清除主侧不可用标记。"""
        result = self._call_with_breaker(
            backend,
            lambda: backend.rank(
                query, documents, top_k=top_k,
                timeout_s=timeout_s, deadline_at=deadline_at,
            ),
        )
        if backend is not self.primary:
            self._mark_primary_recovered()
        return result

    def _score_with_fallback(self, query, documents, top_k, timeout_s, deadline_at):
        """主备评分入口：主 → 备 → 全挂标记。"""
        if self.fallback is None:
            try:
                return self._score_via(
                    self.primary, query, documents, top_k, timeout_s, deadline_at,
                )
            except RerankLateResultDiscarded:
                raise
            except Exception:
                self._mark_all_unavailable()
                raise

        try:
            return self._score_via(
                self.primary, query, documents, top_k, timeout_s, deadline_at,
            )
        except RerankLateResultDiscarded:
            raise
        except Exception as primary_exc:
            logger.warning(
                "[Rerank] 主重排失败（%s），降级备用重排（provider=%s）",
                type(primary_exc).__name__,
                getattr(self.fallback, "_provider_id", "unknown"),
            )
        try:
            return self._score_via(
                self.fallback, query, documents, top_k, timeout_s, deadline_at,
            )
        except RerankLateResultDiscarded:
            raise
        except Exception as fallback_exc:
            logger.warning(
                "[Rerank] 备用重排同样失败（%s），本轮按重排不可用降级",
                type(fallback_exc).__name__,
            )
            self._mark_all_unavailable()
            raise

    def rank(
        self,
        query: str,
        documents: list[str],
        top_k: int = 8,
        *,
        timeout_s: float | None = None,
        deadline_at: float | None = None,
    ) -> list[tuple[int, float]]:
        if not documents or top_k <= 0:
            return []
        return self._score_with_fallback(
            query, documents, top_k, timeout_s, deadline_at,
        )

    def rank_all(
        self,
        query: str,
        documents: list[str],
        *,
        deadline_at: float | None = None,
    ) -> list[tuple[int, float]]:
        """对全部候选评分（不裁剪），按批切分；每批走主备逻辑。"""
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

    def rerank_text(self, doc, limit: int = 2000) -> str:
        """候选评分文本统一用主后端表达。"""
        return self.primary.rerank_text(doc, limit=limit)

    def compress_documents(self, documents, query, **kwargs):
        """单查询路径：主备各走一次 compress_documents，失败语义同评分入口。"""
        if not documents:
            return []
        try:
            return self._call_with_breaker(
                self.primary,
                lambda: self.primary.compress_documents(documents, query, **kwargs),
            )
        except RerankLateResultDiscarded:
            raise
        except Exception as primary_exc:
            if self.fallback is None:
                logger.warning(
                    "[Rerank] 主重排失败且无备用（%s），本轮按重排不可用降级",
                    type(primary_exc).__name__,
                )
                self._mark_all_unavailable()
                raise
            logger.warning(
                "[Rerank] 主重排失败（%s），降级备用重排（provider=%s）",
                type(primary_exc).__name__,
                getattr(self.fallback, "_provider_id", "unknown"),
            )
        try:
            result = self._call_with_breaker(
                self.fallback,
                lambda: self.fallback.compress_documents(documents, query, **kwargs),
            )
            self._mark_primary_recovered()
            return result
        except RerankLateResultDiscarded:
            raise
        except Exception as fallback_exc:
            logger.warning(
                "[Rerank] 备用重排同样失败（%s），本轮按重排不可用降级",
                type(fallback_exc).__name__,
            )
            self._mark_all_unavailable()
            raise
