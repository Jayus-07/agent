"""Reranker 后端工厂与 TokenTracker 单例。"""
from __future__ import annotations

from pathlib import Path

from langchain_core.documents.compressor import BaseDocumentCompressor

from backend.config import (
    RERANK_PROVIDER,
    RERANK_TIMEOUT,
    RERANKER_MODEL_PATH,
    TOKEN_USAGE_LOG_PATH,
)
from backend.infra.llm import specialized as specialized_mod
from backend.infra.token_tracker import TokenTracker, create_tracker_for_rerank
from backend.rag.reranker_modules.compat import get_reranker_attr, set_reranker_attr
from backend.rag.reranker_modules.config import (
    _configured_rerank_model,
    _resolve_rerank_fallback_binding,
    _resolve_rerank_runtime_config,
)
from backend.rag.reranker_modules.dashscope_backend import DashScopeReranker
from backend.rag.reranker_modules.fallback_backend import FallbackRerankBackend
from backend.rag.reranker_modules.local_backend import LocalCrossEncoderBackend
from backend.shared.logger import logger

_reranker_tracker = None


def _get_tracker() -> TokenTracker:
    """懒加载 TokenTracker。"""
    global _reranker_tracker
    tracker = get_reranker_attr("_reranker_tracker", _reranker_tracker)
    if tracker is None:
        provider = get_reranker_attr("RERANK_PROVIDER", RERANK_PROVIDER)
        log_path = get_reranker_attr("TOKEN_USAGE_LOG_PATH", TOKEN_USAGE_LOG_PATH)
        model_path = get_reranker_attr("RERANKER_MODEL_PATH", RERANKER_MODEL_PATH)
        cfg_model_fn = get_reranker_attr("_configured_rerank_model", _configured_rerank_model)
        tracker = create_tracker_for_rerank(
            log_path=str(Path(log_path).expanduser().resolve()),
            model_name=cfg_model_fn() if provider == "cloud" else model_path,
            backend=provider,
        )
        _reranker_tracker = tracker
        set_reranker_attr("_reranker_tracker", tracker)
    return tracker


def _build_rerank_backend_from_binding(
    binding: specialized_mod.SpecializedBinding | None,
) -> DashScopeReranker:
    """按显式绑定构造重排后端（主备共用；不改全局角色缓存）。"""
    resolve_cfg_fn = get_reranker_attr("_resolve_rerank_runtime_config", _resolve_rerank_runtime_config)
    runtime_config = resolve_cfg_fn(binding)
    api_key = runtime_config["api_key"]
    if not api_key:
        raise RuntimeError(
            f"重排供应商 {binding.provider_id} 未配置可用的 API Key，"
            "请先在管理端测试并保存重排模型。"
        )
    dash_cls = get_reranker_attr("DashScopeReranker", DashScopeReranker)
    timeout = get_reranker_attr("RERANK_TIMEOUT", RERANK_TIMEOUT)
    return dash_cls(
        api_key=api_key,
        timeout=timeout,
        model=runtime_config["model"],
        api_format=runtime_config["api_format"],
        base_url=runtime_config["base_url"],
        provider_id=runtime_config["provider"],
        billing_model=runtime_config["billing_model"],
    )


def get_reranker_backend() -> BaseDocumentCompressor:
    """获取 reranker 后端实例。"""
    spec = get_reranker_attr("specialized_mod", specialized_mod)
    provider = get_reranker_attr("RERANK_PROVIDER", RERANK_PROVIDER)
    model_path = get_reranker_attr("RERANKER_MODEL_PATH", RERANKER_MODEL_PATH)

    binding = spec.resolve_binding("rerank")
    if provider == "cloud" or binding is not None:
        build_fn = get_reranker_attr("_build_rerank_backend_from_binding", _build_rerank_backend_from_binding)
        resolve_fb_fn = get_reranker_attr("_resolve_rerank_fallback_binding", _resolve_rerank_fallback_binding)
        fallback_cls = get_reranker_attr("FallbackRerankBackend", FallbackRerankBackend)

        primary = build_fn(binding)
        logger.info(
            f"[Reranker] 主重排后端初始化完成 "
            f"(provider={primary._provider_id}, model={primary._model})"
        )
        fallback_binding = resolve_fb_fn(binding)
        if fallback_binding is None:
            return primary
        try:
            fallback = build_fn(fallback_binding)
        except (RuntimeError, ValueError) as e:
            logger.warning(
                "[Reranker] 备用重排后端构建失败，按无备运行: %s", e,
            )
            return primary
        logger.info(
            "[Reranker] 主备重排初始化完成 "
            f"(primary={primary._provider_id}/{primary._model}, "
            f"fallback={fallback._provider_id}/{fallback._model})"
        )
        return fallback_cls(
            primary,
            fallback,
            primary_provider_key=(
                f"{primary._provider_id}|{primary._endpoint}|{primary._model}"
            ),
            fallback_provider_key=(
                f"{fallback._provider_id}|{fallback._endpoint}|{fallback._model}"
            ),
        )

    logger.info(f"[Reranker] Local 模式初始化完成 (model={model_path})")
    local_cls = get_reranker_attr("LocalCrossEncoderBackend", LocalCrossEncoderBackend)
    return local_cls()
