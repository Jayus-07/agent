# 评测数据集盘点（2026-11-07 更新）

> 位置：`backend/evaluation/datasets/`。加载入口统一为 `backend/evaluation/dataset/loader.py::load_dataset(module, selection)`。
> 优先级：`selection`（suites/）→ `{module}/cases.jsonl`（V3 canonical）→ `{module}/` 目录分片 → 顶层 `{module}_v2.json` / `{module}_test_kb.json` / `{module}.json`。文件名含 `.deprecated.` 一律跳过。

## 各模块现状

| 模块 | Canonical | 条数 | 版本 | 加载方式 | 备注 |
|------|-----------|------|------|----------|------|
| rag | `rag/cases.jsonl` | 24 | 6.0.0-desktop-candidate.1 | `load_dataset('rag')` | `desktop_upload_smoke`(8) / `desktop_upload_full`(24)，对应 `rag_eval_kb` 的 28 份上传样本 |
| planner | `planner/cases.jsonl` | 20 | v2.0 | `load_dataset('planner')` | 业务域和 capability 对齐当前平台；每条样本锁定完整依赖边和步骤范围，hash 由 manifest 校验 |
| cs | `cs/cases.jsonl` | 324 | v2.2 | `load_dataset('cs')` | 2026-09-19 锁版 320 条（20 v1 + 300 cs-v2）；2026-11-02 P2 修订升 v2.1（faq 标注口径同源化 + intent→target 映射矛盾修复）、P3 收编 4 条候选（t_balance_query×2 / t_order_cancel×2，词表扩圈后回放全绿）升 v2.2。依据见 manifest notes。消费：决策层回放门禁 `backend/tests/customer_service/test_cs_decision_replay.py`（离线口径 284/244，multi_turn 与 safety-risk 显式 skip）+ 词表门禁 `cs/gate/`（test_cs_eval_gate）；管理端评测中心已接线（2026-11-02 P4：dataset_key `cs_locked_v2_2`，domain=cs，v1.0.0 版本 324 cases，offline run 324/324 pass）|
| sql | `sql/cases.jsonl` | 15 | v1.1 | `load_dataset('sql')` | 含 S014~S017 安全用例；已退役的竞品采集域问题为 no_table 拒答 |
| e2e | `e2e/cases.jsonl` | 25 | v1.0 | `load_dataset('e2e')` | manifest case_count 2026-09-15 由 13 校正为 25 |
| travel-provider | `travel-provider/cases.jsonl` | 8 | v1.0 | `load_dataset('travel-provider')` | Fake Provider 离线探针；`manifest.content_hash` 锁定样本，真实第三方链路见 `backend/scripts/e2e_travel_providers.py` |
| planner_params | `planner_params.json` | 6 | v1.0 | `backend/tests/evaluation/test_planner_params.py` 直读 | live 模式（真实 LLM）参数填充集，路径被测试硬引用，**勿移动** |
| tool_selector | `tool_selector_eval.json` | 63 | v1.4 | `backend/evaluation/run_tool_selector_eval.py` | FC 工具选择独立跑批，不走统一 loader；同一标签集也供 `run_router_candidate_eval.py` 使用，后者忽略样本中的固定候选快照 |

## 特殊文件

- `rag_test_kb.json`（v4.0，103 条）：迁移期兼容数据；知识库注册源为 `backend/config/knowledge_base.py` 中的旧 KB `rag_test_kb`，仍被部分检索/indexer 测试引用。新的 RAG 评测使用 `rag/cases.jsonl` 和 `rag_eval_kb` fixture。
- `rag.v1.deprecated.json` / `rag_v2.deprecated.json`：历史存档，loader 自动跳过。
- `cs.v1.deprecated.json`：旧 cs 集（ID CS001~020），与新集零交集，2026-09-15 标记弃用。
- `cs/v2.deprecated/`：cs-v2 生成中间分片归档（2026-11-02 治理定案，由 `cs/v2/` 改名）。304 条 = 与锁版逐字段一致的 300 条 + 4 条候选（t_balance_query×2 / t_order_cancel×2；P2 评审规则层无覆盖暂不收编，P3 词表扩圈后回放全绿并已按锁版流程收编进 v2.2，本目录仅存历史归档）。锁版 `cs/cases.jsonl` 是唯一事实源，分片不再维护；后续增补一律走锁版升版流程（升版本号 + 重算 sha256）。
- `planner.v1.deprecated.json`：迁移前的顶层 planner.json 原件留档。
- `sql_v2/` 至 `sql_v5/` 是不可变历史快照，不再接受新评测加载。`sql_v6/cases.jsonl` 是 65 条 SQL 候选基线，含已退役 crawler 来源题拒答用例和 20 条零售 ERP 合成用例；`sql_retail_erp_v1/` 是已并入 v6 的历史组成集。`sql_v7/cases.jsonl` 在 v6 上修正 SC-002、SC-107、SC-112、SC-125，仍保留 65 条，并验证销量/销售额排名过滤已取消订单；该候选不进入默认 SQL 集。结果级 live 评测可用 `--module sql --dataset sql_v7/cases.jsonl --live --no-ragas`，需在共享环境空闲、服务健康且获准时运行。
- `sql/cases.v1.0.deprecated.jsonl` 与 `sql/manifest.v1.0.deprecated.json` 只用于历史审计；当前有效默认 SQL 集为 v1.1，竞品采集域问题仅作为 `no_table` 拒答样例，不允许生成或评测 `crawler.competitor_*` 查询。
- `sql/golden_v2.deprecated.jsonl` 是旧 SQL Golden 的重复归档副本；loader 会拒绝 `.deprecated.` 文件，所有 SQL 用例加载入口也会拒绝 gold SQL/目标表引用已退役 crawler 表。
- `GROUND_TRUTH_ENRICHMENT_PLAN.md`：数据集增强计划文档（历史）。

## 维护约定

1. 新增/修改用例一律改 `{module}/cases.jsonl`；rag 模块改完记得同步受影响的 suites（suite 只存 case_id 引用，不会自动适配期望变化）。
2. manifest 的 `case_count` 必须与 cases.jsonl 行数一致（本次发现 e2e 曾失同步）。
3. 版本锁定的 canonical 数据集必须在 manifest 写 `content_hash`；已有 hash 不匹配时按新版本流程治理，不要静默重刷。
4. 弃用集不删除，改名加 `.deprecated.` 中缀 + `_DEPRECATED`/`_replacement` 字段，loader 与 storage 均按此约定拦截。
5. Planner 样本必须声明 capability、`should_not_contain`、`min_steps`、`max_steps` 和完整 `edges`。样本期望边用 `{from, to}` 表示“前置 capability → 依赖它的 capability”；模型原始 Plan 的 `edges` 则按目标步骤 ID 映射其依赖步骤 ID。改题时同步升版本、重算内容 hash，并运行 Planner 离线契约测试。

## 模块 ↔ 测试知识库对照（2026-10-08 修正版，manifest kb_id 为权威）

> 口径：**独立测试库 = audience=test 的隔离库**（合成/受控数据，禁止对客，UI 按设计不可见、
> 只能内部脚本/fixture 灌数）。cs_faq/travel/policy_general 均为**生产对客检索库**，
> 不得声明为测试库，不得灌测试性质语料。测试库（audience=test）仅 super_admin 主体可见/可用（authz include_test 口径，2026-10-08 拍板），UI 上传/检索治理用，对客链路恒不可见。

| 模块 | kb_id | 性质 | 说明 |
|------|-------|------|------|
| rag | `rag_eval_kb` | ✅ 唯一独立测试库（audience=test） | 当前桌面上传候选版含 24 道问答、28 份正式 fixture；详见 `fixtures/rag_eval_kb/README.md`。旧 data/docs 目录仅作兼容留存；UI 不可见，走 fixture/脚本灌数 |
| cs | `cs_eval_kb` | ✅ 独立测试库（audience=test，2026-10-08 建） | `graph_only` 不检索；登记的 `full_path` suite 仅在服务器内部评测 scope 中检索该库，普通客服仍按 customer 授权访问生产 `cs_*`。合成语料/事实来源见 `fixtures/cs_eval_kb/manifest.json`；显式导入需调用 embedding Provider，当前离线验收未导入或运行 Live |
| travel | `travel_eval_kb` | ✅ 独立测试库（audience=test，2026-10-08 建） | 离线评测零检索依赖；合成测试语料存此库；live 探针仍走生产库 travel，接线为后续任务 |
| sql | （空） | 非 RAG | NL2SQL 直连业务库 agent_business |
| planner | （空） | 无检索依赖 | 只评任务拆解 |
| e2e | （空） | 无检索依赖 | Graph 故障注入 |

`content_hash` 只锁 cases.jsonl，manifest 加字段不触发不可变锁。
