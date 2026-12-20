# 客服候选发布输入清单（本机报告）

日期：2026-12-07
工作树：`codex/cs-unified-acceptance-20261207`
候选基线：`8b8903dcc5952ab503a72231f31bb87ccc707802`
状态：清单与部分离线回归已完成；没有提交、推送、构建镜像、部署或访问服务器。

## 候选运行时代码

| 镜像 | 应纳入的源文件 | 影响范围 |
| --- | --- | --- |
| `backend` | `backend/config/customer_service.py`、`backend/customer_service/handoff/dispatch/reaper.py`、`scripts/init_db.py`、`scripts/ensure_dbs.py` | 客服超时摘要调度，以及只读授权迁移按配置库名安全定位、大小写保持和校验和一致性。没有改历史 SQL 迁移文件。 |
| `frontend` | `frontend/src/cs2/ConfirmCard.tsx`、`frontend/src/cs2/CustomerAnswerMarkdown.tsx`、`frontend/src/cs2/CustomerServicePage.tsx` | 客户客服回答和确认卡的展示与交互。 |
| `cs` | `frontend-cs/src/app/cs/refunds/page.tsx`、`frontend-cs/src/cs2/ConversationsAdminPage.tsx`、`frontend-cs/src/cs2/TicketsAdminPage.tsx`、`frontend-cs/src/cs2/WorkstationShell.tsx`、`frontend-cs/src/cs2/nav.ts` | 坐席/主管退款页面、会话与工单页面、工作台导航和角色入口。 |

本候选没有修改 `frontend-admin/`，因此产品代码改动不影响 `admin` 镜像。正式主线发布工作流会为同一提交产出四镜像清单；这不代表本地未提交候选已经进入四镜像。

## 应随候选保留的测试

| 层 | 路径 | 本轮处理 |
| --- | --- | --- |
| 后端单测 | `backend/tests/customer_service/test_business_service_mock_flow.py`、`backend/tests/customer_service/test_reporter_facts.py`、`backend/tests/customer_service/test_timeout_ticket_summary_jobs.py`、`backend/tests/test_startup_validation.py` | 已有测试文件的本地修改。当前实际执行其中 6 项数据库初始化回归及超时摘要维护文件 7 项。 |
| 客户窗口单测 | `frontend/src/cs2/customer-service-page.test.tsx` | 有本地改动；未运行，缺少 `frontend/node_modules`。 |
| 坐席/主管单测 | `frontend-cs/src/app/cs/dashboard/page.test.tsx`、`frontend-cs/src/app/cs/refunds/page.test.tsx`、`frontend-cs/src/cs2/conversations-admin.test.tsx`、`frontend-cs/src/cs2/nav.test.ts`、`frontend-cs/src/cs2/workspace/use-agent-socket.test.tsx`、`frontend-cs/src/cs2/workspace/workbench-page.test.tsx`、`frontend-cs/src/cs2/workstation-shell.test.tsx`、`frontend-cs/src/cs2/tickets-admin-page.test.tsx` | 有本地改动或新文件；未运行，缺少 `frontend-cs/node_modules`。 |
| 隔离数据库集成测试 | `backend/tests/customer_service/test_timeout_ticket_maintenance_real_pg.py` | 新增但未验证；仅应在获准的独立 PostgreSQL 环境运行。本轮不连接数据库、Docker 或服务。 |

## 仅报告用途，不进运行镜像

- `docs/tasks/cs-dispatch-timeout-ticket/PROGRESS.md`：任务证据记录。
- `docs/tasks/cs-dispatch-timeout-ticket/RELEASE-SPLIT-20261207.md`：发布范围拆分记录。
- 本文件 `docs/tasks/cs-dispatch-timeout-ticket/RELEASE-INPUT-20261207.md`：本机发布输入清单。

以上文档是否随代码 PR 一并提交需在正常审阅时决定；它们不属于应用镜像构建输入。没有为本报告改动产品代码。

## 明确排除但保留的未跟踪验收产物

本候选清单不纳入 `部署/cs-acceptance/` 下这 13 个未跟踪文件；它们保留在工作树，不能误删、混入应用候选或据此声称已部署：

- `部署/cs-acceptance/API-ONLY.md`
- `部署/cs-acceptance/api-only-profile.example.json`
- `部署/cs-acceptance/api_only_preflight.py`
- `部署/cs-acceptance/api_only_runtime_preflight.py`
- `部署/cs-acceptance/api_only_smoke.py`
- `部署/cs-acceptance/create_api_only_conversation.py`
- `部署/cs-acceptance/docker-compose.acceptance.yml`
- `部署/cs-acceptance/docker-compose.api-only.yml`
- `部署/cs-acceptance/render_api_only_gateway.py`
- `部署/cs-acceptance/test_api_only_conversation.py`
- `部署/cs-acceptance/test_api_only_preflight.py`
- `部署/cs-acceptance/test_api_only_runtime_preflight.py`
- `部署/cs-acceptance/test_api_only_smoke.py`

`test_timeout_ticket_maintenance_real_pg.py` 是业务集成回归，不属于上述部署验收工具排除项；其代码应保留，但尚不能以离线测试代替真实 PostgreSQL 证据。

## 本轮实际运行的离线验证

执行环境：`D:\Python\python.exe`，设置 `PYTHON_DOTENV_DISABLED=1`；pytest 使用 `--noconftest --no-cov -p no:cacheprovider`，避免项目全局 pytest 收尾钩子连接共享数据库。未安装依赖、未读取 `.env` 或配置值。

1. 初始化和授权迁移边界：

   ```powershell
   D:\Python\python.exe -m pytest --noconftest --no-cov -p no:cacheprovider -q backend/tests/test_startup_validation.py -k "readonly_role_migration_targets_validated_business_database or database_initializers_reject_invalid_business_name_before_connect or ensure_dbs_targets_configured_database_for_readonly_migration or ensure_dbs_applies_password_revocation_after_004 or heal_missing_readonly_role_respects_tracking_table_gate or pending_readonly_migrations_uses_configured_database_checksum"
   ```

   结果：`6 passed, 59 deselected`。这些用例检查默认 SQL 不变、自定义库名、非法名拒绝、迁移执行/恢复和校验和目标；连接及迁移执行由测试替身承接，没有真实数据库连接。

2. 超时摘要维护：

   ```powershell
   D:\Python\python.exe -m pytest --noconftest --no-cov -p no:cacheprovider -q backend/tests/customer_service/test_timeout_ticket_summary_jobs.py
   ```

   结果：`7 passed`。该文件使用内存替身验证摘要重试、并发领取、开关关闭和不覆盖坐席编辑等；没有调用真实模型或数据库。

本轮合计实际运行 `13 passed`。这是离线单测证据，不是超时关单的真实 PostgreSQL T2、浏览器实机、服务器或生产验收。

## 构建、回退与待验边界

- GitHub `main` 与候选 `HEAD` 都是 `8b8903dcc5952ab503a72231f31bb87ccc707802`；本候选实际改动仍在工作树中，尚无包含这些改动的提交 SHA。历史发布 run `47549055304` 为该基线生成了四镜像清单，但后续部署 run `47549228319` 在 runner 预检失败，部署步骤跳过。它是基线制品记录，不是本候选制品，也不是已确认的服务器回退版本。
- 当前可走的发布准备顺序：在独立干净候选中仅纳入上表源文件与测试；保持验收工具和本机报告排除；完成对应前后端定向测试；随后通过正常 PR/审批取得干净 SHA 和同 SHA 四镜像 digest 清单。此报告没有执行这些发布动作。
- 任何未来服务器操作前，还需要由获准的只读证据记录服务器当前运行 revision 与镜像 digest，确认可回退基线；现有部署 run 失败，不能把该 run 的目标 SHA 当作服务器当前版本。
- `frontend` 与 `frontend-cs` 均无本地 `node_modules`，所以本轮没有运行 Vitest 或 TypeScript 检查；没有联网安装依赖。真实 PostgreSQL 集成测试、WebSocket 投递、三角色浏览器整页和服务器版本仍未验。
- 当前候选仍未提交；没有改动或清理其他工作树、Docker 容器、数据库或服务器。

## 2026-12-08 回复恢复复核后的当前候选清单

本节和同目录 SHA-256 JSON 是当前统一候选的准确信息，覆盖并更新上面 12 月 7 日的阶段性文件数量。候选仍基于 `8b8903dcc5952ab503a72231f31bb87ccc707802`，工作树改动尚未提交，因此文件摘要不是发布版本号，也不代表镜像已构建。

- `RELEASE-INPUT-20261207.sha256.json` 现列出 app 后端运行文件 11 个、客户前端运行文件 3 个、坐席/主管前端运行文件 8 个；另列 23 个相关测试文件。清单包含本工作树所有产品代码改动、6 个未跟踪测试和 1 个未跟踪前端运行文件；没有把 `部署/cs-acceptance/` 验收工具、环境文件、账号资料或生成产物纳入摘要。
- 独立本机核对命令：`D:\Python\python.exe scripts/verify_cs_release_input.py`。2026-12-08 结果：`PASS: groups=3 runtime=22 tests=23 untracked_tests=6 base=8b8903dc manifest_sha256=6a217f8201a9b91c0be9c53845632b1b861fecf93cc004fcb75b214bccc9aee3`。此命令只读 Git 和列明文件字节，不联网、不连接数据库或 Docker；它只证明文件范围和摘要一致。
- 本轮 `backend/sql/` 与 `backend/alembic/` 没有迁移文件差异；没有新增迁移。`scripts/init_db.py`、`scripts/ensure_dbs.py` 仍属于后端候选输入，需要和后端镜像、初始化/迁移执行版本保持同一个代码提交，并在独立测试库核对 migration 台账。
- 三角色整页验收使用客户前端 `/customer-service`，坐席与主管客服工作台 `/cs/workspace`、会话 `/cs/conversations`、工单 `/cs/tickets` 和退款审核 `/cs/refunds`。完整发布清单应由正式流程产出同一个提交 SHA 下的 `backend`、`frontend`、`admin`、`cs` 四个不可变镜像 digest；即使 `admin` 本轮没有产品代码差异，也不得从另一提交拼镜像。API-only profile 不启动前端，其 app、`cs-dispatcher`、`maintenance-worker`、`beat`、`db-migrate` 必须使用同一个 backend digest；APISIX 配置源 SHA 与代码提交一致，PostgreSQL、Redis、PgBouncer 使用独立固定 digest。
- 现有 API-only 启动命令见 `部署/cs-acceptance/API-ONLY.md`，步骤是静态预检、Compose 配置检查、拉取指定镜像、启动隔离数据服务、执行同版 `db-migrate`、启动固定服务列表，再做只读运行态预检。本轮仅阅读，未执行。该文档要求以项目名限定隔离栈并保留数据库卷；没有发现可直接把旧服务切换到候选的回退命令。停止本批 project 只是清理/停测步骤，不等于回滚到已证实的版本。实际启动前仍须由只读版本与 digest 证据确认回退镜像、兼容迁移和隔离资源。
- API-only profile 不提供客服页面或真实浏览器 WebSocket 验收；当前未核实可用的测试 HTTPS/WSS 入口。历史只读记录中的服务器也没有候选镜像，且资源预算低于该验收 profile 门槛；本轮没有重新连接服务器核对这些旧记录。

### 回复结果与页面恢复边界

- 后端状态接口按 tenant、actor 和 client key 查询；查询 SQL 过滤 `expires_at` 已过期行，路由将没有可见记录统一返回 404。已有坐席回复终态写入没有填写 `expires_at`，所以新回复通常不会被该 TTL 清理；若旧记录已过期、根本未写入或当前身份不匹配，现有接口不能区分。
- 前端把网络错误、503、404、`running` 和不确定终态都保留为“无法确认”，只提供重新查询；它不自动重发。对该会话的发送区会持续锁住，直到权威状态能确认成功或失败。这个保护可能长期存在，是避免重复发客户消息的选择；当前缺少安全的“记录已过期但原消息是否提交”的权威查询/人工解除流程，列为服务器验收与产品待补项。
- 状态按会话 ID 分开存放。核对时还发现另一个跨会话锁：原 `sendingReply` 是整页共用布尔值，若 q1 发消息请求一直未回，q2 输入区也会被禁用。本轮已在 `WorkbenchPage.tsx` 将发送中状态改为按会话记录，重复发送仍只阻止同一会话。C06 模拟状态查询 503 后处理 q2；C07 模拟 q1 的 POST 延迟未返回时处理 q2，随后再完成 q1；两个场景都要求保留 q1 原操作键且不把 q1 正文带到 q2。测试源已加入摘要，但因 `frontend-cs/node_modules` 不存在且本轮不安装依赖，Vitest 未运行；结果为 `UNVERIFIED`，不能声称页面行为已经通过。
- 404 路径已有前端用例模拟状态仍不确定并验证禁止重发；后端 7 项状态契约离线测试此前通过，覆盖操作者/租户过滤、响应白名单及成功/失败/不确定/运行中映射。当前这一轮没有连接真实 PostgreSQL，也没有复跑这些测试。真实账本 TTL 到期的页面与服务端行为、WebSocket、刷新后的真实历史/Trace 对账均未实测。
- 前端依赖缺失；本轮未运行 Vitest、TypeScript 或浏览器。已有 12 月 7 日的前端测试记录只适用于当时的候选内容，不覆盖本轮的回复恢复代码与 C06 新用例。新清单的 SHA 核验通过，不可替代测试、构建或三角色整页验收。
