"""存量测试 monkeypatch 穿透与兼容辅助。"""
from __future__ import annotations

import sys
from typing import Any

from backend.config import (
    DOCS_DIRECTORY as _DEFAULT_DOCS_DIRECTORY,
)
from backend.config import (
    OVERALL_REQUEST_TIMEOUT as _DEFAULT_OVERALL_REQUEST_TIMEOUT,
)
from backend.config import (
    RAG_ANSWER_CACHE_ENABLED as _DEFAULT_RAG_ANSWER_CACHE_ENABLED,
)


def get_pipeline_attr(name: str, default: Any = None) -> Any:
    """动态读取 backend.rag.pipeline 模块级属性，支持测试 monkeypatch 穿透。"""
    mod = sys.modules.get("backend.rag.pipeline")
    if mod is not None and hasattr(mod, name):
        return getattr(mod, name)
    return default


def get_pipeline_answer_cache_enabled() -> bool:
    """获取 RAG_ANSWER_CACHE_ENABLED，优先读取 backend.rag.pipeline 上的属性。"""
    return bool(get_pipeline_attr("RAG_ANSWER_CACHE_ENABLED", _DEFAULT_RAG_ANSWER_CACHE_ENABLED))


def get_pipeline_overall_timeout() -> float:
    """获取 OVERALL_REQUEST_TIMEOUT，优先读取 backend.rag.pipeline 上的属性。"""
    val = get_pipeline_attr("OVERALL_REQUEST_TIMEOUT", _DEFAULT_OVERALL_REQUEST_TIMEOUT)
    try:
        return float(val)
    except (TypeError, ValueError):
        return float(_DEFAULT_OVERALL_REQUEST_TIMEOUT)


def get_pipeline_docs_directory() -> str:
    """获取 DOCS_DIRECTORY，优先读取 backend.rag.pipeline 上的属性。"""
    return str(get_pipeline_attr("DOCS_DIRECTORY", _DEFAULT_DOCS_DIRECTORY))
