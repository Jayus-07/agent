# Task: Tier 16 RAG Reranker 模块化解耦重构 (reranker.py)

## 1. 目标与背景
对代码库超大单体第二梯队的 **Tier 16: `backend/rag/reranker.py`（1851 行）** 实施模块化解耦重构。
遵循马斯克五步骤（质疑需求 → 删除多余 → 简化优化 → 加快周期 → 自动化）：
- 保持 100% 存量公开/内部接口、类、方法及模块级变量的向后兼容；
- 保持 monkeypatch 穿透兼容（特别是针对 `backend.rag.reranker` 上的 `requests.post`、`get_reranker_backend`、模型配置及各策略函数）；
- 将 1851 行单体拆解至专职子包 `backend/rag/reranker_modules/`，每个专职子模块控制在 600 行以内；
- 门面 `backend/rag/reranker.py` 瘦身至 300 行以内；
- 编写专职架构守卫测试，并接入 `.github/workflows/rag_smoke.yml` 定向清单；
- 全量回归测试通过，发起 PR 并通过 CI，Squash Merge 入 main。
