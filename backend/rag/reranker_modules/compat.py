"""存量测试 monkeypatch 穿透与兼容辅助。"""
from __future__ import annotations

import sys
from typing import Any


def get_reranker_attr(name: str, default: Any = None) -> Any:
    """动态读取 backend.rag.reranker 模块级属性，支持测试 monkeypatch 穿透。"""
    mod = sys.modules.get("backend.rag.reranker")
    if mod is not None and hasattr(mod, name):
        return getattr(mod, name)
    return default


def set_reranker_attr(name: str, value: Any) -> None:
    """同步更新宿主模块状态变量（如 _reranker_tracker）。"""
    mod = sys.modules.get("backend.rag.reranker")
    if mod is not None:
        setattr(mod, name, value)
