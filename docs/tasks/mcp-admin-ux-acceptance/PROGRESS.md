# 验收进度

- 日期：2026-12-06
- 工作树：`C:\Users\wh\.codex\worktrees\mcp-admin-ux-acceptance\agent`
- 分支：`codex/mcp-admin-ux-acceptance`
- 基线 HEAD：`8b8903dcc5952ab503a72231f31bb87ccc707802`
本轮仍在该基线之上未提交；未推送、合并或部署。

## 页面和角色矩阵

| 页面 / 角色 | 要做什么 | 该出现 | 不该出现 | 发现（修前） | 修复与修后 | 证据 | 环境 | 剩余阻塞 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 连接中心 `/mcp` / 管理员 | 从侧栏「能力治理 → Tool 与 MCP → 连接中心」创建连接、测试、发现工具、刷新状态 | 连接名、传输类型、健康状态、最近检查、发现数量；凭据只显示状态/掩码 | 凭据明文、失败却显示健康、没有后续操作提示 | 空态和新建表单清楚；创建 `ux-synthetic-kb` 后显示已连接，首次测试为 14ms/0 个工具；发现后工具数为 1。未发现稳定可复现的连接页缺陷 | 本页无产品代码修改；修后重新打开页面并确认连接健康、工具数与最近检查仍可见 | 修前：`before-01-connections-empty.png`、`before-02-create-form.png`、`before-04-connection-tested.png`；修后：`after-05-connection-healthy.png` | 本地 Next.js 页面 + 回环地址合成 API；没有真实 MCP、数据库或 APISIX | 真实上游连接失败、凭据掩码和健康状态写库仍未用隔离后端验证 |
| Tool 治理审核 / 管理员 | 从侧栏进入「Tool 治理」，查看发现工具并审核 | 工具用途、来源、状态、审核动作；批准后可进入授权 | 待审核时可执行新增授权，或文案与动作互相矛盾 | 待审核工具的「主助手 / 客服」授权按钮可点，但服务端会拒绝；旁边仍写着“仅已生效工具可授权” | 待审核或未批准时禁用新增授权，并解释“审核并生效后才能新增授权”；已有授权仍保留撤销动作。批准后页面显示已生效 | 修前：`before-05-tool-pending.png`；修后：`after-01-pending-grant-disabled.png`、`after-07-agent-grant.png` | 本地合成 API 与隔离管理员浏览器；按钮状态由真实页面快照检查 | 审核/授权持久化、授权拒绝的线上反馈尚未验证 |
| Tool 治理授权 / 管理员 | 给主助手授权，并能看清授权目标 | 目标产品、授权状态和变更结果；待审核前不可新增 | 模糊的授权对象、看似成功但服务端会拒绝 | 待审核状态可点授权；按钮与提示不一致 | 未批准时禁用新增，批准后授权主助手；刷新页面后合成工具仍显示已生效，执行策略页标记“主助手（已授权）” | 修前：`before-08-policy-pending.png`；修后：`after-01-pending-grant-disabled.png`、`after-07-agent-grant.png` | 本地模拟服务进程内数据；不是数据库重启/多实例持久化证明 | 仍须在隔离后端确认 Agent 授权真实落库及刷新/重启后的持续性 |
| Tool 调试 / 管理员 | 执行只读测试；成功后查看结果，失败后知道原因、下一步并跳转 Trace | 成功/失败状态、耗时、错误类别、下一步建议、可点击 Trace；原始返回按需展开 | 只给泛化错误或原始 JSON；重复点击发出重复请求；无 Trace 时误导用户去找 Trace | 超时只显示消息和原始 JSON，没有 `trace_id`、修复建议或 Trace 入口。真实浏览器双击曾发出两次测试请求 | 后端测试调用复用正式 Trace Collector，响应返回 `trace_id`；前端按错误码显示下一步，无 Trace 的未知错误改为检查连接、授权和参数；原始响应折叠。成功、降级和失败结果统一在状态区提供 Trace 入口；HTTP 500 有 Trace 编号时也能跳转。新增同步互斥后，真实浏览器快速双击只发出 1 个请求 | 修前：`before-11-debug-failed.png`；修后失败：`after-02-debug-failed-trace.png`；键盘与窄屏成功：`after-04-narrow-tool-success.png`；成功/降级 Trace 入口由本轮前端定向测试断言，未另拍浏览器截图 | 页面链路走本机合成 API；Trace 契约另由后端定向测试覆盖。模拟器返回固定合成 Trace ID | 未用真实隔离 Trace 存储确认从线上 API 返回的 ID 可查；通用错误分类的完整覆盖仍需真实后端复核 |
| Trace 详情 `/observability/traces/{id}` / 管理员 | 从失败反馈打开 Trace，定位错误步骤 | 错误码/错误类别、Span、耗时和可用的脱敏摘要 | 失败链接到不存在的页面或泄露请求凭据 | 修前测试调用没有 Trace ID，无法从失败页继续排障；展开侧栏时 390px 视口内容横向溢出 | 修后点击链接能打开本地合成 Trace 详情，展示 `UPSTREAM_TIMEOUT`、错误类别和一条工具 Span；小于 768px 时侧栏自动变为 56px 图标栏，展开按钮仍可见；视口从 1280px 缩至 390px 会自动收起，文档宽度 386px、无横向溢出 | 修后：`after-02-debug-failed-trace.png`、`after-03c-trace-narrow-auto-collapsed.png` | 合成 Trace API；非真实后端 Trace 数据 | 真实 Trace 存储、资源授权与租户隔离尚未验证 |
| 管理端全局守卫 / 查看者 | 直接访问 `/mcp` | 清楚说明 403 和需要的平台角色 | MCP 页面内容、管理写按钮或 MCP API 调用 | 查看者访问即被拦截，无需产品修复 | 未改动；修后再核对时仍显示“无管理端访问权限”，该浏览器上下文的 MCP API 请求数为 0 | 修前：`before-12-viewer-denied.png`；修后：`after-06-viewer-denied.png` | 独立浏览器上下文，虚构只读账号；不是企业统一登录系统 | 线上 IdP 与后端角色/租户权限未做验收 |

## 菜单入口与实际操作链

- 侧栏入口位于「能力治理 → Tool 与 MCP」：连接中心 `/mcp`、Tool 治理 `/tools`。导航配置对这两个管理入口要求管理员；查看者直接输入路由时由 `AuthGate` 拒绝。源码：`frontend-admin/src/components/layout/navConfig.tsx`、`frontend-admin/src/components/AuthGate.tsx`。
- 本机真实页面操作链：管理员创建合成连接 → 健康测试成功 → 发现一个合成只读工具 → 在 Tool 治理审核 → 授权主助手 → 成功和超时两种测试调用 → 从超时结果打开 Trace。
- 刷新页面后连接、已生效状态和主助手授权仍显示。这里的“保留”只表示本地模拟 API 进程内状态未因页面刷新丢失，不代表进程重启、数据库持久化或多实例一致性。
- 查看者在独立上下文打开 `/mcp`，获得 403 页面；本次检查未发出 `/api/admin/mcp/*` 请求。
- 本地 Next.js 只监听 `127.0.0.1:3201`，合成 API 只监听 `127.0.0.1:3211`。没有启动容器，也没有连接真实数据库、APISIX、MCP 上游、公司登录系统、真实凭据或云端模型。
- 浏览器失败链接曾在点击工具报告中因导航等待超时而返回超时提示，但后续页面快照确认 URL 已进入 `/observability/traces/ab12cd340901`，详情成功加载；不把点击等待超时误记成路由失败。

## 修后截图与其他证据

所有截图仅包含虚构账号和合成数据，均已复制到本目录 `evidence/`：

- 连接页：`evidence/after-05-connection-healthy.png`
- 待审核授权按钮：`evidence/after-01-pending-grant-disabled.png`
- 已授权状态：`evidence/after-07-agent-grant.png`
- 失败建议和 Trace 链接：`evidence/after-02-debug-failed-trace.png`
- 窄屏工具成功：`evidence/after-04-narrow-tool-success.png`
- 窄屏 Trace 修前展开状态（记录横向溢出）：`evidence/after-03a-trace-narrow-expanded-nav.png`
- 窄屏 Trace 修前手动收起状态：`evidence/after-03b-trace-narrow-collapsed-nav.png`
- 窄屏 Trace 修后自动收起且保留导航入口：`evidence/after-03c-trace-narrow-auto-collapsed.png`
- 查看者 403：`evidence/after-06-viewer-denied.png`

修前截图见同目录下 `before-*.png`。浏览器网络记录显示修复前双击两次 POST；修复后同样双击只出现一次 POST。键盘从工具详情的「调试」页签按 Tab 到输入框和执行按钮，再按 Enter，成功结果可见。前端定向测试用未完成的 Promise 保持请求中，断言提交按钮处于禁用状态且重复点击只调用一次 API；也覆盖未知错误不依赖缺失的 Trace 给出建议。

## 定向验证

- PASS：`D:/Python/python.exe -m py_compile backend/app/api/routes/admin_mcp_subroutes/tool_routes.py backend/tests/api/test_admin_mcp_api.py`。
- PASS：`D:/Python/python.exe -m pytest backend/tests/api/test_admin_mcp_api.py -q --no-cov -k test_invoke_returns_finished_trace_id_without_copying_args_to_summary`：1 passed，27 deselected。测试启动钩子尝试连接本机 PostgreSQL `localhost:5432`，因无密码配置连接失败；本条 Trace 契约测试不依赖数据库，不能据此称数据库验收通过。
- PASS：在 `frontend-admin` 执行 `npx vitest run src/app/layout.test.tsx src/app/tools/page.test.tsx src/components/layout/SidebarUserMenu.test.tsx`：3 个文件、26 个测试通过。
- PASS：在 `frontend-admin` 执行 `npx tsc --noEmit`：覆盖 MCP 调试和窄屏侧栏改动，退出码 0。
- PASS（浏览器，本机合成）：创建连接、健康测试、发现、审核、授权、成功结果、超时结果、Trace 跳转、刷新、查看者拒绝、重复点击以及键盘操作。
- PASS（浏览器，本机合成，窄屏）：Trace 详情 390px 下侧栏自动收为 56px 图标栏，导航展开按钮仍可见；页面宽度 386px，无横向溢出。窗口扩至 1280px 时侧栏恢复 256px，重新缩窄后再次自动收起。
- 未验收：真实 APISIX/API、数据库、MCP 上游、OAuth/IdP、真实 Trace 存储、生产部署。

## Trace 补验：前端状态与同一 Trace 对账（本机合成）

本轮只补管理端测试调用的 Trace 契约，不重新跑整页浏览器链，不启容器、不连共享 PostgreSQL、不访问上游。测试用本机合成账号、工具和故障；Trace Collector 的持久化队列被替换为进程内捕获器，因此只验证记录内容和 ID 关联，不声称验证了 Trace 落库。

| 场景 | 预期和实测对账 | 归类 |
| --- | --- | --- |
| 未登录，治理执行前拒绝 | HTTP 403；不创建 Trace。定向测试断言 Trace start 未调用。 | 预期拒绝，不是漏记 |
| 产品能力授权拒绝 | 用 mock GovernanceRuntime 返回 `unauthorized`；HTTP 200，响应、Trace 记录使用同一 ID，Trace 汇总为 `rejected`。真实授权判定仍未联调。 | Trace 内预期拒绝，不冒充服务故障 |
| 业务失败 | 用 mock ToolResult 返回 `failed`；HTTP 200，同一 Trace 的最终状态为 `error`，记录错误码。 | 受控业务失败样例，不代表真实上游故障 |
| 首次连接失败、重试后恢复 | 适配器只在本地第一次抛合成 `connection reset`，随后成功；实际 `SafeToolExecutor` 执行两次。响应为 `success`，Trace 为 `success`，同一记录里保留 1 次重试、`attempt_start → attempt_failed → retry_scheduled → attempt_start → attempt_success` 阶段事件。异常原文和测试参数没有进入这条 Trace。 | 恢复成功，不误报最终失败 |
| 上游返回 `degraded` 结果封套 | 向路由注入归一化后的合成 `degraded` 封套；响应显示 `degraded` 和原因，Trace 汇总为 `degraded`。源码检查确认该封套形状可由结果校验器生成；未调用真实上游。 | 已修的状态误报 |
| 治理执行意外抛异常 | mock GovernanceRuntime 抛异常；仍返回 HTTP 500，安全错误详情带 `trace_id`，前端显示同一个合成 ID `a1b2c3d4e5f6` 的 Trace 链接。原始异常留在服务端堆栈日志，不放进响应。 | 已修的 Trace 编号丢失 |

测试钩子安全：静态核对发现父级 `backend/tests/conftest.py::pytest_sessionfinish` 会运行迁移残留清理与查询，可能连接并写 PostgreSQL。本轮 API 定向测试使用 `--confcutdir=backend/tests/api`，治理参数测试使用 `--confcutdir=backend/tests/tool_governance`，不加载该父级钩子；输出中没有 PostgreSQL 连接尝试。两组测试都使用合成依赖，没有数据库读写。

补充前端结果核对：成功、降级、失败响应只要包含 `trace_id`，统一显示同一个 Trace 详情入口；失败响应缺少编号时才显示无 Trace 提示。前端定向测试分别断言成功和降级入口，失败与 HTTP 500 的 Trace 入口也有覆盖。本次只跑自动化测试，没有重开浏览器，因此没有声称新增浏览器截图或实机页面验证。

- PASS：Trace/API 合成回归：`python -m pytest --confcutdir=backend/tests/api backend/tests/api/test_admin_mcp_api.py -q --no-cov -k test_test_invoke`，7 passed，26 deselected。
- PASS：GovernanceRuntime Trace 参数收口：`python -m pytest --confcutdir=backend/tests/tool_governance backend/tests/tool_governance/test_runtime.py -q --no-cov -k omit_arguments_from_trace_input`，1 passed，16 deselected。
- PASS：既有 SafeToolExecutor/Trace 契约：`python -m pytest --confcutdir=backend/tests/tool_runtime backend/tests/tool_runtime/test_tool_tracing.py -q --no-cov`，4 passed。
- PASS：管理端相关前端定向测试：3 files / 28 tests passed；`npx tsc --noEmit` 通过。Vite 显示配置加载器兼容性提示，不影响本次测试结果。
- PASS：后端改动 `py_compile`、`git diff --check`。
- 未验收：真实 `/api/admin/mcp`、APISIX、OAuth/IdP、真实 Trace 写入与读取时序、租户授权和生产环境。需要等独占隔离环境、同版本制品与专用测试账号；不能用本地 mock 替代。

## 新增浏览器补验：成功/失败响应与同 ID Trace（本机合成）

按后续要求重开本机管理页面，只走 `127.0.0.1:3201` 的 Next.js 页面/BFF 和 `127.0.0.1:3211` 的回环模拟 API。合成管理员、连接、工具、响应均为本地虚构数据；模拟器不访问填写的 `synthetic.example` 地址。

验收时先发现成功 Trace 详情被页面误标为“执行错误”：成功记录的模拟数据把 `error` 填成了三个空字符串字段，而页面会把任何非空错误对象当成有错误。只将模拟器成功 Trace 改为 `error: {}`，没有改产品代码；重启模拟器后重新通过页面创建连接、发现、审核和授权，再执行两条路径。

| 场景 | 浏览器实测 | 脱敏核对 |
| --- | --- | --- |
| 成功 | 管理端显示“成功”、14ms，并提供 `ab12cd340902` Trace 链接；点击进入同 ID 详情，详情显示“成功”、合成回答和一条工具 Span | 原始响应保持折叠；结果摘要和 Trace 详情默认未包含测试参数或合成 Bearer 值；成功 Trace 不再显示错误框。调试页的测试参数输入框在调用后仍保留刚输入的 JSON（截图可见），它是可编辑输入框，不是结果/Trace 回显；调用后清空或收起输入框不在本轮修改范围 |
| 可控业务失败 | 管理端显示“失败”、10003ms、`UPSTREAM_TIMEOUT` 和下一步建议，并提供 `ab12cd340901` 链接；点击进入同 ID 详情，显示“业务失败”、错误类别 `timeout`、同一错误码和一条工具 Span | 原始响应保持折叠；结果摘要和 Trace 详情默认未包含测试参数或合成 Bearer 值。调试页的测试参数输入框在调用后仍保留刚输入的 JSON（截图可见）；调用后清空或收起输入框不在本轮修改范围 |

浏览器网络面板确认两条 `POST /api/admin/mcp/tools/901/test-invoke` 与各自 `GET /api/observability/traces/{id}` 均返回 HTTP 200。此处经过的是本地 BFF 到本地模拟器，不是 APISIX 或真实 Trace 存储。

- 成功结果和 Trace 入口：`evidence/after-08-success-trace-link.png`
- 成功 Trace 详情：`evidence/after-09-success-trace-detail.png`
- 失败结果和 Trace 入口：`evidence/after-10-failure-trace-link.png`
- 失败 Trace 详情：`evidence/after-11-failure-trace-detail.png`

本轮没有启动 Docker、共享数据库、APISIX、公司登录系统、真实 MCP 上游或云端模型。合成登录态已从浏览器会话清除；只停止了本轮 Next.js 和模拟 API 进程，复查本轮端口 `3201`、`3211` 均无监听。

## 当前状态与下一步

本轮同 ID Trace 跳转和状态核对通过（本地合成）。需要单独说明：成功/失败结果与 Trace 详情没有回显测试参数或认证值，但调试页在结果出现后仍保留输入框中的测试 JSON；若验收标准要求整页都不显示已输入参数，这一项目前不通过，需另做前端行为改动。本轮按范围只修了任务模拟器夹具，没有改前端。修正不代表真实后端缺陷已修复。此前的定向前后端测试、TypeScript 检查和 Python 编译证据仍见上文。本轮不提交、不推送、不部署；真实 APISIX/OAuth、租户授权、Trace 持久化与线上读取仍为 `UNVERIFIED`，需要隔离后端、同版本制品和专用测试身份才能继续验收。

## Trace 终态文案补验：成功、失败、降级（本机合成）

按后续验收要求，在同一管理端合成浏览器里补齐成功、超时失败和部分结果三种终态。Trace 详情使用同一个通用页面 `/observability/traces/{id}`；`InputOutputPanel` 只在该 Trace 页面使用。本次没有改 `runStatus` 的状态归类规则，只按现有状态与 `metadata.business_outcome` 选择标题和提示，避免改变其他业务域的状态含义。

改动后，成功显示中性的「① 业务结果」；失败显示「① 错误诊断 · 业务结果」，原红色错误诊断保留；`degraded` / `partial` 显示「① 部分结果 · 降级说明」，在琥珀色提示中明确返回不完整，并以琥珀色展示原因码、原因类别、降级阶段与重试次数。降级结果不再误用红色“错误信息”、失败步骤和失败评测入口。测试参数输入框按要求仍保留可编辑，以便修改后重试；调用参数没有写入结果摘要或 Trace 详情，原始返回仍保持折叠。

| 场景 | 浏览器实测 | 页面与数据核对 |
| --- | --- | --- |
| 成功 | 管理端测试调用显示「成功」并链接到 `ab12cd340902`；打开该链接后同 ID Trace 显示「成功」 | Trace 标题为「① 业务结果」，出现合成业务回答及工具 Span；没有旧的“错在哪”标题、错误诊断框或 `synthetic-success` 输入值 |
| 可控超时失败 | 测试调用显示「失败」、`UPSTREAM_TIMEOUT`、下一步建议并链接到 `ab12cd340901`；打开该链接后同 ID Trace 显示「业务失败」 | 标题为「① 错误诊断 · 业务结果」，红色错误诊断和错误码保留；未显示中性成功标题或 `synthetic-timeout` 输入值 |
| 降级后返回部分结果 | 测试调用显示「部分成功」、`RERANK_UNAVAILABLE` 并链接到 `ab12cd340903`；打开该链接后同 ID Trace 标记「降级完成」 | 标题为「① 部分结果 · 降级说明」；琥珀色提示说清结果不完整，显示原因码与“降级阶段：rerank · 重试 1 次”；没有红色失败卡、失败步骤或失败评测入口，也没有 `synthetic-degraded` 输入值 |

本轮浏览器截图均为本地合成数据，位于 `evidence/`：

- `after-12-success-neutral-result.png`：成功调用结果与 Trace 入口。
- `after-13-success-neutral-trace.png`：成功 Trace 详情。
- `after-14-failure-diagnostics.png`：超时失败、原因和下一步建议。
- `after-15-failure-trace-diagnostics.png`：失败 Trace 的错误诊断。
- `after-16-degraded-partial-result.png`：降级调用返回部分结果。
- `after-17-degraded-partial-trace.png`：降级 Trace 的部分结果说明、原因与阶段信息。

定向回归覆盖成功、失败、`degraded` 和 `partial` 两种部分结果状态，并检查相应的标题、诊断颜色、原因字段和失败入口显隐。验证结果：Trace 页面 Vitest 11 项通过；`npx tsc --noEmit` 通过；模拟器 `node --check` 通过；`git diff --check` 通过。浏览器调用经过本机 Next.js/BFF 和 `127.0.0.1:3211` 合成 API，不是 APISIX、真实 OAuth、数据库或持久化 Trace 验收。测试参数编辑器有意保留输入值，避免破坏“可修改后重试”行为；输入没有出现在输出区或 Trace 页面中。

本轮没有启动 Docker、共享数据库、真实 MCP 上游或云模型，没有使用真实账号、凭据或生产配置，也没有提交、推送或部署。真实网关、OAuth/IdP、租户授权与 Trace 持久化仍为 `UNVERIFIED`。

## 真实验收前置核对（2026-12-06）

本节只做候选快照、现有设施和安全前置核查；没有启动或替换容器，没有读取 `.env`、密钥或真实凭据。

### 候选与本机状态

- 候选工作树：`C:\Users\wh\.codex\worktrees\mcp-admin-ux-acceptance\agent`；分支 `codex/mcp-admin-ux-acceptance`；基线 HEAD `8b8903dcc5952ab503a72231f31bb87ccc707802`。
- 当前已跟踪改动快照指纹（`git diff --binary HEAD` 的 SHA-256）：`94267db29fa50fcd5416ff890c62dc08455afc59c91fa4c33056b4659e9e1cc8`。该指纹用于识别本轮未提交代码差异，不包含未跟踪的本任务截图与任务记录。
- `docker compose ls` 显示共享 `agent` 项目运行 13 个容器；配置来自其他工作树/主目录，不是本候选快照。宿主机可用内存约 4.29 GB。没有为本任务启动容器。
- 候选前置包端口 `127.0.0.1:13201`、`127.0.0.1:19080` 当前空闲；共享服务已占用 `5433`、`9080`。不使用共享端口或共享数据。
- 本任务目录只有既有合成浏览器 API 夹具，没有隔离 Compose 模板，也没有可直接启动的本地 OAuth 测试 IdP。共享根 Compose 是多服务运行栈，不作为本任务的隔离模板复用。

### 安全可行性判断

- 可以用于无模型正向调用的现有工具是知识域 `list_documents`：只读、分页上限 20，直接读取文档目录并执行租户/知识库范围授权；它不需要 LLM。但真实调用仍需要已验证用户身份及对应租户权限。
- 项目 MCP 协议服务有 OAuth 资源服务器模式，生产/预发会拒绝 API Key 模式；运行时需要已批准 IdP 的 issuer、introspection 地址、资源受众、scope、客户端配置和专用测试身份。这里只核对了变量名与代码契约，没有读取其值；当前没有可用于本轮的测试 IdP 配置或账号证据。
- `backend/app/server.py::warm_main_llm` 在服务启动约 5 秒后无条件调用一次主模型，仓库没有找到关闭该预热的配置开关。由于本任务明确禁止付费模型调用，不能安全启动 API 容器来验证；Compose 的普通隔离网络也不能同时证明“只允许 IdP 出站、阻断模型供应商出站”。
- MCP 协议中间件会为请求生成 `X-Trace-ID` 并写脱敏审计日志；本次静态核对没有找到把标准 MCP `tools/call` 写入管理端 Trace 详情存储的调用链。因此，真实网关日志关联与管理端持久化 Trace 是两项不同验收；后者目前不能声称已有入库证据。只有在要求管理端能查到这类调用的完整 Trace 时，才需要先补接现有 Trace 存储契约。

上述身份、模型出站和 Trace 存储条件未解决前，写一个可启动的 Compose 会造成“模板能启动即等于真实验收”的误导。因此本轮不新建模板，也没有对共享 Compose 执行 `docker compose config`；没有安全、诚实且能覆盖目标路径的现成模板可供收敛。这是明确的 `UNVERIFIED`，不是验收通过。

### 最小真实验收路径与缺件

后续只需准备一套专用服务器上的隔离验证环境，不要复制整套生产栈：

1. 固定本候选快照构建 `frontend-admin` 与后端；只开放回环管理页/网关端口，使用独立网络、PostgreSQL、Redis/认证 Redis 和合成数据，不接共享卷或生产数据库。
2. 最窄 MCP 正向链路使用 APISIX → 知识域 MCP → RAG 文档目录，调用 `list_documents`；用 IdP 签发的专用测试身份验证正常租户可见数据、无 scope/错误租户无数据，并核对同一 `X-Trace-ID` 与审计记录。
3. 启动前必须证明应用不会向模型供应商出站：要么给验收运行模式增加并验证明确的预热关闭开关，要么由独立服务器出口防火墙只放行获批 IdP 并明确阻断模型供应商。当前两者都没有验证，故本地不启动。
4. 若验收要求在管理端 Trace 页面看到 MCP 协议调用，还需先把协议请求接入现有持久化 Trace 契约；只在 stdout/网关日志看到 ID 不算“Trace 入库”。

缺件按类别分开：同候选 API/Admin 制品尚未在隔离服务器构建；获批 IdP 的测试客户端与测试用户/租户/scope 尚无可用证据；隔离服务器及模型出站阻断策略尚未就绪；管理端是否要求展示协议调用的持久化 Trace，需要按第 4 项补齐实现后再验。当前可做的只有本地合成回归，不能替代这四项真实验收。

## 代码前置补强：启动预热与标准 MCP Trace（2026-12-06）

按本轮授权完成两个不接外部服务的最小代码前置，工作树原有管理端与 OAuth 改动保留。

### 主模型预热开关

- 新增 `MAIN_LLM_WARMUP_ENABLED`；未设置时默认 `true`，保持现有生产行为。设为 `false`、`0`、`no` 或 `off` 时，启动钩子不创建预热线程。
- 将调度逻辑移到轻量模块 `backend/app/startup_warmup.py`，让离线测试不必导入整套 API 路由。运维说明已同步到 `docs/operations/commands.md`。
- 第一次直接导入 `backend.app.server` 的测试尝试触发了路由模块的 `feedback.init_db()` 导入副作用；本机 PostgreSQL 因缺少密码而拒绝连接，没有建立连接或写入数据。随后把测试改为直接验证轻量调度模块，并使用 `--noconftest` 避开仓库数据库钩子。
- PASS：`D:/Python/python.exe -m py_compile backend/app/server.py backend/app/startup_warmup.py backend/tests/startup/test_main_llm_warmup.py`。
- PASS：`D:/Python/python.exe -m pytest --noconftest backend/tests/startup/test_main_llm_warmup.py -q --no-cov`：5 passed。覆盖四种关闭值不安排线程，以及默认未设置时仍安排原后台线程；测试从未运行线程目标，因此没有模型调用。

该开关只关闭启动预热，不阻止业务请求调用模型，也不隔离网络出站；真实验收仍须单独阻断模型供应商访问。

### 标准 MCP 工具 Trace

- 管理端只读调试路径原本已有 `TraceCollector.start`、Span 收口和 `finish`；本轮核对后未重复修改。
- 标准 MCP `tools/call` 现在复用 `TraceCollector.start_span` / `finish` 和现有 TraceWriter 入队契约；工具调用响应头、工具审计与 Trace 使用同一个平台格式 Trace ID。`tools/list` 和 `initialize` 仍只写轻量审计，不创建执行 Trace。
- Trace 只保留固定问题标识、工具名、状态、稳定错误码和 OAuth 验证后的用户/租户标签；工具参数、返回正文、令牌和原始异常文本不写入 Trace。执行失败通过现有 Trace `error` 字段参与保留；其余状态遵循现有采样策略。
- PASS：`D:/Python/python.exe -m py_compile mcp_servers/protocol_app.py backend/tests/test_mcp_protocol.py`。
- PASS：`D:/Python/python.exe -m pytest --noconftest backend/tests/test_mcp_protocol.py::TestProtocol::test_tools_call_persists_redacted_trace_with_response_id -q --no-cov`：1 passed。
- PASS：`D:/Python/python.exe -m pytest --noconftest backend/tests/test_mcp_protocol.py::TestProtocol::test_tools_call_persists_safe_failure_trace -q --no-cov`：1 passed。
- 两条协议测试均使用合成 `MCPServer`，并把 TraceWriter 队列替换为内存捕获器；同时禁用测试中的用量回查和指标写入。因此它们证明协议层调用现有持久化契约、Trace ID 一致且无敏感正文，不证明 PostgreSQL 实际入库或 APISIX/OAuth 线上链路。

### 仍未验收

没有启动 Docker、调用模型、连接 IdP 或写数据库。真实验证仍缺同候选 API/Admin 制品、获批 IdP 的专用测试身份和 scope、隔离服务器及模型出站阻断。当前 MCP Trace 写入使用既有异步 TraceWriter 和采样策略；真实数据库落库、读取和采样配置需要在专用环境验证。

## 隔离真实验收前置包（2026-12-06）

本节更新上面较早的“尚无隔离 Compose 模板”状态：现在已在同一候选工作树准备最小隔离配置和可复验步骤；**只完成静态配置验证，仍未构建或启动服务**。

### 新增文件

- `acceptance/compose.yaml`：独立 Compose 项目 `agent-mcp-acceptance`，含 PostgreSQL、缓存 Redis、鉴权 Redis、迁移/种子一次性任务、API、知识域 MCP、APISIX、管理端和只允许 IdP HTTPS CONNECT 的出口代理。API 与 MCP 共用一个候选后端镜像；管理端使用同一源码指纹的独立镜像。APISIX 固定路由所需的 `app:8000` 网络别名也已配置。
- `acceptance/seed-documents.sql`：在隔离数据库添加两个合成租户各自的 `general` 部门和一条无正文的合成文档目录记录，用于验证租户过滤。
- `acceptance/preflight.py`：静态预检不读取环境文件、凭据或 Docker；运行门禁要求 readiness、源码指纹、精确 IdP 白名单和八项验收证据。源码指纹覆盖基线 HEAD、构建/网关输入的 tracked diff、未跟踪代码文件和验收配置，避免漏掉新增的 `startup_warmup.py` 等源码。
- `acceptance/readiness.json`、`acceptance/idp-allowlist.txt`、`acceptance/squid.conf`：当前保留 `ready=false`、全部证据 `false` 及 `idp.example.invalid` 占位主机。没有获批 IdP 与测试身份时，不能通过门禁。
- `acceptance/compose-check.vars`：只用于 Compose 语法解析的假值文件；不得用于启动。
- `acceptance/README.md`：列出结构、变量名、浏览器正常/拒绝/失败步骤、降级边界，以及用响应头、审计日志、管理端和 PostgreSQL 同 ID 对账的方式。

### 静态验证

- PASS：`D:/Python/python.exe -m py_compile docs/tasks/mcp-admin-ux-acceptance/acceptance/preflight.py`。
- PASS：无凭据静态预检；基线 HEAD `8b8903dcc5952ab503a72231f31bb87ccc707802`，候选源码 SHA-256 `5f6482dde058b76b410f96fa5e1783f1a7d3bc1494d2cd72de411e3d64ad6278`。指纹包含新增源码文件与 Compose/网关/合成数据配置，不等同于 Git commit。
- PASS：使用仓库内假值文件执行 `docker compose --profile acceptance ... config --quiet`，没有启动容器或构建镜像。解析到 11 个服务，其中 8 个常驻、3 个迁移/预检/种子一次性任务；只发布回环端口 `127.0.0.1:19080` 与 `127.0.0.1:19090`；私网标记为 internal；三个命名卷及两个网络均带独立 Compose 项目前缀；API 的 `app` 别名指向本隔离服务。
- PASS（预期拒绝）：用合成占位 URL 执行容器门禁检查，返回退出码 2，并明确列出缺少的 IdP、账号、出口和 Trace 证据；没有 Docker 调用。
- PASS：`git diff --check HEAD`。没有运行额外单测、没有读取凭据、没有访问 IdP、没有写数据库、没有调用模型，也没有触碰共享容器或共享卷。

### OAuth 候选与剩余阻塞

- `mcp-enterprise-hardening` 仍是另一棵工作树、另一分支，HEAD `34312c79bb8ecf87395917ec26df80969a69a2c3`。其未提交候选差异为 `backend/app/api/router.py` 修改，以及新增 `backend/app/api/routes/mcp_oauth.py`、`backend/sql/migrations/160_mcp_local_oauth_authorization_server.sql`、`backend/tests/api/test_mcp_oauth_authorization_server.py`。本轮只读列出文件，没有复制、合并或改动它们；当前候选没有这些文件。
- 真实获批 IdP、MCP 专用客户端/受众和测试账号尚缺；管理端获批登录身份也未证明。当前门禁证据的八项全部为 `false`，预检拒绝启动。模型出口策略尚未做运行级验证；Trace 的实际 PostgreSQL 写入、同 ID 读取与浏览器查看也未执行。
- 因用户要求不启动 Docker，本轮没有实际构建 API/MCP/Admin 镜像。配置已固定三个镜像使用同一个 SHA-256 标签，后续可从这份工作树生成同版本制品；本地运行验收仍为 `UNVERIFIED`，正式 OAuth/数据库/网关验收为 `BLOCKED`，不能把静态解析记为生产通过。

## 拆分启动门禁并核对本机身份能力（2026-12-06）

按本轮要求修复了“Trace 只有首轮验收后才能产生，却被要求在启动前提供”的循环门禁。所有改动仍在 `mcp-admin-ux-acceptance` 工作树，没有改另一工作树、共享环境或生产配置。

### 门禁现在分三步

1. `probe` 阶段只允许启动隔离的预检、出口代理和无凭据探针。预检要求当前候选 SHA、已核对的 IdP issuer/introspection 主机、已审核的精确白名单，以及平台管理员和 MCP 正向/负向专用测试身份依据。任一项缺失时预检退出，不启动代理或探针。
2. 探针阶段只在自己的 internal 网络中连接 Squid；代理是唯一接外联网络的容器。探针只发 HTTP CONNECT 请求行，不发送令牌、TLS ClientHello 或业务请求；它核对获批 IdP HTTPS 连通、未列入白名单的 HTTPS 返回 403、普通 HTTP 返回 403，并将结果绑定候选源码 SHA。人工核对并记录报告 SHA 后，主验收 Compose 的 `preflight-app` 才允许启动任何验收服务。数据库、API、MCP、APISIX、管理端和代理均依赖该门禁。
3. `--completion-check` 另行要求真实隔离运行后才产生的最终证据：应用运行期间模型供应商出站确实被阻断、同一 Trace ID 在持久化库读回、管理端显示相同 ID。探针的默认拒绝结果不替代最终出站证据；Trace 证据不再阻止第一轮启动，也不会被脚本预先填写。

### 当前代码是否能自带合成 OAuth/IdP

- 管理端已有平台本地用户名/密码登录（`backend/app/api/routes/auth_local.py:505`）。它可用于受支持地创建的测试用户；注册入口依赖可信租户，并创建普通 viewer（`auth_local.py:939`），超级管理员脚本只提升已经存在的用户（`backend/scripts/bootstrap_super_admin.py:44`），没有从空数据库自助建立测试管理员的完整种子流程。
- MCP 当前是 OAuth 资源服务器：要求 issuer/introspection 配置并按 RFC 7662 校验访问令牌（`mcp_servers/oauth.py:141`、`:261`）。仓库代码中没有找到可签发这些令牌的本地 OAuth 授权服务器；企业 SSO 登录则连接外部 IdP。
- 所以，管理端本地登录不等于 MCP OAuth IdP。只用当前项目无法在隔离环境里自建一套真实的标准 OAuth issuer 来替代已批准 IdP。另一工作树里的 OAuth 授权服务器候选未提交、未评审，本轮只读核对，没有复制或合并。

### 实际验证与状态

- PASS：`py_compile` 覆盖 `preflight.py`、`egress_probe.py`、`test_preflight.py`。
- PASS：`pytest --noconftest docs/tasks/mcp-admin-ux-acceptance/acceptance/test_preflight.py -q --no-cov`，4 项通过。覆盖启动前身份/环境证据缺失时拒绝、Trace 尚未产生时启动门禁仍可通过、最终门禁因缺 Trace/运行证据不能通过，以及没有完成出口探针时拒绝启动。
- PASS：`ruff check` 覆盖上述三个 Python 文件；`git diff --check HEAD`。
- PASS：主验收 Compose 和独立探针 Compose 均使用 `docker compose config --quiet` 通过解析；这只验证配置，不启动容器。
- PASS：无凭据静态预检确认 readiness 指纹与当前候选匹配。启动前和完成门禁在所有 readiness 证据仍为 `false` 时都按预期返回退出码 2。
- 候选基线 HEAD：`8b8903dcc5952ab503a72231f31bb87ccc707802`；候选源码 SHA-256：`8ad7717dd9d40d53406a297f2e629a880e56899b84929e783cb68aecfa3d8a0d`。本指纹覆盖现有候选代码、两个 Compose 文件、探针/门禁代码与定向测试；不包含 `readiness.json` 运行证据状态。
- 本轮没有启动容器、构建镜像、访问 IdP、登录真实账号、读出任何凭据、访问/写入数据库、调用模型、提交或推送。`readiness.json` 所有启动证据、探针证据、Trace 和最终出站证据仍是 `false`；真实 OAuth、网关、数据库 Trace 与浏览器验收仍是 `UNVERIFIED`。

### 接下来需要的外部条件

需要已批准 IdP 的非秘密 issuer/introspection 地址、专用 MCP 客户端和专用正向/缺 scope/跨租户身份，以及一个可合法使用的管理端测试管理员身份；还需要专用隔离主机/同候选制品。具备这些以后，先只跑三容器出口探针并核对结果，再启动主验收栈；真实运行中的模型供应商阻断与 Trace 同 ID 读回只能在验收完成时登记。当前 IdP 仍为 `.invalid` 占位，因此这一步没有安全可运行的真实地址。

## 本机合成 OAuth / IdP 配置（2026-12-06）

用户要求先确认本项目 MCP 是否能用独立的标准本机 IdP 做真实 OAuth 与 Trace 验收准备。结论是：**兼容，可以用隔离的 Keycloak 作为测试身份提供方；项目代码本身仍不签发 MCP OAuth token，线上仍要用正式获批 IdP。** 因此增加本机测试 profile，没有改生产身份链，也没有复制另一工作树里的授权服务器候选。

### 契约核对与配置

- `mcp_servers/oauth.py` 把 MCP 实现为 OAuth 资源服务器：通过 RFC 7662 introspection 核对 `active`、到期时间、`iss`、`aud`、scope、`sub` 和 `tenant_id`，`dept` 供知识域目录授权使用。它不要求某个特定企业 IdP。
- 本机 profile 的第一版曾使用 `mcp-idp.localhost:18543`，后续启动前核查发现当前 Windows 将它解析为非回环地址，因此该设置已被停用并由文末的显式回环/内部服务双地址配置替代。当前本机 Keycloak 候选只启用 HTTPS；staging/production 原有 HTTPS 要求与 OAuth 身份校验没有放宽。应用、MCP、APISIX、Keycloak、数据库和 Redis 都留在项目私有网络中；本机 profile 把出口网络设为 internal，不能访问互联网或模型供应商。
- `acceptance/compose.local-idp.yaml` 固定使用 Keycloak 26.8.2。realm 配置标准授权码 + PKCE 公共测试客户端、独立的保密 introspection 客户端、`mcp:knowledge` scope，以及 `tenant_id`、`dept` 和资源 audience 映射；新版 Keycloak introspection 客户端 audience 校验没有被关闭。realm 不含用户或口令，密钥只通过后续仓库外隔离变量注入。
- APISIX 本机配置由 `local_idp_config.py` 从仓库现行路由生成，仅更改认证、注册、验证码三个匿名入口的可信租户为 `mcp-acceptance-tenant`。普通管理端账号仍按项目自己的注册、登录和管理员提升流程准备；本轮没有创建或冒用管理员身份。
- `preflight.py` 的离线门禁不仅核对 issuer，还会对 Compose 实际传给 MCP 的 introspection URL、资源 URL、audience 和客户端 ID 做精确匹配；任何值偏离本机隔离配置都会拒绝继续。后续配置要求从内网服务读取 OIDC discovery，但 discovery 公布的 issuer 与浏览器 endpoints 仍必须是唯一回环 issuer。完成门禁与生产 readiness 独立，不能互相代替。

官方协议依据：Keycloak 的 OIDC discovery、授权码/token 与 RFC 7662 introspection endpoint 文档说明了该标准链路；introspection endpoint 只允许保密客户端调用。[OIDC endpoints](https://www.keycloak.org/securing-apps/oidc-layers)。Keycloak 26.6.2 起会验证 introspection 客户端在 token 的 `aud`，官方迁移指南推荐把该客户端加进 audience，而不是关闭检查。[Keycloak upgrading guide](https://www.keycloak.org/docs/latest/upgrading/)。本机镜像钉在 26.8.2；该版本于 2026-11-05 发布。[26.8.2 release](https://www.keycloak.org/2026/11/keycloak-2682-released)。

### 实际验证

- PASS：`D:/Python/python.exe -m py_compile docs/tasks/mcp-admin-ux-acceptance/acceptance/preflight.py docs/tasks/mcp-admin-ux-acceptance/acceptance/local_idp_config.py docs/tasks/mcp-admin-ux-acceptance/acceptance/test_preflight.py`。
- PASS：`D:/Python/python.exe -m pytest --noconftest docs/tasks/mcp-admin-ux-acceptance/acceptance/test_preflight.py -q --no-cov`，9 项通过。覆盖正确本机契约、生产 issuer/introspection/discovery endpoint、资源地址、audience、客户端 ID 或租户不匹配时的拒绝，以及本机真实完成门禁与生产门禁分离。
- PASS：`ruff check` 覆盖上述 Python 文件；`git diff --check HEAD`。
- PASS：用只含占位值的 `local-idp-check.vars` 执行本机 profile `docker compose config --quiet`，Compose 静态解析成功；**没有**执行 `up`、`build`、seed、IdP 登录或联网请求。
- PASS：`preflight.py --local-profile-check` 检查本机 profile 与当前候选一致；`preflight.py` 的通用静态检查也通过，并如实列出生产探针和运行证据缺失。
- 预期拒绝：`preflight.py --local-completion-check` 因授权、MCP 调用、Trace 入库和管理端同 ID 证据都仍为 false 而拒绝；没有预填运行结果。
- 候选基线 HEAD：`8b8903dcc5952ab503a72231f31bb87ccc707802`；候选源码 SHA-256：`af8eae63979386c90d7f008c472c3f1850bc31b175b09f9f71adbfd364aacbed`。readiness 中的生产证据及本机 runtime evidence 仍全部为 false。

### 尚未验收与下一步

- 本地 Keycloak realm 导入、真实浏览器授权码 + PKCE、introspection 返回 claims、平台本地合成管理员正常登录、APISIX 到知识 MCP 的 `list_documents` 调用、PostgreSQL Trace 入库读回及管理端同 ID 查看仍是 `UNVERIFIED`；需要独占隔离运行窗口后执行。
- 正式环境的 IdP、HTTPS 出口白名单与正式测试身份仍未提供；本机 Keycloak 不能替代企业 IdP 的线上验收。
- 本机第一段 Trace 计划先用只读目录工具 `list_documents`。原图中的 `search_knowledge` 命中还要单独准备隔离 RAG 数据/索引并进行实际检索验收；本机这份配置没有将它记作完成。
- 本轮没有读取或生成真实凭据，没有启动容器、构建镜像、执行 seed、连接外部 IdP/生产数据库或模型，没有改共享栈，也没有提交、推送或部署。
## 本机 Keycloak 首段运行前核查（2026-12-06）

本轮尝试进入本机合成 IdP 的第一段实测；只做了启动前只读检查，触发安全停止条件后未拉镜像、未创建或启动容器。

- Docker Desktop 实际有 13 个共享 `agent` 容器在运行；宿主机可用物理内存约 3.64 GiB。没有启动额外容器或修改共享栈。Docker Compose 项目列表中没有 `agent-mcp-acceptance` 的运行项目。
- 本机 Keycloak 端口 `18543` 没有监听者。候选 profile 将测试域名写作 `mcp-idp.localhost`，但 Windows 系统解析实际返回 `198.18.0.127` 和 `2001:2::76`，不是回环地址。这样无法证明浏览器的登录/回调请求只会到本机，故按授权要求停止，不尝试访问该地址，也不修改 hosts 文件或宿主信任设置。
- compose `ps` 的只读检查因未提供 Compose 插值文件而报缺少变量；这不是服务启动失败，也没有触发 Docker 状态变化。此前 `docker compose config --quiet` 使用静态占位变量成功，只证明 YAML 与变量语法可解析。
- Keycloak digest `sha256:7e66a96e4739239070aeaf72e4c5decf0f7f682cfc725b9f7ea2b336eaba38b3` 尚未在本机核实或拉取；授权码 + PKCE 与 introspection 冒烟尚未执行。没有生成临时凭据、导入 realm 或创建合成账号。
- `acceptance/README.md` 已加机器特定阻塞提示。下一步先重新设计浏览器可访问的 issuer 与容器内部 introspection 地址，使浏览器目标确定为回环、容器目标确定为隔离网络内 Keycloak，并在启动门禁里明确核对；不写 hosts、不允许外连。修好后重新确认 DNS/端口/内存，再按单容器范围启动。

本次安全状态：没有网络请求到 IdP、没有镜像拉取、没有创建/启动/停止容器；共享 13 容器全部保持原状。首段实测为 `BLOCKED`，不是 OAuth 或项目验收通过。

## 本机 IdP 地址与 TLS 配置修正（2026-12-06）

按本轮要求，只修候选配置并准备离线回归；没有启动或停止容器、拉取镜像、访问共享服务、生成证书或读取凭据。

- 移除有问题的 `mcp-idp.localhost`。浏览器 OAuth issuer 固定为 `https://127.0.0.1:18543/realms/mcp-acceptance`；授权客户端 redirect URI 与 web origin 均改为 `http://127.0.0.1:6274`。回环 IP 是明确地址，不依赖 Windows hosts 或 DNS。
- MCP introspection 与启动时 OIDC discovery 走隔离 Compose 网络里的 `https://local-idp:18543`。Keycloak hostname 仍固定为公开回环 issuer，因此内网地址不会变成另一个 issuer；discovery 检查要求返回的 issuer、授权端点、token endpoint 和 introspection endpoint 都是公开 issuer 下的精确地址。
- Keycloak 禁用 HTTP、启用 HTTPS 18543、使用严格 hostname；容器只挂载仓库外 TLS 目录。启动前门禁需核对 server certificate 有效期、证书/私钥匹配、CA 文件可解析，以及证书 SAN 同时含 `IP:127.0.0.1` 和 `DNS:local-idp`。MCP 只读挂载专用 CA 到 `/acceptance/tls/ca.pem`；`MCP_OAUTH_CA_BUNDLE` 未设置时默认 TLS 验证仍为系统信任，配置时 HTTPX 仅使用指定 CA 文件，并且继续关闭代理环境变量和重定向。
- 本机 `local-idp-ready` 门禁从内部 HTTPS 地址读取 discovery，使用指定 CA、禁用环境代理且拒绝重定向；它仍只接受唯一回环 issuer 的 metadata。`local-idp-config` 先验证 TLS 文件，再允许 Keycloak 启动。
- 离线回归覆盖：精确回环 issuer 和内部目标通过、`mcp-idp.localhost`/非回环 issuer/外部 introspection/外部 discovery 被拒绝、证书 SAN 缺失及证书文件缺失时阻断、授权回调必须是显式回环地址、标准 OAuth introspection 可选 CA 生效且默认系统 TLS 验证与 `trust_env=False` 保持。完整 `backend/tests/test_mcp_oauth.py` 40 项通过；`test_preflight.py` 14 项通过；Python 编译与 Ruff 通过；本机 profile 静态预检和 `docker compose config --quiet` 通过。默认静态预检也通过，但报告仍明确列出生产身份、出站探针、真实 Trace 与本机 OAuth 运行证据未具备。
- 镜像 digest 使用任务给定的固定值，但本机未核对 registry manifest，也未拉取。证书/私钥/CA 尚未生成；浏览器专用临时信任配置也未准备。因此 TLS 联通、Docker 服务名解析、PKCE、introspection、真实 Trace 和浏览器登录仍是 `UNVERIFIED`。

本轮静态配置、定向回归、Compose 解析、源码语法、Ruff、Diff 和候选指纹均已核对完成；除配置解析外没有 Docker 操作。真正运行前仍需准备仓库外证书/专用 CA、只信任该 CA 的临时浏览器环境，并在新的独占资源时段重核镜像 digest、端口和可用内存；不得用静态占位变量启动。

## 本机 IdP 试跑后离线排障与浏览器阻塞（2026-12-06）

本轮只做离线核查和文档校准，没有启动容器或浏览器、访问外部 IdP、调用模型、写数据库或触碰共享栈。

### Compose 绑定与启动时序

- 用只含占位值的 `local-idp-check.vars` 渲染本机 Compose profile。最终配置明确显示 Keycloak 只发布 `127.0.0.1:18543 -> 18543`，镜像固定在 `quay.io/keycloak/keycloak:26.8.2` 的给定 digest。API 和知识 MCP 只在 `acceptance_private`；Keycloak 同时加入隔离私网与 `loopback_ingress`。后者配置了 `host_binding_ipv4=127.0.0.1`、关闭 masquerade/ICC 并设置 `inhibit_ipv4=true`。
- 启动时序是：`preflight-local-idp` 等 `preflight-app` 成功并等 Keycloak `service_started`，之后才进行内部 HTTPS OIDC discovery。`service_started` 只代表容器进程已启动，不代表 Keycloak 可服务；`preflight.py` 会每秒重试、单次请求超时 2 秒，最多等待 90 秒。
- 早先真实隔离试跑中，第一次 90 秒等待超时，待 Keycloak 完全就绪后再跑同一 readiness 门禁才通过。容器内通过专用 CA 对 `https://local-idp:18543` 的 TLS/discovery 曾成功一次；浏览器到宿主回环端口的 TLS 握手没有通过验证（TCP 曾可达，但 TLS 握手等待超时）。因此静态映射正确不等于宿主浏览器链路通过，90 秒启动窗口也已显示偏紧，后续真实重试需继续观察启动耗时。
- 本轮只读容器盘点：共享 `agent` 栈为 13 个运行中容器；`agent-mcp-acceptance` 没有运行中容器；隔离 Keycloak 数据卷 `agent-mcp-acceptance_keycloak_data` 保留。旧共享容器未停未改。网络选项的静态配置不是出站阻断证据；先前检查还见到 loopback 网络网关/默认路由，不能声称模型供应商外联已被实测封死。
- 本轮复跑 `test_preflight.py --noconftest -q`：15 项通过；Ruff 通过；`docker compose ... config --format json` 静态展开成功并核对上述端口、依赖和网络字段；`git diff --check HEAD` 通过。15 项测试主要覆盖分阶段门禁和本机 OAuth 契约；宿主浏览器 CA/HTTPS/PKCE 仍需真实运行验证。

### 独立浏览器方案与限制

- Firefox Computer Use 已被工具政策拒绝：当前 Windows Firefox 控制方式无法保证 URL 域名策略执行。本轮按要求没有重试或绕过，也没有新开浏览器。
- 可用的 Playwright MCP 只提供托管浏览器的 tab/隔离 cookie context 操作，没有给调用方设置临时 NSS 信任库、导入专用 CA 或约束浏览器进程 URL 策略的配置。因此它不能作为这次“只信任临时 CA、保持 TLS 验证、限制仅访问回环 IdP”的合格浏览器。
- 当前没有找到可在本机受支持地同时做到“独立临时 profile、profile 级 CA 信任、地址/有效期/SAN 校验、URL 策略可执行”的浏览器启动入口。浏览器 OAuth 复验保持 `BLOCKED`；下一次真实复验前需要获批的独立浏览器 runner/受控 profile 方案。不能通过忽略证书错误、修改 Windows 全局信任、复用常用浏览器档案或绕开 URL 策略来解阻。

### 临时敏感目录清理

- 本机临时目录 `D:\tmp\mcp-acceptance-idp-1796562837556-3n3v3c36` 仍保留一次性 CA/私钥、隔离 Compose 随机凭据和 Firefox 临时 profile；ACL 仅限当前 Windows 账号与 SYSTEM。自动安全策略拒绝了对该目录执行的递归删除（提示 `blocked by policy`）。按要求没有重试、没有绕过，也没有读取目录内容。
- 该目录需要通过获批的安全清理方式处理；本轮不再操作。项目目录中没有记录或显示任何凭据值。

### 当前验收状态

- 已验证：本机 Keycloak 容器内 HTTPS discovery 一次；静态端口发布与启动依赖；15 项离线门禁测试；隔离容器已停止、测试卷保留、共享栈仍 13 个容器。
- 未验证：浏览器 TLS 链（临时 CA 信任、证书 SAN/有效期在浏览器侧）、授权码 + PKCE、正常合成用户登录、introspection claims、MCP 网关只读调用、PostgreSQL Trace 读回、管理端同 Trace ID、运行期模型出站阻断以及生产 IdP。
- `readiness.json` 所有生产与本机 runtime/completion 证据仍为 `false`，没有把容器 discovery 冒充 OAuth 或项目验收通过。
- 分支 `codex/mcp-admin-ux-acceptance`，HEAD `8b8903dcc5952ab503a72231f31bb87ccc707802`；本轮仅更新本任务 `PROGRESS.md` 与 `acceptance/README.md`。工作树仍有既有未提交代码和证据，未暂存、提交、推送或部署。

## M02/M03/M05 合成验收补充（2026-12-07）

按本轮授权只使用 MCP 管理端候选工作树中的合成夹具，不访问真实 MCP/IdP，不登录、不绕过权限、不启动共享 Docker/数据库，不提交、推送或部署。

### M02：必填、枚举和缺参反馈

- `backend/tests/test_mcp_protocol.py` 的合成 MCP Server `tools/list` 样例声明了必填 `question`、枚举 `kb_id` 和范围参数；既有断言覆盖正常列表返回 Schema 与缺少 `question` 时的可修复提示，本轮增加非法枚举值被拒绝且不回显原值的断言。
- 管理端动态工具抽屉的 Schema 与调试表此前只显示参数名、类型和描述，读者看不到必填标记/允许值。本轮扩展为同时显示“必填/可选”和枚举值；前端合成用例先把工具置为待审核，点击审核通过，再确认 Schema 与调试页仍显示该信息。
- 上述协议测试使用未接 IdP 的本地 TestClient mock；它验证 Schema/错误文案契约，不证明普通用户完成真实 OAuth 登录后看到相同结果。

### M03：25 条结果分页

- 新增纯合成 `MCPResultServer` 用例，固定 25 条数据，以 `page_size=10` 依次读取三页；断言页数为 10/10/5、总量与 `has_more` 正确、ID 从 0 到 24 恰好各出现一次。结果读取器由测试内合成 resolver 提供，没有访问结果库或业务数据库。

### M05：预览、审核发布、回滚和只读界面

- 新增前端 mock 操作链：先看连接配置差异；预览阶段只调用只读差异接口，不创建、导入、发布或回滚；再确认发布，随后对已发布版本确认回滚，并校验页面显示恢复数量和新生成的 v2。
- 连接中心凭据页的合成回归确认只显示“已配置/尾号”，没有密码输入或删除入口，也没有创建、更新、删除 API 调用；点击“前往绑定”后才进入明确的编辑抽屉。
- 治理配置后端快照/差异/发布/回滚集成测试会接触测试数据库，本轮按要求没有运行；前端全流程是 mock，不等于数据库真实回滚已验证。

### 本轮实跑结果与边界

- PASS：`frontend-admin` Vitest 定向 3 个文件（`tools/page.test.tsx`、`mcp/page.test.tsx`、`releases/page.test.tsx`），32 项通过。
- PASS：`D:/Python/python.exe -m pytest --noconftest backend/tests/test_mcp_protocol.py backend/tests/test_mcp_output.py -q --no-cov`，37 项通过；禁用 conftest 自动钩子并将日志落在系统临时目录，没有数据库/Redis/IdP 配置。
- PASS：`frontend-admin/node_modules/.bin/tsc.cmd --noEmit`；Ruff 覆盖两个后端测试文件；`git diff --check HEAD`。
- 未运行：真实账号与 OAuth、后端治理发布/回滚数据库集成、浏览器验收、真实 MCP 调用和共享服务。以上均不因这批模拟测试而判定通过。
- 分支仍为 `codex/mcp-admin-ux-acceptance`，HEAD `8b8903dcc5952ab503a72231f31bb87ccc707802`。本批涉及 `DebugInvokeForm.tsx`、`ToolDrawer.tsx`、MCP/工具/发布页面测试、两个后端合成测试及本进度记录；保留工作树原有其他改动，未暂存或提交。

## 接手复核：离线回归重跑（2026-12-19，ZCode）

- 按 AGENTS.md 长任务续工规则恢复。分支 `codex/mcp-admin-ux-acceptance`，HEAD `8b8903dcc5952ab503a72231f31bb87ccc707802`（2026-12-19 核对仍等于远端 main）；工作区保持未提交，未推送、合并、构建镜像或部署，没有连接 Docker、数据库、IdP 或共享服务。
- 后端重跑（主仓库 `.venv`；进程内设 `PGHOST=127.0.0.1 PGPORT=1 REDIS_URL=redis://127.0.0.1:1/0`，任何连库尝试立即失败）：`backend/tests/api/test_admin_mcp_api.py` 全文件 `33 passed`（12-06 只跑了 `-k test_test_invoke` 的 7 项）；`backend/tests/tool_governance/test_runtime.py` 全文件 `17 passed`（此前只跑 1 项）；`backend/tests/tool_runtime/test_tool_tracing.py` `4 passed`；`backend/tests/startup/test_main_llm_warmup.py` `5 passed`；`backend/tests/test_mcp_protocol.py` 与 `backend/tests/test_mcp_output.py` `37 passed`；`backend/tests/test_mcp_oauth.py` `40 passed`（该文件在本树有改动，此前未记录命令）。前四组沿用 `--confcutdir`，后两组沿用 `--noconftest`。
- 前端重跑（`frontend-admin`）：`layout.test.tsx`、`mcp/page.test.tsx`、`observability/traces/[id]/page.test.tsx`、`releases/page.test.tsx`、`tools/page.test.tsx`、`SidebarUserMenu.test.tsx` 共 6 个文件 `51 passed`；`tsc --noEmit` 退出码 0。已改 Python 文件 `py_compile` 与 `git diff --check HEAD` 通过。本轮未修改任何源码或测试。
- 证据归位：`evidence/` 原有 26 张截图；本任务 2026-12-06 的 10 张 `before-*.png` 此前只完整保存在 `mcp-enterprise-hardening` 工作树。已把本目录缺失的 `before-03`、`05`、`06`、`07`、`09`、`10` 共 6 张复制进来；`before-02`、`before-04` 两边内容不同（本目录版本拍摄于 13:18，晚于治理树的 13:09/13:10），保留本目录版本，治理树版本以 `@from-mcp-enterprise-hardening-20261206` 后缀另存，未覆盖任何现有文件；复制后逐字节校验。现共 34 张。
- 未完成项不变：真实 APISIX/API、数据库、MCP 上游、OAuth/IdP 登录、真实 Trace 落库读回、租户授权和生产部署均未验收；浏览器 OAuth 复验缺"独立临时 profile + profile 级 CA 信任"方案；`readiness.json` 证据仍为 false。`acceptance/` 下的 Keycloak 用户文件与 `*.vars` 含凭据，仓库为公开仓库，这些文件不得原样入库，归档或脱敏方式待维护者决定。
- 状态：`BLOCKED`（外部阻塞）。离线部分就绪；真实验收待维护者提供获批 IdP 测试身份、管理端测试管理员与隔离服务器；提交与 PR 待维护者确认。

## 接手收尾：提交与 PR（2026-12-20，ZCode）

- 按维护者指示接手旧工作树处理（只保留 `enterprise-p0` 在途树）。本树改动按关注点分为 7 个提交推送到分支 `codex/mcp-admin-ux-acceptance` 并开 PR：https://github.com/Jayus-07/agent/pull/629 。未合并 main、未构建镜像、未启动容器、未连接共享栈、数据库或 IdP。
- 提交拆分：`1c0681b` 调试调用 Trace 契约与失败反馈；`f0780d5` 授权门禁、Trace 详情终态与窄屏侧栏；`0086315` 凭据页与治理配置合成操作链；`4f1ed31` `tools/call` 脱敏 Trace 与 introspection 指定 CA；`6ce95e1` 启动预热开关；`bf6ef69` 隔离验收前置包；`13551ae` 任务文档与证据。
- 凭据复核更正：12-19 记录称 `acceptance/` 下 `*.vars` 与 Keycloak 用户文件“含凭据”。本次逐项核对（值掩码显示、不回显）：两个 `*.vars` 的 16 个敏感值全部是占位串（`STATIC_CHECK_ONLY` / `TEST_STATIC_CHECK_ONLY_NOT_A_CREDENTIAL`）；`mcp-acceptance-realm.json` 与 `mcp-acceptance-users-0.json` 的口令分别是 `${MCP_ACCEPTANCE_IDP_CLIENT_SECRET}`、`${MCP_ACCEPTANCE_IDP_TEST_PASSWORD}` 环境变量引用，没有字面值。因此这些文件原样入库，不需要脱敏或删除。
- 本轮验证（2026-12-20 重跑）：后端 `33 + 17 + 4 + 5 + 37 + 40 = 136 passed`；`acceptance/test_preflight.py` 15 passed；`frontend-admin` 6 个文件 51 passed，`tsc --noEmit --incremental false` 退出码 0；`py_compile`、`node --check`、`git diff --check` 通过。ruff：`backend/app/server.py`（17 条）、`tool_governance/guard.py`（4）、`mcp_servers/protocol_app.py`（1）、`tool_routes.py`（2）与 main 相同，均为既有问题；本次改动在 `tool_routes.py` 引入的 1 处函数内导入顺序已修正，修正后复跑 `test_admin_mcp_api.py` 33 passed。验收脚本与其余新增 Python 文件 ruff 无问题。
- 证据抽检：查看 `before-02-create-form`、`before-09-grant-ready`、`after-02-debug-failed-trace`、`after-07-agent-grant`、`after-14-failure-diagnostics`、`after-15-failure-trace-diagnostics` 共 6 张，只含合成连接（`ux-synthetic-kb`、`synthetic.example`）、合成 Trace 号与“本地验收管理员 / 合成管理员”等虚构账号，没有凭据或真实地址。其余 28 张未逐张查看，依据本文件上方“所有截图仅包含虚构账号和合成数据”的记录入库。
- 截图数量更正：现有 34 张 = 修前 15（含 2 张 `@from-mcp-enterprise-hardening-20261206`）+ 修后 19。其中 `before-02-create-form` 与 `before-03-create-filled`、`before-05-tool-pending` 与 `before-07-tool-overview`、`after-06-viewer-denied` 与 `before-12-viewer-denied` 三组内容逐字节相同。`before-03-create-filled` 与空表单截图一致，说明“已填写”状态当时并未实际截到，引用它时不要当作填写态证据。
- 与 `codex/mcp-prod-idp-source-check`（#615）在 `backend/app/server.py`、`docs/development/tool-skill-guide.md`、`docs/operations/mcp-server-governance.md` 三个文件上都有改动；两个 PR 后合入的一方需要解决这三处冲突。
- CI 修复（2026-12-22）：必过检查 `scan` 把 `*.vars` 与 `preflight.py` 里 17 处“口令类变量 = `STATIC_CHECK_ONLY_NOT_A_CREDENTIAL`”形式的占位串判成硬编码口令（`scan_secrets` 只放过 `test`/`dummy` 等开头的值）。占位值统一改为 `TEST_STATIC_CHECK_ONLY_NOT_A_CREDENTIAL`，两个 `*.vars` 与 `preflight.py` 的一致性比对同步修改；仍是假值，禁止用于启动。本地 `scripts/scan_secrets.py --diff origin/main..HEAD` 0 命中，`acceptance/test_preflight.py` 复跑 15 passed。
- 未完成项（不变）：真实 APISIX/API、数据库、MCP 上游、OAuth/IdP 登录、真实 Trace 落库读回、租户授权和生产部署均未验收；`readiness.json` 证据仍为 false；浏览器 OAuth 复验缺“独立临时 profile + profile 级 CA 信任”方案。
- 仓库外残留（2026-12-20 只读核对仍在，未清理）：临时目录 `D:\tmp\mcp-acceptance-idp-1796562837556-3n3v3c36`（一次性 CA/私钥、隔离随机凭据、Firefox 临时 profile，此前删除被安全策略拦截）；Docker 项目 `agent-mcp-acceptance` 的 4 个已停止容器、卷 `agent-mcp-acceptance_keycloak_data`、2 个网络，以及 `quay.io/keycloak/keycloak` 镜像（750MB）。这些不属于工作树范围，需维护者用获批方式清理。
- 状态：`BLOCKED`（外部阻塞不变）。已开 PR，等待评审、与 #615 的合并顺序及合并确认。
