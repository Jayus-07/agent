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
