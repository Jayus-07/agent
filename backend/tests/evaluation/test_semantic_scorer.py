"""评测语义评分器复用私有 reranker 的回归测试。"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from backend.evaluation.semantic import CrossEncoderScorer


def test_private_reranker_scores_pairs_without_loading_local_model(monkeypatch):
    """评测可复用已登记的内网重排服务，避免重复加载本地大模型。"""
    binding = SimpleNamespace(provider_id="internal-reranker")
    calls: list[tuple[str, list[str]]] = []

    class FakeReranker:
        def rank(self, query: str, documents: list[str], top_k: int):
            calls.append((query, documents))
            # 返回顺序故意与输入不同，验证分数仍对应原题顺序。
            return [(index, 0.2 + index * 0.1) for index in reversed(range(len(documents)))][:top_k]

    from backend.infra.llm import models, specialized
    from backend.rag.reranker import LocalModelLoader
    from backend.rag.reranker_modules import factory

    monkeypatch.setattr(specialized, "resolve_binding", lambda role: binding)
    monkeypatch.setattr(
        models, "get_provider_entry", lambda provider_id: {"network_scope": "private"}
    )
    monkeypatch.setattr(
        factory,
        "_build_rerank_backend_from_binding",
        lambda selected: FakeReranker(),
    )

    def fail_local_load():
        pytest.fail("私有 reranker 可用时不应加载本地 CrossEncoder")

    monkeypatch.setattr(LocalModelLoader, "is_loaded", staticmethod(lambda: False))
    monkeypatch.setattr(LocalModelLoader, "get_instance", staticmethod(fail_local_load))

    scorer = CrossEncoderScorer()
    scores = scorer.score_pairs(
        ["同一问题", "同一问题", "另一个问题"],
        ["文档甲", "文档乙", "文档丙"],
    )

    assert scores == pytest.approx([0.2, 0.3, 0.2])
    assert calls == [
        ("同一问题", ["文档甲", "文档乙"]),
        ("另一个问题", ["文档丙"]),
    ]


def test_public_reranker_binding_keeps_local_cross_encoder(monkeypatch):
    """公网绑定不被评测评分器自动调用，继续沿用本地 CrossEncoder。"""
    binding = SimpleNamespace(provider_id="public-reranker")
    model = SimpleNamespace(predict=lambda pairs: [0.0 for _ in pairs])

    from backend.infra.llm import models, specialized
    from backend.rag.reranker import LocalModelLoader

    monkeypatch.setattr(specialized, "resolve_binding", lambda role: binding)
    monkeypatch.setattr(
        models, "get_provider_entry", lambda provider_id: {"network_scope": "public"}
    )
    monkeypatch.setattr(LocalModelLoader, "is_loaded", staticmethod(lambda: False))
    monkeypatch.setattr(LocalModelLoader, "get_instance", staticmethod(lambda: model))

    scorer = CrossEncoderScorer()

    assert scorer.score_pairs(["问题"], ["答案"]) == pytest.approx([0.5])
