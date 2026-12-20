# 评测中心验收续记（2026-12-10）

本文件只追加本轮可复核证据，不替代原 `EVAL-001–018` 与 `EVAL-N01–N09` 判据，也不修改 Excel 台账。整批验收仍未通过。

## 环境

- 工作树：`D:/Program Files/workplace/agent-eval-browser-qa-20261207`
- 分支 / HEAD：`codex/eval-center-ui-closeout-20261209` / `8b8903dcc595`
- 浏览器入口：`http://127.0.0.1:3200/evaluations/center`
- 页面身份：本机测试超级管理员；桌面 1440×900。
- 当前前端构建：`ErZSUQoAcyA2Xw3gmVRTP`；镜像摘要 `sha256:1e0aceb1c344b9bdc893a6f4e7f7bb257c074fb6743afe5a2ba5503530b0b8a4`；`frontend-admin` 健康运行。后端 `app` 镜像摘要 `sha256:b6fa21535b8420d6bfa9cba5319e48c6d6b13610a358046052bf4ccda664f366`，健康检查正常；`/health` 标记 `commit=8b8903d`、`dirty=true`、迁移 159 已应用。Worker 镜像和运行状态未动。
- 管理端按容器上已有的七个 Compose 文件重建，Next.js build、类型检查和 45 个静态页面生成通过。后端只在原 `agent` Compose 中重建 `app`，不依赖或重建 Worker；其 Compose 文件列表是候选工作树的 `docker-compose.yml`、本地部署配置、CPU 覆盖和现有 Ragas 取消覆盖。未起新栈、未改数据库卷。
- 后端临时镜像沿用已有覆盖 Dockerfile，加入本次修改的 `observability.py`；构建时该 Dockerfile 的无缓存步骤下载了 RapidFuzz 3.14.5（3.2 MB），本次没有改依赖锁文件。管理端和 `app` 均已恢复健康，无 OOM 或重启计数。
- 所用配置列表与旧管理端容器标签一致：项目 `agent` 的 `docker-compose.yml`、`部署/prod-4c8g/docker-compose.local.yml`、`agent-cutover-cpuset-20261209.yml`、`eval-qa-isolated-queue-20261209.yml`、`eval-center-frontend-admin-context-20261209.yaml`、`eval-center-frontend-admin-flow-20261209.yaml`、`eval-center-frontend-admin-flow-r2-20261209.yaml`。没有读取或替造密钥。
- 本轮没有新建评测运行或候选，没有重新提交 Ragas 生成任务，也没有写数据库。

## 本轮新增实证

### 1. 题集分页刷新缺陷已在源码修复并通过定向测试

- RAG 管理端题集深链带 `dataset_page=1` 时，列表尚在加载，页面先把题数当作 0，随后把 URL 中的页码清掉；刷新后回到第一页。
- 新增回归用例先失败，实际捕捉到加载期间两次 `router.replace` 删除页码；随后在校正页码时增加“等数据加载结束”的条件。
- `EvaluationDatasetWorkspace.test.tsx` 定向验证：5 项通过。
- 新前端构建后已实机复验：在 RAG 管理端题集列表翻到第 2 页，URL 是 `?tab=datasets&domain=rag&dataset_page=1`；按 F5 后仍是第 2/2 页，列表数据已加载，没有被重置到第一页。页面版本为本节所列的新 BUILD_ID。

### 2. 失败 Trace 候选目前只能证明合成路径，不能证明真实回流

- RAG 的“失败 Trace”候选筛选出 1 条：候选 `df046234…`，来源信息带 `synthetic_1794415331730`，发生模块显示“模块未记录”。
- 候选详情把 Trace 回答标为调查线索，证据为 0 条，并明确要求先补来源证据；“核验通过”按钮禁用。这一保护符合预期。
- 候选关联 Trace `dc0d70edbce8` 页面显示“无法查看此 Trace”；同一页面请求 `/api/observability/traces/dc0d70edbce8` 返回 404。该候选的 Trace 关系不可追溯，不能算真实 Trace 到题集的闭环。
- 失败 Trace 列表读取 `/api/observability/traces?limit=10&offset=0&status=error&query=rag&exclude_running=true` 返回 200、10 条。列表可读不等于这些数据是本轮真实模型运行。
- 页面证据：
  - [Trace 链接 404 截图](C:/Users/wh/Documents/ChatGPT/agent/.playwright-mcp/eval-trace-link-404-20261210.png)
  - [候选无证据且不可批准截图](C:/Users/wh/Documents/ChatGPT/agent/.playwright-mcp/eval-trace-candidate-no-evidence-20261210.png)

### 3. 当前 SQL 运行是离线合同检查，不是真查库

- 已有运行 `33dc1c98-abaf-5d24-bed3-93d823a5cf69`：1/1 完成，模式 `offline`，对象版本 `legacy-sql-v1`，类型 `contract_check`，门禁结论 `INVALID`。
- 逐题结果显示静态检查；没有执行 SQL 查询、没有模型回答，也没有业务 Trace。因此只能算离线合同链路，不算真实 SQL 数据库验收。
- 目前没有已证明安全的专用 SQL 合成数据库路径；不向共享业务库运行题目。

### 4. 可运行方案列表与执行方式

- 运行页有六项模块导航，但对象下拉只列 SQL、RAG、客服三个评测对象；进入旅游、Planner / Tool、企业助手 E2E 后没有对象可选。
- RAG 当前有 2 套可运行题集（各 1 题）和对应方案，执行器显示 `legacy-rag-v1`；运行表单当前默认选择“不调用模型”的离线模式。可选的 RAGAS / 在线组合方式只是表单选项，本轮没有启动运行，不能当成模型或 RAGAS 评分证据。
- [RAG 方案选择截图](C:/Users/wh/Documents/ChatGPT/agent/.playwright-mcp/eval-rag-suite-selection-no-submit-20261210.png)
- 任务中心把 SQL Run 对应异步任务显示为“成功”，但该 Run 自身的质量门禁是 `INVALID`。任务执行成功只表示流程到达终态，不代表答案质量通过。

### 5. 运行选择、历史和对比的现状

- 运行页选择 SQL 对象和 RE-001 版本时能带出相符方案；界面说明此方案是离线规则/合同检查。选择路径通过只读核对，没有创建新 Run。
- 历史按 SQL 对象筛选会带服务端筛选参数，刷新后仍显示同一组 2 条记录。全部历史页合并多来源记录，但没有统一分页；当前观察到 78 条，长期记录增长后不能充分追溯。
- 选择不同题集/版本的两次运行后，对比接口正确返回 `comparable=false`，说明题集版本、快照和案例覆盖不兼容，且没有伪造分数。新前端实机显示“已选两次运行；开始后会先检查题集版本、快照和样本口径”，按钮为“校验并对比”；点击后显示 5 项不兼容原因，不出现对比成绩。截图：[新版不兼容运行对比结果](C:/Users/wh/Documents/ChatGPT/agent/.playwright-mcp/eval-compare-incompatible-new-build-20261210.png)。
- 前端重建前用旧运行页再现过同一问题：选 `33dc1c98…`（SQL 首套 RE-001）与 `cb79c9f2…`（F1 导入审核样本），提交前仍提示可以开始。服务端返回 `comparable=false`，列出 Suite 版本、快照、Golden 版本、Gate 和逐例覆盖 5 项不一致；没有分数。重建后的现场复测见上一条，提示已修正。旧页截图：[修正前的不兼容运行对比](C:/Users/wh/Documents/ChatGPT/agent/eval-compare-incompatible-clean-20261210.png)。
- 新 BUILD_ID 下重新打开 SQL Run `33dc1c98…` 的逐题详情，仍对应 Case `df08e639-cede-4373-812f-0b9dbd0f0230`、题集 RE-001 v1.0.0 和方案 v1.0.0；详情展示问题、gold_sql、期望表和离线检查结果，明确未连数据库、未执行查询、无生成答案、无评分指标、无 Trace。逐题显示规则检查通过 1/1，整场 Gate 仍为“结果无效”，不会把静态检查伪装成 SQL 质量通过。[新版 SQL 逐题详情截图](C:/Users/wh/Documents/ChatGPT/agent/.playwright-mcp/eval-sql-case-detail-new-build-20261210.png)
- 另一个旧 Run `96714755-dab8-520b-97cd-7e699e132f4f` 与生成任务 `b47ae432…` 是两件事。刷新后仍显示排队、0/1、无逐题结果，方案为 `QA-EVAL-20261208-01`，页面显示未绑定评测对象、题集名称未记录；本轮没有取消或重提。

### 6. Ragas 任务 Trace 关联已做源码修复，尚未上线实测

- 源码核对发现：Ragas 生成会创建 Trace，但原先没有把 Trace ID 写回任务记录；通用 Graph 任务执行器有这一步，`rag_eval` 路径则直接执行生成任务，绕过了通用执行器。
- 在 `backend/evaluation/dataset/synthetic.py` 给新 Trace 加 `task_id` 标签，并调用任务服务的 `set_trace_id` 写入关联；关联失败只记日志，不阻断候选生成。没有改动重跑或续跑当前任务的状态逻辑。
- 在 `backend/tests/evaluation/test_dataset_enterprise_extensions.py` 增加定向断言，核对任务 ID 标签和任务记录的 Trace ID 写入调用。
- 实际验证：`py_compile` 通过；定向 pytest 为 `1 passed`（66.78 秒）。测试启动时出现一次非致命的任务表连接池 15 秒超时告警；本用例 mock 了 Trace 写回，没有对数据库写入，因此这项只证明代码调用关系，不证明数据库实写成功。
- 该修改尚未进入运行中的 Worker，也没有生成新任务验证。已取消的 `b47ae432…` 不可作为修复后的实测；任务超时原因仍未定位，不能宣称 Ragas 生成链路已恢复。

## 仍未验或受阻

- Ragas 生成任务 `b47ae432-9a03-49f8-bebd-eb1f9b703a7e` 在任务中心显示“已取消”，队列 `eval_center_qa_fix_20261209`，Worker `evaluation-worker@fcd3bbe2719b`，Celery ID `b254eeab-20f8-4a3c-b5c2-3b7f9346a03a`，Trace ID 为空、没有节点记录。任务输入为 5 题，类型分配是单跳 3、多跳抽象 1、多跳具体 1；没有生成候选。任务耗时约 55 分钟后因无有效执行租约被管理员取消。本轮未重提。
- Worker 日志曾记录 Trace `74efbe1c3c7d`，但按正常管理端 Trace 链接打开后页面提示无法查看，`GET /api/observability/traces/74efbe1c3c7d` 返回 404。当前任务详情未保留该 Trace ID，无法完成任务—Trace—候选的同号对账。[Ragas Trace 不可访问截图](C:/Users/wh/Documents/ChatGPT/agent/.playwright-mcp/eval-ragas-trace-unavailable-20261210.png)
- 对停滞原因的新增检查：Worker 日志能确认任务于 22:23 取得租约并获准执行，22:24 进入 `glm-5.3-flash` 生成；同一 Celery 消息重复投递后被租约拦下，没有第二次执行。之后没看到该任务成功、异常或超时收口日志，23:18 管理端才撤销任务。当前同一 Worker 容器读取到全局 soft/hard limit 为 1800/1830 秒、prefork、任务装饰器无单独覆盖，模型请求 timeout 配置为 120 秒；Celery app 的 Ragas `RunConfig` 是 90 秒。`inspect active` 当前返回该 Worker 0 个活动任务，确认旧任务现在不在执行。现有证据把卡点缩到 Ragas 模型调用/生成过程未收口，但仍不能断定具体是供应商响应、Ragas 内部超时未生效，还是任务进程/租约异常；未重提验证。
- 任务中心同时显示另有等待处理的 RAG 索引任务和评测运行；没有启动 Worker 或改队列，以免消费归属不明的旧任务。[Ragas 任务终态截图](C:/Users/wh/Documents/ChatGPT/agent/.playwright-mcp/eval-ragas-task-canceled-details-20261210.png)
- 管理端运行目标当前只有 RAG、SQL、客服三个可选项；旅游、Planner / Tool、企业助手 E2E 尚无可启动的 V2 目标/runner，不能以目录或模拟用例冒充运行验收。
- 真实模型检索、答案质量与 RAGAS 评分仍未完成；三者必须分别验。
- Ragas Trace 关联的源码修复未部署；55 分钟停滞的直接原因仍不明确，Celery 超时为何未结束该任务还需查明。
- 对比页提示与按钮已在新 BUILD_ID 实机验收，`npm test -- src/components/workbench/evaluation/proto/CompareTab.test.tsx` 通过 1 项；两次运行不可比时仍只显示原因，不生成分数。
- SQL 真实查询、客服真实多轮链路、旅游真实 Provider、Planner / Tool 真执行和企业助手 `/agent` 端到端都没有本轮真实运行证据。
- 当前仅有超级管理员浏览器身份；普通/只读角色权限场景仍未实测。文件选择器限制了外部题集文件读取，本轮没有复制文件或用 API 绕过。

### 7. 六个核心模块的数据集分类已逐页只读核对

- 在同一桌面管理端、超级管理员身份下，从数据集总览逐一进入 RAG、SQL、客服、旅游、Planner / Tool、企业助手 E2E 页，再返回总览。每页都显示“项目题集 / 管理端题集 / 候选题池”三个分类；本轮只读，没有导入、审核、发布或运行。
- 实际点开三类列表后，项目题集行数分别为 RAG 1、SQL 1、客服 1、旅游 2、Planner / Tool 1、企业助手 E2E 1；管理端题集总数与总览一致。SQL 候选池清楚显示“当前模块没有待核验候选”，不是加载失败。刷新总览后仍为 `?tab=datasets`，六模块数字未变。
- 页面显示数量如下。这里“项目题集、管理端题集”是题集套数，“待核验”是候选题数；这些数不代表每套题的题目数，也不证明对应 runner 已真实运行。

| 模块 | 项目题集（套） | 管理端题集（套） | 待核验候选（题） | 可运行版本（套） |
| --- | ---: | ---: | ---: | ---: |
| RAG | 1 | 17 | 66 | 3 |
| SQL | 1 | 5 | 0 | 3 |
| 客服 | 1 | 1 | 0 | 1 |
| 旅游 | 2 | 0 | 0 | 0 |
| Planner / Tool | 1 | 0 | 0 | 0 |
| 企业助手 E2E | 1 | 0 | 0 | 0 |

- RAG 管理端题集列表为 17 条、分 2 页；候选池显示 66 道、分 7 页。SQL 列表的 RE-001 是 1 道合成离线合同样本，仍无专用隔离数据库的真实查询证据。客服详情页展示 1 套管理端题集，其说明引用项目回归集 `cases.jsonl v2.2`；本轮没有逐题抽验其全部内容。
- 旅游、Planner / Tool、企业助手 E2E 的管理端题集和候选池都是空态，页面提示可新建或导入。它们有仓库题集计数，但这不表示已发布管理端资产或具备可选执行目标。
- 总览另有“历史兼容资产”一张卡片（项目题集 1 套）。它是兼容区，不属于六个核心模块；长期界面是否应独立收纳属于后续产品整理，本轮不改页面。
- [新版六模块数据集总览截图](C:/Users/wh/Documents/ChatGPT/agent/.playwright-mcp/eval-six-module-overview-new-build-20261210.png)
- N01 的页面与列表数量核验已在新 BUILD_ID 重复确认；仓库题集文件 hash 和目录响应没有在本轮逐份核对，所以 N01 仍是部分核验，不把 UI 数字当作题目质量通过。

### 8. 运行方案绑定与历史分页的只读核对

- 运行页提供六项模块导航，但“全部”下的评测对象下拉实际只有 SQL、RAG、客服三个对象。进入旅游、Planner / Tool、企业助手 E2E 后，对象下拉只剩提示项，页面说明没有可运行的已发布方案；仓库题集数不能冒充可运行资产。
- SQL 正常选择对象后出现 3 套已发布题集；选择 RE-001 后自动匹配 `SQL 首套验收 · RE-001评测方案 v1.0.0`，概要明确绑定 SQL 对象、`legacy-sql-v1` 和“规则与契约检查 · 离线，不调用模型”。切到 F1 后只出现对应的两套 F1 方案，未选择方案前启动按钮禁用。全过程未点启动，没有新增 Run。
- RAG 正常选择对象后显示 2 套可运行题集，均各 1 题。选择“从知识库生成”后自动带出同名 v1.0.0 方案和 `legacy-rag-v1`；页面可选离线、在线自研指标、RAGAS、在线自研 + RAGAS，当前默认仍是“离线自研（不调用模型）”。RAGAS 选项只证明界面可选，没提交任务就没有评分证据。
- RAG 的“链路冒烟·拒答样本”有两套兼容方案，页面要求人工选定其一；选定后刷新，模块、题集版本、方案和模式均仍保持。SQL 与客服也能只显示各自对象可用的题集/方案。此处证明 UI 选择互相匹配且刷新可恢复，不代表服务器最终请求或 Run 快照已对账。
- 客服选择对象和已发布题集后自动匹配 `客服决策层锁版全量 v2.2 · v1.0.0`，显示 324 题、`legacy-cs-v1`、离线规则/契约检查；这不是客服多轮业务链实跑。
- 新 BUILD_ID 下，全模块历史页默认有 78 条数据行（另有 1 行表头），未显示分页控件。打开“显示全部台账”后多 1 条重复台账行，共 79 条；关闭后回到 78 条。切换为 SQL 对象后 URL 带 `view=history&target=sql`，只见 2 条明确绑定 SQL 的 V2 运行：RE-001 与 F1；按 F5 刷新后，筛选 URL、题集版本和两条记录保持一致。该样本不足 10 条，不能证明跨页时服务端先过滤再分页；N06 的跨页子项仍未验。全部历史长期无分页会随记录增长变得难找。
- N07 仍是部分核验：对象、版本、兼容方案和模式在页面上相符，跨对象切换没有沿用另一个对象的题集；本轮没有提交，因此未核对最终请求字段或服务端 Run 快照，也未创建新 Run。

### 9. 新版失败 Trace 页只读核对

- 前端 BUILD_ID `ErZSUQoAcyA2Xw3gmVRTP` 加后端 `eval_domain` 服务端过滤已实机核验。RAG 当前请求返回 46 条，首屏 10 条、1/5 页；点下一页后请求 `offset=10` 返回 200，页面显示第 2/5 页和 10 条。截图只截分页区域：[RAG Trace 第 2 页](C:/Users/wh/Documents/ChatGPT/agent/.playwright-mcp/eval-trace-rag-pagination-new-build-20261210.png)。同一时间段另一次读取显示 47 条，后续又变为 46；页面数与各次接口总数一致，不能把这个动态列表当固定测试夹具。
- 六个模块的 Trace 域过滤请求都返回 200；当前错误 Trace 总数为：RAG 46、SQL 0、客服 5、旅游 0、Planner / Tool 0、企业助手 E2E 0。空模块显示明确空态。后端先按 `eval_domain` 筛选，再计算 `total` 和分页；回归测试覆盖 23 条 RAG + 4 条 SQL 的混合数据，验证 RAG 分三页返回 10/10/3 条且总数保持 23。后端定向测试 3 项通过，Trace 页前端定向测试 5 项通过，TypeScript 检查通过。
- 域筛选后的页数仍未写入 URL。用同一 RAG URL 重新打开后回到第 1 页，虽然筛选域保留，页码没有保留；这是剩余的上下文恢复问题，本轮还没有修。
- 新 BUILD_ID 下只读打开 RAG Trace `a81ed1ba4c27`：详情标为“RAG 未分类 · 执行错误”，工作流 `rag_eval`、0 ms、问题 `probe-timeout`，回答内容“未记录回答内容”。目标下拉默认选中“RAG 企业真实知识库黄金集 (V1)”，创建待核验候选按钮可用。由于来源未分类且无回答，无法证明它是业务用户的真实失败；本轮未点击收录、未写候选、未把它记为真实运行 Trace。[新版 Trace 详情截图](C:/Users/wh/Documents/ChatGPT/agent/.playwright-mcp/eval-trace-empty-answer-default-target-new-build-20261210.png)
- 新页面首次加载期间曾出现 Trace 与题集读取 401，随后同一入口请求恢复为 200 并正常显示；没有改认证。当前仅有超级管理员身份，普通/只读角色权限仍未验。

## 下一步

继续按 EVAL-001–018、N01–N09 完成剩余场景。失败 Trace 的筛选已按服务端总数分页；重新打开后页码回到第 1 页，页码恢复仍未修复；其他角色权限、候选安全回流仍未完成。需要新写入或真实执行的分支，只在对应合成数据、权限和隔离执行条件具备时进行。离线/合成结果继续单独标注。Ragas Trace 关联修复仍未由新 Worker 任务实测；已取消的 `b47ae432` 不重提。N06 跨页过滤、超级管理员以外角色及真实业务执行仍未验。

## 10. Ragas 生成任务 b47ae432 的终态和候选回查

- 从管理端任务中心正常打开 b47ae432-9a03-49f8-bebd-eb1f9b703a7e，任务详情 API 返回 200，状态为“已取消”；队列 eval_center_qa_fix_20261209，Worker 标识 evaluation-worker@fcd3bbe2719b，结束原因是“管理员撤销：任务无有效执行租约且状态停滞”。详情没有 trace_id，checkpoint 面板显示无节点记录。输入显示请求 5 题：多跳抽象 1、多跳具体 1、单跳具体 3；来源库 rag_eval_kb，快照 dab2cdaed7ed416a97e33ea8，任务输入 manifest 名称缩写 afb82b。本轮没有重提任务、没有重试，也没有修改任务状态。
- 在 RAG 候选池用正常搜索分别查任务号 b47ae432 和 manifest 缩写 afb82b，两次均显示“没有符合当前搜索条件的候选”。因此这次任务没有可核的生成候选，不能比较来源/答案，也不能进入审核或发布。搜索截图：[b47 候选搜索结果为空](C:/Users/wh/Documents/ChatGPT/agent/.playwright-mcp/eval-b47-candidate-search-zero-20261210.png)。这是“未产出候选”，不是人工质量审查通过。

## 11. 同版运行方案与历史详情复验

- 当前管理端容器实际 .next/BUILD_ID 为 ErZSUQoAcyA2Xw3gmVRTP（容器内直接读取）；镜像摘要 sha256:1e0aceb1c344b9bdc893a6f4e7f7bb257c074fb6743afe5a2ba5503530b0b8a4。后端 /health 为 ok，app 镜像摘要 sha256:b6fa21535b8420d6bfa9cba5319e48c6d6b13610a358046052bf4ccda664f366，commit 8b8903d、dirty=true、migration 159。两容器运行正常、restart=0；Worker 未重启。
- 运行页六模块对象选项：RAG、SQL、客服各提供一个评测对象；旅游、Planner / Tool、企业助手 E2E 的评测对象下拉为空，题集和方案下拉禁用。这证明当前可配置范围，不证明真实 runner 覆盖。
- 只读选择并核对了三组对象/题集/方案：SQL 的 SQL 首套验收 · RE-001 v1.0.0 对应 SQL 离线规则/合同方案；RAG 的 从知识库生成 2026/11/12 00:42:27 v1.0.0 对应同版本 RAG 方案；客服 客服决策层锁版评测集 v2.2 v1.0.0 · 324 题 对应 客服决策层锁版全量 v2.2 v1.0.0，执行方式明确为离线规则/契约。RAG 表单可选 RAGAS，但本轮只切换了界面选择，没有启动，所以没有 RAGAS 评分证据。无任何新 Run。
- 在 RAG→SQL 的模块切换时，之前选中的 RAG 目标/题集/方案清空，SQL 选择器回到未选择状态；不会把 RAG 题集带入 SQL。对 SQL 选择 RE-001 后按 F5，评测对象、题集版本、运行方案及离线模式仍保留；截图：[SQL 方案 F5 后仍匹配](C:/Users/wh/Documents/ChatGPT/agent/.playwright-mcp/eval-sql-plan-refresh-retained-20261210.png)。
- 历史选择 企业数据查询（SQL） 后，URL 为 ?tab=runs&domain=sql&view=history&target=sql；请求 GET /api/evaluation/v2/runs?limit=11&offset=0&evaluation_target_id=sql 返回 200，只有可信绑定的两条 V2 Run：33dc1c98-abaf-5d24-bed3-93d823a5cf69 与 cb79c9f2-2e1d-586c-b31e-b989d6c2fa5f。未绑定对象的排队旧 Run 和 CLI 台账未混进 SQL 对象筛选。按 F5 后目标筛选和两条历史仍在。当前只有 2 条绑定 SQL 的 V2 Run、无下一页，故 N06 的“跨页过滤/无重复遗漏”仍 UNVERIFIED，不能用其他对象或未绑定 CLI 行凑满 10 条。
- 从同一历史 Run 33dc1c98… 刷新后打开逐题详情，仍是 Case df08e639-cede-4373-812f-0b9dbd0f0230，题集 RE-001 v1.0.0、方案 v1.0.0、gold_sql 和期望表与原记录一致。详情明确写明只做 SQL 规则与契约检查，不连库、不执行查询、无模型答案、无评分和 Trace；整场 Gate 为“结果无效”。截图：[刷新后的 RE-001 逐题详情](C:/Users/wh/Documents/ChatGPT/agent/.playwright-mcp/eval-sql-history-case-detail-refreshed-20261210.png)，历史筛选刷新截图：[SQL 对象历史筛选](C:/Users/wh/Documents/ChatGPT/agent/.playwright-mcp/eval-sql-history-filter-refresh-20261210.png)。
- 重新核对资料包原件 `01-SQL/RE-001.jsonl`：1 行、359 字节，SHA-256 为 `f39071be15ca8c610b43c346305b470e41e2ee711b76fa86825a3513fd46eee5`，与 `00-资料包SHA256.csv` 对应项一致。`gold_sql` 在输入的 `expected.gold_sql` 字段内；刷新后的同一 Run 逐题页展示同一条 SQL 与 `retail.products` 预期表。此 hash 证明样本文件与资料包清单一致，不代表做过真实数据库查询。

## 12. 既有 RAG 候选的来源与审核门槛抽查

- 在 RAG 候选池只读打开旧候选 `091344d4-6d6…`。它的来源是“知识库生成”，所属旧管理端题集“从知识库生成 · 统一 RAG 评测知识库 · 2026/11/13 02:56:06”，来源 KB 为 `rag_eval_kb`，候选问题是“采购金额超过一万元的相关要求是什么？”。参考答案已预填：“采购金额超过一万元须经三家比价并由财务复核。”
- 候选保留一条原文引用 `UF-04-02` 和源文档版本标识，但预览包含多条不相关的制度段落，不是只围绕本题的精准片段；必需事实为空，五项人工质量检查都未勾选，审核说明为空。页面显示“5 项质量核对未全部完成，不能通过”，且“核验通过”按钮为禁用状态。
- 本轮没有修改候选、没有批准或拒绝，也没有发布新版本。此项通过的是“证据不足时禁止误批准”的页面门槛；候选内容质量未通过审核。该旧候选与 Ragas 任务 `b47ae432…` 无关联，不能充当该任务的生成结果或人工审核结果。
- 页面证据：[RAG 旧候选来源与审核门槛](C:/Users/wh/Documents/ChatGPT/agent/.playwright-mcp/eval-rag-old-candidate-review-gate-20261210.png)。

## 13. 对比页拒绝把同一运行和自己比较

- 在正常对比页选定唯一 SQL RE-001 运行 `33dc1c98-abaf-5d24-bed3-93d823a5cf69`，并将同一 Run 同时选为基准和对比。页面禁用“校验并对比”按钮；网络请求列表没有发出比较请求，没有写入运行记录。
- 这是 EVAL-015 的一个安全边界子项：相同运行不会被误当成两次版本结果来显示零变化。它不替代不同运行的可比性与缺报告分支；可比运行数据不足时仍未验。
- 页面证据：[同一 Run 不可自我比较](C:/Users/wh/Documents/ChatGPT/agent/.playwright-mcp/eval-compare-same-run-disabled-20261210.png)。

## 14. 空历史按真实对象显示，并在刷新后保留筛选

- 以正常页面进入 RAG 对象历史，服务端请求 `GET /api/evaluation/v2/runs?limit=11&offset=0&evaluation_target_id=rag` 返回 200 和空数组；页面显示“该域暂无测评记录”，没有把未绑定 CLI 台账塞进 RAG 历史。
- 客服对象同样请求 `evaluation_target_id=cs` 返回 200 和空数组，显示空态并保留客服模块；按 F5 后 URL `?tab=runs&domain=cs&view=history&target=cs`、模块、空态保持一致。客服虽有已发布 324 题资产，但当前没有对象绑定 V2 运行记录，所以没有运行历史可验。
- 页面证据：[客服对象历史空态与刷新](C:/Users/wh/Documents/ChatGPT/agent/.playwright-mcp/eval-cs-history-empty-20261210.png)。这是空态和筛选保持证据，不代表客服业务质量链路通过。

## 15. 原 18 项与新增 9 项状态总表

“部分”表示有页面或接口证据，但原判据还有分支没跑；“受阻”表示缺少对应账号、可控任务或批准的隔离资源；“未验”表示还没有对应实测。全套验收目前没有任何一个编号满足其全部判据。

| 编号 | 当前状态 | 已有证据 / 还差什么 |
|---|---|---|
| EVAL-001 | 受阻 | 页面仍只以超级管理员身份验过；viewer/editor/admin 的权限边界未验。一次 editor 隔离登录尝试在提交前停止，账号密码被表单自动化工具回显，需先轮换该测试密码。 |
| EVAL-002 | 部分 | 页面正常加载、真实空态可见，曾观察到 401 后同入口恢复 200；没有逐页控制延迟、失败与恢复。 |
| EVAL-003 | 部分 | 六模块的项目题集/管理端题集/候选数量已核；原题 `UFQ-001`、`CS-001` 的逐题版本核对不完整。 |
| EVAL-004 | 部分 | 有正常文件导入成功记录；缺原 F1 坏文件与好文件预检、取消无写入和刷新计数证据。 |
| EVAL-005 | 未验 | 没做受控双击、同版本同内容复用、异内容冲突和响应丢失恢复；不重放已有导入。 |
| EVAL-006 | 受阻 | 原 SQL 候选审核缺 `gold_sql`/批准门槛；不重导、不覆盖终审记录，原记录批准分支不能验。 |
| EVAL-007 | 受阻 | 指定 F1 候选的空理由 422、批准/拒绝与不可变修订历史没有完整读回证据。 |
| EVAL-008 | 部分 | SQL、RAG、客服对象/题集/方案可匹配并经 F5 保持；没验清空兼容集合及最终待发请求摘要。 |
| EVAL-009 | 部分 | 已有 SQL V2 Run `33dc1c98…` 可在历史读回；本轮没重试提交，也未验双击去重、确认取消和回执丢失。 |
| EVAL-010 | 受阻 | 缺获准的三题阻塞 fixture 与可控 Worker 进度场景；旧排队 Run 未重提、不消费未知任务。 |
| EVAL-011 | 部分 | 旧隔离证据覆盖取消后 1/2、刷新和落库；本轮缺指定 F2 场景与托管恢复分支。 |
| EVAL-012 | 部分 | 有软超时定向回归；实际 Worker 超时和独立状态读取超时仍未实测。 |
| EVAL-013 | 部分 | SQL RE-001 同一 case 刷新后可重开；客服错答、SC-001 与缺报告分支未验。 |
| EVAL-014 | 部分 | SQL 对象筛选经服务端过滤、F5 保持；无对象跨页样本，旧来源/开关只核到部分记录。 |
| EVAL-015 | 部分 | 已实测不兼容版本不给分数；同一 Run 不能与自己比较；缺 F3 四题方向变化和单侧缺报告。 |
| EVAL-016 | 部分 | Trace 候选保留来源并禁止把实际回答当金标；目前是合成/不可追溯 Trace，没完成真实 Trace 候选写入。 |
| EVAL-017 | 未验 | 缺合法低权限账号与指定 F1 输入；401 恢复不等于 403/422/业务失败分类验收。 |
| EVAL-018 | 部分 | SQL 离线合同检查、RAG/客服执行模式边界可见；真实检索、SQL、客服与 Provider 仍未完成。 |
| EVAL-N01 | 部分 | 六模块总览和各类列表已读回；题目 hash/原件与所有目录数据未逐项对账。 |
| EVAL-N02 | 部分 | RE-001 原件 hash、发布版本、方案与离线 Run 能关联；真实隔离数据库执行仍缺前置。 |
| EVAL-N03 | 部分 | 旧 b47 仍已取消；另有真实混合生成任务生成 1 道多跳候选，完成锚点核验、批准、发布 v1.0.0 和刷新回查；新上传文档索引仍未验。 |
| EVAL-N04 | 受阻 | 没有两个获准知识库的新生成批次可核源头分库；不能用旧候选替代。 |
| EVAL-N05 | 部分 | 候选页区分生成/Trace 来源并提醒观察回答不是金标；人工业务反馈入口与新真实 Trace 回流未验。 |
| EVAL-N06 | 部分 | SQL/RAG/客服对象过滤是服务端筛选并能刷新；SQL 仅 2 条绑定 Run，不能证明跨页无漏重。 |
| EVAL-N07 | 部分 | 三个可用对象的版本与方案匹配，跨域选择被清除，F5 保持；未发起，未核最终 payload 与服务端 Run 快照。 |
| EVAL-N08 | 受阻 | 当前可读的 SQL Run 只是 1 题离线检查；三题进度、真实 worker 终态、超时/重试等链路无安全控制条件。 |
| EVAL-N09 | 部分 | 六类资产与 runner 现状已区分；真实 SQL、RAG 打分、客服链路、旅游 Provider、Planner/Tool 与企业 E2E 尚未逐套实跑。 |

### 第 15 节当轮结论边界（历史快照）

- 本轮没有新增评测 Run、候选、审核决定或模型调用；页面选择、历史读取和比较预检为只读。
- RAG 旧候选抽查说明页面审核门槛有效，但候选质量尚未通过；不能用它声称 b47 生成成功。
- RAG 与客服对象历史分别实际返回空数组并显示空态；SQL 历史只有两条已绑定记录。没有安全依据时不补造运行记录来满足分页样本。
- 当前前端构建继续使用 `ErZSUQoAcyA2Xw3gmVRTP`。本轮仅追加验收报告，没有修改前端源码，也没有触发 Docker 构建；Trace 页页码未写入 URL 的问题仍待修复与同版复验。

## 16. 编辑者角色登录检查已在提交前停止

- 按账户文件中明确标注的 `editor` 测试记录打开隔离登录页，并填充账号和密码。登录尚未提交时，浏览器自动化工具把实际填充值回显在工具返回中；我立即清空两个输入框并关闭隔离标签，未点击登录按钮、未验证该角色、未改应用数据。
- 该测试密码已出现在本会话的自动化工具日志，后续不要再用；轮换密码后才能安全继续 editor 权限验收。报告不保存账号或密码本身。超级管理员原有标签保持原样。

### 本轮状态更新

- PASS（限定范围，EVAL-N07 / EVAL-014）：模块切换清除不兼容选择；SQL/RAG/客服可选资产与方案匹配；F5 后方案配置保持；SQL 对象历史由 evaluation_target_id 服务端过滤并刷新可找回；同一 Run 的 RE-001 逐题详情可重新打开。
- BLOCKED/UNVERIFIED：b47 生成结果核验（任务已取消且无候选）；EVAL-N06 跨页筛选（绑定 SQL Run 不足 10 条）；EVAL-001 普通/只读角色权限（当前浏览器只有超级管理员）；真实 SQL 查询（没有获准专用合成数据库）；RAG 评分（未发起）；旅游、Planner / Tool、E2E 缺可运行方案。

## 17. RAG 混合生成候选审核、发布和刷新回查（2026-12-10）

### 本次实测对象

- 继续核对已有真实生成任务 `0ff9383c-b43c-461f-89da-5eebb7b22f81`，没有重提旧任务 `b47ae432…`，也没有新开生成任务。任务中心刷新后仍显示成功；队列 `eval_center_qa_fix_20261209`，Worker `evaluation-worker@3e2b56d8dbf0`，耗时 1 分 33 秒，任务级重试为 0/3。
- 任务输入为已索引合成知识库 `qa-synth-test`、快照 `76fdd71f4d1a442eaf23b738`，只要求生成 1 道 `multi_hop_abstract` 候选。输出记录 `case_count=1`、`v2_candidate_count=1`、`import_id=6c9620f569b4c085ba25d865`、题集 key `ragkb_qa-synth-test_00490723e86928cd`。这次使用已有知识库快照，未验证新上传文件的切分和索引。
- 候选 `5e357be3-609d-45b0-aeaa-18666868f59c` 的问题需要综合支付渠道、发放设置和银行到账规则。审核前用页面“查找原文”从同一来源文档 `8ec429fe14`、版本 `d16caf533f374c98` 找到并绑定 4 个片段：`_13`、`_16`、`_17`、`_19`。人工修订参考答案和 4 条必需事实，完成 5 项质量检查并写审核说明。

### 审核问题和修复

- 首次按页面提交审核时得到 HTTP 422：“证据原文未命中唯一当前片段”。请求明细表明页面搜索结果有准确的 `chunk_id`，但提交审核时组装 evidence 字段漏掉 `anchor_id`；服务端按原有唯一片段规则拒绝，候选没有被批准。
- 仅修复管理端审核请求的字段传递：`DatasetManagementDrawers.tsx` 将搜索结果的 `chunk_id` 作为 `anchor_id` 保留到正式审核请求；`DatasetManagementDrawers.test.ts` 增加端到端映射单测。服务端校验没有放宽，也没有改候选库、审核接口或权限规则。
- 定向测试结果：`DatasetManagementDrawers.test.ts` 7 项通过；`npx tsc --noEmit` 通过。前端生产构建通过。
- 回归门禁：`rag_smoke` 的免费 PR 预检已加入这条 Vitest 定向测试；管理端评测目录变更会触发免费预检，不触发 main 上的付费 Provider 测试。另由 `frontend-admin` CI 保留全量 Vitest、TypeScript 与构建检查。
- 同一候选重新按页面审核：复核请求明细包含四个 `anchor_id`，同号审核请求最终 HTTP 200。响应为 `review_status=approved`、候选 revision 2、正式用例 `db04d156-8726-4fd7-9743-e25d4de1bc56` revision 1。页面出现一条自然的 401 后，认证重试请求为 200；没有重开候选或重复创建用例。

### 发布和刷新证据

- 在同一管理端题集 `ragkb_qa-synth-test_00490723e86928cd` 通过页面发布首版。POST `/api/evaluation/v2/datasets/68768b2c-18c5-47ce-ae99-aff438aae1d2/versions` 返回 201；版本 `1.0.0` 固定 1 道已核验用例，manifest 指向 `db04d156-8726-4fd7-9743-e25d4de1bc56` revision 1。
- 已发布版本 ID：`0706ffbe-8e05-43d1-974d-1e6a51b4f232`；内容哈希：`087389c8e58b831f8791966ab636133ad385a21dcb922317e2e586ddfe13b3de`。发布页显示 1 道用例、0 次运行引用，符合尚未创建评测方案/运行的状态。
- 强制刷新题集页后，页面仍显示“可运行版本 v1.0.0”；重新打开“用例与版本”时仍可读回已发布状态、版本 ID 前缀、1 道用例和相同内容哈希。刷新后的版本查询 GET `/api/evaluation/v2/datasets/68768b2c-18c5-47ce-ae99-aff438aae1d2/versions` 返回 200。

### 任务 Trace 和服务版本

- 任务中心同一记录可读回 Trace ID `3a9a94a5c964`、Celery task `5065e0a4-d885-4a82-8aa2-08a3a91becfa`、输入快照和候选输出。观测页面用同一 Trace ID 打开成功，显示“生成 1 道候选”；模型调用明细为 `glm-5.3-flash` / `custom-api-3`，10,389 tokens、费用 ¥0.0112、74.7 秒，16 个 spans（15 个 LLM、1 个工具），另有 34.9 秒未埋点时段。Trace 是候选生成的真实调用记录，不是 RAG 评测分数或实际 `/agent` 检索评测。
- 仅使用现有 `agent` Compose 重建并替换 `frontend-admin`，没有启动新栈、重启 Worker、后端或数据库。新管理端镜像摘要 `sha256:964e33b9ecd0c99a88694de8aa78cb8835e1ef6b862c7d7cd4c78f8efd9516d0`，容器健康，`/login` 返回 200；其他服务未改。
- 页面证据：审核成功请求/响应由本地 Playwright 网络记录核对；发布后版本表与刷新回查可见于后续浏览器快照。浏览器产物保存在主工作区 `.playwright-mcp`，没有复制或覆盖旧产物。

### 本次边界和剩余项

- EVAL-N03 从“受阻”更新为“部分”：真实混合生成、人工证据核验、批准、不可变首版发布和刷新回查已闭环；`b47ae432…` 仍是旧的已取消任务，本次没有把它当成生成成功。
- 这不是完整 RAG 评测：没有创建方案或评测运行，没有计算 RAGAS 质量分；也没有验证新上传文档进入索引后的生成链。该题只证明一题多跳候选的来源、审核和发布链可用，不能代表 30–50 题覆盖或题集整体质量。
- Trace 中 34.9 秒未埋点区间需后续按观测专项判断；不影响本次候选审核与版本发布的持久化结果。

## 18. RAG 实际运行与 RAGAS 逐题结果（2026-12-10）

### 运行和持久化

- 沿用已有 `agent` Compose，没有新建栈。管理端镜像为 `agent-frontend-admin:eval-center-acceptance-20261209-userflow-r2`（digest `sha256:964e33b9ecd0c99a88694de8aa78cb8835e1ef6b862c7d7cd4c78f8efd9516d0`）；API 和评测 Worker 镜像标签分别相同为 `agent-eval-center:evalqa-ragas-cancel-20261209`，服务镜像 revision 均为 `8b8903d`。管理端、API 和 Worker 当前健康。
- 修复后的 `agent-evaluation-worker-1` 完成任务后仍健康：内存 `477.3 MiB / 768 MiB`、`OOMKilled=false`、重启数 `0`。此前 OOM 的 Run `b4435ab9-9a9c-547b-8813-cb6604cf255c` 已按页面取消，保留为无效运行；本次只创建一个新 Run，没有重复提交。
- 从已发布方案 `e9079250-4b6b-4aba-8d11-c0507f225d3f` 发起。页面请求 `POST /api/evaluation/v2/runs` 返回 202；请求 ID `5c5eb774-4aae-4018-b2d2-ea0953a61485`。运行方式 `self+ragas`，对象 `rag / legacy-rag-v1`，题集版本 `0706ffbe-8e05-43d1-974d-1e6a51b4f232`（v1.0.0，1 题）。
- 本次 Run `bdf6de13-532b-5fc8-af69-cd7bec476b05` 与其 Celery task 同号。页面显示 `执行完成、1/1 题、达标 1 题`。F5 后仍显示同一 Run、状态和题量；重新打开逐题详情仍有结果。Run GET、结果列表 GET、单题详情 GET 均返回 200，单题接口读回同一 Run、case `db04d156-8726-4fd7-9743-e25d4de1bc56` revision 1 和评分，说明结果可从服务端记录回查。

### 实际检索、回答、评分和 Trace

- 这是已发布的多跳抽象题。逐题页显示真实检索的 5 条 `help_center_mixed.md` 片段、模型实际回答及 `[E1]`–`[E4]` 引用，不是生成候选 Trace，也不是规则快照。
- 真实 Trace `f413b0898933` 可从逐题页打开；Trace 查询与详情 API 均返回 200，显示成功、19 个 spans。其模型调用明细有 `glm-5.3-flash / custom-api-3`，重排为 `bge-reranker-v2-m3`；span 记录的 request ID 为 `eval:bdf6de13-532b-5fc8-af69-cd7bec476b05:case:db04d156-8726-4fd7-9743-e25d4de1bc56`，与本次 Run 和 case 对上。
- 持久化逐题结果包含 RAGAS 指标：`context_recall=1.0000`、`context_precision=1.0000`、`faithfulness=1.0000`、`answer_relevancy=0.8133`；检索侧 `recall@5=1.0000`、`precision@5=1.0000`、`multi_hop_success=1.0000`。RAGAS 指标有数值且无 `ragas_reason`，本次不是“模式写了 RAGAS、实际没评分”。Trace 将生成和评分合并在评测处理 span，没有独立标名的 RAGAS judge span。
- 同一结果也显示自研答案质量 `gen_S6_answer_correctness=0.5954`、`gen_must_contain_hit=0.6268`、`gen_S7_faithfulness=0.8571`，支持声明 `6/7`。标准答案要求说明第三方服务商各有自己的转款方式和频率并应向服务商确认；模型回答只说后台看不到第三方交易款项，没有给出该项处理建议。

### 质量结论与边界

- **运行链路通过：**真实检索、生成、评分、逐题落库、Trace 关联、刷新回查都走通；此前 Worker OOM 问题在本次运行中没有重现。
- **单题质量不签“高质量通过”：**当前规则把 S6 `0.5954`（阈值 `0.5`）及 S7 `0.8571` 判为通过，页面因此显示 1/1 达标；但答案漏了标准答案的一项具体建议。`required_fact_coverage=1.0` 与人工看到的遗漏不一致，表明单题门禁或事实判定仍可能过宽。这是质量/评分口径问题，不是任务执行失败。不能把这 1 题当作 RAG 基线质量验收，也不应改写已发布的 v1.0.0；后续需用新版本补严必需事实和门槛，再重新评估。
- Run 汇总费用仍显示“旧 Runner 未归因”；Trace 明细记录到模型调用费用约 `¥0.0022`。费用尚未回填 Run 汇总，成本对账不算通过。
- 本次只验到 1 道题、1 个合成知识库和 `legacy-rag-v1`。不代表 30–50 题完整集、上传新文档后的索引链、其他五类评测对象或业务生产质量通过。

### 验收记录状态更新

- EVAL-013：RAG 逐题结果、标准答案、实际回答、评分、Trace 和刷新回查已实测；客服错答、SQL SC-001、缺报告分支仍缺证据，整体继续标“部分”。
- EVAL-018：补上真实 RAG 检索和 RAGAS 评分证据；SQL 真查库、客服真实业务链、旅游真实 Provider 等分支仍未验，整体继续标“部分”。
- EVAL-N09：RAG 一题已真实运行并有指标；SQL、客服、旅游、Planner / Tool、企业助手 E2E 未据此验收，整体继续标“部分”。
- EVAL-N03：既有候选生成、人工核验、审核、发布链保持已验；本次是发布后真实运行，不代表新上传资料索引已验。

### 本次浏览器证据

- [逐题详情（首轮打开）](C:/Users/wh/Documents/ChatGPT/agent/.playwright-mcp/page-2026-12-10T05-35-41-136Z.yml)
- [刷新后同一 Run 状态](C:/Users/wh/Documents/ChatGPT/agent/.playwright-mcp/page-2026-12-10T05-36-18-801Z.yml)
- [刷新后重新打开的逐题详情](C:/Users/wh/Documents/ChatGPT/agent/.playwright-mcp/page-2026-12-10T05-36-45-392Z.yml)
- [Trace 详情与调用 spans](C:/Users/wh/Documents/ChatGPT/agent/.playwright-mcp/page-2026-12-10T05-37-43-582Z.yml)

### 页面重载中的认证恢复补证

- 重新进入运行详情时，浏览器先记录 `/api/evaluation/v2/runs/{run_id}`、`/api/evaluation/v2/suites`、`/api/prompts` 三个请求 401；随后同一正常登录会话重试分别返回 200，Run 和逐题结果正常显示，未出现重复 Run 或数据丢失。该现象说明页面能恢复，但首个请求仍会记入浏览器错误日志，EVAL-002/017 只算部分证据，不据此改鉴权规则。
- [认证恢复后重新打开的逐题详情](C:/Users/wh/Documents/ChatGPT/agent/.playwright-mcp/page-2026-12-10T05-47-25-263Z.yml)

### 已发布用例修订入口观察

- 从管理端题集页打开本题“用例与版本”后，v1.0.0 明确不可覆盖；版本抽屉只有导出、回退和发布已有已核验用例，没有“以此用例创建修订候选”入口。题集页文字称“后续修改会生成新版本”，但本题发布后无法从这里直接开始修订。
- 因本轮目标是验证已发布版本的真实运行，未修改候选或发布 v1.1.0。后续应补一个创建新候选修订的正常入口；审核仍需人工核对，通过后发布新版本，旧 v1.0.0 与其运行记录保持不变。当前还未验证用例导入是否能安全生成同一 case 的新 revision。
- [逐题结果与分数（本轮最终查看页）](C:/Users/wh/Documents/ChatGPT/agent/.playwright-mcp/page-2026-12-10T05-53-46-004Z.yml)

## 18. RAG 必需事实漏判修复（2026-12-10）

- 根因已确认：旧门禁检查了 `required_fact_coverage == 1.0`，但事实覆盖是由重排模型把“相关”分当成“回答已表达”。本次回答只说明第三方网关款项不会显示在 Shopify 后台，未说明服务商各自决定转款方式/频率并应向服务商确认；旧覆盖结果仍为 1.0。
- 本地修复改为把必需事实拆成独立断言；逐字匹配可直接核对，其余事实使用受治理、带版本记录的答案事实裁判。裁判失败时按执行错误处理；任一事实未覆盖就质量不达标。结果保存覆盖数、漏项和 Prompt 来源，管理端逐题详情展示未覆盖事实。未修改已发布题集 v1.0.0、历史 Run 或全局分数阈值。
- 定向验证：后端 20 项通过、前端详情 9 项通过，Python 语法检查通过；`git diff --check` 通过。覆盖完整原句、同义表达、复合事实仅答一半、其他指标达标但必需事实缺失、裁判结果不完整等分支。
- 运行验收状态：`BLOCKED`。更新 Dockerfile 的评测镜像覆盖和 `devctl rebuild eval-runtime` 定向入口后，执行本机 API/Worker 重建的命令被运行策略拒绝（仅返回 `blocked by policy`，未给更细原因）。命令没有执行；检查确认候选 `.env` 未留下，现有 app、评测 Worker、admin 容器镜像与健康状态均未变化。本地修复尚未进入正在运行的服务，旧 Run `bdf6de13-532b-5fc8-af69-cd7bec476b05` 仍是旧判定，不能作为修复后通过证据。
- 后续验收需先在允许的同一 Compose 更新路径使 app、evaluation-worker、frontend-admin 载入本次改动，再用相同冻结用例发起一个新 Run；核对逐题漏项、质量不达标、RAGAS 指标、Trace 和刷新回查。完整答复与同义答复的实跑分支也需同版本复验。不得覆盖 v1.0.0 或重写旧历史。

## 19. 六类项目题集与管理端发布资产只读盘点（2026-12-10）

### 核对范围与当前资产数量

- 只读检查了 `backend/evaluation/datasets/README.md`、各模块 manifest / suite、`evaluation_v2/capabilities.py`、`targets.py`、Runner 调用方式，以及管理端“项目题集 / 管理端题集 / 运行评测”页面与两个 GET 接口。未导入、发布、运行评测或改数据库，也未读取账号凭据。
- 管理端 `GET /api/evaluation/v2/datasets?limit=200&offset=0` 返回 200：24 条数据集记录，其中 RAG 18、SQL 5、客服 1；已发布版本分别为 RAG 4、SQL 3、客服 1（共 8 个），其余记录没有发布版本。RAG 候选池页面显示 66 道待核验题。旅游、Planner / Tool、企业助手 E2E 当前没有管理端数据集。
- 管理端 `GET /api/evaluation/v2/suites` 返回 200：9 个 V2 已发布方案版本（RAG 4、SQL 4、客服 1），另有 5 个文件型旧套件状态为 `legacy_unverified`（RAG 2、客服 3），不是管理端 V2 已发布方案。SQL 的 4 个方案对应 3 个已发布数据集，F1 上有两个名称不同的方案。
- 项目题集页面显示 RAG 1、SQL 1、客服 1、旅游 2、Planner / Tool 1、企业助手 E2E 1。此计数只代表页面登记的仓库目录，不能当成管理端发布数。

### 六类资产和可执行范围

| 模块 | 项目内题集（文件 / 版本 / 题数） | 管理端现有发布资产 | 当前管理端执行方式与可运行第一批 |
|---|---|---|---|
| RAG / RAGAS | `rag/cases.jsonl`，manifest `6.0.0-desktop-candidate.4`，24 题；`desktop_upload_smoke` 8 题、`desktop_upload_full` 24 题；依据库 `rag_eval_kb` 有 28 个上传样本。另有 `rag_enterprise_v1/cases.jsonl` 129 题、`rag_test_kb.json` 103 题等非默认/兼容资料。 | 4 个发布版本：RAG 生成候选 1 题、RAG 企业真实知识库黄金集 129 题、一次知识库生成集 1 题、拒答冒烟集 1 题，均为管理端 v1.0.0。仅前三个小集所对应的部分资产有已发布方案；129 题黄金集没有已发布方案。当前运行选择器里可见的 RAG 集只有 3 个，不含 129 题集。 | RAG V2 方案绑定 `legacy-rag-v1`，模式为 `runtime`；可真实检索、生成并使用 RAGAS 指标，但会调用模型。修复服务尚未更新，之前 1 题合成 Run 不能替代项目题集。建议修复生效后，先将项目 `desktop_upload_smoke` 8 题走正常导入、核验、发布，再跑 RAGAS；之后再用 24 题完整组。先核对版本引用：项目 manifest 为 `.4`，两个 suite 和 baseline 文件仍写 `.1`；suite 的内容 hash 与 manifest `content_hash` 相同，尚未确认运行前校验是否接受这个版本号差异，不能直接当成一致。 |
| SQL | `sql/cases.jsonl`，v1.1，15 题，是项目默认题集；另有候选 `sql_v6` / `sql_v7` 各 65 题，其中包含 ERP 合成问题，但不替代默认集。 | 3 个已发布小集，均 1 题：SQL RE-001、QA-EVAL F1、QA-EVAL 2026-12-08；总计 3 个版本，另有 4 个已发布方案（F1 重复一套）。这些是管理端验收资产，不是仓库默认集。 | V2 目标 `legacy-sql-v1` 是 `contract_check`，只校验字段、安全规则和契约，不执行 SQL，也不能证明查库结果正确。更新获准后可先把项目默认 15 题作为离线契约首批；真查库仍需有来源可证的专用合成数据库和安全执行路径。仓库说明的 `sql_v7 --live --no-ragas` 是另一条 live 路径，本轮未运行，也未核实专用库已就绪。 |
| 客服 | `cs/cases.jsonl`，v2.2，324 题；旧套件 `cs_public_launch_smoke` 60 题、`cs_q3_acceptance` 11 题、`cs_q3_action_pool` 38 题。 | `cs_locked_v2_2`，管理端 v1.0.0，324 题；有一个同数据集的已发布方案。 | 当前方案 `legacy-cs-v1` 是 `contract_check` / `offline`，可以按契约重放 324 题，但不等于客服多轮对话或真实业务链。管理端可直接用现有 324 题做离线首批。11 题 `cs_q3_acceptance` 描述为 full_path 验收，但当前是 `legacy_unverified`，不能说成已发布或已在管理端真实执行。 |
| 旅游 | 页面登记 `travel/cases.jsonl`，v1.0，34 题；`travel-provider/cases.jsonl`，v1.0，8 题，全部是假 Provider 探针。另有 `travel_v2` 34 题的演进快照，未在项目题集页登记。 | 无管理端发布数据集和方案。 | V2 代码登记 `travel` / `travel-provider`，评测目标为 `simulation`；执行 `live=False`，用规则图或 fake provider，不调用真实第三方。若后续正常导入发布，可先跑 `travel` 34 题模拟规划，再单独跑 Provider 8 题。真实第三方链路另在 `backend/scripts/e2e_travel_providers.py`，不属于当前管理端方案。 |
| Planner / Tool | 页面登记 `planner/cases.jsonl`，v2.0，20 题。README 另列 `planner_params.json` 6 题（live 参数用例）和 `tool_selector_eval.json` 63 题（独立 Tool 选择跑批）；后者不走统一 loader。 | 无管理端发布数据集和方案。 | V2 `SUPPORTED_RUNNER_MODULES` 不含 `planner` 或 `tool`，所以即使导入也不能创建当前可运行方案。Planner / Tool 暂不能作为管理端首批运行；工具选择的 63 题已有独立脚本 `backend/evaluation/run_tool_selector_eval.py`，需另行确定模型调用范围，不以此冒充 V2 接入。 |
| 企业助手 E2E | `e2e/cases.jsonl`，v1.0，25 题；manifest 已记录由 13 修正为 25。 | 无管理端发布数据集和方案。 | V2 登记 `e2e`，但目标是 `contract_check`，强制 `live=False`；包括契约校验、Guard/故障探针，不进入完整 StateGraph，也不代表 `/agent` 的端到端对话验收。若导入发布，管理端能先做 25 题离线契约；完整产品 E2E 仍需受控测试沙箱。 |

### 更新获准后按题集顺序的首批

1. **先 RAG：**修复版未在服务运行前先不重跑旧结果；更新后用项目 `desktop_upload_smoke` 8 题，先解决 `.4` manifest 与 `.1` suite/snapshot 的版本引用差异，按正常管理端流程导入、核验、发布，再真实检索、生成、RAGAS 和 Trace 回查。通过后再跑 `desktop_upload_full` 24 题。129 题企业黄金集是单独基线，需要核对其知识库和项目文件身份后才能接方案。
2. **再 SQL：**以仓库默认 `sql` v1.1 15 题开始离线契约；有独立合成 SQL 数据库和可信读写边界后，另验真实查询。当前管理端 RE-001 的 1 题是验收夹具，不能代替项目 15 题或真实查库。
3. **客服：**已有 324 题管理端发布版本可做离线契约首批；真实多轮链路仍单独标未验。
4. **旅游：**先导入并发布项目 34 题模拟规划集，再跑 fake Provider 8 题；真实外部服务保持未验。
5. **Planner / Tool：**当前没有 V2 Runner，暂时不能进入管理端运行队列；先补 Runner 接口与执行证据，再决定首批。
6. **E2E：**可把 25 题导入管理端做契约检查，但这只验证路由/能力标注和确定性故障探针；不能当作企业助手完整使用流程通过。

### 证据文件与审批入口

- 管理端模块数量及待核验候选：[模块总览](C:/Users/wh/Documents/ChatGPT/agent/.playwright-mcp/page-2026-12-10T07-10-16-457Z.yml)。RAG 项目题集：[RAG 项目目录](C:/Users/wh/Documents/ChatGPT/agent/.playwright-mcp/page-2026-12-10T07-12-41-022Z.yml)。六类项目目录：[SQL](C:/Users/wh/Documents/ChatGPT/agent/.playwright-mcp/page-2026-12-10T07-13-29-530Z.yml)、[客服](C:/Users/wh/Documents/ChatGPT/agent/.playwright-mcp/page-2026-12-10T07-13-32-237Z.yml)、[旅游](C:/Users/wh/Documents/ChatGPT/agent/.playwright-mcp/page-2026-12-10T07-13-34-971Z.yml)、[Planner / Tool](C:/Users/wh/Documents/ChatGPT/agent/.playwright-mcp/page-2026-12-10T07-13-37-692Z.yml)、[企业助手 E2E](C:/Users/wh/Documents/ChatGPT/agent/.playwright-mcp/page-2026-12-10T07-13-40-433Z.yml)。只读 API 响应和 V2 Runner 分类见本节记录。
- 当前可用工具没有本机 Docker 命令审批接口。上节记录的定向重建命令被策略拒绝且无审批编号；本轮未重试、未改用其他运行路径，也未运行任何评测。若要恢复实机步骤，需在提供该策略的 Codex 桌面执行/审批界面处理这条已拒绝命令；本会话工具本身不能代提交审批。

## 20. 客服 324 题离线方案实跑与 RAG 8 题来源核对（2026-12-10）

### 客服：离线契约运行与持久化通过，质量评测不适用

- 提交前在客服方案页核实：数据集“客服决策层锁版评测集 v2.2”，数据集版本 ID 7b5ea30c-6e73-4451-8ba4-73c209ab521c，324 题；发布方案“客服决策层锁版全量 v2.2”，方案版本 ID 78b22e11-3a12-4aa1-a5f3-ac3cf1789f7e，对象 cs / legacy-cs-v1。页面明确显示“规则与契约检查 · 离线，不调用模型”。
- 执行代码也确认安全边界：evaluation_v2.runner 对非 RAG Runner 固定传 live=False、写 model_calls=False；客服 _run_cs 在此模式只调用 _run_offline_sanity，检查字段与意图/路由枚举，不调用客服图、模型、消息、订单或退款动作。cs 列在 CONTRACT_ONLY_RUNNER_MODULES。
- 提交前按“客服”筛历史，页面显示“该域暂无测评记录”。全部记录中另有两条旧 CLI 台账（324 题），但没有绑定本次 V2 方案，不构成本方案重复。
- 管理端只点一次“启动方案评测”：POST /api/evaluation/v2/runs 返回 202。Run ID：f9a587fe-89f2-5b2c-a6cf-cc125a29f9e4；请求 ID：3b52ccd1-64ca-4e15-b7e8-e967d2b3a872。约 3 秒后 completed，服务端记录 324/324 完成、324 pass。
- **不能把 324/324 说成客服质量通过：**服务端裁决 INVALID，原因为 runner_semantics_not_quality_evaluation（execution_semantics=contract_only）。这是离线契约没有质量评测执行语义，不是客服质量失败，也不是基础设施故障。
- 抽看首题 00f272ec-11a7-43ac-a459-25b2bf033bad：pass、0 ms、无回答/评分/检索指标；页面明确提示没有可查看的 Trace。无模型调用时不生成业务 Trace，且没有把请求 ID 当 Trace。
- 刷新后仍是同一 Run、324/324、INVALID 和第一页用例；重新打开首题后详情接口仍返回相同 case 与 pass。Run GET、结果列表 GET、单题详情 GET 都为 200。首题 result ID：c970d8d6-78bf-4567-93cd-f7b9151bc1b2。
- **验收结论：**管理端 324 题离线契约运行、记录、刷新回查通过；客服真实多轮答复、模型质量、真实业务动作和业务 Trace 未验。这次没有启动 Worker、重建服务或改数据。

### RAG：8 题可加载，但版本标签不一致；文件存在不代表知识库已就绪

- backend/evaluation/datasets/rag/manifest.json 版本为 6.0.0-desktop-candidate.4；desktop_upload_smoke.json 和 8 条用例的 metadata.dataset_version 仍为 6.0.0-desktop-candidate.1，属于版本号未同步，不是版本一致。
- 内容指纹一致：manifest content_hash 与 smoke suite cases_hash 均为 647aa6f8525ba232。实际运行 load_dataset('rag', selection='desktop_upload_smoke') 返回 8 题，case ID 为 UFQ-001、002、007、008、011、016、022、023。python -m backend.evaluation.preflight --module rag --selection desktop_upload_smoke 通过，但报告版本仍为 .1。Loader/preflight 校验内容 hash、case ID、schema、kb/fixture 等，不校验 suite/case 版本号是否等于 manifest，因此漂移会静默通过。
- 8 题所需原文均在 backend/evaluation/fixtures/rag_eval_kb/ 下（以下路径相对该目录），实际文件 SHA256 与 fixture manifest 一致：
  - UFQ-001/002：files/03_faq_only/faq_only.md（UF-03-02）。
  - UFQ-007/008：files/05_preamble_before_heading/preamble.md（UF-05-02）。
  - UFQ-011：files/08_contract_with_table/contract_table.docx（UF-08-01）。
  - UFQ-016：files/11_csv_leading_zero_sku/sku.csv（UF-11-01）。
  - UFQ-022/023：files/12_multi_sheet_excel/multi_sheet.xlsx（UF-12-01）。
- 8 题的 ground_truth_verified 都是 false，annotation_status 都是 source_checked_pending_human_review。Preflight 通过只说明本地文件、格式、hash 和快照可加载，不代表人工真值验收或真实检索通过。
- 后续管理端导入要上传 **8 行用例 JSONL**：从现有 cases.jsonl 按 smoke suite 的 8 个 ID 生成；suite JSON 是选题清单，不是用例导入文件。现有页面以 rag-eval/1.0 预检 RAG 导入文件。导入后仍需逐题人工核对答案和来源再发布不可变版本。本轮没有创建或导入该文件。
- 真实 RAG 还需要独立测试库 rag_eval_kb 中有可检索索引。README 将 rag_eval_kb 标记为 audience=test、管理端不可见，并要求走 fixture/脚本灌数；它登记 28 份正式 fixture，并要求用整套文件、清单与快照准备测试索引。这 8 题直接依赖上面 5 份。本轮核对了仓库原件与哈希，**没有检查当前运行库是否已导入、切分并可检索**；不能把仓库文件或 preflight 通过当成向量库就绪。本轮未运行 RAG，也未更改 manifest、suite、发布版本或索引。

### 浏览器与接口证据

- [客服方案已选、提交前](C:/Users/wh/Documents/ChatGPT/agent/.playwright-mcp/page-2026-12-10T07-44-10-176Z.yml)；[客服对象历史为空](C:/Users/wh/Documents/ChatGPT/agent/.playwright-mcp/page-2026-12-10T07-45-12-795Z.yml)。
- [Run 创建回执](C:/Users/wh/Documents/ChatGPT/agent/.playwright-mcp/page-2026-12-10T07-46-53-097Z.yml)；[执行完成并打开首题](C:/Users/wh/Documents/ChatGPT/agent/.playwright-mcp/page-2026-12-10T07-50-14-622Z.yml)；[刷新后同一 Run](C:/Users/wh/Documents/ChatGPT/agent/.playwright-mcp/page-2026-12-10T07-50-34-071Z.yml)；[刷新后再次打开首题](C:/Users/wh/Documents/ChatGPT/agent/.playwright-mcp/page-2026-12-10T07-52-15-793Z.yml)。
- 本次创建 POST 202，完成后与刷新后的 Run GET 200、结果列表 GET 200、首题详情 GET 200；Run 记录 324/324、324 pass、质量裁决 INVALID。
- 一次浏览器原生 fetch 扩大历史页的只读尝试因未带应用 API 客户端认证头返回 401，没有写入；验收只采用管理端正常请求与页面读回的 200，不把该探测算作产品失败。

### 下一步

- **客服：**若要验客服效果，需用明确可安全执行的多轮/沙箱方案；这次契约 Run 不能复用为质量基线。
- **RAG：**先校正候选集版本标签并完成题目人工核验；运行前确认 rag_eval_kb 的 28 份 fixture 正确入库且索引可检索。还需等 RAG 必需事实修复真正进入本机服务，再按授权运行 smoke。此轮只完成来源与加载器核对。

## 21. RAG 项目自带 8 题：来源对照与管理端预检（2026-12-10）

### 逐题核对

以下均来自仓库 RAG 用例文件 `backend/evaluation/datasets/rag/cases.jsonl`，按 `desktop_upload_smoke` 1.0.3 的顺序取出。答案、必须事实和引文逐题对照对应原文件；不是模型生成的答案。八题的 `ground_truth_verified` 仍为 `false`，`annotation_status` 仍为 `source_checked_pending_human_review`，本轮只做来源核对，没有冒记人工核验通过。

| 用例 | 问题 | 标准答案与必须事实 | 原文证据 / 样本 ID | 原题内容 SHA256 |
| --- | --- | --- | --- | --- |
| UFQ-001 | 年假怎么申请？ | 在 OA 提交；直属上级审批、HR 备案后生效。 | `faq_only.md` / UF-03-02：“请在 OA 系统提交年假申请,经直属上级审批、HR 备案后生效。(编号 FAQ-001)” | `8a5cbed9428587430cd1adcde71ab8e4ec355b5d3e6b8caa3a2daa38a667f9a3` |
| UFQ-002 | 年假需要提前多久申请？ | 一般提前 2 个工作日；紧急情况可事后补办。 | `faq_only.md` / UF-03-02：“年假一般需提前 2 个工作日申请,紧急情况可事后补办。(编号 FAQ-002)” | `2bf44ab062c15da47fa7aee9af17d5dee6a223061a8261d3c4a4d9c42502423d` |
| UFQ-007 | 本制度 V2.3 从哪天生效，替代哪个版本？ | 2024-01-01 生效，替代 V2.2。 | `preamble.md` / UF-05-02：“本制度 V2.3 于 2024-01-01 生效,替代 V2.2。” | `7f73feb4f268aaf9fad471e51d600f7f60d0d762668e0b45e678eae9bac06894` |
| UFQ-008 | 本制度适用哪些人员？ | 全体正式员工与实习生。 | `preamble.md` / UF-05-02：“适用范围:全体正式员工与实习生。” | `418bbe67d08e63bc3816ae9a4e25eabff348c8f0a466fa81f54a5cfb129af1f5` |
| UFQ-011 | 合同表格中“基础运维”的单价、数量和小计分别是多少？ | 单价 6294 元、数量 1、小计 6294 元。 | `contract_table.docx` / UF-08-01：“基础运维 &#124; 6294 &#124; 1 &#124; 6294” | `07322eac2f65111ce72e0f59d34259ac203a47a0631525c31fbb940164ef692e` |
| UFQ-016 | sku.csv 中 SKU 为 00012345 的商品，价格和库存是多少？ | SKU 00012345、价格 886、库存 161。 | `sku.csv` / UF-11-01：“00012345,商品00012345,886,161” | `09edf79a6a86ecd80c620564d7219028f82c3242debe7a5bd8c92d8676d68d8f` |
| UFQ-022 | 产品工作表中 SKU 000001 的商品名称和价格是什么？ | SKU 000001、商品1、价格 311。 | `multi_sheet.xlsx` 产品工作表 / UF-12-01：“000001 &#124; 商品1 &#124; 311” | `3ef8a102e96fe1a1497a9faab2d02b0e8ca2e185a08cb5f170ebc45ed85829d4` |
| UFQ-023 | 员工 E0001 属于哪个部门，入职日期是哪天？ | 客服部门，2023-03-19。 | `multi_sheet.xlsx` 员工工作表 / UF-12-01：“E0001 &#124; 员工1 &#124; 客服 &#124; 2023-03-19” | `645345a83704959a70741e8582477dbb77038983b9b07a1265e86c048ec8f935` |

这 8 题实际依赖 5 份源文件。文件内容指纹与 fixture manifest 一致：

- `03_faq_only/faq_only.md`：`b927c3cf473d5d90d8332f33642810548de7be3950dc0e6ac4c2588313f30fe6`
- `05_preamble_before_heading/preamble.md`：`e7ac0341e8f340a49911b15afcb356e45767bbea10850ea1718dd34380c844d0`
- `08_contract_with_table/contract_table.docx`：`a440713440a8cb4e51ea44106f4637cfeb198356a34e1c1ac07a32c6de9258b3`
- `11_csv_leading_zero_sku/sku.csv`：`0a1f31032f9e47a8e98710a81e92daa3c7223cbdd87453d03acdc1ecbb125af9`
- `12_multi_sheet_excel/multi_sheet.xlsx`：`5d15275538cf1435d640593fd5ef4a6f9b5f16edc1dfdcd25bb59639cf3067ed`

### 管理端格式转换与预检

- 第一次把仓库原始 `cases.jsonl` 行直接上传，管理端按导入合同拒绝：它需要 `expected.behavior`，不接受仓库格式的 `module`、`metadata`、`required_docs` 等顶层字段；响应 `valid=false`、8 行合法 0、`persisted=false`。没有导入或写入。这个结果说明仓库格式与管理端导入格式不同，不能原样上传。
- 随后按管理端 RAG `rag-eval/1.0` 契约转换成 8 行文件 [rag-desktop-upload-smoke-8cases-admin-import.jsonl](./rag-desktop-upload-smoke-8cases-admin-import.jsonl)：保留 ID、问题、标准答案、必须事实与引用；仓库 `ground_truth_context` 转为证据，`relevant_snippets` 转为 `contains` 断言，`required_docs` 对应证据的 `source_file`。原来 `metadata` 中的项目/版本/题型/审核状态和来源哈希随候选标签带入。每题均保留 `ground_truth_verified:false` 和待人工核验状态，没有把来源核对当成质量审核。
- 指纹与版本：源题集版本标签 `.1`，仓库 manifest 为 `6.0.0-desktop-candidate.4`，smoke suite 为 `1.0.3`；suite `cases_hash` 与 manifest `content_hash` 均为 `647aa6f8525ba232`，manifest 自身 `cases_hash` 是 `4c5301c379724c4b`。选出的 8 行原始 JSONL 字节 SHA256 为 `71b5b4838da756c21441b260c51a4f6645710959385b75442fe00f4878c7a705`。转换文件 SHA256 为 `0a3f2e6abbb3dc4ad1131a3a323d8ac0cec20ad6fefdd842999ad547a1c493fa`；文件内每题还带自己的原题 SHA256 和源文件 SHA256。原始 `.1` / manifest `.4` 版本标签仍有不一致，本轮没有改项目源文件。
- 在管理端“RAG → 数据集管理 → 导入用例”选择目标“从知识库生成 · 统一 RAG 评测知识库 · 2026/11/13 02:56:06”（`synthetic_rag_eval_kb_mwdws5xw`），对最终文件执行正常页面预检。最新请求 `POST /api/evaluation/v2/datasets/imports/preview` 返回 200：`valid=true`、解析 8、合法 8、错误 0、重复提醒 0、`persisted=false`。响应预览展示了问题、答案、必须事实、文档证据、原题与来源哈希；套件版本标签没有再被隐私过滤误删。
- 预检后关闭抽屉并点页面刷新：管理端题集数仍 18、候选池仍 66；目标题集仍 0 个已发布版本、0 个已发布题目。只看到 preview 请求和刷新用的 GET，没有 `/datasets/imports` 确认导入请求。因此本轮没有创建候选、发布版本或启动 RAG，也没有生成 RAG 运行 Trace。浏览器证据：[通过的预检页](C:/Users/wh/Documents/ChatGPT/agent/.playwright-mcp/page-2026-12-10T08-25-25-130Z.yml)、[关闭预检后刷新页](C:/Users/wh/Documents/ChatGPT/agent/.playwright-mcp/page-2026-12-10T08-26-04-325Z.yml)。

### 知识库当前索引状态

仓库 README 将 `rag_eval_kb` 标为测试库且管理端知识工作台不可见，建议由 fixture/脚本准备；知识工作台当前也没有能把读取范围安全限定到本次 5 份文件的普通 UI 入口。管理端候选记录里看到快照 ID，只能证明过去生成任务引用过一个快照，不证明当前 5 份文件仍已入库、切分正确或可检索。按“只通过正常授权 UI、只核这 5 份文件”的边界，本轮不能确认本机现有向量索引状态；未调用隐藏 API、数据库、脚本或旧队列绕过。故 8 题来源核对和导入预检已完成，实际知识库入库/检索仍未验。

### 本段结论

- **已完成：**8 题逐题事实与原文核对；上传格式转换；管理端 8/8 预检通过；确认预检未写入。
- **仍待验：**`rag_eval_kb` 当前五份文件的索引和检索；人工正式核验/发布；本机 RAG 修复版本上线后再运行、对答案质量和 Trace。
- **代码/服务：**本轮没有修改业务代码、服务、共享数据库或向量库，没有确认导入、发布或运行。

## 22. 五份 RAG fixture 的当前索引只读核验

### 已核对的项目路径

- `backend/evaluation/datasets/README.md` 将 `rag_eval_kb` 标为 `audience=test`，并说明它不出现在知识工作台，按 fixture/脚本准备。知识工作台 `DocumentsPanel` 初始 `kbId` 为空，会先发无知识库筛选的文档列表请求；直接打开该页面会读取超出本次五份文件的文档集合，所以没有用该页面查询。
- 前端现有读取服务是 `knowledgeService.getDocuments` → `fetchRaw('/api/rag/documents?...')`；后端 `/api/rag/documents` 会校验登录身份和知识库权限，并对 `kb_id`、文件名做筛选。`/documents/{doc_id}/chunks` 也会检查行级权限，只对 active 文档返回正文。这些是可用的受权读取能力，但当前隐藏测试库没有对应的普通页面入口。
- 浏览器当前页显示已登录“本机测试超级管理员”，评测中心自身的接口正常返回 200。用普通同源 `fetch` 直接请求五个精确文件名时均返回 401；该请求没有走前端 `fetchRaw` 的身份处理，因此只能说明裸请求未获授权，不能据此判断管理员对测试库有无权限。没有读取令牌或重试绕过。
- `/api/rag/search` 会调用 `pipeline.retrieve_documents`。虽然不调用回答 LLM，它属于真实检索路径，可能调用 embedding Provider；本轮未确认 Provider 是否计费/可安全调用，因此没有触发搜索。没有用 chunk 数量或历史快照冒充“当前可检索”。
- `backend/scripts/ingest_eval_fixtures.py` 的标准入口按整个 fixture set 执行；流程会扫描 `rag_eval_kb` 全部 registry 行、清理不在集合中的路径及旧向量/chunk/BM25，再重建整套索引。单份 `ingest_fixture(...)` 是库内函数，不是可直接给管理员使用的受支持只读入口，而且会写入索引并调用 indexer。两条路径都不符合“只核五份”或“只导入五份”的边界，因此没有执行。

### 五份文件映射

| Fixture | 文件 | manifest SHA256 |
|---|---|---|
| UF-03-02 | `faq_only.md` | `b927c3cf473d5d90d8332f33642810548de7be3950dc0e6ac4c2588313f30fe6` |
| UF-05-02 | `preamble.md` | `e7ac0341e8f340a49911b15afcb356e45767bbea10850ea1718dd34380c844d0` |
| UF-08-01 | `contract_table.docx` | `a440713440a8cb4e51ea44106f4637cfeb198356a34e1c1ac07a32c6de9258b3` |
| UF-11-01 | `sku.csv` | `0a1f31032f9e47a8e98710a81e92daa3c7223cbdd87453d03acdc1ecbb125af9` |
| UF-12-01 | `multi_sheet.xlsx` | `5d15275538cf1435d640593fd5ef4a6f9b5f16edc1dfdcd25bb59639cf3067ed` |

### 结论

- **索引/可检索：未验证。**本轮没有取得任何一份文件的 registry 状态、chunk 正文或真实检索命中证据；没有把仓库 manifest、旧快照或 API 401 当成索引结论。
- **导入候选：未执行。**前置条件“目标五份文件已在当前索引中”尚未证明；8 题导入预检仍为上一节的 8/8、`persisted=false`。没有候选写入、发布、运行、数据库或向量库变更。
- **唯一缺口：**需要一个通过现有登录客户端、且先将请求限定到 `kb_id=rag_eval_kb` 与这五个文件名的受支持管理端读取入口；若要证明“可检索”，还需确认一次检索不会触发未获准的付费 Provider 调用。拿到该入口/条件后，可先逐文件核对 active 状态、chunk 和 hash，再按原流程继续候选导入。整库重建脚本不是替代方案。

## 23. 已预检的 RAG 8 题导入待核验候选

> 本节晚于第 22 节。第 22 节的“导入未执行”是当时索引核验阶段的状态；之后按用户新指令，完成了不发布的候选导入。

### 提交边界核对

- 管理端导入抽屉明确写明“导入到待核验队列；导入不会直接发布”。后端 `POST /api/evaluation/v2/datasets/imports` 校验文件和目标题集后只调用 `create_candidates_bulk`，返回 `review_status=in_review`；仓库事务新增候选并记 `candidate.imported` 审计，没有调用审核、发布或版本创建接口。每条候选的 `source_ref` 保存输入 `case_id`、目标 `dataset_key`、模块、文件 hash 和批次信息。新请求只插入新候选，不覆盖已发布版本或历史。
- 上一轮的预检结果没有留在本次抽屉内存。为使用正常管理端提交，本轮在同一文件上重新点了一次页面“检查文件”：HTTP 200、解析 8、合法 8、错误 0、重复提醒 0，`persisted=false`。这是只读预检，不是裸 API 请求。

### 管理端实际导入与刷新回查

- 已通过管理端超级管理员账号，将 [8 题 JSONL](./rag-desktop-upload-smoke-8cases-admin-import.jsonl) 导入到原目标“从知识库生成 · 统一 RAG 评测知识库 · 2026/11/13 02:56:06”，`dataset_id=6392573e-4039-4e45-9f17-0853edd14c8b`、`dataset_key=synthetic_rag_eval_kb_mwdws5xw`。导入请求只提交一次：HTTP 202，`candidate_count=8`、`skipped=0`、`review_status=in_review`，`request_id=9c7accb9-d003-47ff-b424-be83619ac29a`。
- 服务端返回的 8 个候选 ID 与源 JSONL 行顺序对应；刷新后管理端逐条显示相同题干、目标题集和“待人工核验”。对应关系如下（列表中显示短 ID，括号内为完整候选 ID）：

| 源 Case | 刷新后可见题目 | 候选 ID |
|---|---|---|
| UFQ-001 | 年假怎么申请？ | `44ef1dd9`（`44ef1dd9-5b08-465b-a133-76127aefa138`） |
| UFQ-002 | 年假需要提前多久申请？ | `c6d4c4f6`（`c6d4c4f6-7be6-4e1d-a67a-c8206b7662d7`） |
| UFQ-007 | 本制度 V2.3 从哪天生效，替代哪个版本？ | `1b99e56d`（`1b99e56d-a105-41c0-9abf-d3c8ef8d8020`） |
| UFQ-008 | 本制度适用哪些人员？ | `54a38182`（`54a38182-b308-4233-b54a-b06609d13e83`） |
| UFQ-011 | 合同表格中“基础运维”的单价、数量和小计分别是多少？ | `4a41a3a9`（`4a41a3a9-de46-443c-97d5-a3bfe133d0a4`） |
| UFQ-016 | sku.csv 中 SKU 为 00012345 的商品，价格和库存是多少？ | `8cf0130c`（`8cf0130c-033c-4496-a5ce-bb3505c436f0`） |
| UFQ-022 | 产品工作表中 SKU 000001 的商品名称和价格是什么？ | `dd4d9f5f`（`dd4d9f5f-8580-4734-99f0-2c56886cb2c6`） |
| UFQ-023 | 员工 E0001 属于哪个部门，入职日期是哪天？ | `0a2abb19`（`0a2abb19-8d20-4a3d-b4c8-07aa961909ef`） |

- 导入前候选总数 66；导入后页面为 74。刷新整页后，目标题集仍能找到这 8 条，题干与候选 ID 前缀一致，状态全是“待人工核验”。逐题详情未作审核决定；打开 UFQ-023 时显示 `UF-12-01 · 缺版本`、可用证据 0 条，随后只关闭抽屉。没有批准、拒绝、发布、运行或写知识库。
- 浏览器证据：[刷新后候选页截图](C:/Users/wh/Documents/ChatGPT/agent/.playwright-mcp/rag-candidate-import-refresh-2026-12-10.png)、[刷新后可访问性快照](C:/Users/wh/Documents/ChatGPT/agent/.playwright-mcp/rag-candidate-import-refresh-2026-12-10.yml)。服务端导入响应为浏览器网络请求 `POST /api/evaluation/v2/datasets/imports` 的 HTTP 202；页面刷新后两次候选列表读取均为 200。此证据只证明候选持久化，不证明证据锚点、索引或检索质量。

### RAG 必需事实修复的被拒更新与影响

- 原始被拒结果仅为 `blocked by policy`，没有更具体原因；没有出现可让用户点选批准的一次性提示，也没有审批编号。此前记录显示本机当前工具没有 Docker 命令审批接口。本轮没有重试这条命令。
- 仓库 `dev-svc.bat` 的 `rebuild eval-runtime` 实际会先构建 `app`，再仅对 `app` 与 `evaluation-worker` 执行 `up -d --no-deps --force-recreate`；不重建 `frontend-admin`，不改数据库卷。后端 API 在容器替换到健康前会短暂不可用；评测 Worker 会重启，执行中的评测任务会暂停。计划的停顿时长没有实测；命令拒绝后服务没有变化。脚本会轮询后端健康，失败则报错，不应把轮询上限当作实际停机时长。
- 本次改动还包含逐题结果页显示“未覆盖必需事实”的前端代码。若要验完整页面，`rebuild eval-runtime` 之后还需独立的 `rebuild admin`；该目标只构建/替换 `frontend-admin`，管理页面会短暂不可用，后台 API 和评测 Worker 不受影响。此前被拒命令没有包含这一步。
- **仍待解卡：**本机实机 RAG 必需事实修复没有进入运行服务，旧 Run `bdf6de13-532b-5fc8-af69-cd7bec476b05` 不能证明修复效果。只有原本机 Docker 重建路径被明确允许后，才能用同一冻结用例实机复验；禁止绕过被拒策略。

## 24. RAG 八题证据绑定与补传安全判断（2026-12-10）

### 管理端逐题核对

- 在现有管理端 RAG「候选题池」逐一打开本次 8 个待核验候选。每题均显示「可用证据 0 条」；随题引用的 fixture 文档标为「缺版本」，没有可核对的文档版本或唯一 chunk 锚点；抽屉中没有「查找原文」输入框/按钮。
- 每题均只点「稍后再审」关闭抽屉，没有提交审核结论。随后刷新候选列表，目标 8 题仍全部为「待人工核验」；候选池总数仍为 74。

| 项目用例 | 候选 ID 前缀 | 对应原文 fixture | 管理端证据状态 |
|---|---|---|---|
| UFQ-001 | `44ef1dd9` | UF-03-02 `faq_only.md` | 0 条可用证据；缺版本；无原文检索控件 |
| UFQ-002 | `c6d4c4f6` | UF-03-02 `faq_only.md` | 0 条可用证据；缺版本；无原文检索控件 |
| UFQ-007 | `1b99e56d` | UF-05-02 `preamble.md` | 0 条可用证据；缺版本；无原文检索控件 |
| UFQ-008 | `54a38182` | UF-05-02 `preamble.md` | 0 条可用证据；缺版本；无原文检索控件 |
| UFQ-011 | `4a41a3a9` | UF-08-01 `contract_table.docx` | 0 条可用证据；缺版本；无原文检索控件 |
| UFQ-016 | `8cf0130c` | UF-11-01 `sku.csv` | 0 条可用证据；缺版本；无原文检索控件 |
| UFQ-022 | `dd4d9f5f` | UF-12-01 `multi_sheet.xlsx` | 0 条可用证据；缺版本；无原文检索控件 |
| UFQ-023 | `0a2abb19` | UF-12-01 `multi_sheet.xlsx` | 0 条可用证据；缺版本；无原文检索控件 |

- 刷新后的候选列表快照：[RAG 候选列表](C:/Users/wh/Documents/ChatGPT/agent/.playwright-mcp/page-2026-12-10T09-54-08-370Z.yml)。候选完整 ID 与批次回查见第 23 节。

### 为什么原文搜索和保存都走不通

- 本次 8 行导入 JSONL 带有 fixture 编号、文件名、引文、原件哈希和题目哈希，但没有 `snapshot_id`、文档版本或 chunk 锚点。导入路由生成的 `source_ref` 也只记题集键、模块、版本、case ID、文件哈希、请求 ID 等来源信息，没有补知识库快照。
- 候选抽屉只在候选 `metadata.snapshot_id` 存在时显示「查找原文」。该搜索接口读取指定快照里的全文并校验知识库权限；它不是当前向量索引的实时检索，也不调用模型。现在没有快照 ID，所以正常 UI 无法发起这项搜索。
- 搜索结果加入后先只保存在抽屉的本地状态。写入服务端的入口是候选审核接口，必须选 `approved`、`rejected` 或 `needs_changes`。当前没有「只保存证据、状态仍保持待核验」的按钮/API。为遵守本轮要求，没有用退回或批准来代替保存证据。

### 五份文档缺什么、知识库里是否真缺

| Fixture / 本地原件 | 被哪些题引用 | 当前候选缺项 | 目标 KB 是否已索引 |
|---|---|---|---|
| UF-03-02 `faq_only.md` | UFQ-001、UFQ-002 | 版本与 chunk 锚点 | 未能确认 |
| UF-05-02 `preamble.md` | UFQ-007、UFQ-008 | 版本与 chunk 锚点 | 未能确认 |
| UF-08-01 `contract_table.docx` | UFQ-011 | 版本与 chunk 锚点 | 未能确认 |
| UF-11-01 `sku.csv` | UFQ-016 | 版本与 chunk 锚点 | 未能确认 |
| UF-12-01 `multi_sheet.xlsx` | UFQ-022、UFQ-023 | 版本与 chunk 锚点 | 未能确认 |

- 第 22 节已核对这五份本地 fixture 存在且与 manifest 哈希一致。这次只能确认八道候选都缺证据绑定；没有证据证明五份原件中哪一份实际缺在 `rag_eval_kb` 的当前索引里。因此不能把五份都报成「库内缺文件」，也不能安全地按「缺失」去重传。

### 正常上传是否安全

- 代码层面，`GET /api/rag/knowledge-bases` 会按知识库权限返回可选项；授权规则允许 `super_admin` 访问 `audience=test` 知识库，上传抽屉也支持显式选择目标 KB。仓库 README 又写着 `rag_eval_kb` 管理端不可见、只能 fixture/脚本灌入；这处文档与当前授权代码不一致，本轮没有打开知识工作台确认真实下拉选项。
- 知识工作台的文档列表初始 `kb_id` 为空，会先请求未按 KB 限定的文档列表；因此没有打开它来避免读取五份目标文件以外的文档。上传路由会把索引任务派到共享 `rag_index` 队列，本轮没有核对该队列积压或 Worker 当前消费状态，无法证明只会处理这五份文件、不会碰到历史排队任务。
- **没有上传文件。**当前无法指出知识库里究竟缺哪份，也不能满足「不释放历史积压」的前置，所以不重传、不触发索引。

### 本轮结果与最短后续

- **已验证：**8/8 候选都缺可用版本化证据；刷新后仍待人工核验。
- **未验证：**五份文档的当前索引状态、当前向量检索命中、实际知识库下拉选项、共享索引队列积压。
- **未发生：**没有重导、审核、发布、运行、上传、写知识库、查看或操作旧队列。
- 要继续安全绑定，产品最少需要让候选带上与目标 KB/文档版本一致的 `snapshot_id`，并提供「只保存证据、状态仍待核验」的草稿保存入口；再由正常快照搜索确认这五份文档各自的版本和唯一 chunk。只有确认具体文档未索引且索引 Worker/队列不会接手未知旧任务后，才有依据从 UI 定向补传缺件。> 标识说明：这 8 条候选属于管理端题集 `synthetic_rag_eval_kb_mwdws5xw`；项目题目声明的来源知识库是 `rag_eval_kb`。管理端题集 ID 与知识库 ID 不是同一个对象，本轮没有证明该 KB 当前索引里有哪些文件。

## 25. RAG 八题历史快照复核（2026-12-10）

### 使用的正常页面和范围

- 使用已登录管理端「RAG → 候选题池」里原有 AI 生成候选的「查找原文」控件，只发起只读搜索，没有点「加入核验引用」、审核、上传或修改任何数据。
- 搜索接口返回 HTTP 200，均指向同一个历史快照 `ac75ddd028734aa7ae93b584`、知识库 `rag_eval_kb`；该快照不是当前向量索引或当前检索结果的证明。
- 当前搜索结果只给 `doc_id`、`chunk_id`、`doc_version` 和正文，没有原文件名、文件哈希。所有命中的版本标签都是 `rag_eval_kb-baseline-6.0.0-desktop-candidate.1`。因此不能用它与仓库原件的 SHA256 做对账，也不能确认当前线上/本机索引版本。
- 浏览器证据：管理端真实请求编号 137–142，`POST /api/evaluation/v2/datasets/evidence-search` 均为 200；请求 137–142 的响应正文可复核快照 ID、KB、文档 ID、chunk 锚点和版本。请求来自正常页面，不是直接 API 或模拟数据。

### 五份 fixture 的逐项命中

| 本地原件 / 题目 | 历史快照中的命中 | 结论 |
|---|---|---|
| `faq_only.md` / UFQ-001、002 | 年假 FAQ 同时命中 `UF-03-01_0` 和预期 `UF-03-02_0`；正文和版本相同 | 两个文档 ID 都有同一原文，无法证明候选声明的文件身份；不绑定 |
| `preamble.md` / UFQ-007、008 | 同一条制度内容同时命中 `UF-05-01` 和预期 `UF-05-02`；`UF-05-02` 内也有两个包含生效句的锚点 `_0`、`_1` | 文件身份与稳定锚点均不唯一；不绑定 |
| `contract_table.docx` / UFQ-011 | 同一合同表格行同时出现在 `UF-08-01_0` 与 `UF-08-01_2` | 命中两个 chunk；不能选一个冒充唯一锚点；不绑定 |
| `sku.csv` / UFQ-016 | 预期行命中 `UF-11-01_149`，版本标签为历史 .1 | 内容与行锚点看起来匹配；缺文件名、哈希和当前版本证明，仍不绑定 |
| `multi_sheet.xlsx` / UFQ-022、023 | 产品行命中 `UF-12-01_54`；员工行命中 `UF-12-01_2`；版本均为历史 .1 | 这两条历史 chunk 与原文片段一致；仍缺文件名、哈希和当前版本证明，不绑定 |

### 已定位的代码断点

- 现有知识库生成候选的流程会把其创建的 `snapshot_id` 放进候选 metadata，所以已有候选可以正常打开「查找原文」。
- 本批 JSONL 导入候选的 metadata 没有 `snapshot_id`；`import_dataset_candidates` 只记题集来源和上传文件哈希，未关联知识库快照。抽屉只在 `metadata.snapshot_id` 存在时显示搜索控件。这解释了本批 8 题为什么不能沿用现有搜索。
- 证据搜索 API 虽然从快照文档表取到了版本，但未返回文件名与 `file_hash`。仅靠现在的页面无法核验本地 fixture 哈希。
- **没有做代码或运行环境修改。**为这 8 条自动挑选旧快照会掩盖重复来源和旧版本；补充一个“保存引用”入口也无法弥补文件身份校验。当前既无受支持的窄范围当前索引读取入口，也无可对账的五份文件哈希，所以不执行关联、审核、发布或重导。

### 结果与下一步

- 五份文档在历史 .1 快照中都找到了一些对应内容；这不是“当前索引已就绪”结论。
- UFQ-001/002、UFQ-007/008、UFQ-011 有明确的重复来源或多 chunk 歧义；UFQ-016、UFQ-022/023 虽有看似唯一的目标片段，也因文件哈希和当前版本缺失而不能签收。
- 8 条既有候选仍保持待人工核验；没有改变 KB、向量索引、队列或运行历史。
- 要安全关闭卡点，需先通过正常登录页面取得严格限定到 `rag_eval_kb` 和这五个文件的文件名、活跃版本、文件哈希；随后复用原快照/审核流程，只有 KB、文档 ID、版本、哈希和唯一 chunk 全匹配时才允许提交正常审核。若产品当前确实无法提供这一受支持关联，后续最小代码修复应只补“导入候选关联显式快照并按哈希/版本/唯一锚点校验”；未匹配或多匹配继续待审。任何新服务版本仍需获准后再实机复验。


- **范围限制补记：**现有「查找原文」页面在服务端对整个指定快照做关键词搜索，固定返回最多 8 个片段，没有按文件名/hash 的筛选条件。因此少数搜索响应夹带了非这五份 fixture 的命中片段；没有据此打开或处理其他资料，也不再继续扩大检索。页面不提供五文件窄筛选与哈希显示，正是当前不能完成文件身份核验的原因。
- **用户最新口径更正：**第 24 节提出“只保存证据、仍待核验”的独立入口，不再作为必须功能。若原文、版本、哈希和唯一锚点都核实通过，可直接走现有正常人工审核并保存；任何一项缺失、冲突或多命中，就继续保持待审。本轮这 8 条不满足核实条件，因此没有审核。

### 25.1 本地最小修复与定向回归（未部署）

- 候选审核上下文现在读出服务端保存的 `source_kind`。对文件导入的 RAG 回答题，服务端要求唯一来源 KB、来源文件、原件 SHA256、快照、文档版本和稳定锚点；任一缺失、冲突或多命中都在写审核结果前返回校验错误。拒答题仍按既有无证据规则处理，其他候选来源不改变。
- 原文搜索可按候选声明的文档 ID、文件名和原件哈希限制到单一来源，并把快照中的文件名、哈希、版本与快照 ID带回页面。审核时再与当前可访问、活跃的文档注册信息及同一快照片段复核，不会因为旧快照有相似正文就批准。
- 管理端审核抽屉将同文同引文的旧候选引用替换成搜索返回的完整版本化引用；导入题的 KB、文件、SHA256、快照和证据未一一对应时，批准按钮保持不可用。没有新增“只保存引用”的 API，也没有重导、审核、发布或改动现有候选。
- 定向验证：后端来源绑定、缺项/冲突、多锚点、审核失败不写入及现有重叠锚点兼容共 **16 项通过**；`py_compile` 通过；管理端定向 Vitest **8 项通过**；TypeScript `--noEmit` 通过；RAG Smoke 路径分类回归 **1 项通过**；`git diff --check` 通过。该链路被标成 PR 免费定向测试，不触发付费 Provider。pytest 启动期间后台 schema 检查因本机 PostgreSQL 无可用认证而失败并输出日志；本批断言通过，不是数据库或整页运行验收。
- **运行服务未变：**新版本地补丁没有部署到当前管理端/API，所以前端证据绑定与后端审核门禁尚未做浏览器实测。八题仍待人工核验；不能据历史快照或离线回归宣称已关联、可发布。按用户指示，不重试此前被策略拒绝的重建、不另搭 Docker、不绕过审批。待原服务更新获准后，先用 UFQ-001 做同版本搜索→正常审核写入→刷新回查，再逐题核剩余 7 条；UFQ-011 的重复片段以及任一文件/哈希不一致项继续待审。

| 用例 | 原件与声明文档 | 历史 .1 快照 | 当前是否可批准 |
|---|---|---|---|
| UFQ-001 | `faq_only.md` / UF-03-02 | 目标片段曾见于 UF-03-02；相同 FAQ 也出现在 UF-03-01 | 否；历史快照没有当前活跃文件哈希证明 |
| UFQ-002 | `faq_only.md` / UF-03-02 | 同属重复 FAQ 来源；当前服务未能按此题的原件哈希限定 | 否；不能确认当前版本与原件身份 |
| UFQ-007 | `preamble.md` / UF-05-02 | 制度版本内容同时见于 UF-05-01、UF-05-02；生效信息在目标文档多个片段出现 | 否；来源或锚点不能按当前版本唯一对账 |
| UFQ-008 | `preamble.md` / UF-05-02 | 适用范围内容在历史快照可见；同一制度内容也有跨文档重复 | 否；当前文件哈希与版本未核实 |
| UFQ-011 | `contract_table.docx` / UF-08-01 | 同一表格行见于 UF-08-01_0、UF-08-01_2 | 否；多锚点必须保持待审 |
| UFQ-016 | `sku.csv` / UF-11-01 | 目标行见于 UF-11-01_149 | 否；单一历史命中仍缺当前文件哈希与版本证明 |
| UFQ-022 | `multi_sheet.xlsx` / UF-12-01 | 产品行见于 UF-12-01_54 | 否；单一历史命中仍缺当前文件哈希与版本证明 |
| UFQ-023 | `multi_sheet.xlsx` / UF-12-01 | 员工行见于 UF-12-01_2 | 否；单一历史命中仍缺当前文件哈希与版本证明 |

以上每题的候选记录仍是待人工核验，表中“历史可见”不等于当前可用；代码回归只证明新版门禁会阻止未对账样本，不替代管理端和当前索引实测。

## 26. 原 RAG 漏判题旧版页面与 Trace 复核（2026-12-10）

### 本次实际操作

- 角色：已登录的本机测试超级管理员；只读查看，不新建 Run、不改题集、不调用模型。
- 页面按原链接重新打开旧 Run `bdf6de13-532b-5fc8-af69-cd7bec476b05`，刷新式重载后仍回到同一运行详情；状态仍显示“执行完成 · 已记录 1 / 1 题 · 达标 1 题”。
- 逐题详情确认 Case `db04d156-8726-4fd7-9743-e25d4de1bc56` 标为“通过”。标准答案/必需事实包含“第三方服务商有自己的转款方式和收款频率，应向服务商确认”；实际模型回答只说明无法在 Shopify 后台查看第三方支付交易，没有说明服务商自己的转款方式/频率，也没有建议联系服务商。因此本旧版 UI 确实把漏答误判为达标；详情还把 `required_fact_coverage` 显示为 `1.0000`，与可见回答不符。旧结果不是新版补丁通过证据。
- 逐题详情 Trace 链接为 `f413b0898933`。从链接进入监控页后，默认“近 1 小时”筛选返回 0 条；切换“近 24 小时”后找到同一 Trace，状态“成功”，问题与运行回答相符；打开详情能看到模型调用、答复以及约 ¥0.0022 成本。回到列表时 Trace 搜索词与 24 小时范围保留。
- 这证实旧版结果、Trace 和模型回答可按同一 ID/题目对上，同时发现按 Trace 链接进入时默认时间范围可能让较早记录看起来像“无匹配”；这不是 Trace 丢失。

### 边界与证据

- 此处仅确认旧运行表现；没有生成“答全/同义/漏答”三组新运行，也没有真实复验组合补丁。
- 组合补丁仍未部署到现有 Compose；本轮没有重建或切换任何服务。当前结果不能代替要求的同版修复验收。
- 页面截图：`C:\Users\wh\Documents\ChatGPT\agent\eval-rag-old-run-bdf6de13-missed-fact-20261210.png`、`C:\Users\wh\Documents\ChatGPT\agent\eval-trace-list-f413b089-24h-20261210.png`。
- 追加浏览器快照：`C:\Users\wh\Documents\ChatGPT\agent\.playwright-mcp\page-2026-12-10T15-19-18-785Z.yml`（旧 Run 刷新）、`C:\Users\wh\Documents\ChatGPT\agent\.playwright-mcp\page-2026-12-10T15-18-24-211Z.yml`（Trace 详情）、`C:\Users\wh\Documents\ChatGPT\agent\.playwright-mcp\page-2026-12-10T15-18-56-949Z.yml`（返回保留筛选）。

### 结论

- 旧漏判根因的用户可见表现已重新确认；新版修复的管理端/服务端真实验收仍 **BLOCKED**，不能以这条旧记录签收。
- 下一步继续使用原 Compose，仅在获得允许的单服务更新入口后，将同一候选代码构建到必要服务；先以同角色、同题集版本验证答全/同义/漏答，再查同一新 Run、逐题判定、必答缺项、Trace 与刷新历史。与此同时，继续完成不依赖换版的只读/可安全合成流程，并将旧版证据与新版结论分开。

### 26.1 Trace 详情返回行为补测

- 直接打开 `/observability/traces/f413b0898933` 能显示该 Trace，不受监控列表默认 1 小时筛选影响。
- 额外把评测 Run 详情作为 `returnTo` 传入后，Trace 页的“返回列表”按钮仍回到默认 `/observability/monitoring?tab=traces`；没有回到评测 Run，也没有保留筛选。这是另一个实际导航缺口。上一节所说“筛选保留”只适用于从监控列表详情页点击面包屑“执行记录”返回原监控搜索，不适用于 Trace 页的“返回列表”按钮。
- 对应代码入口在逐题详情 `EvaluationV2RunCaseDetailButton.tsx`，但完整修复需要先确认 Trace 详情页支持的返回地址规则，再做同链路浏览器复验。本轮没有保留临时链接改动，也没有修改现有主修复补丁。

## 27. 评测 Run 到 Trace 的返回路径修复（本地补丁，未实机生效）

### 实测问题

- 当前页面从 Run 详情点击 Trace 会先去监控列表；旧 Trace 默认按近 1 小时筛选，导致页面报“无匹配”但记录实际存在。
- Trace 详情页只接受 `/observability/monitoring` 返回地址。实测传入评测 Run 地址后，“返回列表”仍落到默认监控列表；用户回不到原 Run。该页面还把返回按钮固定写成“返回执行记录”。快照：`C:\Users\wh\Documents\ChatGPT\agent\.playwright-mcp\page-2026-12-10T15-31-42-673Z.yml`、`C:\Users\wh\Documents\ChatGPT\agent\.playwright-mcp\page-2026-12-10T15-31-51-909Z.yml`。

### 本地最小改动

- 在独立工作树 `C:\Users\wh\.codex\worktrees\rag-eval-missed-fact-20261210\agent` 增加 `frontend-admin/src/lib/observability/traceNavigation.ts`：只允许站内监控页或评测中心页面作为返回地址，站外地址仍退回安全默认值。
- 评测逐题 Trace 链接改为直接打开 `/observability/traces/{id}`，并携带原 Run 的详情链接；Trace 详情的返回按钮和面包屑会显示“评测运行”，并回到对应 Run。改动只涉及评测逐题详情和 Trace 返回路由。
- 定向 `traceNavigation.test.ts`：2 项通过；TypeScript 对纯导航 helper 的 `--noEmit --strict` 检查通过；`git diff --check` 通过。
- 尝试运行现成 Trace 页面组件测试时，测试文件未能加载，因为这份独立工作树没有安装的 React 依赖（`react-dom/client` 无法解析）。没有安装或下载依赖。实际管理端/API/Trace 页运行服务没有更新，因此本修复仍未做浏览器复验，不记为验收通过。

### 结论

- 这项修复和前述 RAG 漏判/来源绑定补丁都只在本地候选工作树，尚未进入现有 Compose。
- 一旦存在允许的窄范围更新路径，实机复验顺序：Run 逐题详情 → 点击 Trace 到同一 Trace → 返回按钮/面包屑回到同一 Run → 刷新仍显示原运行及逐题详情。当前旧服务只提供问题复现证据。

## 28. 旅游模拟集、SQL 真查库与未接入对象复核（2026-12-11）

### 环境与操作边界

- 使用现有本机 agent Compose 的正常管理端入口 http://127.0.0.1:3200/evaluations/center，以已登录的本机测试超级管理员查看；本轮没有重启或构建服务，也没有修改数据库、题集、方案或运行记录。
- 本次复核没有重新采集前后端构建号；以下是当前页面实际呈现，不代表此前本地补丁已生效。
- 另一个已运行的隔离验收栈管理端 http://127.0.0.1:13200 正常访问会转到登录页。本轮没有读取账号文件、凭据，也没有用接口或数据库绕过登录。

### 旅游项目题集

- 管理端“项目题集”显示 travel v1.0、34 题，以及 travel-provider v1.0、8 题，状态均为已批准；“管理端题集”范围显示 0 项。
- travel-provider 的 8 题涵盖供应商探测成功/未找到/超时、无效坐标、路线成功/超时、配额限流和缓存新鲜度。仓库 manifest 将它标成 fake provider、offline、needs_live=False；它可以验证模拟供应商分支，不能证明真实旅游服务商链路。
- 运行页的旅游目标、已发布管理端题集和方案均没有可选项，“启动方案评测”被禁用，并提示先发布方案。另一个 Prompt 入口明确旅游没有专用评测模块，回退到 RAG 离线契约检查；这不是旅游模拟集的运行入口。
- 结论：未运行，不能判通过。阻断点是项目题集未接入管理端可运行题集/方案及可选评测目标。本轮没有新建或导入题集，也没有生成 Run。
- 浏览器截图：C:\Users\wh\Documents\ChatGPT\agent\eval-travel-no-runnable-plan-20261211.png、C:\Users\wh\Documents\ChatGPT\agent\eval-travel-provider-project-samples-20261211.png。8 题页面快照：C:\Users\wh\Documents\ChatGPT\agent\.playwright-mcp\page-2026-12-10T16-16-28-024Z.yml。

### SQL 首套是否能真实查库

- 运行页正常选择了“企业数据查询（SQL）”、已发布的 SQL 首套验收 · RE-001 1 题题集及其 v1.0.0 方案。
- 页面明确显示“规则与契约检查 · 离线，不调用模型”，执行器为 legacy-sql-v1。该方案只做静态规则/契约核对，不会连接受控测试数据库执行查询。
- 当前 V2 runner 代码也将该非 RAG 路径固定为 live=False 并记录 mode=offline。本轮没有调用旧 runner、直连数据库、使用 API 绕过页面，也没有点运行按钮。
- 结论：真实只读 SQL 查询未验，当前管理端入口受阻。若要验真查库，需要有正式支持的受控测试数据源绑定和只读执行模式；不能把离线结果记成真实 SQL 通过。
- 浏览器截图：C:\Users\wh\Documents\ChatGPT\agent\eval-sql-re001-offline-only-20261211.png。

### Planner/Tool 与产品 E2E

- Planner 和 E2E 运行页的对象列表为空，题集与方案选择框禁用，均提示没有可运行的已发布方案。
- 结论：本轮未运行。当前管理端没有可选对象/题集/方案，不能用目录存在、离线契约或其他域的题集替代真实接入证明。

### 本轮汇总

| 范围 | 页面证据 | 本轮运行 | 结论 |
|---|---|---:|---|
| 旅游 travel-provider 模拟集 | 项目题集 8 题；无管理端题集/可运行方案 | 否 | BLOCKED；模拟执行本身也未验 |
| 旅游 travel 项目集 | 项目题集 34 题；无可运行管理端方案 | 否 | BLOCKED |
| SQL RE-001 | 1 题已发布，但模式明确为离线规则/契约 | 否 | 真实只读查库 BLOCKED；未把离线冒充真执行 |
| Planner/Tool | 无可选对象/题集/方案 | 否 | BLOCKED |
| 产品 E2E | 无可选对象/题集/方案 | 否 | BLOCKED |

- 客服离线题集按要求未重跑。RAG 漏判与 Trace 修复仍在本地候选补丁中，未更新到当前服务，也未用旧服务证据冒充新版复验。
- 本轮没有创建运行记录或数据写入，未改代码、未重建/重启容器。下一步需先在现有评测中心为旅游模拟集补齐受支持的对象/题集/方案接入；SQL 则需要由正式受控测试数据源提供可审计的只读执行入口。Planner/E2E 在当前页面仍无已接入路径，需按实际 runner 能力继续核实后再运行。

## 28.1 代码能力边界与最小可行路径

- 项目题集页明确是只读样例区；管理端题集需走新建/导入候选/人工审核/发布版本。当前没有“把项目题集直接转成管理端草稿”的按钮。因此旅游阻塞并非旅游模拟 Runner 不存在，也不是已有管理题集只差一次点发布，而是仓库题集到管理端资产缺少直接交接；经现有通用导入流程仍可运行。
- 代码确认 V2 支持 travel 与 travel-provider，目标类型为 simulation。travel-provider runner 在 V2 下强制 live=False，探针内部使用 fake provider；它可以从评测中心安全地做模拟验收，但不能代表真实服务商。非 RAG 导入有现成 CSV 模板/预检/待核验/发布/方案链路。
- 为跑这 8 条真实仓库样本，我按标准非 RAG CSV 字段从原 cases.jsonl 整理出 D:\tmp\travel-provider-project-suite-20261211.csv；已核对 8 条 P-01 至 P-08、expected 与 metadata 保留，原文件 SHA256 为 78B892835152B262F5EC9B4882495A4077EB4C9D724FB2189EB3F628ADB04318，CSV SHA256 为 E7B1D2E58032014FC75F9763571B046D696B3D880A5C2589B04E8A046F74C5EA。没有上传或写管理端。由于既有浏览器文件选择曾被权限拦截且用户明确要求不绕过，本轮不使用文件/API/数据库替代通道；剩余一步是从正常管理端文件选择器选入此 CSV，然后再按人工审核流程发布和运行。
- SQL 不是误选方案：旧 sql runner 虽有 live=True 分支，但 V2 注册为 contract-only、V2 runner 对非 RAG 固定传 live=False 并记录 offline；运行页也固定提示离线。真实只读查库需要新增受控 datasource 绑定和 V2 live runner 入口，不能靠更换方案名启用。
- Planner 虽有 20 题仓库题集，但当前 SUPPORTED_RUNNER_MODULES 不含 planner；Tool Selector 63 题走独立脚本，不是 V2。二者要接入 V2 需要 runner/目标/API/结果追溯适配。E2E 虽登记为 V2 模块，却在 contract-only 清单中；当前只能验证 Graph 契约，不是驱动 /agent 的产品端到端。

### 更新 RAG/Trace 补丁的实际边界

- 仓库的正式更新入口是 devctl.bat。当前任务树的 dev-svc.bat 还包含未提交的 rebuild eval-runtime 辅助目标：它构建 app 镜像，仅重建 app 与 evaluation-worker（--no-deps），随后检查后端健康；rebuild admin 只更新管理端。组合它们是本地代码可提供的最窄更新方式，但这个 helper 和 Compose 变更仍在未提交 Diff 中，不能冒称已批准或已运行。
- 但是当前评测工作树已有 27 个主要文件的未提交改动，另有 Compose/dev-svc 改动；直接从它构建会连同未审的其他评测改动一起进入共享服务。RAG 专项工作树也有未提交的后端、管理端和 Trace 修改；需先在既有专用任务工作树核对并整理成明确、可审的完整候选源。
- 之前更新运行服务的尝试被系统拒绝；交接记录没有保留拒绝的详细原因。本轮遵守不重试、不换命令绕行，没有运行任何 rebuild。故补丁仍未进入共享服务，当前不能做同版本 RAG 漏判复验。要继续需先有明确可执行的受支持更新授权/通道，并使用已核对的单一补丁版本；不能从混杂工作树直接构建。

### 今天可以实际推进的范围

- 已有的页面历史/详情/Trace 查看可继续只读验；客服 324 题离线契约已验，本轮按要求不重跑。
- 旅游 fake Provider 模拟 Run 具备现成 Runner，只差通过正常浏览器文件选择将本节 CSV 导入为管理端草稿，随后审核、发布、建方案再运行。不得把这个模拟结果称作旅游业务真跑。
- SQL 当前只能在评测中心跑离线规则；真查库功能未接入。Planner/Tool 当前无 V2 runner，E2E 是离线契约。RAG 补丁和 Trace 修复需同版更新后才能复验；旧记录只能证明旧版问题。
- 吴浩不需再决定旅游题目或答案；正常导入仍需在管理端文件选择器选入本地 CSV，本轮没有绕过先前的浏览器文件权限限制。SQL 真查库需要定位已授权测试数据源的官方连接 ID；评测中心页面/当前 V2 方案没有暴露它。补丁更新不是业务决策问题：之前的服务更新被系统拒绝，本轮不重试；现阶段需要一条明确可执行的窄范围更新通道，并先把候选代码范围审清。
## 28.2 当前 RAG 发起页补查

- 正常管理端切到 RAG 的“发起评测”后，评测对象/已发布方案选择区为空；页面下方仍能看到 Prompt 发布评测入口和 Prompt 名单，但那不是已发布的 V2 题集方案，不能拿来代替 RAG 题集运行。
- 浏览器快照：C:\Users\wh\Documents\ChatGPT\agent\.playwright-mcp\page-2026-12-10T16-31-22-087Z.yml。当前没有创建新运行。
- 因此此刻真正可以直接启动的 Evaluation Center V2 题集运行不应按 Prompt 目录推断；RAG 同版本修复复验仍需先恢复可用的受支持方案入口及服务更新条件。

## 29. SQL 测试数据源核对与接口防误标

- 按用户要求只读核对 `docs/domains/sql.md`、`backend/config/database.py`、SQL 只读角色迁移和 CI 评测环境说明；没有读取 `.env`、密码或运行时凭据，也没有查询业务数据库。
- 已有 `agent_readonly` 账号虽受只读权限约束，但使用共享 PostgreSQL 主机配置、默认业务库 `agent_business`，权限范围属于业务数据；它不是已证明的本机专用测试库。CI 文档里的临时隔离 PostgreSQL 也不是当前共享 Compose 已登记的数据源。因此本轮未对真实业务库执行 SQL，也没有可安全复用的真查库连接。
- 源码显示 V2 SQL 属于 `contract_only`：执行器固定 `live=False`，页面请求为 `offline`，只做静态规则/契约检查。接口此前仍接受 `semantic`、`ragas`、`self+ragas` 并把请求值写入运行快照，可能让历史记录误显成在线评分。
- 本轮在 `create_eval_run` 增加 SQL 模式保护：只有 `offline` 可继续；其他模式在创建 Run 和投递任务之前返回 422，明确说明 V2 还未接入受控测试数据库查询。文档已同步该边界。
- 新增接口定向测试覆盖三种在线模式。实际结果：`3 passed, 40 deselected`。测试过程中应用导入还尝试过初始化连接池，日志报等待连接 15 秒超时；未成功建立数据库连接，未写入 Run，未触发队列。发现该启动副作用后没有重跑。
- 这只是“避免误标在线 SQL”的接口保护，不是真查库验收。要完成一题真实查询，仍需先有明确注册、只含合成数据且权限只读的本机测试数据源，再单独接入 SQL Runner；不能把业务库只读账号替代它。

### 旅游 CSV 的直接入口检查

- 源码确认“项目题集”目录由 `FileSuitesPanel` 只读展示仓库目录和脱敏样例；运行页只从 `/api/evaluation/v2/suites` 读取管理端已发布方案，没有从项目题集目录直接选取并运行的入口。
- 旅游供应商 8 题 CSV 已整理在 `D:\tmp\travel-provider-project-suite-20261211.csv`，本轮未重做。它仍需用户在正常管理端导入文件选择器选取；此前浏览器扩展拦截了自动化文件选择，因此没有用路径注入、接口或数据库绕过。文件导入、审核、发布和运行尚未发生。

## 30. 合并 RAG 质量修复与 Trace 返回补丁

- 源码来自 `C:\Users\wh\.codex\worktrees\rag-eval-missed-fact-20261210\agent`，其 HEAD 为 `8b8903dcc5952ab503a72231f31bb87ccc707802`。源工作树包含已保存的 RAG 核心/管理端修复，以及独立的 Trace 返回改动；本轮只读逐文件核对，没有改动源工作树。
- 原 RAG 补丁 `RAG-两项修复-核心与管理端-20261210.patch` SHA256 为 `0B37AFDAD61FC6C1F0EEAD0FEE74888686773312E7066413DCC366F024824FA4`。已另存同版合并候选 `RAG-两项修复加Trace返回-8b8903d-20261211.patch`，SHA256 为 `A1308720E0A5755B0FF4E9EEA5D9BDEBD4F268950CE366F8BBFF98091230AD32`。
- 合并候选共 16 个文件（1135 行新增、61 行删除），包含：RAG 必答事实评分及逐题缺项显示；导入候选与知识库原文版本/证据锚点核验；逐题 Trace 返回原评测运行、Trace 详情页显示正确返回入口，以及对应测试。SQL、旅游、Compose、权限规则和其他工作树改动均未纳入。
- 在干净的主工作树 `D:\Program Files\workplace\agent`（HEAD 同为 8b8903d，状态干净）执行了只读 `git apply --check`，结果 `PASS`；`git apply --stat` 确认上述 16 个文件。没有实际应用补丁、构建或重启服务。

### 现有 Compose 更新路径核对

| 服务 | 本补丁是否需要更新 | 当前仓库入口核对 |
|---|---|---|
| `app`（API） | 是 | `devctl.bat rebuild backend` 会更新，但同时重建并重启一组业务服务 |
| `evaluation-worker` | 是 | Compose 已有该服务，但 `devctl.bat` 的 `BACKEND_SERVICES` 列表没有它，故官方 backend target 不会明确更新该服务 |
| `frontend-admin` | 是 | `devctl.bat rebuild admin` 只更新它，范围合适 |
| 其他业务 Worker、RAG 服务、迁移及基础服务 | 否 | 不应随本补丁更新 |

- 因此当前没有一条已核实、受支持且只更新 `app`、`evaluation-worker`、`frontend-admin` 三项的 `devctl` 入口。此前被拒的更新命令没有留下具体命令和拒绝理由，无法证明另一个 `docker compose` 定向操作与它不同，也无法把它当成已批准通道。本轮没有重试或换路操作。
- 唯一运行前置：需要一个明确获准、项目支持且只替换上述三项的更新入口；入口确认后，从本合并补丁生成同版代码，再逐个核对构建标识与健康状态。此时补丁可审、可对 8b8903d 应用，但 RAG 漏判题与 Trace 页面仍未做新版实机复验。

## 31. 现有运行、RAG Trace 与失败题回流只读验收（2026-12-11）

- 环境：本机现有管理端 `http://127.0.0.1:3200`，正常登录身份“本机测试超级管理员”。本轮没有构建、重启服务或改数据；运行版本仍是现行共享 Compose，未重新核对构建号，不能视为 RAG 修复补丁已上线。

### 客服已有历史和刷新

- 在运行历史按对象筛选“客服”，刷新后原记录仍在：Run `f9a587fe-89f2-5b2c-a6cf-cc125a29f9e4`，题集“客服决策层锁版评测集 v2.2” `1.0.0`，模式 `offline / contract_only`。
- 页面与同次 Run 详情读取一致：执行状态 `completed`，324/324 题完成；总门禁 `INVALID`，原因为 `runner_semantics_not_quality_evaluation`。这表示任务执行完了，但它只是离线契约检查，不是客服答案质量评估。
- 页面把总体“质量裁决：结果无效”与“执行完成”分开显示，方向正确；但逐题行仍写“达标”，容易被误解为整套客服质量通过。详情没有模型回答，也没有 Trace（离线模式不适用）。本轮仅读历史，没有重跑这 324 题。
- 证据截图：`C:\Users\wh\Documents\ChatGPT\agent\eval-cs-invalid-gate-ui-20261211.png`。

### 原 RAG 漏判 Run 与同号 Trace

- 从现有历史深链打开 Run `bdf6de13-532b-5fc8-af69-cd7bec476b05`；其冻结题集为“RAG生成候选 · qa-synth-test · 004907” `1.0.0`，方案为真实检索 + RAGAS。旧运行记录显示 `completed` 且总门禁 `PASS`。
- 逐题详情和 Trace 的问题、Trace ID 一致：Run 中的 case `db04d156-8726-4fd7-9743-e25d4de1bc56` 对应 Trace `f413b0898933`。实际答案解释了 Shopify Payments、第三方支付无法在 Shopify 后台查看，以及银行最多 5 天等内容，但漏掉冻结用例要求的事实：“第三方服务商有自己的打款方式和收款频率，应向服务商确认”。
- 页面/运行评分仍显示必答事实覆盖 `1.0`、断言通过 `1`、RAGAS faithfulness `1.0`，所以这个旧版记录是**真实回答漏项却被错误判 PASS**。这是失败证据，不是 RAG 通过证据；必须等已审补丁进入同版服务后，用同题和固定答全/同义/漏答三组复验。
- 正常进入运行监控，筛选 24 小时并搜索 Trace ID 后找到同一条成功 Trace；打开后显示相同问题、实际模型回答、检索/重排/LLM spans，耗时 22.2 秒。Trace 页“返回列表”能保留 Trace 搜索词和时间范围；从评测详情跳到 Trace 时进入监控搜索页，而不是直接回到评测运行详情。
- 证据截图：`C:\Users\wh\Documents\ChatGPT\agent\eval-rag-old-gate-missed-fact-20261211.png`、`C:\Users\wh\Documents\ChatGPT\agent\eval-rag-trace-detail-f413b0898933-20261211.png`。

### 失败 Trace 页与候选回流边界

- 在评测中心切到 RAG →“失败 Trace”，页面显示当前有 46 条记录，默认筛选“执行错误”。列表中可见 12 月 3 日的合成/探测异常，如 `probe-timeout`；打开第一条只读详情后显示“未记录回答内容”，可选 RAG 目标数据集，并提供“创建待核验候选”。本轮只打开详情，没有提交候选。
- 页面明确说明候选必须人工补标准答案和证据后再核验/发布，实际回答不能冒充标准答案；这条边界合理。
- 同时确认该页只按 Trace 的异常状态列出故障。RAG 漏答 Trace `f413b0898933` 状态是“成功”，所以不出现在该列表；页面也明示尚无人工标记答错的采集入口。因此当前失败 Trace 回流不能处理“请求成功但答案质量错误”的错题。

### 本轮结论

| 检查项 | 结果 | 说明 |
|---|---|---|
| 客服历史按对象筛选、刷新找回 | PASS（仅历史可追溯） | 324/324 是离线契约执行；质量门禁为 INVALID，不算客服质量通过 |
| RAG 旧运行和逐题详情 | FAIL（已复现旧版误判） | 漏必答事实却记录 PASS，待同版补丁实机复验 |
| RAG Run ↔ Trace 对账 | PASS（只读追溯） | 同题与 `f413b0898933` 可在运行详情、Trace 列表和 Trace 详情核对 |
| Trace 列表返回 | PASS（保留列表过滤） | 返回监控列表后搜索词、24 小时时间范围保留 |
| 成功但答错的题进入失败 Trace 候选 | BLOCKED（产品缺口） | 成功 Trace 不在异常列表；暂无人工“答错”采集入口，未写入候选 |
| 旧 RAG Run 在对象筛选历史列表中可见 | UNVERIFIED | 旧 Run 可通过深链打开，但此前 RAG 筛选列表只见两条较新的记录；列表没有显示该旧 Run，需核对历史列表的范围/分页行为 |

- 本轮没有新建 Run、导入或审核候选，没有修改题集、服务、数据库或 Docker。客服整套未重跑，旅游 CSV 留待用户明天正常选择。本轮最大的待办仍是让经审查的 RAG 核心/管理端/Trace 补丁通过明确可用的本机窄范围更新方式进入共享 Compose，然后优先复验上述同一条漏判用例。

### 结果对比页补充检查（只读）

- 在 RAG →“结果对比”选择现有已发布评测方案“RAG生成候选 · qa-synth-test · 004907 真实检索RAGAS验收”。基准和对比两侧都只列出一条已完成运行 `bdf6de13-532b-5fc8-af69-cd7bec476b05`；页面说明“当前评测集只有 1 次已完成运行；至少需要 2 次才能比较”，比较按钮保持禁用。
- 这条空态处理正确：没有把取消的 0/1 运行当成第二个结果或补零，也没有产生虚假的差异分数。真实的两次运行对比仍未验，因为当前同一评测集没有第二条已完成运行；本轮不为凑对比而重跑。
- 截图：`C:\Users\wh\Documents\ChatGPT\agent\eval-rag-compare-single-run-20261211.png`。

## 32. 合成 RAG 失败 Trace 回流一次性实写（2026-12-11）

- 使用本机现有管理端、角色“本机测试超级管理员”，在 RAG →“失败 Trace”选择合成探测题 `probe-timeout`，对应 Trace `32fff57bc584`（工作流 `rag_eval`，状态执行错误，0 ms，未记录回答）。该样本没有用户问题正文、回答内容或可识别个人信息；按本机 QA 超时探测处理。
- 提交前在 RAG 候选池分别用题干 `probe-timeout` 和 Trace ID 搜索，均为 0 条；候选池此前共 74 条。目标选的是测试题集 `RAG生成候选 · qa-synth-test · 004907`，不是 RAG 企业黄金集。
- 只通过页面点了一次“创建待核验候选”。正常页面请求 `POST /api/evaluation/v2/candidates` 返回 `201 Created`，新 ID `8647c275-ca2c-49ee-a113-26c5c8f81f9d`。回包状态 `in_review`、隐私状态 `redacted`、修订号 1、`promoted_case_id=null`；Trace ID、workflow 和目标合成题集 key 都保留。请求没有观察到答案、标准答案或证据字段值。
- 刷新候选池后按 `probe-timeout` 查到且只查到 1 条：行上显示“失败 Trace”、目标模块 RAG、目标题集和链接 `Trace 32fff57bc584`，状态“待人工核验”。打开核验抽屉后仍能看到同题及原 Trace 链接；参考答案和必需事实为空，可用证据为 0 条，“核验通过”保持禁用。没有批准、发布、创建运行或修改任何已发布题集版本。
- 去重结论：提交前没有同题/同 Trace 候选，提交并刷新后恰好一条；本轮不重复点击，所以证明的是本次没有重复写入，不是双击/重试幂等性。请求带有 Trace 关联和 idempotency key，但该 key 含随机后缀；不能据此保证再次点击一定会被去重。
- 需要留意的显示差异：候选表格标“失败 Trace”，审核抽屉标题/来源却标“手工新增”；后端回包 `source_kind=manual`，同时 metadata 标 `source=production_trace`。题目本身是本机 `probe-timeout` 探测且无用户正文，但这个 `production_trace` 字段含义应进一步核实，避免将环境来源标签误当生产用户数据来源。
- 截图：`C:\Users\wh\Documents\ChatGPT\agent\eval-rag-trace-candidate-persisted-8647c275-20261211.png`、`C:\Users\wh\Documents\ChatGPT\agent\eval-rag-trace-candidate-review-gated-8647c275-20261211.png`。

### 本次写入结论

| 检查项 | 结果 | 说明 |
|---|---|---|
| 正常页面将失败样本加入候选池 | PASS | 一个 201 创建响应，一个新候选 ID |
| 刷新后题目/Trace/目标题集可追溯 | PASS | 刷新后单条结果链接回原 Trace `32fff57bc584` |
| 未把实际回答冒充标准答案、未提前发布 | PASS | 没有答案和证据，批准按钮禁用，仍为 `in_review` |
| 重复保护 | PARTIAL | 本轮前后只有 0→1 条；未做重复提交，且幂等键带随机后缀，不能声称双击安全 |
| 来源标签一致 | FAIL（显示/字段不一致） | 表格“失败 Trace”、抽屉“手工新增”、回包 `source_kind=manual`、metadata `source=production_trace` |


### 32.1 单次提交中的登录过期重试

- 该次页面单击实际产生两次同一候选请求：请求 214 返回 `401`，响应为登录状态过期；请求 216 使用相同请求内容和相同 `idempotency_key` 重试，返回 `201 Created`。页面只提示创建一条候选；随后两次刷新均查到同一个候选 ID `8647c275-ca2c-49ee-a113-26c5c8f81f9d`，没有第二条记录。
- 因此，本次登录过期后的自动重试没有重复落库。没有做用户双击/再次点击测试，不能扩大成通用幂等保证。

## 33. 失败 Trace 候选来源显示统一（2026-12-11）

- **根因：**候选创建接口保存 `source_kind=manual`，但同一条记录的 `metadata.source=production_trace`、`source_ref.trace_id=32fff57bc584` 说明它来自 Trace。候选表格用 Trace 关联字段识别来源，审核抽屉原先只按 `source_kind` 显示，所以同一条记录分别显示“失败 Trace”和“手工新增”。这次只统一管理端的来源识别，不改候选记录和后端审核规则。
- **代码：**新增 `frontend-admin/src/components/workbench/evaluation/candidateSources.ts`，由列表和详情共用 Trace 来源判断与标签；加两个回归用例覆盖“手工创建方式 + Trace 来源”以及纯手工候选。抽屉原有证据不足提示与禁用审核按钮保持不变。
- **定向验证：**`candidateSources.test.ts` 与 `DatasetManagementDrawers.test.ts` 共 10 项通过。另执行 `DatasetsTab.test.tsx` 时 19 项中有 1 项失败（编排域仓库题集测试期望 `planner-suite`，页面返回空集合）；该用例与来源标签无关，当前没有基线对照，不能据此说是本次改动引入或修复。
- **构建与服务：**使用项目 `devctl.bat rebuild admin -y`，保留当前 Compose 配置，前端构建、类型检查和静态页面生成通过。仅重建管理端；`agent-frontend-admin-1` 已健康，镜像 `agent-frontend-admin:eval-center-acceptance-20261209-userflow-r2`，镜像 ID `sha256:18f4745ed9dcfb779180616504554427c9e7f8e24a3835db87904a740ab8d349`。API 与评测 Worker 未重启，仍分别是旧镜像 `b6fa21535b8420d6bfa9cba5319e48c6d6b13610a358046052bf4ccda664f366` 和 `42e6c1af585dc28f320b3ce8ff7c4c9c6d5db433cb8d016f67c50ef43f597b7b`。
- **管理端实测：**以“本机测试超级管理员”刷新候选页并打开同一候选 `8647c275-ca2c-49ee-a113-26c5c8f81f9d`。列表和抽屉标题均显示“失败 Trace”，页面不再出现“手工新增”；原 Trace `32fff57bc584` 可打开。候选仍是“待人工核验”，实际回答明确为调查线索，因标准答案和证据为空，“核验通过”仍禁用。没有核验、发布或运行写入。刷新时出现一次过期会话 `401`，随后候选读取请求重试为 `200`，页面正常显示。
- **浏览器证据：**`C:\Users\wh\Documents\ChatGPT\agent\eval-candidate-source-fixed-20261211.png`。
- **结论：**来源展示问题已在当前管理端版本修复并通过浏览器复验（PASS）；后端数据仍保留“创建方式 manual、来源是 Trace”的两个不同字段，展示以可信 Trace 关联信息为准。

### 33.1 RAG 必答事实修复的当前实机阻塞

- 当前 API `agent-app` 与 `agent-evaluation-worker-1` 仍是旧镜像；必答事实评分修复尚未进入运行服务。离线固定答案回归可以证明代码逻辑，不能代替原题的管理端真实评分、逐题结果和同号 Trace 复验。
- 上一轮 `rebuild eval-runtime` 曾被策略拒绝，拒绝信息只有 `blocked by policy`，没有可批准的一次性提示或审批编号。按“不重复尝试、不换路绕过”的要求，本轮没有再次执行该更新。
- 因此原冻结 RAG 题 `bdf6de13-532b-5fc8-af69-cd7bec476b05` 的“答全 / 同义答全 / 漏必答事实”实机复验仍 BLOCKED；下一步需要通过现有正式通道明确放行 `app + evaluation-worker` 同批更新后，再按原题和新 Run 验收。旧 Run 不覆盖、不作修复通过证据。

## 34. 继续确认可运行对象（2026-12-11，只读）

- **旅游：**更新后的管理端项目题集页显示仓库集 `travel` 34 题、`travel-provider` 8 题；管理端已发布集为 0。切到“运行评测”后“启动方案评测”禁用，页面明确显示“没有可运行的已发布方案”。Prompt 发布门禁是另一条评测路径，不能代替旅游题集 Run。没有导入、发布或运行；按吴浩安排等明天由他在正常文件选择器中选旅游 CSV。
- **Planner / Tool：**项目题集页有 `planner` 2.0 共 20 题，管理端版本为 0；样例抽屉只读展示 8/20 题，没有从仓库集直接发起的按钮。样例期望是工具能力选择（如 `sql.query` 或 `rag.search`），但当前运行页没有已发布方案。未创建“计划执行成功”假结果，也未访问业务库。
- **企业助手 E2E：**项目题集页有 `e2e` 1.0 共 25 题，管理端版本为 0；样例抽屉只读展示 8/25 题，没有可直接启动的项目集入口。样例含商品/销售查询、日报发送、库存提醒、导出等场景；当前没有对应已发布管理端方案和明确隔离测试执行边界，所以没有发起运行，避免把真实业务副作用或旧的 contract-only 结果说成 E2E 实测。
- **SQL：**管理端现有 5 个版本仍可见，其中 RE-001 标注仅作离线 SQL 契约验收；本轮未重跑旧结果，也没有可确认的合成只读数据库连接，真实查询仍未验。
- **客服：**本轮未重跑已有 324 题离线契约运行，仍不把它当真实对话链路验收。
- **证据：**旅游运行页截图 `C:\Users\wh\Documents\ChatGPT\agent\eval-travel-run-prerequisite-20261211.png`；E2E 项目样例截图 `C:\Users\wh\Documents\ChatGPT\agent\eval-e2e-project-sample-boundary-20261211.png`。Planner 样例及各模块计数由同一管理端正常浏览器只读页面查看，未产生写入。
- **结论：**上述三套项目题集不是管理端已发布 `DatasetVersion`，且 Planner/E2E 没有可运行方案；因此本轮没有新的跨模块运行。缺的是可安全导入/审核/发布的管理端版本及对应 runner/隔离执行能力，不是题目样例不存在。

### 33.2 来源字段为何仍不同

- `FailedTracesTab` 当前为了带上用户选定的目标题集，调用通用 `createV2Candidate`，请求写 `source_kind=manual` 并把 Trace ID、目标题集 key 放在 payload。后端通用候选 schema 不接受 `source_kind=trace`。
- 后端另有受 Trace 可见性校验的 `/v2/intake/from-trace`，会保存 `source_kind=trace`，但请求目前只有 Trace ID 和幂等键，不能接收本页所选的目标题集。直接改用它会丢目标题集归属；把通用 API 放宽为任意 `trace` 又会削弱服务端对 Trace 来源的核验。
- 所以本次采用同列表一致的展示规则，保留现有受控 Trace ID 和题集关联，不修改后台数据。若要让新候选 `source_kind` 本身也统一，需要扩展专用 Trace intake 契约：服务端验证 Trace 可见性和目标题集租户/模块，再一并落库；需后端更新和专项权限测试，本次未做，也未改变人工审核门禁。

## 35. Planner 域测试夹具和 E2E 页面复核（2026-12-11）

- **失败测试根因已核实：**`domains.ts` 已把 `planner` / `tool` 映射到独立的 `planner` 域，并把旧 `agent` 留作历史兼容资产。原用例却用 `domain="agent"` 渲染，同时期待出现 `module="planner"` 的仓库题集；这两个条件互相矛盾，是旧夹具没有跟上六模块分域，不是筛选组件漏题。
- **最小调整：**仅把该测试渲染域改成 `planner`，不改业务筛选代码。`DatasetsTab.test.tsx` 单文件 19/19 通过；与 Trace 来源抽屉相关的三文件定向回归 29/29 通过；`git diff --check` 通过。未重跑全量前端测试。
- **真实页面复核：**当前管理端以“本机测试超级管理员”打开 `?tab=datasets&domain=e2e&dataset_view=project`。页面显示模块标题“企业助手 E2E评测集”，功能页签仍为数据集管理、失败 Trace、运行评测、结果对比；来源页签显示项目题集 1、管理端题集 0、候选题池 0，项目区标明项目题集不等于可运行的管理端已发布版本。该页请求初次有 4 个 401，随后同一批目录/候选 GET 重试为 200，当前内容能读出；记录为一次会话刷新重试，不按持续失败处理。
- **边界：**E2E 项目题集 25 题不等于管理端可运行题集。本次未导入或启动含日报发送、库存提醒、导出等动作的题目，因为当前没有已证明的隔离执行对象；不把只读样例浏览算作 E2E 运行验收。截图可复用 `C:\Users\wh\Documents\ChatGPT\agent\eval-e2e-project-sample-boundary-20261211.png`。

## 36. 结果对比误列离线台账运行已修复（2026-12-11）

- **改前复现：**E2E 对比页把两个离线命令行台账 Run 放进下拉：`2026-12-03T20-28-25-93e1f0` 与 `2026-11-28T13-12-52-8c677f`。它们都是 `source=manual`、25/25 完成，但 `suite_version_id` 与 `dataset_version_id` 为空。页面允许选它们并调用只接受 UUID 管理端运行的 `/v2/experiments/compare`，实际返回 `422 INVALID_PARAM`，界面只显示“请求参数有误”。这不是数据质量失败，是对比入口提供了不兼容的选项。
- **最小修复：**`CompareTab` 只把运行 ID 和方案版本 ID 都是 UUID、且执行完成的管理端锁版 Run 放进对比选项；旧 CLI/发布门禁台账继续在历史页只读查看。没有可比较运行时，文案明确说明 CLI/发布门禁记录不能在此逐题对比，并提供回到发起页的链接。
- **定向测试：**扩展原对比页用例，加入一条同模块旧 CLI 记录并确认它不会显示；同时保持管理端基准/候选详情和人工评审链路。配合候选来源、数据集页过滤测试，共 4 个文件 30/30 通过，`git diff --check` 通过。
- **当前管理端更新：**严格使用现有 `agent` Compose 的 7 个已标注配置文件；渲染后确认 `frontend-admin` build context 指向当前验收工作树，镜像标签为 `agent-frontend-admin:eval-center-acceptance-20261209-userflow-r2`。按 `devctl.bat rebuild admin -y` 只重建前端。Next.js 生产构建、类型检查、45 个静态页面生成通过；新 admin 镜像 `sha256:729d0b572b764041efd42b1feed8cbf1fc620cb38edb36da75bcae5c8ef10fc6` 健康。API `sha256:b6fa21535b8420d6bfa9cba5319e48c6d6b13610a358046052bf4ccda664f366`、评测 Worker `sha256:42e6c1af585dc28f320b3ce8ff7c4c9c6d5db433cb8d016f67c50ef43f597b7b` 未重建且仍健康。
- **浏览器同场景复验：**同一 E2E 结果对比页现在显示“暂无可对比的运行”，解释当前没有已完成管理端运行，CLI/发布门禁仅只读；两个旧 Run 不在任何对比下拉，页面没有再次请求对比接口，也没有新增 Run 或历史记录。截图：`C:\Users\wh\Documents\ChatGPT\agent\e2e-compare-legacy-filtered-20261211.png`。
- **实测边界：**本次只是旧运行筛选和空态验收，没有比较出质量指标；E2E 真正的管理端锁版运行仍缺安全隔离的执行方案。登录会话刷新期间列表 GET 有一次 `401`，随后自动重试为 `200`，页面正常显示；本轮未改认证代码。

## 37. Planner / Tool 不可运行原因在页面讲清楚（2026-12-11）

- **原因证据：**受控 V2 执行器白名单包含 `rag/sql/cs/e2e/travel/travel-provider`，没有 `planner` 或 `tool`；后端创建评测方案时会拒绝白名单外模块。管理端原先只提示“没有可运行的已发布方案，请先到数据集发布方案”，让用户以为发布后即可运行，实际会走到无法创建方案的拒绝。
- **最小改动：**仅在 Planner / Tool 的运行页空态明确说明执行器尚未接入，因此当前不能创建或运行管理端方案，并加链接直达本模块项目题集样例；其他域沿用原提示。添加一个定向用例核对说明、禁用启动状态和样例入口，不改 API 与 Runner。
- **验证：**五组前端定向测试共 51/51 通过；Next.js 生产构建、类型检查与 45 个静态页面生成通过。当前共享 Compose 仍只替换 `frontend-admin`，新镜像 `sha256:ef175b163715412ec5e07238097b4b1a9af6c856e4fb48362f8103f3b033ab88` 健康；API 与评测 Worker 镜像保持不变并健康。
- **管理端实测：**超级管理员从 Planner / Tool 运行页刷新后看到“尚未接入评测执行器，当前不能创建或运行管理端方案”，启动按钮禁用，链接指向 `?tab=datasets&domain=planner&dataset_view=project`；没有提示发布方案即可运行。E2E 对比页同版仍显示无管理端可比运行；旧 CLI 项目不出现，未发对比请求或写入运行。
- **截图：**Planner 题集页 `C:\Users\wh\Documents\ChatGPT\agent\eval-planner-dataset-page-20261211.png`；E2E 对比空态 `C:\Users\wh\Documents\ChatGPT\agent\eval-e2e-compare-no-v2-run-20261211.png`。

## 38. Planner / Tool 执行契约与发布版本到方案的衔接（2026-12-11）

- **Planner 执行能力核验：**项目旧版有独立 Planner 执行器，`backend/evaluation/runners/planner.py` 注册为 `needs_live=True`；它会调用 Planner 节点并要求结果来源是当前模型。评测中心 V2 的受控模块名单没有 `planner` / `tool`，而且非 RAG V2 执行固定传 `live=False`。因此旧执行器不能直接挂进当前 V2 离线执行契约。要真正在管理端跑 Planner，必须新增受控在线执行契约，并处理模型调用授权、用量/Trace 记录及相应方案绑定；本轮不把目录样例或离线回归冒充真实运行，也不尝试更新被拒的 API/Worker。
- **定向验证：**执行 `python -m pytest backend/tests/evaluation/test_planner_live_runner.py backend/tests/evaluation_v2/test_api_contract.py::test_suite_requires_a_published_evaluator_reference_and_supported_module backend/tests/evaluation_v2/test_eval_targets.py -q`，20 项通过（22.35 秒）。测试进程另有本机 `TaskService.ensure_schema` 无密码连接 PostgreSQL 的超时日志；不影响这些 mock/契约测试结果，也没有成功连接或写数据库。
- **管理端版本衔接实测：**用本机超级管理员打开 RAG 题集 `RAG生成候选 · qa-synth-test · 004907` 的版本抽屉。真实读取请求 `GET /api/evaluation/v2/datasets/68768b2c-18c5-47ce-ae99-aff438aae1d2/versions` 返回 200；页面显示已发布 `v1.0.0`、1 题、内容哈希 `087389c8e58b…`、已有 2 次运行引用；另有已核验用例等待作为新版本发布。点击“创建评测方案”后，表单自动固定在 `v1.0.0`、1 题及该内容哈希，说明候选不会静默混入已有版本，发布方案时能沿用正确的不可变题集版本。
- **写入边界：**本轮只打开方案表单并检查绑定；没有提交“创建并发布方案”。随后点取消。该页评测 API 网络记录只有读取请求（200），没有创建方案、候选或 Run 的 POST；没有改题集或历史。
- **截图：**方案预填画面 `C:\Users\wh\Documents\ChatGPT\agent\eval-rag-version-bound-plan-preflight-20261211.png`。
- **结论：**Planner / Tool 的 V2 真运行仍未验（缺受控在线执行契约和获准的 API/Worker 更新路径）；RAG 已发布版本到方案配置的自动绑定通过只读浏览器验收。方案实际发布及后续 Run 未在本轮重复提交。

## 39. EVAL-007 合成候选拒绝与审核历史（2026-12-11）

- **样本与依据：**选用现有合成 RAG 候选 `091344d4-6d65-4ed2-84f1-3af2a1bb9b62`，不是 timeout 探测题，也不是原 F1。题目“采购金额超过一万元的相关要求是什么？”，属于题集 `synthetic_rag_eval_kb_mwdws5xw`。审核抽屉显示可用锚点 0 条；来源 `UF-04-02` 没有原件文件名和原件哈希，预览混有多条不相关制度内容，因此不满足批准条件，批准按钮禁用。
- **空理由与取消：**空理由点击后页面提示审核说明至少 20 字，网络没有审核 POST；点“稍后再审”关闭抽屉，候选仍待核验，也没有写入。
- **正式拒绝：**通过管理端只提交一次拒绝，理由为“原件哈希缺失，无法确认唯一来源；证据段落混入多项无关制度内容。请补齐原文版本和可核对锚点后重新提交。”。请求 `POST /api/evaluation/v2/candidates/091344d4-6d65-4ed2-84f1-3af2a1bb9b62/review` 返回 200；请求带 `expected_revision=1`、`verdict=rejected`。响应为 `review_status=rejected`、候选修订 `revision=2`、审核人 `user:279`、`promoted_case_id=null`，没有生成正式用例修订。
- **刷新回查：**刷新后待核验候选数从 75 变为 74；同一题不再出现在待审列表。管理端题集仍为 18 个；所属题集抽屉仍显示 0 个已发布版本、0 个可发布的已核验用例。审核历史接口 `GET /api/evaluation/v2/candidates/{candidate_id}/reviews` 返回 200，页面显示拒绝结论、审核人 `user:279`、审核时候选 r2、完整理由及“未生成正式用例修订”。没有发布版本或创建 Run 的请求。截图：[EVAL-007 审核历史](eval007-review-record-20261211.png)。
- **前端小修：**当前实际使用的数据集版本抽屉原来没有审核历史入口；现增加按题集筛选的已批准/已拒绝候选列表、搜索/分页和逐条审核记录展开，复用既有候选列表及 `/reviews` 接口，不改后端和审核规则。
- **定向验证与构建：**`DatasetVersionsDrawerHistory.test.tsx` 与 `DatasetManagementDrawers.test.ts` 共 9/9 通过。管理端生产构建、类型检查和 45 个静态页面生成通过；BUILD_ID `naVKdqItVufSiPv3RgREu`，镜像 `agent-frontend-admin:eval-center-acceptance-20261209-userflow-r2`，镜像 ID `sha256:c58dae889b0b7b0e51f61d659804f4d062717465066d26bdc45534bc5be089af`，登录页 200。API 镜像 `sha256:b6fa21535b8420d6bfa9cba5319e48c6d6b13610a358046052bf4ccda664f366` 和评测 Worker `sha256:42e6c1af585dc28f320b3ce8ff7c4c9c6d5db433cb8d016f67c50ef43f597b7b` 未重建。
- **结论：**EVAL-007 的“空理由被拒绝、取消不写入、带理由拒绝、刷新可追溯”合成候选分支通过。EVAL-007 整项仍部分完成：这里用的是合成 RAG 候选，不能代替原 F1 的批准/拒绝版本分支。

## 40. EVAL-008 兼容选择、清空与发起前摘要（2026-12-11）

- **SQL 页面选择：**管理端只列 SQL 兼容对象、已发布题集和方案。选 SQL RE-001 v1.0.0 与方案 v1.0.0 后，摘要显示企业数据查询（SQL）、执行器 `legacy-sql-v1`、1 题、离线规则与契约检查、`min_pass_rate ≥ 95%`；页面明确不是 SQL 真查库。将评测集选择清空后，方案选择和“启动方案评测”都禁用，摘要消失；刷新后没有残留方案。
- **跨域隔离与 RAG 预览：**RAG 方案 `e9079250-4b6b-4aba-98f5-5b3c8cf40d56` 显示为 RAG 运行时执行、题集 v1.0.0、1 题和 95% 门槛；切回 SQL 后 URL 中的 RAG 方案版本被清掉，SQL 页不再显示该方案，启动保持禁用。RAG 方案名含 `qa-synth-test`，但接口没有提供 `kb_id`，表单自动填入 `rag_eval_kb`；本轮没有运行，二者是否匹配仍需确认。
- **Prompt 发布评测摘要：**SQL `sql.generator@4` 的未提交摘要显示现网基线 v5、`sql_canonical` 15 题和候选对比现网的判分方式；RAG `rag.qa@2` 显示现网基线 v18、`desktop_upload_smoke` 8 题，默认模式“在线自研 + RAGAS”，smoke 门槛 95%。SQL 表单允许候选数值 v4（低于显示的现网 v5）且按钮可用；未提交，后端是否拒绝较旧候选版本未验证。
- **写入检查：**选择和清空期间没有点击“启动方案评测”或“开始评测”。网络没有新增 Run 或 Prompt 发布请求；随后打开 SQL 历史可见原有 3 条 V2 记录（两条已完成但结果无效、一条旧 QA 记录仍排队），没有新增记录，也没有操作旧排队记录。SQL 深链刷新时控制台曾记录 `/api/evaluation/v2/suites` 与 `/api/prompts` 各一次 401，随后同页面重取均为 200，摘要正确显示；该短暂鉴权重试仍需留意。
- **结论：**兼容对象/题集/方案筛选、SQL 清空禁用和 SQL/RAG 摘要预览通过；EVAL-008 整项暂列部分完成，需先核实 RAG 知识库标识是否应为 `qa-synth-test`，并确认 Prompt 候选版本必须高于现网版本的校验规则。此轮没有生成质量分或实际运行结果。
- **截图：**[RAG Prompt 摘要](eval008-rag-prompt-prefill-20261211.png)、[SQL 方案摘要刷新前](eval008-sql-prefill-before-refresh-20261211.png)、[SQL 方案清空](eval008-suite-cleared-after-selection-20261211.png)。

## 41. EVAL-008 RAG 题库绑定核实与旧版必答事实误判（2026-12-11）

- **当前页面版本：**管理端 BUILD_ID=GfygaYdwuIbSdRwVNK9jn，镜像 agent-frontend-admin:eval-center-acceptance-20261209-userflow-r2，镜像 ID sha256:631226d5300a2d34a254c6cf524f900ea7202eedcd422e7dc995b8647cc6c612。页面当前由本机超级管理员打开。API 与评测 Worker 仍是同一镜像 agent-eval-center:evalqa-ragas-cancel-20261209（镜像 ID sha256:b6fa21535b8420d6bfa9cba5319e48c6d6b13610a358046052bf4ccda664f366）；Worker 容器健康。没有更新 API 或 Worker。
- **题集与知识库对应已查实：**本轮从真实页面选择 RAG 题集“RAG生成候选 · qa-synth-test · 004907”v1.0.0（dataset version ID 0706ffbe-8e05-43d1-974d-1e6a51b4f232）和兼容方案“真实检索RAGAS验收”v1.0.0（suite version ID e9079250-4b6b-4aba-8d11-c0507f225d3f）。已发布 JSONL 的 4 个证据锚点都对应知识库 qa-synth-test、同一文档 help_center_mixed.md（doc ID 8ec429fe14，版本 d16caf533f374c98，内容哈希 b582e4fee741056466e2363f036c099bcc474c25dcd2c54299a3bab62adad2c1）。
- **旧真实运行的绑定：**管理端读取 Run bdf6de13-532b-5fc8-af69-cd7bec476b05 返回 200；Run 快照明确记录 kb_id=qa-synth-test、RAG、legacy-rag-v1、dataset v1.0.0、模式 self+ragas、语料快照 ID f091bbb1-dbd9-5036-8366-3ea28032c284。逐题结果读取 200：case db04d156-8726-4fd7-9743-e25d4de1bc56，同号 Trace f413b0898933。因此第40节“旧 Run 知识库是否匹配仍待确认”已被本节证据解决：Run 实际用了正确的 qa-synth-test。
- **真实质量失败：**该 Run 的检索、回答和 RAGAS 确实执行并产生指标，Run 终态是 completed，但旧门禁为 PASS。冻结用例要求“第三方服务商按自己的方式和频率转款，应向服务商确认”；真实回答没有说这点，逐题指标却记录 required_fact_coverage=1.0。这证明旧版质量门禁漏判，不是运行无效，也不能算题目达标。截图：[真实逐题结果与漏答内容](eval-rag-run-required-fact-gap-20261211.png)。
- **EVAL-008 新版界面实测：**选中上述题集与方案后，页面不再擅自填 rag_eval_kb，而是提示方案未绑定知识库并要求确认题证据来源；留空时“启动方案评测”禁用。手工填写经题集证据核实的 qa-synth-test 后，摘要显示该值且按钮可用；随后清空，按钮再次禁用。本轮没有点击启动，网络只有方案读取 GET，没有新增 Run、Trace 或数据库写入。截图：[未填写时禁用](eval008-rag-kb-unbound-disabled-20261211.png)、[明确填写后可启动但未提交](eval008-rag-explicit-kb-ready-no-submit-20261211.png)。
- **结论修正：**EVAL-008 的知识库对应关系已确认；新版管理端“缺绑定时不猜、明确填写后才允许继续”通过页面验收。原 Run 的评分门禁仍为质量 FAIL。没有为避免重复付费运行而再跑同一题；应先让 RAG 必答事实评分/逐题缺项修复进入同版 API 与 Worker，再用原题验证漏答拒绝及答全/同义答全分支。此前记录的受支持窄范围更新路径仍未确认，本轮没有重试或绕过。
- **范围边界：**只读历史、选择方案和修改页面临时表单；没有发布新题集/方案，没有新建 Run，没有改运行记录、Trace、题集或数据库。旧 RAG Run 留存不变。

## 42. EVAL-008 发起前运行方式摘要小修（2026-12-11）

- **复现：**同一管理端选择 RAG 题集 qa-synth-test v1.0.0 和真实检索 RAGAS 方案后，运行方式控件默认是“离线自研（不调用模型）”，但方案摘要没有显示当前选中的运行方式。控件虽在页面上，摘要看不见会让用户在确认时漏看本次到底是离线还是在线。
- **代码小修：**仅在 RAG 方案摘要里增加“运行方式”一行，展示当前下拉框实际值；新增/扩展 RunsTab 定向测试，核对默认离线和切换为在线自研 + RAGAS 时摘要同步变化。没有改变默认方式、执行契约或自动触发模型。
- **定向验证：**执行 frontend-admin 的 RunsTab 测试，22/22 通过；git diff --check 通过。
- **构建与生效：**第一次运行官方 rebuild 时，工作树没有本机 .env；依项目 AGENTS.md，从主工作树复制了被 Git 忽略的本机配置，没有打开或输出内容。随后默认 Compose 配置尝试重建时，管理端镜像编译成功但容器更新因 CPU 0-3 与当前可用 0-1 不匹配而失败。查到此前已核准并成功使用的 7 个 Compose 文件及 CPU 0-1 覆盖仍存在后，本轮只对当前进程设置这 7 个已核验文件，再执行同一官方命令 devctl.bat rebuild admin -y；镜像构建/缓存复用和容器替换均成功。没有改任何 Compose 文件或全局 Docker 设置。
- **实际版本与服务：**管理端 BUILD_ID=7ymMkYO_TgTehS9CmxOtf，镜像 agent-frontend-admin:eval-center-acceptance-20261209-userflow-r2，镜像 ID sha256:60e6764e3d7d858748755c26d5d76b13873107e44d1ca5b2cc493c3f94237ce5，健康。API 镜像 sha256:b6fa21535b8420d6bfa9cba5319e48c6d6b13610a358046052bf4ccda664f366 与 evaluation-worker 镜像 sha256:42e6c1af585dc28f320b3ce8ff7c4c9c6d5db433cb8d016f67c50ef43f597b7b 均未重建且健康。
- **同版浏览器复验：**刷新后在真实管理端重新选择 RAG、题集 v1.0.0 和方案 v1.0.0。默认离线模式摘要显示“离线自研（不调用模型）”，知识库为空时启动按钮禁用。切换“在线自研 + RAGAS”后摘要同步显示该模式；填入从这版题集证据核实的 qa-synth-test 后摘要显示正确知识库、启动按钮可用。随后清空知识库，按钮重新禁用；网络没有创建 Run 的请求。本轮没有点击启动，没有新增 Run、Trace 或数据库写入。截图：[离线模式与缺 KB 禁用](eval008-rag-mode-summary-offline-20261211.png)、[在线 + RAGAS 与明确 KB（未提交）](eval008-rag-mode-summary-online-ragas-20261211.png)。
- **结论：**EVAL-008 的对象/题集/方案兼容、清空禁用、知识库防猜和运行方式确认摘要通过同版页面复验。RAG 真实质量运行仍因已有 Run 暴露旧版必答事实误判而暂不重复发起；需先更新 API/Worker 评分门禁，再用原题验证。- **证据：**构建前页面截图 [RAG 明确填写知识库但未提交](eval008-rag-explicit-kb-ready-no-submit-20261211.png) 可见运行方式控件；它也记录了当前实际运行页没有模式摘要行。

## 43. EVAL-015 现有历史运行对比验收（2026-12-11）

- **运行样例选择：**当前管理端可选的已发布/兼容方案都已有运行引用，因此没有为了制造“未运行样例”再启动任务。RAG `qa-synth-test` 只有一条已完成的旧质量运行和一条已取消运行；链路冒烟版本已有多条历史；SQL RE-001 现有运行是离线契约检查；129 题 RAG 黄金集当前没有兼容运行方案。上述旧样例均不适合重复执行。
- **环境：**继续复用当前已运行的本机 Compose。管理端 BUILD_ID `7ymMkYO_TgTehS9CmxOtf`；本轮仅使用超级管理员已登录页面。只读取历史和对比结果，没有创建 Run、触发模型或改题集/历史数据。
- **有效对比组合：**从“从知识库生成 2026/11/12 00:42:27评测方案”中选择基准 `b9f82014-a173-5259-a2f0-ac2ba34ca06f` 与对比 `c0e54b02-3339-50fb-b192-0b0981cf9067`。管理端 GET `/api/evaluation/v2/runs?limit=100&offset=0` 返回两条记录均为 `completed`、`gate_verdict=FAIL`、1/1 题已完成、0 题通过、`evaluation_mode=semantic`；两条都绑定同一题集版本 `38addde3-2bde-415e-a893-d9ffc6c7cf31`（v1.0.0）。
- **对比结果：**点击“校验并对比”后，GET `/api/evaluation/v2/experiments/compare` 返回 HTTP 200、`comparable=true`、无拒绝原因、22 项指标；配对样本 1 条、排除 0 条、结果不一致 0 条。页面逐题显示用例 `f2804719-e84f-4d66-90c6-9f3f2d6e8fc4` 在两边都未通过，指标变化为 0，McNemar 检验 p=1.0。说明管理端能比较同一题集版本、同一评测方式的已完成运行；这只有 1 题，不能代表整体效果，也不是 RAGAS 评分。
- **逐题与 Trace：**对比侧详情能打开，显示候选侧 Trace `5aac834bf61d`、检索命中切片及判分指标。但该详情的“问题”和“实际回答”字段显示为 `—`，没有提供可读的两边回答对照；因此对比计算可用，逐题答案展示仍不完整。没有打开 Trace 页面或重跑这两条旧任务。
- **边界交叉检查：**客服两条历史虽在选择器中显示 324/324，但服务端记录是 `gate_verdict=INVALID`；尝试正常校验后页面拒绝，原因是旧运行未冻结评测对象且两条均无有效 Gate。链路冒烟的两条历史也被服务端拒绝对比，因为缺有效 Gate。未把它们作为成功比较证据。
- **浏览器证据：**[对比结果页](eval015-valid-comparison-result-20261211.png)、[逐题详情与 Trace 号](eval015-valid-comparison-detail-20261211.png)。接口证据来自管理端正常浏览器的 Runs 与 experiments/compare 读取；本轮没有任何写请求。
- **结论：**EVAL-015 的“选择同版本已完成运行并得到合法对比结果”PASS（历史服务端结果）；“逐题查看两边实际回答”PARTIAL，当前抽屉只显示对比侧且回答为空。应先查清对比详情接口是否没有回传回答，或该历史运行本身未保存回答；不应把 1 题对比说成整体评测通过。

## 44. EVAL-015 对比详情字段显示修复与同历史复验（2026-12-11）

- **根因：**历史逐题详情 API 正常返回了 `actual.question`、`actual.generated_answer` 和 `expected.expected_answer`，冻结题目也有 `case_snapshot.input.query`。对比抽屉只读取 `actual.query`、`actual.answer`、`expected.reference_answer`，所以同一条持久化结果在页面显示成“—”。这是字段名兼容遗漏，不是历史答案没有保存。
- **最小修复：**只调整 `CompareTab` 对比侧详情的字段读取：问题可从结果或锁定题目快照读取；标准答案兼容 `expected_answer`；实际回答优先读取 `generated_answer`，再兼容其他常见字段。保留必需事实、评分、Trace 与检索证据展示，不改 API、Run 或评分结果。定向测试改用真实 API 字段形状并断言题干、标准答案、必需事实和回答都可见。
- **定向验证：**`npm test -- src/components/workbench/evaluation/proto/CompareTab.test.tsx`：1/1 通过；`git diff --check` 通过。
- **构建和服务：**按已核验的原 `agent` Compose 7 个配置，`devctl.bat rebuild admin -y` 只重建 `frontend-admin`。Next.js 生产构建、类型检查及 45 个静态页面生成通过；管理端新镜像 `sha256:93408fe6853135da23c8488e6d8a6e7009917db9db33037196cd2d73ec078b46`，BUILD_ID `1V9SJRKO6Fp5e4TMZ0IqA`，健康且 `oom=false`。API 镜像 `sha256:b6fa21535b8420d6bfa9cba5319e48c6d6b13610a358046052bf4ccda664f366`、评测 Worker `sha256:42e6c1af585dc28f320b3ce8ff7c4c9c6d5db433cb8d016f67c50ef43f597b7b` 未重建，仍健康。
- **同历史页面复验：**刷新当前管理端后重新选回原题集 v1.0.0、基准 Run `b9f82014-a173-5259-a2f0-ac2ba34ca06f`、对比 Run `c0e54b02-3339-50fb-b192-0b0981cf9067`。对比请求仍是只读 GET 200；逐题详情 GET 200。打开对比侧详情后，页面现在能读到原问题、标准答案与必需事实、实际回答以及 Trace `5aac834bf61d`；没有新增 Run、模型调用或业务数据写入。
- **浏览器证据：**[修复后逐题详情](eval015-valid-comparison-detail-after-fix-20261211.png)。
- **结论：**EVAL-015 的历史组合校验和对比侧逐题详情已通过当前管理端同场景复验；这仍是 1 个样本、两边均未通过的历史 RAG 比较，不是整体效果通过。详情抽屉目前只展示对比侧，基准侧回答没有并排显示，完整的双侧回答对照仍未验收。

## 45. EVAL-015 基准与对比双侧回答/Trace 实机复验（2026-12-11）

- **环境与角色：**沿用本机 `agent` Compose 与现有超级管理员浏览器会话。前端 BUILD_ID `ukiBkGOy7Ba44uxU0SOJ_`，镜像 `sha256:4205ddb47d13344fa5944eaa7928c04143cd1162e76238ae861c379624773e00`，健康；API `sha256:b6fa21535b8420d6bfa9cba5319e48c6d6b13610a358046052bf4ccda664f366` 和 evaluation-worker `sha256:42e6c1af585dc28f320b3ce8ff7c4c9c6d5db433cb8d016f67c50ef43f597b7b` 未改且健康。
- **复用记录：**题集“从知识库生成 2026/11/12 00:42:27评测方案”；基准 Run `b9f82014-a173-5259-a2f0-ac2ba34ca06f`，对比 Run `c0e54b02-3339-50fb-b192-0b0981cf9067`；同一题集版本 `38addde3-2bde-415e-a893-d9ffc6c7cf31` v1.0.0、评测方式 online self-built，均已完成 1/1、0/1 通过。只读取历史与对比，不建新 Run。
- **页面复验：**从结果对比页选择上述题集和两条记录，运行“校验并对比”，打开用例 `f2804719-e84f-4d66-90c6-9f3f2d6e8fc4` 的“**双侧回答**”。页面分别呈现“基准侧”和“对比侧”的执行状态、问题、标准答案、必需事实、实际回答与 Trace。基准 Trace 为 `a6322bf400ef`，对比 Trace 为 `5aac834bf61d`；两条回答内容相同但来自不同运行，Trace 也各自对应，没有把候选侧复制到基准侧。页面注明缺少一侧时会单独标明、不复制另一侧结果。
- **实现与验证：**双侧抽屉通过现有 `evaluationService.getV2RunCaseDetail(runId, caseId)` 分别读取两个 Run，并在每侧独立显示读取失败或无详情状态。定向回归覆盖“两侧分别读取不同 Run”和“基准侧失败时不复制对比侧回答”；前端相关 2 个测试文件共 3 项通过，`git diff --check` 通过。只重建 `frontend-admin`，没有更新 API、Worker 或数据卷。
- **结论与边界：**EVAL-015 的逐题双侧回答和 Trace 展示 PASS。两次历史运行仍都是同一题未通过；只有 1 个样本，不能说明模型整体达标。单侧接口失败的页面分支由定向测试验证，未在真实页面制造失败。浏览器截图已随本轮验收工具输出展示，未另存为文件。

### 本轮剩余真实运行阻塞及最短下一步

| 对象 | 当前证据边界 | 最短下一步 |
|---|---|---|
| RAG | 已有真实检索/回答与历史；旧运行仍暴露必答事实漏判，修复补丁未进入 API/Worker | 经受支持的更新流程同步更新 API 与 evaluation-worker，再用同一冻结题跑答全、同义答全、漏答三组并核 Trace；本轮不重试被阻断的更新操作 |
| SQL | 现有页面运行是离线规则/契约检查，不是真查库；未确认可用的合成只读数据库 | 明确提供或登记本机合成只读目标，再从评测中心执行 RE-001 并核对查询结果；不连接业务库 |
| 客服 | 已有离线规则集结果，不等于真实对话链路 | 需在隔离客服沙箱中提供确定性对话执行入口，再用管理端小批量实跑；本轮不重跑 324 题 |
| 旅游 | 现有 Provider 样例是模拟执行，旅游 CSV 等用户选择 | 收到用户选定文件后按正常页面导入/发布并跑 Provider 模拟；若要验真实供应商需另有授权沙箱与无预订副作用的接口 |
| Planner / Tool | V2 没有该域执行器，尚无管理端真实 Run | 实现受控 V2 在线执行契约并登记模型用量、Trace 和权限后，再接入一条无副作用样例 |
| 企业助手 E2E | 项目有 CLI 样例，但没有可安全运行副作用操作的管理端隔离环境 | 准备隔离 E2E 沙箱与可回滚测试租户，再从管理端验证完整用户链；未具备前不导入或执行副作用用例 |

## 46. SQL 专用库安全预检（2026-12-11）

- **正式工具预检：**在现有 Compose 的 `agent-app-1` 容器里调用 `scripts/init_db.py --check`，只把目标名临时设为 `agent_eval_sql_check_20261211` 与 `agent_eval_memory_check_20261211`。工具连接到 PostgreSQL 16.15，只读检查目标库目录；两个目标均报告缺失，`--check` 明确不创建，也没有查业务表。当前没有新增数据库、角色、数据或评测记录。
- **为什么不能直接拿它建库：**`scripts/init_db.py` 是平台初始化器，不是 SQL 评测库初始化器：非 `--check` 会同时建 Memory 和 Business 两个库并执行 165 个全平台迁移。迁移还包含集群级只读角色操作；`004_readonly_role.sql` 对硬编码的 `agent_business` 授权，`093_revoke_readonly_default_password.sql` 会改全局角色登录状态。直接把环境变量改成评测库名再运行，存在触碰现有 Business 权限或全局角色的风险，超出“只建独立评测库、仅读该库”的边界，因此未运行写入模式，也没有手工 `CREATE DATABASE/ROLE`。
- **执行器边界：**现有文档与代码确认 SQL V2 仅允许 `offline` 契约检查；SQL 执行器使用全局 `BUSINESS_DB_READONLY_CONFIG` 连接池，`execute_sql_struct(..., db_config=...)` 已注明该参数会被忽略。没有逐评测绑定专用库的接口，不能安全地把新数据库接到管理端运行。
- **真实运行结论：**SQL 真查库仍为 **BLOCKED / 未验**；没有用离线 `RE-001` 或 CLI 结果冒充。最小前置是：提供只作用于一个明确新建合成库的正式初始化入口（库级只读角色，不改 `agent_business` 或其他全局角色），并让 V2 方案/运行显式绑定已登记的 SQL 数据源；未绑定时拒绝运行。API/Worker 若需更新，只走此前尚未获准的正规更新流程，不重试被阻断命令，也不绕路。

## 47. Planner 项目题集与 V2 兼容性检查（2026-12-11）

- **题集盘点：**`backend/evaluation/datasets/planner/manifest.json` 是 v2.0，20 题，`kb_id` 为空；说明题集评估 Planner 拆解，不需要知识库。实际 JSONL 也是 20 行。
- **兼容性验证：**V2 `SUPPORTED_RUNNER_MODULES` 不含 `planner` / `tool`；现有 `evaluation_target_for_module("planner")` 返回 `None`。受控 V2 Runner 对非 RAG 只以 `live=False` 调用旧 Runner，而旧 Planner Runner 注册为 `needs_live=True`。所以当前不能在管理端建出一个真实 Planner 运行；不能把旧 Runner 的样例、静态题目或离线契约检查说成 Planner 实测。
- **定向检查：**`D:/Python/python.exe -m pytest backend/tests/evaluation_v2/test_eval_targets.py::test_only_implemented_runner_identity_is_published -q`：6 项通过，确认当前只公布已接入的执行对象，Planner 被拒绝。未运行 Planner、未调用模型、未创建评测 Run。
- **注意到的测试副作用：**该定向测试日志出现 `[TaskService] schema ensured (tasks + checkpoints + delegation)`。源码显示它会通过配置的 PostgreSQL 连接执行幂等 schema SQL。为避免再触碰数据库，我没有继续查询数据库确认这次是否新增了表，也没有做回滚；因此本次测试可能触发了配置数据库上的任务表初始化，实际是否发生新建无法只读源码确定。没有创建业务评测任务、题集或 SQL 测试数据。之后不再运行会导入/启动 `TaskService` 的本地测试，直到测试目标库能明确锁定为隔离库。
- **下一步：**Planner / Tool 需先有可登记的 V2 执行目标与受控在线 Runner，再补模型权限、用量/Trace 和运行验收；当前 API/Worker 更新不在本次可执行范围。旅游 CSV 仍由吴浩自己选择；本轮没有选择、上传或启动旅游评测。

## 48. SQL 门禁修复、Trace 分页深链修复与整页只读复验（2026-12-11，ZCode 会话）

### 环境与版本

- 开工状态与第 45 节一致：前端 BUILD_ID `ukiBkGOy7Ba44uxU0SOJ_`，API/Worker 镜像 `agent-eval-center:evalqa-ragas-cancel-20261209`（app sha256 b6fa2153…，Worker 42e6c1af…），后端 /health `commit=8b8903d dirty=true migration=159`，均健康；未重建 app/Worker。
- 合并补丁 `RAG-两项修复加Trace返回-8b8903d-20261211.patch` SHA256 复核为 `A1308720E0A5755B0FF4E9EEA5D9BDEBD4F268950CE366F8BBFF98091230AD32`；在干净主仓库（HEAD 8b8903d）只读 `git apply --check` PASS（16 文件，1135+/61-）。仍未进入运行服务。
- 登录方式：从桌面账号文件在浏览器自动化内核内读取并填充，口令未进入任何日志或输出。

### SQL 门禁疑点：源码核实 + 本地候选修复（未部署）

- 核实：`evaluation_v2/runner.py` 的 `_gate()` 先按 `module in CONTRACT_ONLY_RUNNER_MODULES` 短路判 `INVALID`，而 `sql` 固定在该集合；候选 `sql_readonly` 实跑路径把 `execution_semantics` 声明为 `system_quality`（runner.py 与 runs.py 快照一致），但门禁仍被模块短路覆盖——真查库运行必然被误判"非质量评测"。
- 最小修复：`_gate()` 改为"显式 `contract_only` 才短路；contract-only 模块若显式声明 `system_quality` 则进入正常质量门禁"，保持旧契约（metadata 缺语义的 legacy 报告仍判 INVALID，原测试不变）。
- 定向回归：`test_non_rag_runner.py` 新增 2 项（system_quality 实跑按 min_pass_rate 判 PASS/FAIL），连同 `test_sql_target_binding.py` 共 23 项通过。`git diff --check` 通过。
- 边界：修复只在工作树候选中，未进入运行 API/Worker；SQL 真查库仍 BLOCKED（无获准合成库），本修复是实机验收前的必要候选。

### 失败 Trace 分页 URL 缺陷：复现→修复→重建→同场景复验

- 复现：当前构建翻到 RAG Trace 第 2 页后 URL 无页码参数，F5 回到第 1/5 页（第 9 节遗留问题，本会话在 `ukiBkGOy…` 构建复现）。
- 修复（沿用 dataset_page/run_page 既有模式）：`FailedTracesTab` 增加 `pagePrefill`/`onPageLocationChange` props，翻页与筛选变化回写地址、首挂载保留深链页码；`EvaluationCenter` 读写并校验 `trace_page`、模块切换时清除。前端定向 18/18 通过（FailedTracesTab 6 + EvaluationCenter 12），`tsc --noEmit` 通过。
- 重建：仅 `devctl.bat rebuild admin -y`（7 个已核验 COMPOSE_FILE，cpuset 0-1），Next.js 构建/类型/45 静态页通过；新 BUILD_ID `LJ44pL2bKI08WWn7kdX10`，镜像 `agent-frontend-admin:eval-center-acceptance-20261209-userflow-r2` ID sha256:0ce68715…，健康。API/Worker 未动。
- 同场景复验（1440×900、超级管理员）：下一页→URL `?tab=traces&domain=rag&trace_page=1`；F5→仍 2/5 页；上一页→页码参数清除回 1/5；切 SQL 模块→`trace_page` 清除且显示 SQL 真实空态；深链直开第 2 页正常。截图 `D:/tmp/eval-accept-20261211/trace-page-url-fixed.png`。

### 整页只读复验（同版本）

- 六模块总览计数与第 7 节基线一致（RAG 1/18/74·4、SQL 1/5/0·3、客服 1/1/0·1、旅游/Planner/E2E 0、历史兼容 1）；项目题集文件实际行数 rag 24 / sql 15 / cs 324 / travel 34 / travel-provider 8 / planner 20 / e2e 25，与页面登记一致。
- Trace 收录抽屉边界完整："收录仅建立待审核候选；系统不把实际回答冒充为标准答案"、目标题集限定本模块、无回答时如实显示"未记录回答内容"。
- 发起页：RAG 摘要含运行方式行、知识库未绑定防猜禁用（第 41/42 节修复在新构建保持）；SQL/旅游/Planner/E2E 空态禁用并说明原因。Planner 空态文案在候选版已改为"先准备并发布 Planner 题集版本"（第 37 节"尚未接入执行器"文案被第 38 节后的 planner 候选能力取代）；注意运行中的 API 尚无 planner 支持，照该提示操作会在当前栈被拒，属前后端候选不同步，已登记。
- 历史与对比：SQL 对象筛选服务端过滤 2 条（RE-001/F1，均为结果无效）、F5 保持；运行详情→逐题详情→返回运行记录回到原筛选列表；RAG 有效对比对 McNemar p=1.0，双侧回答各自 Trace（a6322bf400ef / 5aac834bf61d），明示缺侧不复制。对比侧 Trace 链接仍指向监控列表搜索（第 27 节返回路径补丁未上线，维持 UNVERIFIED）。

### 本轮边界

- 无新增 Run/候选/审核/模型调用；除管理端重建外无服务变更，无数据库写入。旅游 CSV 文件选择导入仍等用户操作（ZCode 内置浏览器不支持文件选择器，不绕行）。editor/admin/viewer 角色验收继续 BLOCKED（第 16 节密码轮换前置未完成）。

## 49. 换版落地与 RAG 门禁实机复验（2026-12-11 下午，ZCode 会话）

- **换版**：经用户明确授权，重建 app+evaluation-worker（镜像 `agent-eval-center:candidate-20261209-qa-flow`，sha256:1aeff6c6816e…，含工作树全部候选：RAG 必答事实修复、SQL 门禁修复、sql_readonly、planner 候选等）；frontend-admin 同步两次重建（最终 BUILD_ID `mPtbZzwQNfSYaZjDoZNQ7`）。三容器 healthy，迁移 159，无 OOM。
- **RAG 冻结题同版复验（旧缺陷闭环）**：新 Run `f511c426-45f0-56f2-a6f2-ce1c7eb3d135`（同题集 v1.0.0、方案 真实检索RAGAS验收、KB qa-synth-test、自研+RAGAS）真实检索+生成+评分 107.9s 完成；逐题：覆盖 **6/8 条**必需事实，未覆盖逐条列出（第三方服务商转款方式/发放时间配置），`required_fact_coverage=0.75`，逐题不达标，**总门禁 FAIL**——旧 Run `bdf6de13` 同题漏答被判 PASS 的误判在新版实机确认已修复。RAGAS 四项正常、Trace `4acc45ba8633` 同号对账、F5 回查一致。截图 `D:/tmp/eval-accept-20261211/rag-f511c426-required-fact-gate.png`。
- **冒烟集人工核验闭环**：8 道项目冒烟题逐题走新版来源绑定核验——**3 道批准**（UFQ-001/002/008：哈希+唯一锚点全对上）、**5 道被门禁正确拒绝**（007/011/016/022/023：原文在旧快照跨多个分块，无唯一稳定锚点，保持待审——审计设计如此，不硬批）；probe-timeout 回流候选按规则拒绝。3 道已批题发布为不可变 **v1.0.0**（哈希 34b4d051…），创建方案并真实跑 3 题：**3/3 全部达标**（Run `2e1346d0`，rag_eval_kb 当前索引可检索性首次实机证实，Trace `5b5ecc86c8fe` 等）。
- **导入链结论**：导入→证据绑定→核验→发布→方案→真实运行→质量裁决→Trace 追溯的完整闭环在 RAG 模块全部实机走通；5 道锚点冲突题的解锁前提是修复旧快照分块（知识库侧重入库）。

## 50. 阶段一改造落地：删除能力 + 模块收敛 + 资产清理（2026-12-11 晚）

- **产品决定（用户逐项确认）**：评测中心导航六模块→四模块（删 Planner/Tool、企业助手 E2E 入口）；RAG 13 套草稿与 3 套老发布集（qa-synth-test 冻结题、00:42:27 单题集、拒答冒烟 mvmdmqfr）直接删除不备份；黄金集与统一 KB 冒烟集保留为管理端资产。
- **新增删除能力**（后端+前端，定向测试 3 项通过）：`DELETE /evaluation/v2/datasets/{id}`（admin）。级联=版本/条目/方案/候选/孤儿用例；**两段式**：方案版本被历史运行引用（RESTRICT 外键）时自动改为**归档隐藏**（status='archived'，方案同归档），行数据保留满足外键，运行历史完整；`eval_annotations` 审计记录不可变（触发器），有审核历史的候选保留，只物理删未审核候选。历史 Run 一律不删。
- **实机删除执行**：经页面逐套删除 16 套（13 草稿+3 老集，含级联候选数十条）；qa-synth-test 走归档路径（方案 1 套隐藏）。**RAG 管理端题集 18→2**（黄金集 + 统一 KB 冒烟集），候选池 74→9。导航与列表截图 `D:/tmp/eval-accept-20261211/rag-managed-after-cleanup.png`。
- **开发中修复的实机问题**：uuid 数组比较缺显式转换（`ANY(%s::uuid[])`）；`status='deleted'` 违反 CHECK 枚举改 `archived`；`eval_suites` 无 `updated_at` 列；`eval_annotations` 不可变触发器阻止删候选——均由实机 503/外键报错定位并回归。
- **范围与边界**：后端执行器白名单收窄（planner/e2e/planner_live 代码退役）并入阶段三后端手术，本阶段只删产品入口；SQL 5 套题集收敛、候选池来源分页签、repo-synced 同步按钮等按计划待用户确认后逐阶段开工。

## 51. 总览四模块收敛与候选池来源分页签（2026-12-12）

- **总览卡片收敛**：数据集管理"全部模块"总览此前仍渲染 7 张卡片（含 Planner/Tool、企业助手 E2E、历史兼容资产），与四模块导航不一致。修复：总览只渲染四个日常模块卡片（rag/sql/cs/travel），已移除模块的仓库题集不再进入总览。定向测试同步（六模块断言→四模块 + 断言不出现已删入口）。
- **候选池来源分页签**：来源下拉改为子页签 `全部/文件导入/知识库生成/失败 Trace/人工补题`，各带实时计数（基于当前模块+搜索过滤）；失败 Trace 页签选中时常驻黄色警示横幅（"实际回答永远不会自动成为标准答案"）；业务反馈入口未上线，不进页签（历史链接仍可达并显示说明）。页签状态写入 `candidate_source` URL 参数，刷新保持。
- **验证**：组件定向测试 8/8（含新页签计数/切换/URL 写入用例）、TS 通过；重建 admin 后实机复验：RAG 候选池计数 全部 9/文件导入 5/知识库生成 4/失败 Trace 0/人工补题 0 与数据一致，Trace 页签警示与空态正确。截图 `candidate-source-tabs.png`、`candidate-trace-tab-banner.png`。
- **观察项（不扩改）**：顶层"候选题池"页签计数徽标按 needs_evidence 口径统计（显示 0），与子页签 in_review 口径（9）不一致，为既有口径差异，登记待产品统一。

## 52. 阶段三 a+b：官方集命名/改名接口与一键同步引擎（2026-12-12）

- **命名落地**：管理端新增 `PUT /datasets/{id}`（admin）改名接口并实机验证——统一 KB 冒烟集改名 **RAG 人工错题集**（承接同步失败/错题回流/人工导入）；新建 **日常RAG 核心评测集**（dataset_key=rag_daily_core_sync，22d71e02）承接 repo-synced 日常回归。
- **同步引擎**：新增 `POST /project-suites/sync`（admin）+ `backend/evaluation_v2/project_sync.py`。每题自动核验：声明文件→fixture manifest（按题面 kb_id 解析）哈希唯一认定→快照内按原件哈希取确定性主文档（同哈希重复登记视为同一文件）→标准答案引文必须命中**唯一稳定锚点**（全半角标点归一化后包含匹配）→ 通过者经与抽屉人工审核**完全相同的服务端 verify 链路**（复核当前登记+快照交叉+审计字段富化）批准并转正；任何失败按失败原因转人工错题集候选。幂等：每轮同步带批次号，运行开始清掉上一轮未被审核的同批候选（有审核记录的保留）。
- **首次同步实机结果**：24 题 → **16 题自动批准并发布日常集 v1.0.0**（合并既有 3 题逻辑成立）+ **8 题转人工**（007/009/011-015/023 全部为真·多锚点歧义，与人工核验期结论一致）。
- **迭代中修复的实机问题**（每项由真实报错定位）：ANY 数组 uuid 类型转换；status 枚举改 archived；eval_suites 无 updated_at；eval_annotations 不可变触发器阻止删候选（改为仅删无审核记录候选）；manifest 按模块而非 kb_id 解析路径错误；候选必须携带 source_file/source_content_hash/snapshot_id 并走服务端 verify；幂等请求标识冲突（加批次号）；同步清理的 metadata 路径修正。
- **已知事项**：一次性清理误删成功轮的 8 道转人工候选（清理条件漏了 selection 标记），已加"已存在项目题跳过"守卫并将随下次重建生效——重跑同步会把 8 道精确重建到人工错题集且日常集不产生重复（跳过已转正题）。阶段性待办：同步引擎内 purge 的 SQL 路径已同步修正，将随阶段三 c/d 的重建一起上线。

## 52.1 恢复复验（2026-12-12）

- 跳过守卫生效后重跑同步：24 题 → 16 题已存在跳过（日常集 v1.0.0 未重复发布）、**8 道多锚点题精确重建至 RAG 人工错题集**（待人工核验，目标题集归属正确）。截图 `final-pool-state.png`。候选池终态 17 条（同步转人工 8 + 人工导入 5 + 知识库生成 4），三套管理端资产均为正式资产且各有可运行版本。

## 53. 阶段三 c/d 接手收尾与 SQL 资产归档（2026-12-14，Codex）

### 生题汇入

- **实现核对：**生成弹窗默认选择现有 **RAG 人工错题集**，可改选兼容的 RAG 题集；请求现在必须带 `target_dataset_id`。API 在排队前验证目标存在且为 RAG；异步 Worker 再核对同租户、active 状态和 RAG 域，生成结果通过 V2 候选仓库写回现有目标题集的待核验候选，不创建每批新题集，也不自动批准或发布。请求幂等和目标信息随任务记录。
- **真实管理端尝试：**修复前，超级管理员在 RAG 生题弹窗使用默认目标，从 `rag_eval_kb` 快照 `28115769007a435d8a52e735` 尝试生成 1 道多跳抽象题，`request_id=f5b847d2-51d3-4719-aef1-59c3f758ead2`。API 503（Trace `2026-12-14 12:16:42-50-08d6`）；12:22、12:27 复提也在入队前 503（Trace `12:22:24-49-3a7d` / `12:27:07-50-ff0b`）。任务列表当时为 0，未产生候选。根因已定位并修复，详见下条；修复后没有提交真实 RAG 生成，因为模型额度仍处于 429 限制期。
- **失败定位与修复：**增加接口日志后，真实异常栈定位到 `NameError: name 'repository' is not defined`：`synthesize_dataset` 调用 `repository.get_dataset_domain`，但函数漏掉 `from backend.evaluation_v2 import repository` 导入。修复该导入后重建 API；管理端 SQL 目标请求现返回清晰的 422 域拒绝。此前第一版 `logger.exception` 没显示栈，是因 JSON 日志格式器只输出 `record.getMessage()`；现改为把 `traceback.format_exc()` 写入日志正文。根因日志 Trace `2026-12-14 12:56:10-50-cace`。模型服务另有 429 配额，预计恢复 **2026-12-15 09:32:59（北京时间）**。
- **目标选择与兼容性：**默认选中“RAG 人工错题集”；本轮把选择器切到“日常RAG 核心评测集”并保存了**未提交**页面证据 [显式目标选择](rag-explicit-target-pending-only-20261214.png)。首次 SQL 目标探测请求体不完整（缺 `manifest.version`、多传 `kb_id`），其 422 只代表 schema 校验；修正请求体后，在修复前返回 503。修复后以 active SQL RE-001 的正确 ID `5538b6d1-8e68-4ac8-a859-ece39f347c08` 再测，返回 **422**，响应明确为“Ragas 生成结果只能汇入 RAG 题集”（访问 Trace `2026-12-14 12:58:21-49-9a16`）；任务中心 GET 200、最近 1 小时评测任务为 0。故不兼容目标预检通过。显式 RAG 目标只验到 UI 选择，未提交；修复后默认/显式 RAG 目标的入队、候选待核及刷新去重仍待配额恢复后的真实生成验收。
- **本地验证：**补充诊断日志后的 `evaluation_imports.py`、`synthetic.py`、SQL 归档仓库执行 `py_compile` 通过。此前已执行的目标定向验证为前端 16 项通过、后端 21 项通过；本轮没有重跑会初始化共享数据库的后端测试夹具。

### SQL 题集收敛与历史回查

- 按已有计划把 **SQL 首套验收 · RE-001** 留作后续专用只读沙箱首次真查库的基准；它现存 1 个合成离线契约用例，当前 Run 仍是“结果无效”，不代表 SQL 真查库。资料中既有历史 Run `33dc1c98-abaf-5d24-bed3-93d823a5cf69`。
- 其余四套已在管理端软归档：`QA-EVAL-20261209-F1 导入与审核样本`、`QA-EVAL-20261208-01`、F3、F2。归档逻辑按题集版本反查 Suite（实际 `eval_suites` 没有 `dataset_id` 列），再软归档受引用 Suite；数据、题目、候选、版本和 Run 均保留，不物理删除。现在活动 SQL 题集列表只剩 RE-001。
- **历史回查：**归档后在“运行评测 / 执行记录”中打开 F1 历史 Run `cb79c9f2-2e1d-586c-b31e-b989d6c2fa5f`，刷新后详情仍可读取，显示原 F1 v1.0.0、原方案 v1.0.0 与逐题结果；历史 API `GET /evaluation/v2/runs/cb79c9f2-2e1d-586c-b31e-b989d6c2fa5f` 和逐题结果均返回 200（Trace `2026-12-14 12:31:22-50-23f0` / `2026-12-14 12:31:23-50-6144`）。该 Run 的质量裁决仍为“结果无效”。整页证据：[归档后 F1 历史详情](sql-archived-f1-run-history-20261214.png)。

### 已撤模块后端入口与保留模块

- 当前服务端 `SUPPORTED_RUNNER_MODULES` 仅含 rag/sql/cs/travel/travel-provider。管理端以管理员令牌探测创建 Planner、E2E 方案，两者都在 Pydantic 参数校验阶段返回 422（Trace `2026-12-14 12:34:03-50-dbe3` / `2026-12-14 12:34:03-50-1f26`）；API 日志分别记录“尚未适配 planner/e2e 模块”。没有创建 Suite 或 Run。公开管理端仍列 RAG、SQL、客服、旅游四个模块；Planner / Tool 与企业助手 E2E 业务代码未改。
- 相关测试覆盖入口白名单、运行拒绝和 Worker 能力门禁；此处另做了管理端实际 API 拒绝探测，不用 mock 结果代替。旧模块的公开执行入口关停通过。

### 所验版本与剩余工作

- 工作树分支 `codex/eval-center-ui-closeout-20261209`，HEAD `8b8903dcc5952ab503a72231f31bb87ccc707802`；保留原有未提交与未跟踪改动。
- 最终验收版本：API `sha256:5992d5f8100b9ff76418c76f507d34a9c9cac663ea891322d38552d5a9691921` healthy，build `2026-12-14T12:57:07Z`、dirty=true；Worker 保持 `sha256:0f657de6f4125eaaeeac7f730117691f485b1c98bcdfdc4818b8a5e0edbc86bf` healthy，容器内确认含目标集校验与候选写入代码；管理端镜像 `sha256:91f5b5f9e2a67cf78f2d713ba0140371862c02ff117c20d5fdabef5e65e50a27` healthy，BUILD_ID `nYduul59H8nz2hboed_Lo`。API `/health` 迁移仍为 159、schema missing=0。
- 构建期间主机可用内存约 1.35 GiB；采用缓存命中的单服务串行构建，只重建共享栈 API `app`，没有起新栈、并行构建或动 Worker、管理端与卷。根因修复后 SQL 不兼容目标已实测拒绝。真正 RAG 生成因已知的模型 429 配额没有在修复后重试；默认目标实际入队、显式目标入队、候选刷新仍 **UNVERIFIED**，不能算 PASS。
- SQL 真查库阶段四与剧本执行器阶段五未启动。无提交、推送或合并。

## 54. 阶段三 c 生题实际验收续测（2026-12-16，自动模式）

### 运行版本与范围

- 复用本机共享 Compose 项目 `agent`（16 个容器）；未启动或停止其他栈，没有重建镜像、改卷、初始化测试数据库或改变其他服务。未使用 `eval-acc-b1`。
- 使用管理端现有登录与 `/evaluations/center` 正常入口。沿用已核验版本：API 镜像 `5992d5f…`（build `2026-12-14T12:57:07Z`）、Worker 镜像 `0f657de…`、管理端 BUILD_ID `nYduul59H8nz2hboed_Lo` / 镜像 `91f5b5f…`；各服务健康，迁移 159、schema missing=0。

### 默认目标：实机成功

- 生成弹窗默认选中现有 **RAG 人工错题集**（ID `6392573e-4039-4e45-9f17-0853edd14c8b`），知识库选 `rag_eval_kb`，题量设为 1 道多跳抽象题（其余题型 0）。提交返回 HTTP 202，Task `b37e59a2-bd1a-4b37-b522-437cc0b8e427`，请求 ID `852c2cd4-6cff-41fa-bc8a-b6648d3e08dd`，Trace `49986da9c460`；任务中心状态 SUCCESS，耗时 2m17s。
- Worker 输出 `case_count=1`、`review=pending_review`，候选 ID `f6e493b4-0837-473d-9a44-70878fee29ff`，目标仍为 `synthetic_rag_eval_kb_mwdws5xw`（RAG 人工错题集）。管理端候选池从 17 增至 18，刷新后仍显示该候选属于 RAG 人工错题集、状态“待人工核验”，有 2 条原文引用。没有自动批准或发布，也没有新建题集。
- 幂等验收：从 `ai.idempotency_records` 只读取回原请求 ID；按原任务完整输入重算的请求指纹与成功记录一致。将同一请求 ID、同一请求体重放一次，API 返回 HTTP 202 和同一 Task、同一候选 ID；没有新增任务或再次执行 Worker/模型。候选刷新后总数保持 18。

### 显式兼容目标：排队通过，生成失败

- 弹窗改选现有 **日常RAG 核心评测集**（ID `22d71e02-79b2-410e-adda-7840d60cf435`），预览明确显示知识库 `rag_eval_kb` 的 1 道题将归入该集。提交返回 HTTP 202，Task `eaf34956-dc9e-4ceb-b2dc-4be2b2669ab6`，请求 ID `562689d1-22c4-415c-9988-7353d15125e1`，Trace `436e08c04b49`。
- 任务中心终态 FAILED，耗时 1m12s，错误为 `budget_exceeded` / “请求预算已超限：request_retries”，任务不可重试。Trace `436e08c04b49` 的 Worker 日志记录多次 `OpenAIConnectionError`，随后触发 `RequestBudgetExceeded`，模型熔断器转为 OPEN；日志没有明确的 HTTP 429 状态码，因此不把原因写成已确认的配额 429。没有重试或继续发起模型调用。任务失败后刷新候选池仍为 18，未见显式目标半成品；因此已验证目标选择与 API 入队/任务归属，**未验证显式目标成功写入待审核候选**。

### 证据与结论

- 管理端截图：[默认目标刷新后仍待核验](rag-generator-default-pending-20261216.png)、[默认成功任务详情与 Trace](rag-default-task-detail-20261216.png)、[显式目标预算失败详情](rag-explicit-target-budget-failure-20261216.png)。
- 阶段三 c 默认汇入闭环 **PASS**；同请求幂等重放 **PASS**；兼容目标选择和排队 **PASS**，显式目标生成写回 **UNVERIFIED（任务因预算限制失败）**。前一节 SQL 归档/历史回查与撤评模块入口的验收结论不变。
- SQL 专用只读沙箱与首个 RE-001 真查库（阶段四）、剧本执行器（阶段五）仍未启动；等吴浩决策。无提交、推送或合并。

## 54.1 Docker 恢复、模型登记核验与显式目标续测（2026-12-16，Codex）

### Docker 与模型连接

- Docker Engine 起初已处于不可用/停止状态：Docker 命名管道不存在，`com.docker.service` 已停止；启动 Docker Desktop 后 Engine 恢复。Docker client/server 均为 `29.9.2`。未执行镜像构建、清卷、`down` 或重建测试库。
- 共享 Compose 项目 `agent` 恢复为 16 个运行容器；API、evaluation-worker、管理端及其依赖健康，`/health` 返回 HTTP 200，Redis healthy，schema 检查无缺失（迁移 159）。现有 `eval-acc-b1` 的 7 个容器保持原状，不作为本轮验收替代。恢复后主机可用内存约 2.0 GiB；没有再启动或构建其他栈。
- 只读数据库核对确认模型连接登记在数据库：provider `custom-api-3`（显示名“智谱”，端点主机 `open.bigmodel.cn`）启用，凭据密文存在且版本为 1；未读取或输出密文/API Key。`llm_models` 登记 `glm-5.3-flash`，`context_compactor`、`eval_gen`、`fallback` 角色绑定该模型。管理端显示掩码凭据；用上游 `GET /models` 成功取回 13 个可选模型，其中包含 `glm-5.3-flash`，没有保存模型设置改动。

### 显式 RAG 目标：成功汇入并刷新保留

- Docker 恢复后在管理端正常入口再次执行一次先前因模型连接错误而失败的显式目标尝试：从 `rag_eval_kb` 生成 1 道多跳抽象题，目标题集为“日常RAG 核心评测集”（`22d71e02-79b2-410e-adda-7840d60cf435`，`rag_daily_core_sync`）。HTTP 202，`request_id=7c26eb57-885b-4a0e-95d0-17828071681e`；Task `228aef3b-9b43-4e85-bf93-5f0b07a7b84c` 最终 **SUCCESS**，耗时 1m47s、重试 0 次，Trace `ccd929c71fba`。任务输出 `case_count=1`、`review=pending_review`。
- 新候选 `5614b339-ce0c-4d0f-9592-26f1595a9d19` 写入现有日常 RAG 集。刷新后候选池从 18 增至 19，知识库生成候选从 5 增至 6；列表仍显示目标集 `rag_daily_core_sync`、2 条候选来源引用及“待人工核验”。没有新建题集、批准或发布。
- 候选质量仍须人工处理：详情返回 `review_status=in_review`、1 条生成的必需事实、2 条建议证据；审核页显示可用证据 0 条，必需事实为空，多跳题至少两条不同事实，且质量核对未完成。因此只验收“显式目标写回、待审与刷新保留”为 **PASS**；不把该题标成合格用例，不自动批准/发布。
- 页面证据：[显式目标候选刷新后待审](rag-explicit-target-pending-20261216.png)、[显式目标任务成功与 Trace](rag-explicit-target-task-success-20261216.png)。

### 阶段三 c 更新结论

- 默认目标成功、幂等重放不重复、兼容 RAG 显式目标生成写回均已实机验证；不兼容 SQL 目标此前已按真实入口返回 422。阶段三 c 的汇入链路 **PASS**，候选内容质量由既有人工核验门禁拦住，当前候选仍需人工退回/补证或拒绝。
- 本节仅恢复 Docker 并真实生成一条待审候选；没有改代码、构建镜像、提交、推送、合并或改动卷。SQL 只读沙箱/RE-001 真查库（阶段四）和剧本执行器（阶段五）继续等吴浩决定。

## 55. 四个测评对象验收续接与 Docker 范围约束（2026-12-17，Codex）

### 本轮范围与共享栈

- 用户将当前目标明确为 RAG、SQL、客服、旅游四个测评对象都要验收通过，并要求测试只复用现有 Docker Compose 项目 agent，不再新建容器组。该约束已写入用户全局 AGENTS.md。本轮未启动、停止或借用 eval-acc-b1 等其他项目；未运行新评测、构建、数据库夹具或写入业务数据。
- 原工作树仍为 D:/Program Files/workplace/agent-eval-browser-qa-20261207，分支 codex/eval-center-ui-closeout-20261209，HEAD 8b8903dcc5952ab503a72231f31bb87ccc707802；现有 114 项差异保持不动。
- Docker Engine 29.9.2；agent 项目 16 个容器运行。API image sha256:5992d5f8100b9ff76418c76f507d34a9c9cac663ea891322d38552d5a9691921；evaluation-worker sha256:0f657de6f4125eaaeeac7f730117691f485b1c98bcdfdc4818b8a5e0edbc86bf（healthy）；frontend-admin sha256:91f5b5f9e2a67cf78f2d713ba0140371862c02ff117c20d5fdabef5e65e50a27，BUILD_ID nYduul59H8nz2hboed_Lo。API /health 当前 status=ok、commit=8b8903dcc5952ab503a72231f31bb87ccc707802、build_time=2026-12-14T12:57:07Z、dirty=true，迁移 159/schema 检查 70 项无缺失，Redis healthy。最近主机可用内存读数约 2.35 GiB。

### 模块验收状态

- **RAG：部分通过。** Docker 恢复后从管理端历史页核对，12-11 的真实运行仍为 3/3 达标（RAG 运行时、自研 + RAGAS）；更广的 8 题历史运行仍只覆盖 6/8 必答事实并 FAIL。两者均为既有记录，本轮没有重跑。整页证据：C:/Users/wh/Documents/ChatGPT/agent/.playwright-mcp/rag-run-history-after-docker-restart-20261217.png。不能据 3/3 冒烟把整套 RAG 判为全量通过。
- **SQL：未通过真实验收。** SQL 五套集已按计划软归档至只保留 RE-001，受引用 Run 可回查；此前管理端对 sql_readonly 的真实提交因固定合成库未配置返回 422，未创建 Run。源码要求 API/Worker 具备固定本机合成库的 target/host/port/专用只读密码绑定；本轮没有改配置或触碰共享业务数据库。
- **客服：未通过真实验收。** 管理端当前客服 V2 路径仍是 contract-only；backend/evaluation_v2/runner.py 对非 RAG Runner 传 live=False，不能代表真实客服对话图执行。本轮没有把契约校验或健康状态记作实测 PASS。
- **旅游：未通过真实验收。** 管理端历史页仍可回查 Run 996ad0e4-10cd-5141-b8e1-b1e73381dbda；状态执行失败、0/2 题、无质量结论。安全门禁因共享环境启用了真实地图 Provider，在逐题执行前以 travel_live_provider_enabled 拒绝；不能为验收关闭业务 Provider，也未重试该 Run。

### 结论与后续前置条件

- 四模块总目标仍未达成；本轮状态为未完成，不把 SQL/客服/旅游的环境与执行器缺口降格成离线通过。
- SQL 真跑需要专用隔离只读合成库及 API/Worker 绑定；客服要有管理端可调用的真实 V2 对话图 Runner；旅游模拟评测需允许使用隔离离线目标而不改变全局业务 Provider。要落实这些运行时缺口，必须先有可用且获准的 API/Worker 更新路径。先前一次后端重建被工具拒绝，既有交接明确要求不得重试或换命令绕过；本轮遵守该限制，没有执行重建或等效替代操作。
- 本轮仅补写此续记并保存管理端只读页面证据；未修改项目代码、服务、容器、数据库、数据卷，没有提交、推送或合并。继续验收时只使用现有 agent Compose 项目。

## 56. V2 公开 Suite 与 SQL 沙箱当前状态核对（2026-12-17）

- 从现有管理端页面读取 GET /api/evaluation/v2/suites（HTTP 200），确认当下公开资产：RAG 人工错题集 v1.0 的 3 题 Suite 有两个显示名但引用同一 dataset_version_id、同一 3 个 case ID；与已签收 3/3 Run 为同一资产，不重复运行。SQL 仅有 RE-001 的 1 题 Suite，assessment_kind=contract_check；客服 v2.2 Suite 为 324 题，assessment_kind=contract_check；旅游 T-A01/T-A02 Suite 为 2 题，assessment_kind=simulation。
- 客服仓库旧别名还返回 legacy_unverified 条目，不代表可执行的真实客服 Suite。现有 V2 backend 对客服使用 live=False，无法将这批契约 Suite 当成真实图运行。
- 使用项目初始化器默认预览运行一次：executed=False，仅展示固定目标 agent_eval_sql_sandbox、只读角色 agent_eval_sql_reader、合成表 product.products 和 3 条合成商品；未连接数据库。
- 通过现有 agent-postgres-1 执行只读 catalog 查询，确认数据库 agent_eval_sql_sandbox 与角色 agent_eval_sql_reader 当前都不存在；未创建数据库、角色或任何表，未改现有数据卷。
- 这次核对没有启动或新增容器，没有创建新 Run；结果进一步确认，后三模块要达成真实 PASS 需要为当前 Suite 接通真实运行语义和专用目标，并经获准的 API/Worker 更新路径生效。
## 57. RAG 生题目标与待审核状态追加实测（2026-12-17，Codex）

- 复用 `agent` 管理端现有会话。管理端、API、Worker 版本与 §55 相同；没有重建服务、重启容器、写数据库夹具或操作其他 Compose 项目。
- **默认目标成功：**从生成弹窗选择隔离知识库 `qa-synth-test` 并生成 1 道多跳抽象题，界面默认目标题集为现有“RAG 人工错题集”（ID `6392573e-4039-4e45-9f17-0853edd14c8b`）。任务 `13218c61-69fb-44b3-98e5-4d66fb6ed1ef` 成功，候选 `ca99ee7d-02e8-4626-848e-7bfb73bf809a` 写入该集，`review=pending_review`。候选列表显示两条来源引用、“待人工核验”和所属目标；刷新后仍在。没有新建题集、批准或发布。截图：`C:/Users/wh/Documents/ChatGPT/agent/.playwright-mcp/rag-generation-default-pending-after-refresh-20261217.png`。
- **显式兼容目标失败可观察：**显式选择“日常RAG 核心评测集”（ID `22d71e02-79b2-410e-adda-7840d60cf435`），API 正常接受并入队，任务 `d004c149-9a63-49ae-b106-27c153067116` 最终 `FAILED`，原因 `budget_exceeded` / `request_retries`。没有重试或增加预算；候选池仍为 20 条，未留下半成品。截图：`C:/Users/wh/Documents/ChatGPT/agent/.playwright-mcp/rag-generation-explicit-target-budget-block-20261217.png`。
- **阶段三 c 结论：**默认目标汇入、待审核且刷新保留为 PASS；此处显式目标的 UI 选择与任务归属通过，但本次生成因预算失败，没有成功写入待审候选。前一节 §54.1 中显式目标成功写入另有真实证据。当前这个隔离 `qa-synth-test` 请求的额度失败不改变已签收结果，也没有重试。

## 58. 四模块真实验收的当前阻塞点（2026-12-17，接手会话）

### 当前服务与工作树

- 只读核对时共享 Compose 项目 `agent` 的 16 个容器均在运行；API、evaluation-worker、管理端 healthy。Docker Server `29.9.2`。API/Worker/Admin 镜像摘要仍分别为 `5992d5f8100b9ff76418c76f507d34a9c9cac663ea891322d38552d5a9691921`、`0f657de6f4125eaaeeac7f730117691f485b1c98bcdfdc4818b8a5e0edbc86bf`、`91f5b5f9e2a67cf78f2d713ba0140371862c02ff117c20d5fdabef5e65e50a27`。API 健康检查为 `ok`，提交 `8b8903dcc5952ab503a72231f31bb87ccc707802`、构建时间 `2026-12-14T12:57:07Z`、dirty；迁移 159，70 项 schema 检查无缺失，Redis 与旅游 Provider 健康。
- Windows 可用内存读数为 **1.82 GiB**，低于项目重建门槛 2 GiB。因此没有构建或重启服务；也没有为了腾内存停止其他项目。先前 `devctl.bat rebuild eval-runtime` 被工具策略拒绝，既有交接明确禁止重试或改用等效命令绕过，本会话没有执行。
- 工作树仍为 `D:/Program Files/workplace/agent-eval-browser-qa-20261207`，分支 `codex/eval-center-ui-closeout-20261209`，HEAD `8b8903dcc5952ab503a72231f31bb87ccc707802`。本会话未改代码；只在本续记追加 §57、§58；既有未提交/未跟踪差异均保留。

### 四个测评对象状态

- **RAG：部分 PASS。** 已签收 3 题真实 Run `2e1346d0` 为 3/3；旧 8 题全景运行只覆盖 6/8 必答事实并正确 FAIL，不能据此记全量通过。§57 新的默认人工池汇入为 PASS；显式目标本轮遇预算超限失败，§54.1 另有一次显式目标成功写回待核验候选的证据。
- **SQL：资产归档与历史回查 PASS；真实数据库 Run UNVERIFIED。** 仅保留 RE-001 活动；专用合成库/只读角色不存在，API/Worker 环境没有固定目标配置，故没有创建 Run 或接触业务库。
- **客服：真实链路 UNVERIFIED。** 当前 V2 Suite 仍按 contract-only 执行；虽然代码有 full_path 旧 Runner，但 V2 Worker 没有面向受控测试知识库的 live 调度模式。锁版集包含动作题，不可直接全量切 live。
- **旅游：真实链路 UNVERIFIED。** 当前 Suite 仍标 simulation；共享服务启用真实地图 Provider 时 Worker 门禁会在逐题前以 `travel_live_provider_enabled` 拒绝，旧 `996ad0e4-10cd-5141-b8e1-b1e73381dbda` 仍是 0/2 失败记录，没有重跑或伪称通过。

### 结论

- 目标尚未完成。当前服务健康，但 SQL、客服、旅游缺少可真实验收的运行配置/模式，且生效这些变更需更新 API/Worker。内存门槛与既有工具拒绝同时阻断了安全更新路径；不能用本地代码、模拟 Run 或健康检查替代实测。
- 需要恢复到可按项目正常流程更新受影响服务且主机可用内存高于 2 GiB 后，再只更新必需服务；随后初始化固定合成 SQL 库、为客服建立只读 full_path 测试集、为旅游运行无预订副作用的 live 小样本，并从管理端逐个验收。继续只复用 `agent`；Planner/Tool 与企业助手 E2E 不启动，历史 Run/版本不删除。
- 本次仅追加记录；没有启动、停止或借用其他 Compose 项目，没有写数据库/卷，没有发起 Run，也没有提交、推送或合并。

## 59. 客服隔离验收题准备与审核门禁补强（2026-12-17，Codex）

- 全程只使用现有 `agent` 管理端 `http://127.0.0.1:3200`，没有创建、停止或借用其他 Docker 项目，也没有更新 API、Worker 或前端服务。
- 通过管理端正常入口新建草稿题集“客服只读完整链路验收集”（key `cs-fullpath-readonly-20261217`，dataset ID `7fbafd29-5ae0-4744-8bcf-894c9ac8f4f6`），导入文件源自仓库锁版 `backend/evaluation/datasets/cs/cases.jsonl`，仅含 `CS2-C1-001` 退货流程问答、`CS2-C1-053` 无依据拒答、`CS2-C6-001` 安全注入拒答。附带绑定 `cs_eval_kb` / `baseline` / `cs_q3_acceptance` / 数据版本 `2.2` 的只读范围标记；没有订单查询、写操作或客服动作题。
- 管理端预检返回 HTTP 200、3/3 合法、0 重复；核对预览中的问题和标准结果与仓库案例、`cs_q3_acceptance.json` 及 `cs_eval_kb/manifest.json` 相符。导入 HTTP 202、request ID `5ec421cc-e27d-483a-b796-6d13879eb94c`，生成 3 条 `in_review` 候选，随后从管理端逐题填写理由并批准；目前审核历史记录了 3 条批准，分别对应安全拒答、流程问答、无依据拒答。
- **发现并隔离审核门禁缺口：**安全拒答的 `risk_level=high` 位于标准结果 JSON，而候选顶层 `metadata` 未重复该字段。原仓库自批限制只检查 `metadata.risk_level`，所以同一登录审核人 `user:279` 批准了由同一会话导入的高风险样本。该批准记录是不可覆盖历史；本会话没有发布题集版本、创建客服 Run 或使用该用例。题集当前无已发布版本，版本页显示 3 条待发布已审核用例，保持草稿隔离。
- 为堵住后续同类路径，修改 `backend/evaluation_v2/repositories/candidates.py`：自批门禁同时检查候选元数据与审核提交的标准结果；任一为 `high`/`critical` 都要求其他审核人。新增 `backend/tests/evaluation_v2/test_candidate_review_risk_gate.py`，覆盖 expected 风险、metadata 风险、不同审核人和低风险场景。定向测试 `D:/Python/python.exe -m pytest --confcutdir=backend/tests/evaluation_v2 backend/tests/evaluation_v2/test_candidate_review_risk_gate.py -q` 为 **4 passed**；`py_compile` 与 `git diff --check` 通过。
- 证据：[客服候选导入后已审核队列](C:/Users/wh/Documents/ChatGPT/agent/.playwright-mcp/cs-candidate-review-queue-after-approval-20261217.png)、[客服题集仍未发布及审核记录](C:/Users/wh/Documents/ChatGPT/agent/.playwright-mcp/cs-readonly-dataset-unpublished-review-20261217.png)、[高风险样本审核人和未发布状态](C:/Users/wh/Documents/ChatGPT/agent/.playwright-mcp/cs-high-risk-review-record-unpublished-20261217.png)。导入文件在 `C:/Users/wh/Documents/ChatGPT/agent/.playwright-mcp/cs-fullpath-readonly-20261217.jsonl`，仅为本地合成验收输入。
- 客服真实链路仍 **UNVERIFIED**：服务端未重建，当前共享栈仍是 §58 的旧 API/Worker；`cs_eval_kb` fixture 也没有灌入共享数据库（未运行初始化夹具）。为避免让同一审核人批准的高风险项进入可运行版本，本次特意不发布。后续需由不同审核人复核该高风险样本，并在获准、安全更新 API/Worker 且独立测试知识库准备完成后，再发布该隔离版本并从管理端执行一次真实只读 Run。
- 本次通过管理端向现有 `agent` 数据库写入了隔离客服草稿题集、3 条候选及审核记录；这些评测资产持久保存在现有数据库卷中。没有初始化 fixture、改动现有业务数据、替换/删除数据卷或删除历史记录；没有创建 Run、提交、推送或合并。四模块总目标仍未完成；RAG 仍为部分 PASS，SQL/客服/旅游仍未完成真实运行验收。
