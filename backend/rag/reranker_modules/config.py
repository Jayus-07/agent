"""Reranker 运行时配置解析、预算超时守卫与数学/文本辅助函数。"""
from __future__ import annotations

import math
import os
import time
from contextvars import ContextVar
from typing import Any

from backend.config import (
    RERANK_API_FORMAT,
    RERANK_BASE_URL,
    RERANK_MODEL,
    RERANK_PROVIDER,
    model_roles,
)
from backend.infra.llm import credentials as credentials_mod
from backend.infra.llm import specialized as specialized_mod
from backend.rag.reranker_modules.compat import get_reranker_attr
from backend.shared.logger import logger

_DEFAULT_RERANK_BASE = {
    "dashscope": "https://dashscope.aliyuncs.com/api/v1",
    "jina": "https://api.siliconflow.cn/v1",
}
_DASHSCOPE_RERANK_PATH = "/services/rerank/text-rerank/text-rerank"
_JINA_RERANK_PATH = "/rerank"

_RERANK_BATCH_SIZE = max(1, int(os.getenv("RERANK_MAX_CANDIDATES", "100")))
_RERANK_MQ_MIN_BUDGET_MS = max(0.0, float(os.getenv("RERANK_MQ_MIN_BUDGET_MS", "1200")))
_RERANK_MIN_ATTEMPT_S = 0.2
_RERANK_SCORE_EPS = 1e-6

_primary_rerank_dispatch: ContextVar[Any] = ContextVar(
    "primary_rerank_dispatch", default=None,
)
_rerank_query_index: ContextVar[int | None] = ContextVar(
    "rerank_query_index", default=None,
)


class RerankLateResultDiscarded(RuntimeError):  # noqa: N818
    """Provider 已返回但共享检索 deadline 已过；只结算用量，不采用分数。"""


def _configured_rerank_model() -> str:
    """读取重排角色；无 DB 覆盖时保持历史模块常量语义。"""
    roles_mod = get_reranker_attr("model_roles", model_roles)
    model_const = get_reranker_attr("RERANK_MODEL", RERANK_MODEL)
    return roles_mod.resolve_runtime_name("rerank", model_const)


def _resolve_rerank_runtime_config(
    binding: specialized_mod.SpecializedBinding | None = None,
) -> dict[str, str]:
    """解析专项 DB 绑定；未配置时返回未配置状态，不读取旧 env。"""
    spec = get_reranker_attr("specialized_mod", specialized_mod)
    creds = get_reranker_attr("credentials_mod", credentials_mod)
    api_format = get_reranker_attr("RERANK_API_FORMAT", RERANK_API_FORMAT)
    base_url = get_reranker_attr("RERANK_BASE_URL", RERANK_BASE_URL)
    cfg_model_fn = get_reranker_attr("_configured_rerank_model", _configured_rerank_model)

    if binding is None:
        binding = spec.resolve_binding("rerank")
    if binding is None:
        cfg_model = cfg_model_fn()
        return {
            "model": cfg_model,
            "billing_model": cfg_model,
            "api_key": os.getenv("RERANK_API_KEY", "") or os.getenv("DASHSCOPE_API_KEY", "") or "local-rerank-key",
            "api_format": api_format,
            "base_url": base_url,
            "provider": "local_service" if base_url else "unknown",
        }

    credentials = creds.resolve_credentials(
        binding.provider_id,
        model_name=binding.model_name,
    )
    adapter_format = {
        "dashscope_rerank": "dashscope",
        "jina_rerank": "jina",
    }.get(binding.adapter)
    if adapter_format is None:
        raise RuntimeError(f"未知重排适配器：{binding.adapter}")
    return {
        "model": getattr(binding, "upstream_name", "") or binding.model_name,
        "billing_model": binding.model_name,
        "api_key": credentials.api_key or "",
        "api_format": adapter_format,
        "base_url": binding.base_url,
        "provider": binding.provider_id,
    }


def _resolve_rerank_fallback_binding(
    primary: specialized_mod.SpecializedBinding | None,
) -> specialized_mod.SpecializedBinding | None:
    """解析 rerank 备用绑定：llm_model_role_policy.fallback_model（内存读，零 IO）。"""
    if primary is None:
        return None
    roles_mod = get_reranker_attr("model_roles", model_roles)
    spec = get_reranker_attr("specialized_mod", specialized_mod)
    fallback_name = str(
        roles_mod.resolve_runtime_policy("rerank").fallback_model or ""
    ).strip()
    if not fallback_name or fallback_name == primary.model_name:
        return None
    try:
        binding = spec.registered_binding("rerank", fallback_name)
    except (RuntimeError, ValueError) as e:
        logger.warning(
            "[Reranker] rerank 备用模型 %s 派生绑定失败，本次按无备运行: %s",
            fallback_name, e,
        )
        return None
    if not binding.enabled:
        return None
    return binding


def _reranker_runtime_signature() -> tuple[Any, ...]:
    """返回影响重排客户端的配置签名，供已存在的 RAGPipeline 热切换。"""
    spec = get_reranker_attr("specialized_mod", specialized_mod)
    creds = get_reranker_attr("credentials_mod", credentials_mod)
    roles_mod = get_reranker_attr("model_roles", model_roles)

    binding = spec.resolve_binding("rerank")
    if binding is not None:
        fallback_name = str(
            roles_mod.resolve_runtime_policy("rerank").fallback_model or ""
        ).strip()
        return (
            "specialized",
            binding.provider_id,
            binding.adapter,
            binding.model_name,
            binding.base_url,
            repr(sorted(dict(binding.options).items())),
            creds.credentials_version(binding.provider_id),
            fallback_name,
        )
    provider = get_reranker_attr("RERANK_PROVIDER", RERANK_PROVIDER)
    api_format = get_reranker_attr("RERANK_API_FORMAT", RERANK_API_FORMAT)
    cfg_model_fn = get_reranker_attr("_configured_rerank_model", _configured_rerank_model)
    return (
        "unconfigured",
        provider,
        cfg_model_fn(),
        api_format,
        "",
        False,
    )


def _budget_deadline_at() -> float | None:
    """当前请求的检索 deadline（monotonic）；旁路调用/离线评测返回 None。"""
    from backend.rag.retrieval_budget import current_budget

    budget = current_budget()
    return None if budget is None else budget.deadline_at


def _bounded_attempt_timeout(
    provider_timeout: float,
    requested_s: float | None,
    deadline_at: float | None,
) -> float:
    """单次 HTTP 尝试可用超时 = min(Provider 超时, 指定超时, 真实剩余预算)。"""
    limit = float(provider_timeout)
    if requested_s is not None:
        limit = min(limit, float(requested_s))
    if deadline_at is not None:
        limit = min(limit, deadline_at - time.monotonic())
    return limit


def _budget_allows_extra_query(
    deadline_at: float | None, min_ms: float | None = None,
) -> bool:
    """剩余预算是否还够发起额外查询评分（原问题评分不走此守卫）。"""
    if deadline_at is None:
        return True
    default_min_ms = float(get_reranker_attr("_RERANK_MQ_MIN_BUDGET_MS", _RERANK_MQ_MIN_BUDGET_MS))
    need_s = (min_ms if min_ms is not None else default_min_ms) / 1000
    return (deadline_at - time.monotonic()) >= need_s


def _rerank_document_text(doc, limit: int = 2000) -> str:
    """Provider 侧授权文本表达：文件名标题 + 正文（截断），不含本机路径。"""
    source = str(doc.metadata.get("title") or doc.metadata.get("source") or "")
    title = source.replace("\\", "/").rsplit("/", 1)[-1][:160]
    text = f"文档：{title}\n{doc.page_content}" if title else doc.page_content
    return text[:limit]


def full_candidate_scores(
    backend, query: str, documents: list[str], deadline_at: float | None = None,
) -> list[tuple[int, float]]:
    """对同一批候选取得全部（不裁剪）评分；后端不支持时抛 TypeError。"""
    rank_all = getattr(backend, "rank_all", None)
    if callable(rank_all):
        return list(rank_all(query, documents, deadline_at=deadline_at))
    rank = getattr(backend, "rank", None)
    if callable(rank):
        return list(rank(query, documents, top_k=len(documents)))
    raise TypeError("rerank 后端不支持全候选评分")


def _backend_rerank_text(backend, doc) -> str:
    """按后端既有授权文本表达构造评分文本。"""
    builder = getattr(backend, "rerank_text", None)
    if callable(builder):
        return builder(doc)
    return (doc.page_content or "")[:2000]


def _resolve_rerank_base() -> str:
    """兼容入口：未配置时回退到 RERANK_BASE_URL。"""
    base_url = get_reranker_attr("RERANK_BASE_URL", RERANK_BASE_URL)
    return base_url or ""


def _sigmoid(x: float) -> float:
    """数值稳定的 sigmoid，把 CrossEncoder 输出的 logit 归一化到 0-1。"""
    if x >= 0:
        return 1.0 / (1.0 + math.exp(-x))
    e = math.exp(x)
    return e / (1.0 + e)
