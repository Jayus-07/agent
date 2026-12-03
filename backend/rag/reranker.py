"""Reranker Module — CrossEncoder + Cloud API Integration 兼容门面。

架构解耦说明：
  底层实现已物理拆解至 backend.rag.reranker_modules 专职子包：
  - compat: 测试 monkeypatch 穿透适配器
  - config: 运行时配置解析、备用绑定、热切换签名与预算/文本工具
  - dashscope_backend: Cloud Reranker (DashScope / Jina) HTTP 实现与记账
  - fallback_backend: 主备自动降级与熔断隔离后端 FallbackRerankBackend
  - local_backend: 本地 CrossEncoder 懒加载与推理后端
  - factory: 后端选择工厂与 TokenTracker 单例
  - scoring: 多查询并发评分、数据校验与 max 聚合排序
  - compressor: LangChain DocumentCompressor 高层入口 RerankCompressor
  本模块作为 100% 向后兼容门面，对外统一重新导出全部符号。
"""
from __future__ import annotations

import requests  # noqa: F401
from langchain_core.documents.compressor import BaseDocumentCompressor  # noqa: F401

try:
    import dashscope  # noqa: F401
    DASHSCOPE_AVAILABLE = True
except ImportError:
    DASHSCOPE_AVAILABLE = False

from backend.config import (  # noqa: F401
    ENV_MODE,
    RERANK_API_FORMAT,
    RERANK_BASE_URL,
    RERANK_MODEL,
    RERANK_PROVIDER,
    RERANK_SCORE_THRESHOLD,
    RERANK_TIMEOUT,
    RERANK_TOP_K,
    RERANKER_DEVICE,
    RERANKER_MODEL_PATH,
    TOKEN_USAGE_LOG_PATH,
    model_roles,
)
from backend.infra.llm import credentials as credentials_mod  # noqa: F401
from backend.infra.llm import specialized as specialized_mod  # noqa: F401
from backend.infra.token_tracker import TokenTracker, create_tracker_for_rerank  # noqa: F401
from backend.rag.reranker_modules import (  # noqa: F401
    _DASHSCOPE_RERANK_PATH,
    _DEFAULT_RERANK_BASE,
    _JINA_RERANK_PATH,
    _RERANK_BATCH_SIZE,
    _RERANK_MIN_ATTEMPT_S,
    _RERANK_MQ_MIN_BUDGET_MS,
    _RERANK_SCORE_EPS,
    DashScopeReranker,
    FallbackRerankBackend,
    LocalCrossEncoderBackend,
    LocalModelLoader,
    RerankCompressor,
    RerankLateResultDiscarded,
    _backend_rerank_text,
    _bounded_attempt_timeout,
    _budget_allows_extra_query,
    _budget_deadline_at,
    _build_rerank_backend_from_binding,
    _configured_rerank_model,
    _get_tracker,
    _is_real_score,
    _is_valid_index,
    _primary_rerank_dispatch,
    _query_scorer,
    _read_runtime_queries,
    _rerank_document_text,
    _rerank_query_index,
    _reranker_runtime_signature,
    _reranker_tracker,
    _resolve_rerank_base,
    _resolve_rerank_fallback_binding,
    _resolve_rerank_runtime_config,
    _sigmoid,
    _supports_full_scoring,
    aggregate_multi_query_scores,
    full_candidate_scores,
    get_reranker_backend,
    validate_rerank_scores,
)

__all__ = [
    "BaseDocumentCompressor",
    "DASHSCOPE_AVAILABLE",
    "DashScopeReranker",
    "ENV_MODE",
    "FallbackRerankBackend",
    "LocalCrossEncoderBackend",
    "LocalModelLoader",
    "RERANKER_DEVICE",
    "RERANKER_MODEL_PATH",
    "RERANK_API_FORMAT",
    "RERANK_BASE_URL",
    "RERANK_MODEL",
    "RERANK_PROVIDER",
    "RERANK_SCORE_THRESHOLD",
    "RERANK_TIMEOUT",
    "RERANK_TOP_K",
    "RerankCompressor",
    "RerankLateResultDiscarded",
    "TOKEN_USAGE_LOG_PATH",
    "TokenTracker",
    "_DASHSCOPE_RERANK_PATH",
    "_DEFAULT_RERANK_BASE",
    "_JINA_RERANK_PATH",
    "_RERANK_BATCH_SIZE",
    "_RERANK_MIN_ATTEMPT_S",
    "_RERANK_MQ_MIN_BUDGET_MS",
    "_RERANK_SCORE_EPS",
    "_backend_rerank_text",
    "_bounded_attempt_timeout",
    "_budget_allows_extra_query",
    "_budget_deadline_at",
    "_build_rerank_backend_from_binding",
    "_configured_rerank_model",
    "_get_tracker",
    "_is_real_score",
    "_is_valid_index",
    "_primary_rerank_dispatch",
    "_query_scorer",
    "_read_runtime_queries",
    "_rerank_document_text",
    "_rerank_query_index",
    "_reranker_runtime_signature",
    "_reranker_tracker",
    "_resolve_rerank_base",
    "_resolve_rerank_fallback_binding",
    "_resolve_rerank_runtime_config",
    "_sigmoid",
    "_supports_full_scoring",
    "aggregate_multi_query_scores",
    "create_tracker_for_rerank",
    "credentials_mod",
    "full_candidate_scores",
    "get_reranker_backend",
    "model_roles",
    "requests",
    "specialized_mod",
    "validate_rerank_scores",
]
