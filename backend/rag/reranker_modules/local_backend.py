"""本地 CrossEncoder Reranker 实现与模型懒加载器。"""
from __future__ import annotations

import threading
import time
from typing import TYPE_CHECKING

from langchain_core.documents.compressor import BaseDocumentCompressor

from backend.config import (
    RERANK_SCORE_THRESHOLD,
    RERANK_TOP_K,
    RERANKER_DEVICE,
    RERANKER_MODEL_PATH,
)
from backend.rag.reranker_modules.compat import get_reranker_attr
from backend.rag.reranker_modules.config import _RERANK_BATCH_SIZE, _sigmoid
from backend.shared.logger import logger

if TYPE_CHECKING:
    from sentence_transformers import CrossEncoder


class LocalModelLoader:
    """本地 CrossEncoder 模型懒加载单例。"""
    _instance: CrossEncoder | None = None
    _loaded_at: str = ""
    _lock = threading.Lock()

    @classmethod
    def get_instance(cls) -> CrossEncoder:
        """获取或创建 CrossEncoder 实例 (线程安全双检锁)。"""
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    from sentence_transformers import CrossEncoder
                    model_path = get_reranker_attr("RERANKER_MODEL_PATH", RERANKER_MODEL_PATH)
                    device = get_reranker_attr("RERANKER_DEVICE", RERANKER_DEVICE)
                    cls._instance = CrossEncoder(model_path, device=device)
                    cls._loaded_at = __import__('datetime').datetime.now().isoformat()
                    logger.info(f"本地 reranker 模型懒加载完成：{model_path} (device={device}, at {cls._loaded_at})")
        return cls._instance

    @classmethod
    def is_loaded(cls) -> bool:
        """检查模型是否已加载。"""
        return cls._instance is not None

    @classmethod
    def reset(cls) -> None:
        """重置实例 (用于测试)。"""
        cls._instance = None
        cls._loaded_at = ""


class LocalCrossEncoderBackend(BaseDocumentCompressor):
    """本地 CrossEncoder 实现。"""

    def __init__(self):
        loader_cls = get_reranker_attr("LocalModelLoader", LocalModelLoader)
        self.__dict__['model'] = loader_cls.get_instance()
        self.__dict__['_backend_name'] = "local"

    def rank(
        self,
        query: str,
        documents: list[str],
        top_k: int = 8,
        *,
        timeout_s: float | None = None,
        deadline_at: float | None = None,
    ) -> list[tuple[int, float]]:
        """使用本地 CrossEncoder 进行重排序。"""
        if not documents:
            return []
        pairs = [(query, doc) for doc in documents]

        try:
            scores = self.model.predict(pairs)
        except Exception as e:
            logger.error(f"本地 reranker 推理失败: {e}")
            return None

        indexed_scores = list(enumerate(scores))
        indexed_scores.sort(key=lambda x: x[1], reverse=True)

        sigmoid_fn = get_reranker_attr("_sigmoid", _sigmoid)
        scored = [
            (idx, sigmoid_fn(float(score)))
            for idx, score in indexed_scores
        ]
        return scored[:top_k]

    def rank_all(
        self,
        query: str,
        documents: list[str],
        *,
        deadline_at: float | None = None,
    ) -> list[tuple[int, float]]:
        """对全部候选评分（按批控制单次输入规模）。"""
        scored: list[tuple[int, float]] = []
        total = len(documents)
        batch_size = int(get_reranker_attr("_RERANK_BATCH_SIZE", _RERANK_BATCH_SIZE))
        for start in range(0, total, batch_size):
            batch = documents[start:start + batch_size]
            rows = self.rank(query, batch, top_k=len(batch))
            for local_idx, score in rows:
                scored.append((start + local_idx, score))
        return scored

    def rerank_text(self, doc, limit: int = 2000) -> str:
        """本地后端沿用正文截断表达。"""
        return (doc.page_content or "")[:limit]

    def compress_documents(self, documents, query, **kwargs):
        """BaseDocumentCompressor 接口实现。"""
        t0 = time.monotonic()

        if not documents:
            return []

        cfg_top_k = get_reranker_attr("RERANK_TOP_K", RERANK_TOP_K)
        cfg_thresh = get_reranker_attr("RERANK_SCORE_THRESHOLD", RERANK_SCORE_THRESHOLD)

        texts = [doc.page_content[:2000] for doc in documents]
        scored_indexed = self.rank(query, texts, top_k=kwargs.get("top_k", cfg_top_k))

        if scored_indexed is None:
            for doc in documents:
                doc.metadata["rerank_unreliable"] = True
            duration_ms = (time.monotonic() - t0) * 1000
            self._record_tokens(len(texts), duration_ms, status="error")
            return list(documents)

        doc_idx_map = {idx: documents[idx] for idx, _ in scored_indexed}

        threshold = kwargs.get("threshold", cfg_thresh)
        top_k = kwargs.get("top_k", cfg_top_k)

        result = [
            (doc_idx_map[idx], score)
            for idx, score in scored_indexed
            if score > threshold
        ][:top_k]

        for doc, score in result:
            doc.metadata["rerank_score"] = round(float(score), 4)

        duration_ms = (time.monotonic() - t0) * 1000
        self._record_tokens(len(texts), duration_ms)

        return [doc for doc, _ in result]

    def _record_tokens(self, doc_count, duration_ms, status="success"):
        """写入用量账本，软失败不影响主流程。"""
        model_path = get_reranker_attr("RERANKER_MODEL_PATH", RERANKER_MODEL_PATH)
        try:
            from backend.observability.llm_usage_store import get_llm_usage_store
            from backend.observability.tracer import current_trace_context
            trace_id, session_id = current_trace_context()
            estimated_tokens = doc_count * 150
            get_llm_usage_store().record({
                "component": "rerank",
                "model": model_path,
                "provider": "local",
                "prompt_tokens": estimated_tokens,
                "completion_tokens": 0,
                "total_tokens": estimated_tokens,
                "cost_usd": 0.0,
                "duration_ms": duration_ms,
                "trace_id": trace_id or "",
                "session_id": session_id or "",
                "finish_reason": status,
            })
        except Exception:
            pass
