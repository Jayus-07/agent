# EVAL-008/009 桌面真浏览器复验 Runbook（等待放行）

> 本文件是隔离合成数据准备与放行后的操作脚本。真实浏览器操作须等吴浩明确放行；
> 放行前不启动任何服务、不写任何数据库。所有检查 SQL 均为只读、参数化。

> **2026-12-22 合并说明**：本批已随 #633 合入；随后合入的 #634（评测中心重新设计）重写了
> `RunsTab`、`RunHistoryDetail`、`EvaluationCenter`，合并时这三个组件以 #634 为准——本批的
> 「一页发起评测」卡片及其前端测试（`LaunchOnePage.test.tsx`、`launchTargets.ts`）不再保留。
> 后端 `/v2/launch`、`/v2/launch-options`、`evaluationService.createV2Launch` 与
> `backend/tests/evaluation_v2/test_launch_one_page.py` 保留并继续通过。下文涉及一页发起卡片的
> 浏览器步骤已不适用，需按新的发起页重写后再复验。

## 0. 冻结状态（2026-12-08）

- 工作树：`D:/Program Files/workplace/agent-eval-launch-batch1-20261208`
- 分支/基线：`feat/eval-center-launch-batch1-20261208` @ `8b8903d`（= origin/main）
- 改动全集：10 tracked（+624/-3）+ 3 untracked = 13 文件；另一候选（agent-eval-browser-qa-20261207）零混入、四个重叠前端文件不合并不覆盖
- 定向回归：后端 206 passed；前端 evaluation 全目录 73 passed；tsc 0 错

## 1. 数据前置（隔离合成环境，放行前由数据方准备并只读核验）

| # | 前置 | 只读核验（psql，参数化占位） |
|---|---|---|
| D1 | 合成 SQL 题集已发布版本 `1.0.3`（EVAL-009 唯一可用题集） | `SELECT version, status FROM evaluation_v2.eval_dataset_versions WHERE dataset_version_id = :'dv';` → 恰 1 行且 `published` |
| D2 | D1 存在兼容已发布方案（EVAL-009 要求"不额外发布资产"，否则停在提交前） | `SELECT sv.version FROM evaluation_v2.eval_suite_versions sv JOIN evaluation_v2.eval_suites s ON s.suite_id = sv.suite_id WHERE sv.dataset_version_id = :'dv' AND sv.status='published' AND s.status='active' AND s.module='sql';` → ≥1 行 |
| D3 | rag.qa 现网 v2、sql.generator 现网 v4（EVAL-008 切换场景） | prompts 发布记录按现有治理页核对 |
| D4 | 一个"无匹配对象"（如 travel 无已发布版本）用于空态 | `launch-options?module=travel` 返回 `items: []` |
| D5 | 操作者为获准超管（不自行改角色） | 由吴浩确认账号 |

注：D2 不满足时 EVAL-009 不得继续——确认单会明示"系统将绑定默认方案（新增方案资产）"，此时按任务单停在提交前，先补方案再复验。

## 2. EVAL-008（P0，1440×900、100%）

1. 评测中心 → 运行评测 → 发起评测；一页发起卡：选「SQL 数据查询」→ 仅列 `1.0.3`；方式区显示「离线规则校验（不调用模型…不是模型生成质量评分）」+「留痕（INVALID=非质量评测）」；无方式下拉。
2. 选 `SQL 合成题集 · v1.0.3 · 15 题` → 生成确认单：核对对象/题集版本/方式/方案（应显示"复用…不新增任何资产"）/未发送状态（无任何请求）。
3. 切「RAG 检索问答」→ 题集版本清空、确认单收起；方式下拉默认「离线（不启用在线判分）」；调用说明含本地嵌入/重排、生成模型、在线判分、不会自动切换或回退在线；知识库输入出现。
4. 切回「SQL 数据查询」→ 版本仍为空、知识库不残留。
5. Prompt 发布门禁卡：选 `sql.generator` → 填 4 → 确认口径 `sql_canonical`；切 `rag.qa` → 版本输入必须为空（本轮修复 A 的回归点）且口径切 `desktop_upload_smoke`；切回 `sql.generator` 版本仍空。
6. travel 对象 → 空态文案（该对象暂无兼容的已发布题集版本…）；刷新整页 → 无新增运行。
7. **不该出现**：草稿/未发布版本出现在选择器；跨域题集；任何残留选项；SQL 区出现"在线"字样或质量分暗示；原始日志、敏感值、无权限入口；未确认前任何 POST（网络面板核验）。

## 3. EVAL-009（P1，仅合成 SQL v1.0.3，原因"验收离线规则"）

1. 前置 D2 已核实（复用方案存在）；发起原因填「验收离线规则」→ 确认单显示该原因 + "复用…不新增任何资产"。
2. 确认前取消 → 无任何新增（运行数不变，网络无 POST）。
3. 重新生成确认单 → **双击确认发起** → 仅 1 条运行；页面直达详情，`?tab=runs&run=<id>`；刷新仅只读恢复同号详情。
4. 三方对账：页面 run_id = `POST /evaluation/v2/launch` 响应 = 数据库 `evaluation_v2.eval_runs`（request_id 与快照 note="验收离线规则"、source=`eval-center-launch`、module=sql、evaluation_mode=offline、execution_semantics=contract_only）。
5. 模式核对：实际路径=离线规则校验；不调用模型（无 eval_gen/embedding 出站——SQL runner live=False）；工作器 Trace 不适用（契约运行留痕以 audit + run 记录为准，业务 Trace 标不适用）。
6. 丢回执（仅在可控条件且吴浩同意时测）：断网回包后先查权威运行记录（按 request_id），结果未知不重发。
7. **不该出现**：第二条运行记录；重复 POST；自动重发；新增方案/评分器/数据集资产（audit 无 launch-default-binding 之外的 suite/evaluator 写入）；在线模式字段。

## 4. 放行前置条件（当前卡点）

- [ ] 吴浩明确放行真实浏览器操作
- [ ] Docker 单槽（EVAL-001 的 8b8903d 基线）让渡或另批授权本候选重建（`devctl.bat rebuild`）
- [ ] 隔离合成数据 D1–D4 就绪并只读核验通过
- [ ] 获准超管账号（不自行改角色/授权）

## 5. 门禁核验实录（2026-12-08 17:45–17:47，全部只读）

| 门禁 | 结论 | 证据 |
|---|---|---|
| runbook + 脱敏 | ✓ | 本文件在位；`test_launch_rejects_sensitive_note` 现场 1 passed |
| 候选口径 | ✓ | 13 代码/测试文件（tracked 10 +624/-3、untracked 3）+ 本文档；当轮 8 文件 = RunsTab.tsx、schemas.py、runs.py、repositories/datasets.py、evaluation.ts、LaunchOnePage.test.tsx、test_launch_one_page.py、本文档（tracked +585/-2→+624/-3） |
| 另一候选零混入 | ✓ | 特征标识 grep=0；参考树 35 条 @8b8903d 原样 |
| EVAL-001 保全 | ✓ | 双快照 17:45:33 / 17:46:55 完全一致：旧共享栈 `agent` 13 容器 Up 5 days、单槽 `agent-acc-8b89` 7 容器 Up ~1h，无重启无重建 |
| 候选服务路径 | △ 待交接 | 隔离栈 compose（D:/tmp/agent-acc-8b89/）用 GHCR 按摘要预构建镜像，非工作树构建；交接后最短路径 = 仅在 `agent-acc-8b89` 项目内以本候选构建镜像重建该隔离栈（共享 `agent` 13 容器不动），或统筹改派镜像摘要 |
| 同版前后端 | ✗ 未证 | 未启动；放行后用三证据法：openapi.json 含 `/evaluation/v2/launch`、前端 bundle 含「一页发起评测」、run 快照 `source=eval-center-launch` |
| 隔离库 | △ 部分成立 | `agent-acc-8b89-postgres-1` 真隔离（postgres 未发布宿主，仅容器网 5432）；schema evaluation_v2 存在但 **0 条题集版本** |
| 获准超管会话 | ✗ 缺 | 由吴浩放行时提供，不自行改角色 |
| 合成 SQL v1.0.3 | ✗ **实测不存在** | 共享栈库仅 cs/rag v1.0.0 共 4 条已发布版本；两库按 `version='1.0.3'` 全状态查询均 0 行 |

**数据最短安全补法（交接后在隔离库执行，绝不碰共享栈库 5433）**：用候选自身治理链路（导入→审核→发布）在 `agent-acc-8b89-postgres-1` 重建合成 SQL v1.0.3 并发布（fixture 参考只读来源 agent-eval-browser-qa-20261207 的 E04-SYNTHETIC-FIXTURE-20261207.md），再经一次 launch 绑定默认方案资产（此步属准备，不属 EVAL-009 计数）；随后用本文件 §1 D1/D2 只读 SQL 复核，才开始 EVAL-009。

## 6. 启动前置实录（2026-12-08 18:30–18:37）——资源门禁不过，已停在启动前

- 保全与回退已备妥并核验：基线 compose 指纹 `02c2e657c88dea1e0e0f9653…`（未改动）、目录含 `.env`（凭据插值源，未读未复制）、6 个 `agent-acc-8b89_*` 卷在位、ghcr 基线镜像在位、`config --services` 可解析（8 服务）；回退命令 = `docker compose -p agent-acc-8b89 -f D:/tmp/agent-acc-8b89/docker-compose.yml up -d`（卷随 down(无 -v) 保留）。
- 候选栈方案已备妥：`D:/tmp/eval-acc-b1/docker-compose.override.yml`（仅换 3 个 image 为本候选本地制品，**零凭据字面量**），合并配置 `config --services` 可解析；卷/网络均为项目作用域，`-p eval-acc-b1` 自动全新隔离，不会挂旧数据卷；db-migrate 服务会在空隔离库自动执行 `scripts/init_db.py`（schema 初始化属栈自身启动行为）。
- **资源门禁实测不过**：启动前宿主空闲内存 701MB；基线栈实际占用 ~645MiB（app 362.5 + pg 82.6 + frontend 127.8 + apisix 58.4 + 3 redis ~13），down 后预计 ~1.35GB，仍低于 2GB 门槛；且 WSL2 内存归还宿主有滞后，候选栈启动峰值（init_db + uvicorn，上限 768MiB）在该水位有 OOM 风险，会波及受保护共享栈。→ **未执行 down、未启动**。
- 原样快照 18:36:51：两栈 20 容器与 17:46 快照一致（共享 13 容器 Up 5 days、acc-8b89 7 容器 Up 2 hours healthy）。
- **最短补法**：① 统筹在共享栈低载窗口执行替换（先 down 释放后再核 ≥2GB 才 up）；或 ② 临时调高 Docker Desktop WSL2 内存配额后重测；或 ③ 明示可临时停止的其他本机负载。启动后入口 = `http://127.0.0.1:13200`（管理端，经 apisix 19080 → app 18000）；同版三证据命令已备（镜像 ID / openapi.json 含 `/evaluation/v2/launch` / 前端含「一页发起评测」）。
