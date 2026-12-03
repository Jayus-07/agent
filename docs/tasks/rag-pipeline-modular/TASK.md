# Task: Tier 15 RAG Pipeline 模块化解耦重构 (pipeline.py)

## 1. 目标与背景
对代码库超大单体第二梯队的 **Tier 15: `backend/rag/pipeline.py`（1873 行）** 实施模块化解耦重构。
遵循马斯克五步骤（质疑需求 → 删除多余 → 简化优化 → 加快周期 → 自动化）：
- 保持 100% 存量公开/内部接口、类、方法及模块级变量的向后兼容；
- 保持 monkeypatch 穿透兼容（特别是针对 `backend.rag.pipeline` 模块级符号的 mock）；
- 将 1873 行单体拆解至专职子包 `backend/rag/pipeline_modules/`，每个专职子模块控制在 600 行以内；
- 门面 `backend/rag/pipeline.py` 瘦身至 400 行以内（消减 75% 以上）；
- 编写专职架构守卫测试，并接入 `.github/workflows/rag_smoke.yml` 定向清单；
- 全量回归测试通过，发起 PR 并通过 CI，Squash Merge 入 main。

## 2. 验收标准
1. `backend/rag/pipeline.py` 物理行数 <= 400 行；
2. 子包 `backend/rag/pipeline_modules/` 内子模块物理行数均 <= 600 行；
3. 架构守卫测试覆盖：行数限制、专职子模块完整性、导出符号完整性、Pipeline 类方法/属性契约；
4. 存量全部 RAG Pipeline 核心测试 100% 绿灯；
5. CI 门禁全绿并通过 PR 合并到 main；
6. 严格按工作树规范清理与收尾。
