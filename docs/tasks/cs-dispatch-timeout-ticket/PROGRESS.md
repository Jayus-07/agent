# 客服收尾进度

## 2026-11-25

- 工作树 D:/Program Files/workplace/agent-cs-dispatch-timeout-ticket，分支 fix/cs-dispatch-timeout-ticket，基线 5415b2c4fdd0638a92d153e69fcb9cbbcec43151。本轮仍为未提交变更。
- 香港生产应用、坐席端、用户端、RAG、派单和后台 worker 实际版本均为 5415b2c。自动派单模式 off，应用和派单进程的人工接入期限配置均为 30 秒。
- O11 专用会话复现 409，已关闭该测试会话。目标在线、允许接单，同租户，真实占位 0。旧算法把 13 条关联已关闭转接的活动记录计入 10 条上限。本地修复容量口径、主管重派入口和错误提示。
- O14 历史专用会话确认已经关闭，没有关联工单。已将维护扫描和运行时兜底接入回收器的关单事务，工单、通知、事件与会话终态一起写入。
- 定向后端 126 项通过，另有 2 项通过，含真 PostgreSQL 派单及接单回归。前端首批 19 项通过并完成类型检查。
- O3 生产 Prometheus 仍使用旧发布目录，RAG 采集正常，应用采集目标异常，目标告警规则未加载。O7 生产 customer_service.response_composer 仍为已发布 v1，缺少订单回复定制规则。均待另行走发布审批和实测。
- 生产缺陷和证据汇总见 D:/tmp/cs-production-closeout-20261125/REPORT.md。本轮未提交、未创建 PR、未发布。

- 本地 app、maintenance worker 与 dispatcher 已复用已有 agent Docker 项目重建并健康。实际 WebSocket 定向及并发超时闭环通过，模拟 LLM 超时保留工单、成功回填同一张工单。
- 前端增加定向重派页面回归，累计 20 项通过，TypeScript 检查通过。生产新版验收待授权与部署。
- 现行权限矩阵和 CI 清单契约 20 项通过。坐席端工作台、会话管理和退款页本地启动检查均返回 HTTP 200。

## 2026-12-01 生产验收续跑

- 当前复验工作树 `fix/cs-dispatch-timeout-ticket-recheck` 的 HEAD 与 `origin/main` 均为 `ddcace3d9e6428cb720e411f24de08f2460233df`；没有源码修改，本轮未运行本地测试。
- PR #602 已于 2026-12-01 合并为 `ddcace3d9e6428cb720e411f24de08f2460233df`；生产 Deploy workflow `46635312236` 以该 SHA 完成。此前 SSH 只读盘点也确认生产 Compose 发布目录指向该 SHA，应用、派单器及 worker 健康。
- 生产 `cs_faq` 原有 `CS-BASE-002-v1.0.md` 保持不变。新增 FAQ `D:/tmp/CS-FAQ-SANDBOX-REFUND-20261201-v1.md`（SHA-256 `05d865a16455510a12e70c338311f398528dffc2dff0dbb292605a329524fd5c`）经现有 editor 账号上传到 `default/cs_faq/customer`；上传 ID `e211d0d7b8d605f2ed908cb8b2712d3f76bc209d286120cd472e598128e33d16`，文档 ID `7dfdc722c3`，状态 active、质量 pass、12 个分块。生产检索接口命中新文件；客服窗口使用的 `/api/chat/customer-service/stream` 对“客服接待的等待时间有明确的固定承诺吗？”返回无固定时限答复并带新 FAQ 引用。未做浏览器截图视觉核对。
- 同一客服对话接口把“沙箱退款审核是否退回钱包”误路由为订单选择，未返回知识引用；包含“人工客服”的测试问法返回“正在排队”文案，但坐席队列未发现匹配的测试会话。未确认退款或创建工单；仍需定位这两类意图与服务端状态不一致。
- 凭据安全处理：一次诊断输出意外显示账号文件中的密码值。已通过官方改密接口轮换 6 个生产用户账号；新密码逐个登录成功，已验证的旧密码均被拒。生产 root 备用密码随后经 SSH 密钥连接轮换，账号文件已更新且密钥登录复验成功。CI `e2e_domain` 当前文件密码登录失败；没有重置 CI 账号或更改 GitHub production secret。任务记录不保存凭据值。
- 生产资料目录无独立 FAQ 正文的旧结论已更新；新 FAQ 已按授权补充并上传。三份撤回的 RAG 文件及服务器资料包均保持原状，没有重传或改动。
- 待续：主管定向派单与超时关单的生产专用会话复验、坐席工单入口和退款文案实机验收、订单专家自由回复与 RAG 告警核对，以及坐席端质检/申诉/AI 建议/退款驳回和实体手机软键盘/长对话/卡片混排验收；最终再更新 `DEFECTS.md` 与结项报告。

## 2026-12-02 生产复验与主管定向重派修复

- 复验工作树从 `ddcace3` 快进到刚拉取的 `origin/main`：`47b44d01b237f469d681133fd1ee91ac33e7729e`（包含 PR #604）；生产最新已知部署仍为 PR #604 的 Deploy run `46826770205`，SHA `47b44d0`。
- 生产专用客户会话 `mUBHph5tn1` 超时后，客户端显示超时通知和工单 `GD-20261202-7E3D`，刷新后客户工单列表确认该单为 `open`；同一会话初始转人工时另有一张 `HANDOFF-*` 工单。之后页面中的待接入状态过期，主管误点“强制接管”返回 `404 No open handoff`，未视作派单验收通过。
- 第二个专用会话等待期间也因操作超过 30 秒接入窗口，主管认领返回相同 404。定位到主管详情查询只返回 `agent_offered/human_active` 的 handoff_id，而 PR #603 的重派服务已允许 `waiting_human`；因此排队会话详情把“重派”按钮禁用。已修改详情查询纳入 `waiting_human`，保留原租户、角色、可接单和并发上限校验，并新增详情回归测试。
- 最新 main 上本地定向验证：会话详情 + IDOR + 坐席 offer/重派测试 `42 passed`；超时 reaper、维护扫描、handoff store `44 passed`；`git diff --check` 通过。pytest 启动的 TaskService schema 检查有连接池超时日志，但测试结果通过。
- 客服前端 Vitest 依赖未安装，未额外联网安装；现有 `conversations-admin.test.tsx` 已覆盖排队会话的重派弹窗和服务端 409 文案，且 `rag_smoke.yml` 已包含 `test_cs_admin_api.py`。
- 按用户授权尝试用本工作树更新本机共享 `agent` 栈：工作树 `.env` 缺失，按仓库规则从主仓库复制了本机忽略文件；可用内存降至约 0.45 GB 时，app 镜像已导出、其他后端镜像仍在导出，故在 Compose `up` 前停止构建。`agent-app-1`、dispatcher、maintenance worker 仍为原容器且健康；本机容器未验证为新代码版本。
- 下一步：将上述最小修复提交并走 PR；CI 与生产门禁通过后部署新 SHA，再用新的专用会话在 30 秒内实测主管选定坐席邀请、坐席收到并接单、无效目标拒绝；之后继续余下客服、客户端、资料上传与告警验收。

## 2026-12-05 续跑检查

- 最新 `origin/main` 为 `55afeda27cbece2ab77158d1f0e7f59fee676193`。PR #619 修复已评分质检任务详情显示为零分，PR 已合并；合并提交即当前 HEAD。回归用例先在旧实现复现四维均为 0，再在修复后通过。`frontend-cs/src/app/cs/qa/page.test.tsx` 定向 Vitest 7 项通过，`tsc --noEmit` 通过；PR `frontend-cs-functional`、`frontend-cs-security`、RAG Smoke、actionlint、secret-scan 均通过，Codex Review 无发现。付费 RAG Smoke Evaluation 按路径过滤跳过。仓库没有 ESLint 配置，`next lint` 会进入交互初始化，本轮未生成配置。
- PR #619 镜像发布工作流 `47420522171` 成功；部署工作流 `47420881284` 的镜像校验成功，`Deploy selected images` 仍等待 `production` 环境审批。未开始部署。用 SSH 只读核对容器 OCI revision，生产 app、dispatcher、坐席前端和 RAG 均为 `1aa3693a170464599150d9a9267cf89fbb0a8705` 且健康，尚未包含 `55afeda`。
- 只检查 `/opt/agent/.env.production` 键是否存在、未输出值：`COMPOSE_PROFILES`、`MCP_PROTOCOL_AUTH_MODE`、`TOOL_APPROVAL_MODE`、OAuth issuer/introspection/client ID/client secret、knowledge/data/results resource URL、`MCP_EGRESS_ALLOWLIST` 均缺失。该状态会使部署预检拒绝发布，因此保留环境门禁，不批准该次部署，也没有修改服务器配置。需沿用公司已批准 IdP 补齐配置后，才能继续生产部署与新版实机复验。
- 生产 Prometheus 的 `RagServiceUnavailable`、`RagServiceProcessRestarted`、`RagServiceOomKill`、`RagServiceMemoryPeakNearLimit` 规则均 `health=ok` 且 inactive；`agent-platform-app`、`rag-service` targets 为 `up`。RAG 当前约 340 MiB / 1.25 GiB，OOM=false、重启数 0。Prometheus 发现一个 Alertmanager target，但 `/api/v2/status` 不可达，外部告警送达仍未验。
- 生产 `customer_service.response_composer` 当前只有 v1 published；`CS_RESPONSE_COMPOSER_ENABLED=true`，超时 6000 ms。尚未核对当前专用会话是否实际命中该 Prompt、是否按预期自由组织回复；尚未创建或发布 Prompt 新版本。
- 既有 12 月 1 日证据记录 FAQ 已通过 editor 账号上传并由检索 API 正向命中；客户端客服窗口的命中引用视觉展示仍未截图核对。此前撤回的三份 RAG 文件及服务器资料包保持原状，本轮未上传或改动。
- 待完成：补齐公司 IdP/分域配置并按正式门禁部署最新 main；部署后用专用会话复验 #603/#605 派单、#616 超时工单、#617 转派、#618 退款文案和 #619 质检详情。普通坐席工单入口、沙箱退款驳回此前有生产通过记录，部署后仍需在最新版本抽验。订单回复 Prompt 的自由组织、可采用 AI 建议、客户端知识命中引用展示、真实手机软键盘和 RAG 外部告警渠道仍未验。最后按新证据核销 `DEFECTS.md` 与结项报告。

## 2026-12-05 排版复核与发布阻断

- 客服正向命中记录中出现过原始 Markdown、`[E#]` 引用编号、内部文档名、相关度和过滤标记；这不适合客户阅读，先前验收漏掉了该问题。
- PR #622 已合并到 `origin/main`（merge SHA `a1cf6cd8df03bf80d06fc51608a0b06dd957b595`），增加服务端引用清理和客户端 Markdown 渲染。PR 对应前端定向用例 `21 passed`；后端回复格式定向用例 `1 passed`。后端测试退出码为 0，但导入期 TaskService 数据库连接检查记录了连接失败日志，不代表数据库集成验证通过。
- 生产部署 run `47515229155` 在 `Preflight deployment runner` 失败。通过 SSH 只核对 `/opt/agent/.env.production` 中变量是否存在、没有读取或输出值；MCP OAuth、授权模式、审批模式、域 profile、出站白名单和三个域资源地址均缺失。部署工作流拒绝继续，未绕过门禁、未更改生产配置。
- 前端生产页面仍未能证明 #622 已生效；格式修复的生产实机验收保持 `UNVERIFIED`。项目本地 MCP OAuth 授权实现正由独立工作树处理，本任务没有改动该工作树。
- 仅清理此前专用生产验收产生且明确带测试标记的 4 张开放工单；主管接口均返回 `closed`。未删除会话历史或触碰其他工单。
- 本任务工作树已切到基于最新 `origin/main` 的 `codex/cs-closeout-followup-20261205`，HEAD `a1cf6cd8df03bf80d06fc51608a0b06dd957b595`；原有 `.playwright-mcp` 证据保留。
- 下一步：等待/核对项目本地 OAuth 正式合入后，按受保护生产工作流配置并部署；随后在生产客户窗口复验排版和知识引用展示。派单、超时、Prompt、权限、告警及其余端到端验收继续按本任务目标逐项完成，最后更新缺陷登记与结项报告。

## 2026-12-05 排版投诉复核

- 用户指出客服回答排版不适合面向客户展示。结论：目前不能判定通过，排版仍是生产阻断验收项；此前未在真实正向命中回复上做完整视觉核对，是验收遗漏。
- 合入版 `a1cf6cd8` 的服务端清理逻辑先保留 `CAUTIOUS_SUFFIX` 再移除引用尾注；前后端列表格式正则都用 `(?!\d)` 排除小数。后端回归用例覆盖 `1.5%`、`3.5元` 和谨慎提示，本机定向 pytest `1 passed`。导入期仍记录 TaskService 数据库连接超时，因此这不是数据库集成验证。
- PR #622 的前端定向测试此前在其独立工作树通过 `21 passed`；当前工作树没有 `frontend/node_modules`，没有重复安装依赖。PR 的 GitHub RAG Smoke 与 secret scan 都成功。
- 在生产公网客服演示页做了三条无副作用对话：前两条只返回兜底；已知 FAQ 问题“客服接待的等待时间有明确的固定承诺吗？”实际命中生产知识库。该回答在当前页面以单个长段落显示，直接露出 `**没有**`、`[E2]` 等引用、内部文件名、相关度分数、`[已过滤]` 和文档 ID，明确不适合客户阅读。截图 `D:/tmp/cs-answer-format-20261205/before-fix.png`，完整 AX 快照 `.playwright-mcp/page-2026-12-05T14-23-57-598Z.yml`。页面标注“演示数据”，因此这是公网前端的真实渲染复现，不计作专用客户账号的生产验收；没有触发订单、退款或转人工，工单计数保持 65。
- 当前生产容器版本 `1aa3693a170464599150d9a9267cf89fbb0a8705` 可对应到 PR #605；相对最新 main，它没有 #616–#622。PR #602 的生产部署 run `46635312236` 已核实为 success，head SHA `ddcace3d9e6428cb720e411f24de08f2460233df` 且该提交仍是最新 main 的祖先。
- 为证实主线修复确实能处理该类内容，将 PR #622 前端源文件与当前 `origin/main` 比较确认一致，并复跑客服 Markdown 定向 Vitest：`1 passed, 20 skipped`。这只证明组件 DOM 结构与过滤断言通过，公网页面修复仍要等部署后实机复验。
- 本机 `agent` Compose 项目实际包含 13 个运行服务，栈配置拼接了 MCP 安全、移动端和多个客服工作树；前端代码在镜像中而非当前工作树挂载。为避免覆盖其他任务，未用该共享容器冒充最新 main 进行构建或验收。
- 生产工作流 `47515229155` 的预检失败，部署步骤被跳过；线上仍是 #605 的版本，未包含 #616–#622。唯一仍打开的 PR #615 是生产 IdP 配置来源核对文档，不提供 OAuth 凭据或可部署服务。需要按批准的身份配置补齐门禁，再部署并用已授权专用会话做知识命中回复的桌面与手机实机检查。

## 2026-12-05 首条列表粘连补修

- 真实命中回答的第一条序号跟在引导语冒号后；#622 原有规则只会从句号/问号后断开，第一条仍粘在正文。新增后端回归用例先在旧代码上复现失败，输出确为“承诺： 1.系统…”，随后修复服务端和前端归一化：冒号后遇到非小数序号时断行。
- 后端格式用例 `2 passed`，覆盖小数金额/比例、谨慎提示、来源清理及冒号后的首条列表。pytest 导入期仍有 TaskService PostgreSQL 无密码连接超时日志，不代表 DB 集成验证。
- React SSR 预览又发现自动加粗字段后紧跟数字时会留下原始 `**`。已在服务端与前端的加粗标签后补空格，并将金额/比例、标签加粗和无原始 Markdown 断言加入回归用例。当前 `CustomerAnswerMarkdown.tsx` 使用缓存的 TypeScript + React Markdown + ReactDOMServer 渲染真实命中内容：生成 4 条有序列表、3 条可读来源项；加粗与谨慎提示保留；`1.5%`、`3.5元` 原样显示；引用号、相关度、过滤标记、内部 ID 和 `**` 均未留在 HTML。脚本为 `D:/tmp/cs-answer-formatter-preview-run.mjs`。
- 新增前端回归用例；当前客服前端工作树没有依赖，直接 Vitest 无法解析 `react-dom/client`，因此该用例的 Vitest 状态为 `UNVERIFIED`。实际组件 SSR 已对同一场景运行验证，但仍需在依赖完整的 CI/主线工作区跑前端用例。
- 代码、测试和本进度记录目前在 `codex/cs-closeout-followup-20261205` 未提交变更；完成本地差异复核后走新 PR。主线与生产仍未包含 #622，生产部署继续受 MCP OAuth 门禁阻断。

## 2026-12-07 统一客服测试候选组装与离线验证

- 新建独立工作树 `C:\Users\wh\.codex\worktrees\cs-unified-acceptance-20261207\agent`，分支 `codex/cs-unified-acceptance-20261207`，基于本机 `origin/main` 精确 SHA `8b8903dcc5952ab503a72231f31bb87ccc707802`。按本轮离线要求没有刷新远端；此 SHA 是本机当前 origin/main ref，不是线上已部署版本。
- 旧分支 HEAD `fe9b2dd24fab34cfc8e89aa52faa6319ce9c31cc` 与 `origin/main` 分叉；分支提交 `5b8a90d`、`fe9b2dd` 不在 origin/main 祖先链中。逐文件比较这两笔提交涉及的 8 个文件，origin/main 与旧分支当前文件内容一致，故认定相同修复逻辑已覆盖，没有重复移植代码：`backend/customer_service/experts/handoff.py`、`backend/customer_service/experts/complaint.py`、`backend/customer_service/handoff/lifecycle.py`、`backend/customer_service/handoff/dispatch/reaper.py`、`backend/tests/customer_service/test_dispatch_reaper.py`、`backend/tests/customer_service/test_handoff_expert_waiting.py`、`backend/tests/customer_service/test_handoff_lifecycle.py`、`backend/tests/customer_service/test_complaint_triage.py`。超时复用工单、投诉单关联、租户归属、坐席已编辑内容保护均由新候选基线现有内容覆盖。
- 业务/API-only 跟踪修改共 21 个文件。后端：`backend/config/customer_service.py`、`backend/customer_service/handoff/dispatch/reaper.py`、`backend/tests/customer_service/test_business_service_mock_flow.py`、`backend/tests/customer_service/test_reporter_facts.py`、`backend/tests/customer_service/test_timeout_ticket_summary_jobs.py`。客户窗口：`frontend/src/cs2/ConfirmCard.tsx`、`frontend/src/cs2/CustomerAnswerMarkdown.tsx`、`frontend/src/cs2/CustomerServicePage.tsx`、`frontend/src/cs2/customer-service-page.test.tsx`。坐席端：`frontend-cs/src/app/cs/dashboard/page.test.tsx`、`frontend-cs/src/app/cs/refunds/page.tsx`、`frontend-cs/src/app/cs/refunds/page.test.tsx`、`frontend-cs/src/cs2/ConversationsAdminPage.tsx`、`frontend-cs/src/cs2/TicketsAdminPage.tsx`、`frontend-cs/src/cs2/WorkstationShell.tsx`、`frontend-cs/src/cs2/conversations-admin.test.tsx`、`frontend-cs/src/cs2/nav.ts`、`frontend-cs/src/cs2/nav.test.ts`、`frontend-cs/src/cs2/workspace/use-agent-socket.test.tsx`、`frontend-cs/src/cs2/workspace/workbench-page.test.tsx`、`frontend-cs/src/cs2/workstation-shell.test.tsx`。另纳入未跟踪坐席工单页测试 `frontend-cs/src/cs2/tickets-admin-page.test.tsx`。
- API-only 批次完整纳入 13 个文件：`部署/cs-acceptance/API-ONLY.md`、`部署/cs-acceptance/api-only-profile.example.json`、`部署/cs-acceptance/api_only_preflight.py`、`部署/cs-acceptance/api_only_runtime_preflight.py`、`部署/cs-acceptance/api_only_smoke.py`、`部署/cs-acceptance/create_api_only_conversation.py`、`部署/cs-acceptance/docker-compose.acceptance.yml`、`部署/cs-acceptance/docker-compose.api-only.yml`、`部署/cs-acceptance/render_api_only_gateway.py`、`部署/cs-acceptance/test_api_only_conversation.py`、`部署/cs-acceptance/test_api_only_preflight.py`、`部署/cs-acceptance/test_api_only_runtime_preflight.py`、`部署/cs-acceptance/test_api_only_smoke.py`。另纳入拆分文档 `docs/tasks/cs-dispatch-timeout-ticket/RELEASE-SPLIT-20261207.md`。
- 合并原分支的主管 Trace 展示断言到 `frontend-cs/src/cs2/conversations-admin.test.tsx`，验证主管详情显示最近 Trace 链接和数量；沿用候选已有的角色返回夹具及普通坐席不显示重派/退回队列用例。
- 严格排除四域名/Playwright/构建批次：`.github/workflows/cs-acceptance-images.yml`、`frontend/e2e/*`、Playwright 配置、`frontend/package.json`、`frontend/package-lock.json`、`frontend/vitest.config.ts`、生成的 `frontend/next-env.d.ts`、浏览器入口/profile 及四域名检查。没有改正式发布工作流、镜像清单或部署门禁。

### 本机离线验证

- 后端定向 pytest（`--noconftest --no-cov -p no:cacheprovider -q`）：`backend/tests/customer_service/test_dispatch_reaper.py`、`test_handoff_expert_waiting.py`、`test_handoff_lifecycle.py`、`test_complaint_triage.py`、`test_timeout_ticket_summary_jobs.py`、`test_business_service_mock_flow.py`、`test_reporter_facts.py` 共 `58 passed`，有 1 条 Starlette/httpx 弃用提醒。使用 `--noconftest` 避免项目级钩子访问共享数据库；覆盖超时重复扫描/工单复用、退款幂等、handoff 生命周期和 Trace 事实。
- API-only 合成测试：`部署/cs-acceptance/test_api_only_conversation.py` 与 `部署/cs-acceptance/test_api_only_smoke.py`，`17 passed, 9 subtests passed`。登录、会话创建和网络交互均由合成夹具/替身承接，没有网络、真实账号、数据库或容器连接。
- 坐席端 Vitest：8 个文件 `44 passed`：`frontend-cs/src/app/cs/dashboard/page.test.tsx`、`frontend-cs/src/app/cs/refunds/page.test.tsx`、`frontend-cs/src/cs2/conversations-admin.test.tsx`、`frontend-cs/src/cs2/nav.test.ts`、`frontend-cs/src/cs2/workspace/use-agent-socket.test.tsx`、`frontend-cs/src/cs2/workspace/workbench-page.test.tsx`、`frontend-cs/src/cs2/workstation-shell.test.tsx`、`frontend-cs/src/cs2/tickets-admin-page.test.tsx`。客户客服窗口 Vitest：`frontend/src/cs2/customer-service-page.test.tsx`，`28 passed`。
- `frontend-cs` 与 `frontend` 的 `tsc --noEmit --incremental false` 均通过；本轮涉及的 Python 源码、测试和 API-only 脚本 `py_compile` 通过。摘要开关验证在进程内清除环境覆盖后执行，`test_timeout_ticket_does_not_wait_for_summary` 和 `test_summary_switch_off_skips_model_scheduling` 为 `2 passed, 24 deselected`：默认开启时仍登记并异步调度摘要；显式关闭只跳过模型调度，保留原文工单和待处理任务。
- `git diff --check` 通过；Git 提示 `conversations-admin.test.tsx` 工作副本的 CRLF 将在后续 Git 写入时转为 LF。没有运行全量测试、Docker、浏览器、服务、模型、共享数据库或线上命令。

### 当前边界与下一步

- 这是基于 8b8903d 的未提交本机测试候选，不能当作服务器/生产验收。候选 API-only 运行入口仍要求正式四镜像发布清单中的 backend digest 与本批完整源码 SHA 一致；旧清单不覆盖本工作副本改动，且原 Actions 部署预检曾失败。因此本轮不部署、不申请生产发布，也没有生成可直接运行的同版服务器镜像。
- 下一步如进入服务器测试阶段，需先按正常 PR/CI 流程形成完整 SHA 与正式发布清单，再只读确认隔离服务器资源、专用租户/三角色账号和同版镜像；API-only 仅在独立数据库/Redis/队列/卷和 loopback 网关门禁通过后执行。当前主管派单、超时工单的服务器真实写链、Redis 事件和跨角色数据库 Trace 对账仍未验。
- 主工作树、原客服工作树、旧 acceptance candidate 均未写入；没有提交、推送、建 PR、合并、触发 CI 或部署。统一候选工作树保留未提交状态供下一阶段审阅。

## 2026-12-07 本机独立客服超时 PostgreSQL 回归（BLOCKED）

- 目标路径为真实维护入口 `backend/customer_service/maintenance.py::scan_handoff_timeouts`；新增的可选 T2 用例为 `backend/tests/customer_service/test_timeout_ticket_maintenance_real_pg.py`。合成场景会创建一个已超时 `waiting_human` 会话和用户消息，重复调用维护扫描，并核对会话终态、唯一关联工单、客户通知消息、同工单号的 handoff 关闭/outbox 与 SLA 事件，以及摘要任务仍为 pending。此测试本轮未执行，不能作为通过证据。
- 本机使用获准基础镜像 `agent-app:cs-closeout-runtime-base`（image ID `sha256:127ee7edf38d0d5141ecfd7f2196273dfc6d9b69272c3a7408385a0ba5a724e6`）和本地已有 `pgvector/pgvector:pg16`、`redis:7-alpine` 镜像。基础镜像原代码较旧；从本候选复制了 1,655 个 Python 源文件、全部登记迁移、`scripts/init_db.py` 和该用例到一次性容器，无宿主目录挂载。复制后 SHA-256 清单校验 1,655 项、0 项不符；清单摘要 `8ff741c2e549d3d20bad34d953dcd6ae8bf2196e7f9c5632cdce615c39a2c99a`。
- 镜像 Python 为 `/opt/venv/bin/python`；pytest 9.1.1、FastAPI 0.161.1、SQLAlchemy 2.0.55、asyncpg 0.32.0、psycopg2-binary 2.9.13、alembic 1.20.1、redis 5.3.1 与当前锁文件一致。首次初始化命令清空环境时把该 Python 路径漏出 PATH，初始化尚未连接数据库；确认依赖存在后用同一镜像和隔离方案修正路径，未换镜像或改用其他测试工具。
- 修正后的官方候选 `scripts/init_db.py` 对全新临时 PostgreSQL 发现并登记 165 个迁移；迁移 `159_cs_timeout_ticket_summary_jobs.sql` 显示 `applied`。但整体验证以 `rc=1` 结束，最后只读账号连通性检查失败：PostgreSQL 报 `password authentication failed`。按本任务边界在初始化失败处停止；没有运行 `--reset`、演示 seed、回归用例，也没有绕过/跳过只读账号检查。因此本轮没有真实 PG 业务通过证据。
- PostgreSQL 数据目录使用本次容器的临时 tmpfs；测试网为 Docker `internal=true`，PG、Redis、runner 均无宿主端口；仅向子进程传入本次生成的临时测试环境值，模型摘要开关关闭。工作结束已删除本轮自己创建的 PG、Redis、runner 和网络；复核共享 `agent` 项目仍为原 `running(13)`。没有触碰共享 PG/Redis、真实账号、客户订单、退款、生产服务或付费模型。
- 结论：候选源码哈希覆盖和镜像依赖预检通过；T2 业务回归为 `BLOCKED / NOT RUN`，不是失败也不是通过。下一步须先查明仓库正式初始化流程中隔离 `agent_readonly` 账号校验为何在全新临时 PG 失败；该校验通过后再运行同一个用例，检查通知/outbox 的数据库持久化。WebSocket 实际投递、生产版本和浏览器端状态仍不在本次证据范围。
- 清理说明：`D:\tmp\cs-timeout-candidate-047fe7f5e37744da88012656ed4405c9` 临时源码快照仍保留。本机安全策略拦截了对该确认目录的递归删除；目录仅含候选 Python/SQL 源码快照、哈希清单和不含凭据的初始化输出日志。未尝试换用其他方式删除。容器、临时数据库和内部网络已移除。

## 2026-12-07 隔离 PostgreSQL 初始化阻塞离线定位

- 已只读核对正式初始化链及上一轮保存的脱敏输出，没有打开 `.env`、读取口令内容、重试认证或启动容器。失败路径的准确根因是隔离业务库名与迁移 SQL 不一致，不是已证实的凭据错误。
- **凭据**：`scripts/init_db.py::main` 从 `PG_READONLY_USER` / `PG_READONLY_PASSWORD` 读目标身份；`ensure_readonly_role` 负责在授权迁移都成功后对齐该身份和口令。上一轮的只读认证失败不能证明口令错误，因为输出中的只读角色对齐步骤明确被前置迁移失败跳过，角色认证条件尚未建立。日志中错误详情不作为用户名或口令取值证据。
- **主机/端口**：初始化连接由 `--host/--port` 覆盖 `PGHOST/PGPORT`；管理员连接、各业务迁移和最后的 `verify_readonly` 都沿用同一组参数。已成功进入该临时 PostgreSQL 并执行迁移，所以证据不指向连接主机或端口错误。
- **数据库**：隔离运行把 `BUSINESS_PGDATABASE` 指向独立测试库。新库路径上的 `heal_missing_readonly_role` 对 fresh/未登记状态按设计不提前重放迁移；随后正常迁移链直接执行 `004_readonly_role.sql` 原文，而该文件硬编码 `GRANT CONNECT ON DATABASE agent_business`。脱敏 `init-db.log` 明确记录 `004` 因临时集群不存在 `agent_business` 而 `error`；这与当前隔离数据库名不一致完全吻合。恢复库自愈函数虽已安全替换为实际 `dbname`，但 fresh 初始化没有复用该替换。
- **初始化顺序**：`004` 整文件执行失败并回滚，角色未创建；`043_readonly_public_revoke.sql` 与 `083_readonly_ai_grant_scope.sql` 随后因 `agent_readonly` 不存在而失败；`093_revoke_readonly_default_password.sql` 因只读权限前置未完成被跳过；`readonly_migrations_ready` 为 false，故 `ensure_readonly_role` 不运行；主流程仍进入最终只读连通性探测并以 `rc=1` 结束。这解释了末尾认证失败是前序库名错误的后果。
- **最小修复/离线测试计划（本轮仅记录，未改代码）**：抽取受标识符白名单校验保护的 `004` SQL 业务库名替换助手，让 fresh 迁移调用 `apply_migration` 前使用它，并复用到 `heal_missing_readonly_role`；默认库名 `agent_business` 时 SQL 字节保持不变，避免生产现有迁移校验和漂移。增加纯离线单测覆盖默认库不变、自定义库只替换授权目标、非法标识符在执行 SQL 前拒绝，以及 fresh `main` 路径实际把替换后的 SQL 交给迁移器。离线测试通过后，才按原隔离 T2 路径重建临时数据库并运行真实维护逻辑；不得跳过 093 或只读认证门禁。
- **本轮状态**：完成源代码与已保存安全日志的离线诊断；未修改 init/迁移代码，未运行数据库或业务回归。本机 T2 仍为 `BLOCKED / NOT RUN`，不是通过。快照目录 `D:\tmp\cs-timeout-candidate-047fe7f5e37744da88012656ed4405c9` 按要求保留。

## 2026-12-07 只读角色迁移目标库修复与离线回归

- 修复范围：`scripts/init_db.py`、`scripts/ensure_dbs.py`、`backend/tests/test_startup_validation.py`。未修改 `004_readonly_role.sql`、历史迁移映射或冻结校验和；未改变账号创建、`NOLOGIN` 屏障、密码对齐或最终只读登录验证。
- 抽取 `target_readonly_role_database` 共用转换和 `validate_business_database_identifier`。正常初始化、`ensure_dbs`、只读迁移待执行/校验和判断、恢复库自愈现在都按同一配置业务库名计算和执行 `004`。`agent_business` 默认值时转换结果与迁移源文件逐字相同；隔离库转换后的 SQL 既用于执行，也用于对应迁移状态判断，避免后续启动反复误判。非法 `BUSINESS_PGDATABASE` 在两个初始化入口连接数据库前拒绝；转换路径也单独 fail closed。
- 定向测试覆盖：默认迁移内容不变、自定义库首次迁移、恢复重放默认库与自定义库、注入式非法库名拒绝、初始化入口连接前拒绝、隔离库迁移校验和识别同一转换文本，以及原有迁移屏障和只读门禁回归。
- 验证：`D:\Python\python.exe -m py_compile scripts/init_db.py scripts/ensure_dbs.py backend/tests/test_startup_validation.py` 通过。`D:\Python\python.exe -m pytest --noconftest -p no:cacheprovider --no-cov -q` 加 9 个 `TestReadonlyPassword` 定向用例，结果 `9 passed`。使用 `--noconftest` 避免仓库全局 pytest 收尾钩子调用会触及业务 PostgreSQL 的残留清理；测试进程禁用 dotenv 自动加载，且用例里的连接均为 mock。`git diff --check` 通过。
- 未运行 Docker、数据库、真实业务逻辑或线上命令；没有读取凭据，没有复用失败认证值。原 T2 仍是 `BLOCKED / NOT RUN`。待评测 Docker 时段释放后，再用全新隔离 PG 数据目录和新生成的一次性测试凭据，先通过正式初始化门禁，再运行原 T2 回归；若认证失败仍应停下诊断，不能跳过账号检查。

## 2026-12-07 大小写库名回归与隔离 PostgreSQL 复跑结果

- `scripts/init_db.py` 的只读授权迁移转换已修正：默认库 `agent_business` 原 SQL 保持逐字不变；其他合法配置库名使用双引号保留大小写；非法标识符仍在连接/执行前拒绝。首次初始化、恢复重放和待执行迁移校验和都共用转换后的同一 SQL。未改历史迁移文件或冻结校验和。
- 本轮对相关初始化、迁移目标、恢复及校验和用例执行定向 pytest，`6 passed`；涉及 Python 文件 `py_compile` 通过。之前的 9 项定向回归仍保留为前一轮证据，本轮没有重跑全套或前端测试。
- 隔离 T2 预检使用候选工作树基线 `8b8903dcc5952ab503a72231f31bb87ccc707802`，源码快照清单 SHA-256：`20525994b07fdb3834ecf41fb541356de0a1fffad3e91adcb2fd094d743bca1d`。复用本机镜像：应用 `agent-app@sha256:127ee7edf38d0d5141ecfd7f2196273dfc6d9b69272c3a7408385a0ba5a724e6`，PostgreSQL `pgvector/pgvector@sha256:7b822b0aac60967beb1ea5e576b8602c94c300a157d187f385ae3e0da199b90a`。
- 本轮仅创建带 `internal=true` 的一次性网络、临时 PostgreSQL 和 runner 容器；无端口映射、无宿主机卷，数据库目录使用临时 tmpfs。PostgreSQL 就绪后，候选源码复制步骤失败；执行脚本未保留 Docker CLI 的具体错误内容，因此失败原因未查明。按边界立即停止，没有改用其他传输途径或重试。
- 所以正式数据库初始化、只读账号认证和真实 `scan_handoff_timeouts` 业务用例均未执行；工单唯一性、通知/outbox 持久化及真实 Trace 均没有 T2 证据。状态为 `BLOCKED / NOT RUN`，不是测试失败，也不是通过。没有执行迁移、seed、模型或真实订单/退款操作。
- 仅清理本轮按唯一名称创建的 runner、PostgreSQL 和内部网络，逐项复核均已不存在；共享 `agent` 容器仍为原来的 13 个运行容器，本机 QA 槽已释放。没有触碰其他容器或数据卷。
- 这只是本机隔离 PostgreSQL 的尝试结果，不是服务器三角色整页验收、浏览器验收或生产部署验收。当前工作树仍未提交；后续需由维护者查明候选源码复制为何失败，并在获准的隔离时段重新安排 T2，不能把本轮记录计作业务通过。

## 2026-12-08 坐席回复刷新后核验

- 复核确认：工作台原先把待重试正文和操作键放在 React 内存中，刷新后两者都丢失；后端已有 `GET /api/idempotency/operations/{client_key}`，按当前认证身份的租户与操作者查询安全状态摘要。该接口不返回结果正文；坐席回复账本的 `client_key` 是会话、坐席和原操作键的 SHA-256 摘要。
- 复用现有状态契约完成最小前端恢复：当前标签页的 `sessionStorage` 只保存会话号与操作键，不保存回复正文；刷新后用当前坐席标识计算同一摘要并查询。`succeeded + has_result` 确认已提交后，通知坐席并通过原会话历史显示消息；`failed + 非空 error_code + 无结果` 确认未提交，清除恢复标记并允许坐席重新输入；`running`、`uncertain`、404、503、认证变化、摘要不匹配均保持“无法确认”，保留标记、禁用发送，只提供重新查询，不自动重发、不按正文猜测。
- 角色边界：状态请求用当前 JWT 身份，后端按 tenant/user 过滤；前端摘要再绑定当前会话与坐席。若登录人或坐席映射变化而查询不到记录，按未知处理并阻止重发，不能据此判失败。
- 整页验收清单：
  - **已提交**：通知中心显示“已确认提交”；点击通知定位到对应会话，普通会话历史展示已持久化回复；发送区恢复可用。页面不自动 POST 第二次，不展示状态查询结果载荷或操作键。
  - **确认未提交**：通知明确说明“未提交”，正文没有被浏览器恢复；定位会话后可重新输入并显式发送新操作。页面不冒充显示上一条回复，也不自动重放。
  - **无法确认/查询中**：通知与当前会话状态显示“核对中/仍无法确认”，提供只读“重新查询状态”；发送区和发送按钮保持禁用。不得标成成功或失败，不得生成新操作键、自动重发或匹配相同正文。
  - **不应出现**：sessionStorage、URL、Trace 标签或状态提示中不出现回复正文；不出现原始幂等键；不展示其他租户/坐席的操作记录；不把 GET 状态请求的 Trace 说成原业务消息 Trace；不增加确认弹窗或写入副作用。
- Trace 口径：成功回复的业务 Trace 仍关联原持久化 `CSMessage.trace_id`；重试 POST 和状态 GET 都各有自己的请求 Trace，幂等账本状态仅说明操作终态。刷新确认成功后通过会话历史拿回带原 `trace_id` 的消息；失败请求的业务动作 Trace 与状态查询请求 Trace 分开记录。未知状态没有成功/失败业务结论。
- 离线后端回归：`D:\Program Files\workplace\agent\.venv\Scripts\python.exe -m pytest --no-cov -p no:cacheprovider --confcutdir=backend/tests/api backend/tests/api/test_cs_agent_message_idempotency.py -q`，结果 `7 passed`。包含操作者/租户过滤、状态结果白名单及 succeeded/failed/uncertain/running 映射；全部使用假存储/假连接。
- 一次最初的状态契约 pytest 命令加载了仓库全局 `backend/tests/conftest.py`；虽然断言 `6 passed`，日志显示 TaskService 尝试获取 PostgreSQL 连接并超时，所以不计作离线证据且不再用该启动方式重跑。将假连接状态映射覆盖移到 API 目录并用 `--confcutdir=backend/tests/api` 重跑后通过；未执行 SQL 业务写入。
- 前端用例已补：操作键 URL 摘要、sessionStorage 正文排除、刷新后成功/失败/未知三态、未知时重查且不发送。当前 `frontend-cs/node_modules` 不存在；按要求没有安装依赖，Vitest/浏览器结果为 `UNVERIFIED`。真实 PG/Redis、线上页面和整页视觉验收也未运行。

## 2026-12-08 回复状态隔离与三角色服务器验收准备

- 复核到状态查询路由只按可信 tenant/actor 查询；数据库查询只返回未过期行，找不到记录时路由统一返回 `404 NOT_FOUND`，数据库不可用返回 `503`。因此服务端现在无法用 404 区分“请求没入账”“记录过期/已清理”或其他不可见情形。坐席回复终态写入没有设置 `expires_at`，正常新回复记录预期不会由该 TTL 清理。未新增数据库字段或状态后门。
- 对已提交未回执、明确失败、仍未知三类状态的边界保持原保护：只有有终态结果的 `succeeded + has_result` 清除待核对标记；只有明确失败码且无结果清除标记；404、503、running、uncertain、认证变化继续阻止该会话发送，人工重新查询也不自动重发。若账本记录确实缺失或过期，原会话可能长期待确认；没有权威消息/操作关联契约前不解除锁，不按回复正文匹配。
- 逐段核对发现发送过程另有整页共享的 `sendingReply` 布尔值：q1 的 POST 未返回时切到 q2，q2 输入区也会禁用。已在 `WorkbenchPage.tsx` 改为按 conversation ID 管理发送中状态，并保留同会话的并发保护。新增 C06 场景“q1 状态查询 503 → q1 保持锁定 → 处理 q2 → q2 提交成功”；新增 C07 场景“q1 回复 POST 挂起 → q1 仍显示发送中 → 切到 q2 正常发送 → q1 后续回执只更新 q1”。测试在 `frontend-cs/src/cs2/workspace/workbench-page.test.tsx`，因 `frontend-cs/node_modules` 缺失且本轮不安装，Vitest 未运行；修复实际行为因此仍为 `UNVERIFIED`。
- 原有前端合成用例还覆盖刷新后成功回读、确定失败后重新输入、未知状态 404/重新查询期间禁止重发；这些用例也未在本轮重新运行。先前 `backend/tests/api/test_cs_agent_message_idempotency.py` 的 7 项离线状态契约测试通过，但不代表真实 PostgreSQL、账本 TTL 或页面测试。
- 更新 `scripts/verify_cs_release_input.py` 和 `RELEASE-INPUT-20261207.sha256.json`，将当前整个统一候选的 22 个运行文件、23 个测试文件、6 个未跟踪测试和 1 个未跟踪运行文件纳入可核对范围；没有 SQL migration 文件变化。`D:\Python\python.exe -m py_compile scripts/verify_cs_release_input.py` 通过；随后 `D:\Python\python.exe scripts/verify_cs_release_input.py` 输出 `PASS: groups=3 runtime=22 tests=23 untracked_tests=6 base=8b8903dc manifest_sha256=6a217f8201a9b91c0be9c53845632b1b861fecf93cc004fcb75b214bccc9aee3`。此为本地文件清单校验，不是构建或发布。
- 新增 `SERVER-ACCEPTANCE-20261208.md`，按客户 `/customer-service`、坐席/主管 `/cs/*` 路由列出同版门槛、正常三角色流程、权限失败、沙箱退款、持久化/Trace、超时工单和 404/503 恢复检查。人工回复业务 Trace 预期要求 `CSMessage.trace_id` 非空并与 TraceStore 同 ID；不同 HTTP 请求仍各有自己的请求 Trace。当前没有本轮服务器或浏览器执行证据；历史服务器资源和旧版本记录未刷新。现存 API-only 文档给出固定隔离服务启动步骤，但不提供客服浏览器整页入口；只查到停用本批 Compose project 的动作，没有已验证的镜像/数据库回退路径。
- 本轮未连接数据库、Docker、服务器或模型；没有安装依赖、提交、推送、合并或部署。待办是取得经过正常发布的同 SHA 候选镜像、满足资源要求的独立测试服务器与 HTTPS/WSS 入口，然后执行新清单；账本 404 的权威解除/人工核对契约仍未解决。

## 2026-12-19 接手复核：离线回归重跑与两处测试修正（ZCode）

- 按 AGENTS.md 长任务续工规则恢复本工作树。分支 `codex/cs-unified-acceptance-20261207`，HEAD `8b8903d`（2026-12-19 用 `git ls-remote` 核对仍等于远端 main）；工作区保持未提交。本轮只做离线验证与测试文件修正，没有提交、推送、合并、构建镜像或部署，也没有连接 Docker、共享数据库、服务器或模型。
- 依赖复用：`frontend`、`frontend-cs`、`frontend-admin` 的 `node_modules` 以目录联接指向主仓库同名目录（三端 `package.json`、`package-lock.json` 与 HEAD 无差异），没有安装依赖。后端测试使用主仓库 `.venv`（Python 3.10.2）在本工作树根目录运行，被测模块解析到本工作树路径。
- 连库防护：测试进程设置 `PGHOST=127.0.0.1 PGPORT=1 REDIS_URL=redis://127.0.0.1:1/0`，并沿用 `--noconftest` 或 `--confcutdir=backend/tests/api`，避免仓库全局收尾钩子连接本机 5432 或共享栈 5433 的数据库。
- 后端重跑：`backend/tests/customer_service/` 下 7 个文件 `58 passed`（与 12-07 记录一致）；`backend/tests/api/test_cs_agent_message_idempotency.py` `7 passed`（与 12-08 记录一致）；`backend/tests/api/test_cs_admin_agent_message_trace.py` `4 passed`；`部署/cs-acceptance/test_api_only_conversation.py` 与 `test_api_only_smoke.py` `17 passed, 9 subtests passed`；`backend/tests/test_startup_validation.py` 全文件 `65 passed`。
- 修正 1（既有用例未随实现更新）：`scripts/ensure_dbs.py::_apply_business_migrations` 现以 `business_db=` 调用 `pending_readonly_authorization_migrations`，但 `TestReadonlyPassword` 的 `test_ensure_dbs_permission_failure_keeps_role_disabled`、`test_ensure_dbs_skips_barrier_when_authorization_is_current` 仍用 `lambda _conn` 替换该函数，重跑时 `TypeError`；同样两例在干净 main 上通过，属本候选引入。按同文件 12-07 新用例的写法把两个 lambda 改为 `lambda _conn, *, business_db`，并新增"传入库名等于配置的 `agent_business`"断言。未改生产代码，未删断言。
- 修正 2（12-08 新增用例首次类型检查）：`frontend-cs/src/cs2/workspace/workbench-page.test.tsx` 的 `tsc --noEmit` 报 5 处错误——3 处 `[role="tab"]` 查询结果未窄化为 `HTMLElement` 就调用 `.click()`；2 处 `mockResolvedValueOnce` 传入字符串 `error_code`，与未标注返回类型的 mock 初始实现（`error_code: null`）推断冲突。给 3 处查询加 `<HTMLElement>` 泛型，并按文件顶部既有做法给 `getAgentReplyOperationStatus` mock 标注 `Promise<IdempotencyOperationStatus>`。运行时断言未变。
- 前端重跑：坐席端 Vitest 10 个文件 `52 passed`（12-07 记录为 8 个文件 44 passed；本次含 12-08 新增、当时因缺 node_modules 未运行的 `api.test.ts`、`reply-recovery.test.ts` 与 C06/C07 用例）；客户窗口 `customer-service-page.test.tsx` `28 passed`；`frontend` 与 `frontend-cs` 的 `tsc --noEmit --incremental false` 均退出码 0。12-08 两条"Vitest/tsc UNVERIFIED"更新为离线通过；浏览器与整页行为仍不在离线证据范围。
- 其他检查：`git diff --check` 通过；已跟踪与未跟踪 Python 文件 `py_compile` 通过。
- 发布输入清单：因上述两个测试文件变化，`scripts/verify_cs_release_input.py` 校验曾拒绝（拒绝项恰为这两个文件）；以 `--refresh-manifest` 安全刷新并把脚本内固定值同步为新清单 SHA256，复跑输出 `PASS: groups=3 runtime=22 tests=23 untracked_tests=6 base=8b8903dc manifest_sha256=5a03875ee1069cf0a52a41d0330284d5ab98bb97a03d321cada46129bcefaff1`。仍是本地文件清单校验，不是构建或发布。
- 状态：`PAUSED`（离线就绪，等待维护者确认提交与 PR）。未完成项不变：T2 `test_timeout_ticket_maintenance_real_pg.py` 仍为 `BLOCKED / NOT RUN`（需获准的隔离 PostgreSQL）；服务器三角色整页验收未执行；账本 404 的权威解除/人工核对契约未决；`部署/cs-acceptance/` 验收工具是否随 PR 提交待定。
- 前序工作树记录并入：两棵前序工作树 `PROGRESS.md` 中未进入本树的 13 个章节（候选树 5 个、续作树 8 个）已逐字并入 [PROGRESS-PRIOR-WORKTREES-20261207.md](PROGRESS-PRIOR-WORKTREES-20261207.md)；候选树版 `DEMO-ACCEPTANCE-HANDOFF.md`（比续作树版多 27 行）已复制到本任务目录，与来源逐字节一致。候选树独有的 E2E/构建批（`frontend/e2e/*`、Playwright 配置、`cs-acceptance-images.yml`、`部署/cs-acceptance/` 下 4 个文件）未并入，仍只存在于前序工作树。
- 下一步：维护者确认后提交任务分支并走 PR/CI；T2 待隔离数据库时段；两棵前序工作树按 `scripts/worktree_lifecycle.ps1` 处理之前，须先由维护者确认 E2E/构建批的去留（进仓库另立 PR，或仓库外归档）。

## 2026-12-20 接手收尾：提交与 PR（ZCode）

- 维护者指示：不归档，全部接手处理，最终只保留 `enterprise-p0` 在途工作树。据此把本候选按后端 / 坐席端 / 客户窗口 / API-only 验收工具四组提交到分支 `codex/cs-unified-acceptance-20261207`（`c5a0160`、`207d43a`、`b10ffd7`、`690846f`）并推送，PR [#626](https://github.com/Jayus-07/agent/pull/626)。未合并 main、未构建镜像、未部署。
- `部署/cs-acceptance/` 验收工具随本 PR 提交；两棵前序工作树的独有进度记录已并入本目录（见上节）。候选树独有的浏览器 E2E/构建批另分支提报，不在本 PR 内。
- 状态：`PAUSED`，等待 PR 评审与合并。未完成项不变：T2 真库用例、服务器三角色整页验收、账本 404 契约缺口。
- 工作树处理：提交并推送后，按 `scripts/worktree_lifecycle.ps1` 流程移除本工作树——目录联接的 `node_modules` 先用 `rmdir` 摘除，缓存等忽略文件清理，HEAD 游离到 `origin/main` 后执行 `Remove -Apply -ConfirmInactive` 与 `VerifyCloseout`；本地分支保留。需要续改时：`git worktree add <路径> codex/cs-unified-acceptance-20261207`。
