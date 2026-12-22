# cs-dispatch-timeout-ticket 前序工作树进度记录（并入存档）

> 2026-12-19 并入统一验收工作树。本文件只保存两个前序工作树里没有进入统一验收树的进度与证据记录，
> 章节正文逐字复制；主记录与当前状态见 [PROGRESS.md](PROGRESS.md)。
> 代码层面两棵前序树的业务改动已被统一验收树覆盖或有意排除（E2E/构建批不在统一候选内），本文件不作为验收通过证据。
>
> 2026-12-20 补记（接手收尾）：两棵前序工作树已于 2026-12-20 按 `scripts/worktree_lifecycle.ps1` 收尾移除。
> 下文引用的 `.playwright-mcp/*.png` 截图与 `console-*.log` 均为本机浏览器临时产物，**未进入仓库**（公开仓库不收录运行快照）；
> 需要时按对应章节记录的步骤在本机重新生成，不要把这些路径当作已随库保存的证据。

## 来源 A · cs-acceptance-candidate-20261206

工作树 `C:/Users/wh/.codex/worktrees/cs-acceptance-candidate-20261206/agent`；分支 `codex/cs-acceptance-candidate-20261206`，HEAD `8b8903d`，最后改动 2026-12-07 15:36。
以下 5 个章节仅存在于该工作树，正文逐字保留，未改写、未重新验证。

---

## 2026-12-07 API-only 离线验收准备

- 在 `codex/cs-acceptance-candidate-20261206`（基线 HEAD `8b8903dcc5952ab503a72231f31bb87ccc707802`）新增独立 API-only profile、离线预检、隔离 APISIX 租户映射副本生成器和业务 API 顺序说明；没有改动原四域名浏览器预检门槛、Compose、APISIX 源配置或部署流程。
- 预检固定 HTTP 目标为回环 `/api`，绑定 SSH 双端回环地址；强制后端与网关配置源 SHA 对齐、生成配置 SHA-256 对账、单批隔离数据库/缓存/认证 Redis/队列/租户、沙箱与无模型控制；服务清单排除全部前端。APISIX 生成器只改仓库外副本中 `auth-service`、`sys-register`、`sys-register-captcha` 三条租户映射，路由结构变化即拒绝。
- 预检保留 4 vCPU / 8192 MiB 总内存与 512 MiB 可用内存门槛；磁盘需求按唯一镜像 digest 解包大小 + 数据/日志预留 + 一份后端回退镜像计算。样例中的容量/镜像均留空并预期 fail-closed，不把未知压缩尺寸当作解包预算。
- 通过指定 HTTPS 代理刷新后，候选仓库的 `origin/main` 仍为 `8b8903d`。客服 API 路由与本机 `main`（`157e24d`）定向比对只发现坐席主动转接端点的一处差异；本脚本使用主管 `/reassign` 与坐席 offer 路由，该处变化不影响脚本路径。未将其它工作树的提交搬入候选。
- Python 编译、JSON 解析通过；API-only + 原浏览器 profile 回归共 `25 passed`；样例 profile 预检按预期 `BLOCKED`，列出未填镜像、生成配置、内存和磁盘证据。
- 新增 `api_only_smoke.py`，默认 dry-run；显式执行前需匹配独立只读运行 attestation、隔离服务清单、固定合成三角色用户名和专用会话 ID。脚本禁止代理/重定向、不会自动重试，转人工带稳定幂等键；严格核对转人工、重派、offer、接单、客户刷新后的 conversation/handoff/message ID，且必须是新 handoff。`test_api_only_smoke.py` 只用模拟 HTTP 响应，覆盖默认不发请求、身份/隔离匹配、幂等键、错误脱敏和消息二次回读。
- 本轮 Python 3.10 `py_compile` 通过；API-only profile、smoke runner 和原四域名浏览器 profile 离线回归 `34 passed`，本轮新增/修改的 API-only Python 文件行宽均不超过 88 列。样例 smoke 命令按预期 `BLOCKED`，未发网络请求。新增写链路测试仍是“纯离线契约模拟”，不算登录、数据库、派单、通知或线上验收。
- 最新已知 `agent-hk` 只读状态仍是旧 revision `1aa3693`、没有隔离客服项目或本候选镜像；总内存约 7.8 GiB，低于 8 GiB 门槛，可用约 3.1 GiB，Docker 数据盘余 4.9 GiB，但本候选及隔离基础镜像解包大小未证实。当前仓库 APISIX 源配置把公开登录/注册租户注入固定为 `default`；本地副本生成器已准备，但尚未装载到任何服务器。
- 当时尚未运行 API 登录或写链路：同版隔离服务、目标服务器资源及镜像预算、正常创建的隔离租户/三角色都未证明，且没有空会话 REST 端点。后续核对确认现有 `ConversationManager.create` 可用于无模型合成会话准备，并补了仅离线测试过的受限创建器；具体证据和边界见下方 2026-12-07 后续记录及 [`API-ONLY.md`](../../../部署/cs-acceptance/API-ONLY.md)。


---

## 2026-12-07 API-only 无模型合成会话准备

- 确认现有 `ConversationManager.create` 可以建立无消息的客服 `open/ai` 会话：它用 ORM 在事务中写入会话行，不调用模型，也没有要求增加新 API。创建器先经隔离 APISIX 对 `<runId>-customer` 正常登录并核对返回用户名、角色和租户，再调用 `ConversationManager.create`，提交后用 `get_by_owner` 按 conversation/user/tenant 重新读取。
- 新增 `部署/cs-acceptance/create_api_only_conversation.py`。它只在 `--execute` 时执行写入；执行前拒绝生产模式、非隔离镜像/网络标记、版本或 gateway digest 不匹配、非回环 SSH 目标、未隔离的数据库/Redis/队列空间、前端/模型/退款/外部回调启用、资源或磁盘证据不足，以及非本批服务地址。应用 DB 目标须为本隔离网络内 `postgres:5432` 或 `pgbouncer:6432`，且连接客服使用的 `agent_memory`；DB 服务与卷仍须从独立 Compose project 只读核实。标准 Dockerfile 不包含 `部署/`，脚本没有加入生产镜像或路由。
- 会话 ID 由 `runId + attemptId` 确定生成；重复 attempt 若已有同 ID 会停止，不另建第二条。创建后复读用于验证持久化。只输出后续 smoke 使用的 manifest，包含隔离版本、合成会话 ID、租户、创建时间和 customer user ID 哈希，不包含账号、口令、令牌或原始 user ID。
- 更新 `api_only_smoke.py` 使用 manifest，并把普通登录后得到的 customer user ID 哈希与创建时对账；attestation 增加 `isolatedNetwork`，须由服务器只读盘点填写。`API-ONLY.md` 已更新会话准备步骤、隔离容器暂存边界和运行前置。
- Python 3.10 `py_compile` 通过；定向离线契约回归 `41 passed`（创建器 7、smoke 9、API-only profile 10、原四域名 profile 15），只用 mock login/session/manager，无数据库连接。未运行 Docker、SSH、服务器、真实登录、模型或业务 API；没有提交、推送、CI 或部署。
- 当前服务器与资源状态没有本轮重查，仍沿用上一份只读证据：旧 revision `1aa3693`、无隔离 API-only project/候选镜像，总内存低于 8 GiB，磁盘与候选镜像解包预算未证明。因此本次只证明“现有服务层有无模型的创建方式且有离线保护”，不代表可在该服务器执行或通过客服闭环验收。后续需先有满足既有资源门槛、拥有单独数据库/Redis/队列/卷的隔离服务器环境，再创建正常租户和三角色专用账号，核实同版镜像和网络 attestation，最后才可在隔离 app 容器暂存创建器并执行完整写链路。


---

## 2026-12-07 C04/C05 合成回归

- C04 首次复跑发现真实 UI 缺口：React `submitting` 状态更新前的同一帧双击会调用两次确认 API。确认卡现在用同步 `ref` 作提交闸门；同场景客户页测试验证第二击不发请求、按钮禁用、完成后刷新不显示待确认卡或“已退款”。取消测试确认调用取消决定且不显示申请成功/已退款；后端业务 Mock 流程先断言取消没有申请，再对同一 `proposal_id`、不同 `client_action_id` 重放，结果为 `duplicate` 且仍只有一张 `pending_review` 沙箱申请、资金未退回。
- C05 首次复跑发现另一真实恢复缺口：选择历史会话时取 handoff 状态失败会被当成 `none`，因此不会启动人工会话轮询，网络恢复后用户端无法追上坐席状态/消息。增加“状态尚未知”标记；仅此状态每 3 秒重试读取权威状态，成功读取 `none` 后停止，若读到人工状态则进入既有消息/状态轮询。页面回归模拟断网后恢复，验证客户 `conv-q1` 与坐席工作台相同会话、主管合成重派事件的 `handoff-c05-synthetic` offer、接单版本 `7` 及坐席回复均对齐。
- 实际定向验证：`frontend` 客户页 Vitest `28 passed`；该包 `tsc --noEmit --pretty false` 通过。`frontend-cs` 工作台 + 主管会话管理 Vitest `15 passed`；该包 TypeScript 检查通过。后端 HTTP 业务 Mock + 内存确认存储重复重放及主管定向重派事件 `2 passed`（`--no-cov -p no:cacheprovider`）。Vite 均只提示现有配置加载器警告。
- 后端 pytest 导入时，已有 `TaskService.ensure_schema` 初始化钩子尝试连接本机 `localhost:5432`，因无数据库密码而连接失败；未建立数据库会话、未读取或改写业务数据。上述退款用例业务调用走内存 FastAPI Mock 和内存确认存储，不能视为 PostgreSQL 集成验证。
- 本轮全部是本地合成夹具与组件测试，不代表服务器、生产部署、真实 WebSocket、真实客户端网络或手机实测通过；未连服务器/共享 Docker、未使用真实账号订单或退款，未提交、推送或部署。候选工作树仍有此前任务的其他未提交改动，均保留。


---

## 2026-12-07 API-only 同版/数据库/Trace 预检

- 继续在客服候选工作树 `C:/Users/wh/.codex/worktrees/cs-acceptance-candidate-20261206/agent`，分支 `codex/cs-acceptance-candidate-20261206`，HEAD `8b8903dcc5952ab503a72231f31bb87ccc707802`。编辑前确认 API-only 相关文件没有本轮未提交差异；此前客服/其他任务未提交内容保持原样。
- 新增 `部署/cs-acceptance/api_only_runtime_preflight.py`：先核验正式 `production-image-digests.json` 四镜像、commit 和 profile backend digest；要求干净 checkout SHA 对齐；只对 profile 指定的 Compose project 使用 Docker 只读 inspect。运行服务必须精确符合 API-only 清单；app、dispatcher、db-migrate 同 backend digest 与 revision；db-migrate 退出码为 0；APISIX/PG/三类 Redis/PgBouncer digest、项目内部网络、项目卷、回环 4380 端口、只读 APISIX 配置挂载及含 runId 的 eval 路径都要匹配。
- 预检不输出容器环境。它从 app 进程只取脱敏后的 PG/Redis 主机、端口、库名；在核实镜像和隔离后，用既有 `backend/scripts/verify_migration_state.py` 只读核对 agent_memory/agent_business 台账，再从 `/health` 只取构建 SHA、迁移水位和两库 schema 状态。缺 project、任一配置不符、未知数据库状态、schema 漂移或迁移失败都退出 `BLOCKED`，不会启停容器或写数据库。
- 更新 `api_only_smoke.py`：要求会话首次读取确实为空、未有 handoff；转人工、主管 `/reassign`、坐席 offer/accept/发消息后，客户刷新回读；主管再用正式详情/Trace API 复读 DB 消息，并要求非空 `CSMessage.trace_id` 集合与 TraceStore 的 ID 完全一致。当前无模型合成会话中预期集合为空；所有 REST 的 `X-Trace-Id` 是逐请求编号，以 `conversation_id → handoff_id → message_id` 连业务状态，不伪称为同一个业务 Trace。最后坐席关闭本次合成 handoff，客户回读 `closed`，避免留下活动会话。
- 更新 `部署/cs-acceptance/API-ONLY.md`，给出无域名、无浏览器的 GitHub manifest/服务器只读预检命令、必需同版关系、客户/主管/坐席 API 路径、Trace 对账边界和清理顺序。正式镜像清单中 frontend/admin/cs 只用于证明完整 release artifact；API-only 不启动前端。
- 镜像覆盖结论：已记录 Actions `47549055304` 为 `8b8903d` 四镜像与 digest manifest 发布成功；部署预检 `47549228319` 失败、部署被跳过，不是线上版本。当前工作树 `backend/config/customer_service.py` 和 `backend/customer_service/handoff/dispatch/reaper.py` 的超时处理改动未提交，8b8903d 镜像不含它们。迁移 `159_cs_timeout_ticket_summary_jobs.sql` 已在该 SHA；仍需同版 app/db-migrate 与实际数据库水位通过，不能用 schema 到位代替 reaper 行为验收。主管派单也须实际 API 行为验证，镜像 SHA 本身不证明 409 已修复。
- 实际离线验证：Python 3.10 `py_compile` 覆盖 runtime preflight、runtime tests、smoke、smoke tests、profile 与 profile tests，通过；`unittest` 定向 `26 passed`；本轮 Python 文件均不超 88 列；`git diff --check` 通过，唯一提示是既有 `frontend/e2e/cs-pending-confirmation.spec.ts` CRLF/LF 行尾提示。未启动 Docker、未连服务器/数据库/模型，未执行登录或业务 API，未触发 CI、提交、推送或部署。
- 服务器和 API 三角色实测仍 `UNVERIFIED`。此前只读事实是服务器 `1aa3693`、无客服隔离 project，内存低于 8 GiB；本轮未重新核对。当前候选工作树有未提交源代码，新增预检也会拒绝脏 checkout；必须先在正式流程取得包含目标修复的干净 main release artifact，再在资源与隔离条件满足的客服专用 project 运行预检和合成 API 链路。没有用旧栈或纯模拟结果冒充通过。


---

## 2026-12-07 API-only 部署入口补全

- 补 `docker-compose.api-only.yml` 薄覆盖层，沿用根 Compose、4C8G 资源层、release digest 层和客服隔离层。它把隔离租户 APISIX 配置以只读方式挂入、保持内部网络和回环 API 入口、让三种前端仅在显式浏览器 profile 启用，并把 `beat` 与 `maintenance-worker` 加进客服同版服务清单。没有启动 Docker 或解析含凭据的 Compose 环境。
- 静态 profile/Compose 预检现在要求维护 worker 与 beat 存在；runtime inspect 要求 `app`、`cs-dispatcher`、`maintenance-worker`、`beat`、`db-migrate` 均匹配 manifest backend digest 和同一 source revision，且 migration 成功。它也只接受 app/maintenance 的 runId 专属评测目录和三项精确只读 APISIX 源挂载；额外 bind（即使只读）、共享网络/卷、额外服务或非回环端口都会阻断。
- API smoke 先对不存在的本批坐席做定向重派，必须返回 `409`，再验证有效主管重派、坐席邀请/接单、客户消息两次刷新、主管详情持久化及 TraceStore 对账，最后关单。请求级 Trace ID 各自不同；业务关系通过 conversation/handoff/message ID 对齐，当前无模型合成消息的业务 Trace 集合应为空。
- API-only 服务器命令和清理顺序已写入 `部署/cs-acceptance/API-ONLY.md`。目前正式 artifact `8b8903d` 包含 #624 的超时工单核心实现和 `159_cs_timeout_ticket_summary_jobs.sql`；当前未提交的 `CS_TIMEOUT_TICKET_SUMMARY_ENABLED` 开关/reaper 调度短路不在 artifact。新运行清单包含超时所需同版 beat/maintenance worker，但现有 smoke 尚未覆盖“无可接坐席→等待超时→只建一张关联工单”，也因无模型配置而不验证摘要超时后的回填；这两项仍不能判通过。
- Python 3.10 `py_compile` 通过；客服 API-only 四组离线测试 `37 passed`，包含 Compose YAML 解析、私网/绑定合同、manifest 版本/摘要、非法目标 409、正常客户/主管/坐席 API 序列以及数据库/Trace 对账断言。样例 profile 按预期 `BLOCKED`（镜像 digest、资源与磁盘预算仍为空）；未启动 Docker、连接服务器/数据库、登录、调用模型或写业务数据，也未提交、推送、触发 CI 或部署。
- 生产实测未更新：上次已知线上 revision `1aa3693`，无隔离客服项目且主机低于 8 GiB 门槛；本轮没有重查。当前分支 `8b8903dcc5952ab503a72231f31bb87ccc707802` 与现有发布证据分开标注，不宣称线上版本或完整客服功能通过。所有既有 dirty/untracked 修改均保留。
- 现有 `8b8903d` 清单对应的干净 checkout 没有本轮新增的 Compose 覆盖/脚本，因此不能直接执行这套新入口；须按 PR 合入后取得包含该入口与待验产品改动的 main SHA 和新 manifest，当前没有提交或触发发布。

---

## 来源 B · cs-closeout-progress

工作树 `C:/Users/wh/.codex/worktrees/cs-closeout-progress/agent`；分支 `codex/cs-timeout-single-ticket-20261206`，HEAD `fe9b2dd`，最后改动 2026-12-07 16:28。
以下 8 个章节仅存在于该工作树，正文逐字保留，未改写、未重新验证（原文为 CRLF/LF 混合换行，此处保持原样）。

---

## 2026-12-06 线上复核（未发布、未改生产配置）

- 恢复时刷新 `origin/main`：`8b8903dcc5952ab503a72231f31bb87ccc707802`。当前客服任务工作树仍是 `C:\Users\wh\.codex\worktrees\cs-closeout-progress\agent`，分支 `codex/cs-timeout-single-ticket-20261206`，HEAD `fe9b2dd24fab34cfc8e89aa52faa6319ce9c31cc`；浏览器证据 `.playwright-mcp/` 保留。没有改代码、没有提交、没有合并。
- SSH 只读检查 app、frontend-cs、cs-dispatcher、rag-service、maintenance-worker，五个容器均健康，实际镜像 revision 均为 `1aa3693a170464599150d9a9267cf89fbb0a8705`。最近成功部署 run `46832223864` 对应同一 SHA。main 上 #622/#623 排版修复及 #624 超时工单修复尚未在生产运行。
- 最新部署 run `47549228319`（main `8b8903d`）失败在 `Preflight deployment runner`，日志明确是生产环境配置校验不通过；`Pull and deploy the verified digests` 被跳过。缺项/不合规项为生产 MCP OAuth 模式、工具审批模式、MCP 域 profile、IdP issuer/introspection/client 配置、出站白名单和 Knowledge/Data/Results 域资源 URL。不是镜像构建失败；没有绕门禁、改服务器配置或触发部署。PR #615 仍是开放的 IdP 来源核对文档；MCP 由另一工作树处理，本客服任务未碰该工作树。
- 生产派单器环境 `CS_DISPATCH_MODE=off`、接入期限 30 秒；app 环境未单独设置派单模式。main 配置代码说明 `off` 关闭自动派单算法，不停回收/事件投递；主管手动重派是独立接口 `/api/cs/handoffs/{handoff_id}/reassign` 并要求主管角色。此结论是配置与代码核对，不是线上主管操作验收；已有普通坐席会话可用，但没有主管会话，本轮没有触发 handoff 或坐席通知。
- 在公网明确标注“演示数据”的客服窗口完成两条合成知识问答，分别等待约 32 秒和 15 秒后得到答复，均命中知识。固定等待时限问答回答“没有固定承诺”；沙箱退款知识问答回答“审核只更新申请和审核记录，不改变钱包余额”。语义结果通过，但客户窗口仍原样显示 Markdown 标记、内部来源名、检索分数、过滤标记、引用编号和内部 ID，排版验收失败。截图和页面快照在 `.playwright-mcp/page-2026-12-05T18-43-22-118Z.png`、`.playwright-mcp/page-2026-12-05T18-42-22-302Z.yml`、`.playwright-mcp/page-2026-12-05T18-44-55-081Z.yml`。
- 点击“申请退款”快捷入口后，演示客服自动发出一条“我要申请退款”消息并展示一张已有退款申请状态的演示订单。没有选择订单或提交退款，以免改动已有订单。没有发起真实退款、外部通知或新的资料上传。沙箱退款 FAQ 文案已在知识问答层实测；订单选择、驳回和退款状态流转仍未验。
- RAG 只读监控：rag-service healthy，内存 `292.3MiB / 1.25GiB`；Prometheus 中 `agent-platform-app` 与 `rag-service` target 为 up，`alertmanager` target 为 down。`RagRejectRateHigh`、`RagHitRateLow` 当前 firing；OOM、服务不可用、重启和内存接近上限规则当前 inactive。未向外部渠道发送测试告警，因此告警实际送达仍未验。
- 已有普通坐席会话可用。直达 `/cs/tickets` 页面提示需要 supervisor 权限；`GET /api/cs/tickets/admin/list?limit=100` 实际返回 403，`/api/cs/agents/me/status` 返回 200。普通坐席不能查看工单管理已通过生产权限核验。没有主管会话；质检评分/申诉、AI 建议采用、退款驳回、主管派单/坐席接单/客户状态、移动端真实软键盘和多卡混排仍未完成实机验收。未尝试旧账号信息。
- 本轮在公网演示会话写入三条合成消息（两条知识问答和一条快捷退款咨询）；未选订单、未建/改退款申请、未派单、未更改生产配置或容器。实际耗时：生产版本与配置 SSH 核对约 7 秒；Prometheus/RAG 只读核对约 10 秒；两次知识答复的页面等待约 32 秒和 15 秒；项目地图生成约 1 秒。其余工具调用未统一计时，不补造总耗时。
- 脱敏一页项目地图：`D:\tmp\cs-demo-map-20261206.md`。DEFECTS.md 与结项报告暂不核销，需等生产修复部署并完成角色化实测后再更新。
- 下一步：等待 MCP 任务给出获准的生产 IdP/域配置来源并通过正式预检；在不切生产的前提下先补齐已登录专用坐席/主管会话或确认现有专用会话，然后完成派单闭环与坐席端核验。生产新版部署必须走受保护 workflow，不能绕过门禁；部署和配置变更不在本轮授权范围内。


---

## 2026-12-06 客服答复与沙箱卡片本机复验

- 本轮仅在客服工作树 `C:\Users\wh\.codex\worktrees\cs-closeout-progress\agent` 验证；`origin/main` 为 `8b8903dcc5952ab503a72231f31bb87ccc707802`，工作树 HEAD `fe9b2dd24fab34cfc8e89aa52faa6319ce9c31cc`。答复组件、退款确认卡和对应页面测试在修改前与最新 main 一致。
- 复现 #622/#623 相关答复格式缺口：引用区与正文拼在同一行时，清理逻辑未识别 `--- ### 参考文献`；客户页面会看到内部文件路径、检索分数和引用标记。现已让客户答复隐藏整个来源尾段，不输出文件名、分数或引用编号。
- 沙箱确认卡按钮原来仍叫“确认退款”。现改为“提交审核申请”，并将说明改成提交后只进入沙箱人工审核、只记录申请、不改变钱包余额。
- 最新客服页面定向测试 `npm test -- src/cs2/customer-service-page.test.tsx`：`23 passed`；覆盖单行来源尾段隐藏、状态和下一步保留、沙箱按钮文案及余额不变说明。`git diff --check` 通过。
- 浏览器用当前工作树的真实答复、确认卡和工单卡组件，配合本地合成响应做前后对照；桌面宽度 1440、窄屏 390，均无横向溢出，修复后浏览器控制台无错误。截图：`.playwright-mcp/cs-answer-coherent-before-desktop-20261206.png`、`.playwright-mcp/cs-answer-coherent-after-desktop-20261206.png`、`.playwright-mcp/cs-answer-coherent-before-mobile-20261206.png`、`.playwright-mcp/cs-answer-coherent-after-mobile-20261206.png`。
- 这是本机组件预览与定向回归，不是完整登录页面或后端集成验收；所有请求为合成数据，没有访问公网客服页面、生产接口、真实账号或会话，也没有触发退款。修复尚未提交、推送、合并或部署；生产仍按上一条记录中的版本与门禁状态，不能据本轮判定线上已修复。
- 后续：若要上线，按仓库规则先审 Diff、再走 PR 和正式发布门禁；之后还需在获准的专用环境复验线上知识命中、完整客服闭环及其余未验功能。此前生产预检阻塞与其他客服验收项继续保持未通过/未验，不因本机结果核销。


---

## 2026-12-06 客服实际路由本机浏览器回归

- 在同一客服工作树 `codex/cs-timeout-single-ticket-20261206`、HEAD `fe9b2dd24fab34cfc8e89aa52faa6319ce9c31cc`，用独立 Next 开发服务打开实际 `/customer-service` 路由，视口 390×844。为了通过页面登录门槛，只在隔离浏览器中使用本机合成身份；没有运行真实登录、接触真实账号或调用生产/共享后端。
- 用临时、确定性的本地 `/api/cs/*` 夹具覆盖当前会话、消息、待确认操作及退款/工单读取；其余 API 上游指向未监听的本机端口。夹具只服务本机测试，结束时已删除；Next 服务已停止。
- 回复路径：发送合成留言得到本机 POST 200；刷新后从个人中心重新打开会话，留言、人工接入状态和退款待确认卡均恢复。确认路径：提交后本地 POST 200，卡片消失；刷新并重开后保留“审核申请已提交；钱包余额未改变”的结果，不再显示待确认卡，退款申请数量为 1。取消路径：本地 POST 200，显示“已取消申请，没有创建退款审核记录”；刷新并重开后该结果保留、待确认卡消失，退款申请数量仍为 1，取消未新增审核申请。
- 390px 页面没有整页横向溢出；站点导航和快捷入口是各自可横向滚动的栏。客服答复没有露出原始 Markdown、内部资料路径、检索分数或引用编号；沙箱按钮和说明保持为“提交审核申请”，并明确钱包余额不变。浏览器控制台错误数为 0。
- 截图保存在 `.playwright-mcp/`：`cs-real-route-before-actions-390-20261206.png`、`cs-real-route-reply-390-20261206.png`、`cs-real-route-confirm-restored-390-20261206.png`、`cs-real-route-cancel-restored-390-20261206.png`，另保留确认/取消动作后的视图。
- 通过范围是客服前端真实路由 + 本机合成 API 夹具，不是后端联调或真实账号验收；实体手机、原生软键盘、共享/生产服务仍未验。本轮无产品代码改动、未提交/推送/合并/部署；临时接口已清理，原有组件与页面测试改动继续保留。


---

## 2026-12-06 #624 超时工单定向回归

- 当前分支 `codex/cs-timeout-single-ticket-20261206`，HEAD `fe9b2dd24fab34cfc8e89aa52faa6319ce9c31cc`。解释器为 `D:/Program Files/workplace/agent/.venv/Scripts/python.exe`。PowerShell 将 PGHOST 设为 `127.0.0.1`、PGPORT 设为 `1`、PGPASSWORD 置空、MEMORY_PGDATABASE 设为 `cs_timeout_test_no_db`，日志写入 D:/tmp。运行命令：
  `python -m pytest --confcutdir=backend/tests/customer_service backend/tests/customer_service/test_dispatch_reaper.py::test_total_deadline_creates_ticket_and_notice backend/tests/customer_service/test_dispatch_reaper.py::test_repeated_timeout_scan_creates_only_one_ticket backend/tests/customer_service/test_dispatch_reaper.py::test_timeout_ticket_does_not_wait_for_summary backend/tests/customer_service/test_timeout_ticket_summary_jobs.py::test_failed_summary_retries_and_success_updates_existing_ticket backend/tests/customer_service/test_timeout_ticket_summary_jobs.py::test_parallel_summary_scans_claim_only_once backend/tests/customer_service/test_timeout_ticket_summary_jobs.py::test_pending_summary_retry_is_scheduled_without_waiting backend/tests/customer_service/test_maintenance.py::TestMaintenanceScans::test_handoff_scan_does_not_wait_for_summary_retry -q --no-cov -p no:cacheprovider`
  结果 `7 passed in 3.19s`。
- 第一次普通 pytest 调用输出 `7 passed in 22.61s`，但仓库根 `backend/tests/conftest.py` 的 `pytest_sessionfinish` 会调用 RAG migration residue guard，继而调用 `TaskService.ensure_schema()` 连接 MEMORY PostgreSQL。连接池在 15 秒后未能取得连接并在建表/清理前失败；没有成功查询、DDL 或清理，但这次调用确实尝试了数据库连接。实际配置的连接目标未读取，因此不能把第一轮记作完全隔离。
- 为避免再次触碰任何共享库，最终通过 `--confcutdir=backend/tests/customer_service` 跳过该全局清理钩子，并将 PostgreSQL 目标钉到不可达的 `127.0.0.1:1`、使用测试库名后重跑；7 项全部通过。客服状态机使用 `FakeSession`，摘要任务用内存 `_SummaryDb`；本次通过结果没有成功建立数据库连接。
- 通知只验证内存假会话里出现 system `CSMessage` 和带工单号的 outbox `CSEvent`；未验证数据库持久化、outbox relay、WebSocket 或真实通知送达。重复工单验证是受控假仓储的顺序重复扫描；真实 PostgreSQL 多进程锁/唯一约束竞争仍未验。
- 只读查看 Docker 状态发现共享 `agent` 项目有运行容器；本轮未启动、exec、连接或改动容器/共享栈。生产、真实订单、真实账号和付费模型均未使用；本轮无产品代码改动或提交/推送/合并/部署。


---

## 2026-12-06 坐席/主管工单权限界面本机复核

- 仍在客服隔离工作树 `codex/cs-timeout-single-ticket-20261206`、HEAD `fe9b2dd24fab34cfc8e89aa52faa6319ce9c31cc`。没有访问生产、共享栈、真实账号或真实业务数据；用本机 Next 开发服务 `127.0.0.1:4311` 和只含合成坐席/主管、合成工单的本地接口夹具 `127.0.0.1:49191` 跑了实际 `/cs/tickets` 页面。复核结束后已停止两个服务并删除临时夹具脚本。
- 修前实际页面证据确认两个缺口：普通坐席直达 `/cs/tickets` 收到 403 后仍看见状态/类型筛选和“点击左侧工单”提示；主管对已被并发操作关闭的工单收到 409 后，页面仍显示“待受理”并保留“受理/关闭”。截图：`.playwright-mcp/cs-agent-deep-link-before-20261206.png`、`.playwright-mcp/cs-supervisor-stale-before-20261206.png`。
- 局部修复 `frontend-cs/src/cs2/TicketsAdminPage.tsx`：只有明确的 403 才显示权限拒绝页；拒绝页不再展示筛选、空详情或工单操作；网络/服务错误单独显示可重试的加载失败提示。流转返回 409 或其他失败时重新获取列表并同步/清除选中工单，关闭态不再出现过期按钮；提交过程中禁用流转按钮。
- 用真实 `/cs/*` 路由复验后，普通坐席导航只显示工作台、会话、质检、知识四项；直接打开工单路径时明确说明无权，筛选和处理控件均隐藏。主管模拟并发关单后，页面刷新为“已关闭”并移除操作区。修后截图：`.playwright-mcp/cs-agent-deep-link-after-20261206.png`、`.playwright-mcp/cs-supervisor-stale-after-20261206.png`。
- 同一两条路径随后在桌面视口 1280×900 复验，导航和页面状态可读，主管已关闭工单没有任何流转按钮；截图 `.playwright-mcp/cs-agent-deep-link-after-desktop-20261206.png`、`.playwright-mcp/cs-supervisor-stale-after-desktop-20261206.png`。
- 额外发现：坐席状态接口不可达时，工作台之前把未确认身份显示成“客服坐席”。`frontend-cs/src/cs2/WorkstationShell.tsx` 现在在核验中/状态不可用时准确显示“正在核验客服身份”/“客服权限暂不可用”，主管入口仍按安全默认隐藏；本机断开合成接口后的页面截图为 `.playwright-mcp/cs-supervisor-status-unavailable-20261206.png`。
- 定向前端回归：`npm test -- src/cs2/workstation-shell.test.tsx src/cs2/nav.test.ts src/cs2/tickets-admin-page.test.tsx`，结果 3 个测试文件、9 项全部通过。新增 `frontend-cs/src/cs2/tickets-admin-page.test.tsx` 覆盖普通坐席 403、409 后状态刷新/过期按钮移除、网络错误不冒充权限错误；工作台测试新增状态接口不可用时保持受限导航并显示准确标签。`git diff --check` 无空白错误。
- 上述结果仅代表本机合成身份、接口夹具和浏览器页面；不代表生产或真实登录验收。未运行后端 pytest、数据库、共享栈或完整前端构建。代码和测试保持未提交；未推送、创建/更新 PR、合并或部署。


---

## 2026-12-06 三角色权限缺口与共享栈基线

- 本轮只读检查共享 Compose `agent`：13 个容器运行，宿主机可用内存约 1.83 GiB。`agent-app-1`、dispatcher、maintenance worker 报告 OCI revision `c7d6729`；`agent-frontend-1` 来自客服移动端旧工作树、没有 revision 标签；没有 `frontend-cs` 容器。容器来源混合多个工作树，无法证明没人使用，所以没有替换、重启或 exec 任何服务，也没有启动第二套栈。
- 只读页面检查：旧前端 `127.0.0.1:3100/customer-service` 返回 200；`/cs/workspace`、`/cs/conversations`、`/cs/tickets`、`/cs/refunds`、`/cs/qa`、`/cs/dashboard`、`/cs/knowledge` 均返回 404；后端 `127.0.0.1:8000/health` 返回 200。健康页只证明旧后端存活，不证明新客服候选版已部署。生产未访问。
- 没有读取凭据、环境变量或数据库。仓库内测试 mock 的合成用户/订单 ID 不等于可登录账号；因此当前不能确认共享服务已有合成客服账号或测试租户，也不能安全做真实登录闭环。按授权立即释放共享栈验收时段；没有停用其他会话可能在用的容器。
- 最新本地 `origin/main` 为 `8b8903dcc5952ab503a72231f31bb87ccc707802`；客服工作树 HEAD 为 `fe9b2dd24fab34cfc8e89aa52faa6319ce9c31cc`，相对它是 2 个仅本分支提交、1 个仅 main 提交。当前前端验证只代表该客服工作树及合成数据，不代表最新 main 的完整候选版或生产。
- 确认三处页面/权限不一致并做了小修：普通坐席会话详情不再显示只允许主管使用的“重派/退回队列”；数据看板仍向坐席开放并标记“个人”范围（后端已有 `scope=self` 的查询）；退款审核 403 时显示无权限说明并隐藏审核控件，加载失败时清空旧队列并提供重试。后端角色、租户、目标坐席和并发校验均未改。
- 本机定向回归：`cd frontend-cs; npm test -- --no-file-parallelism src/cs2/nav.test.ts src/cs2/workstation-shell.test.tsx src/cs2/conversations-admin.test.tsx src/app/cs/refunds/page.test.tsx src/app/cs/dashboard/page.test.tsx`，5 个文件、18 项通过；`frontend-cs/node_modules/.bin/tsc.cmd --noEmit --pretty false` 退出码 0；`git diff --check` 通过。Vite 输出一条现存 configLoader 兼容性提示，不影响测试退出码。

### 页面/角色验收矩阵（当前证据）

| 角色 | 页面与应出现的内容/动作 | 不应出现的内容/状态 | 本轮证据与边界 |
| --- | --- | --- | --- |
| 客户 | `/customer-service`：客服答复、人工排队/接入状态、工单卡、退款“提交审核申请”卡；加载/失败提示与下一步清楚；窄屏聊天和卡片可操作 | 原始 Markdown、内部来源路径/检索分数/引用编号；把沙箱申请说成到账；主管操作、Trace 内部链接 | 12/06 本机实际客服路由配本地合成 API 在 390px 验了刷新恢复、回复、退款确认/取消；合成组件及客服页用例此前通过。共享栈 200 是旧页面基线，生产新版未验；真实手机键盘未验 |
| 坐席 | `/cs/workspace`：本人状态、待接入/定向 offer、本人可接单会话、消息和下一步；`/cs/conversations`：允许范围内会话详情和 Trace；`/cs/qa`：本人任务、评分和申诉；`/cs/dashboard`：个人数据；`/cs/knowledge`：可用知识和搜索 | `/cs/tickets` 管理和 `/cs/refunds` 审核入口；会话详情里的主管重派/退回；身份状态未知时误显示为普通坐席 | 菜单及状态不可用用例、会话按钮权限、个人看板范围、退款 403 均有本机合成 Vitest 证据；工单页坐席深链接曾用本机真实路由+夹具验为明确 403 页面。共享旧前端没有这些 `/cs/*` 路由；本轮未用真实账号登录 |
| 主管 | `/cs/workspace`：团队状态和待处理队列；`/cs/conversations`：可看会话/Trace，重派目标、服务端原因和反馈一致；`/cs/tickets`：队列/详情/受理状态；`/cs/refunds`：申请详情、必填意见、沙箱提示和审核记录；`/cs/qa`：团队质检/申诉处理；`/cs/dashboard`：全租户数据；`/cs/knowledge`：团队知识能力（具体授权仍按后端） | 空结果冒充加载失败；加载失败仍展示旧数据或可操作过期工单；把退款申请当成钱包余额变化；跨租户数据 | 主管导航、会话重派 409 提示、工单并发关闭后刷新、退款审核交互已有合成测试/本机路由证据。没有当前共享服务候选前端、专用账号或新版生产证据，主管整页/跨租户/实际 WS 邀请均未在本轮线上验收 |
| 各角色状态 | 每个页面都应有明确加载、空、网络失败、403/无权、窄屏表现；写操作中禁重复提交；服务端拒绝原因可理解 | 权限未知时放开主管入口；请求失败静默显示“暂无数据”；刷新/并发后保留过期操作 | 退款增加初始 loading、403 专页和网络失败重试；工单旧状态清理已有页面测试。本轮没有在实际 `/cs/*` 浏览器路由上逐页走完所有状态；窄屏 `/cs/*` 未测，不能写成全端通过 |

### 新版线上演示路径与关联证据

| 顺序 | 合成操作与预期 | 现场应记录的关联字段 | 通过条件 |
| --- | --- | --- | --- |
| 1. 客户排队 | 新建专用合成会话，触发转人工；客户看到排队中、预计下一步，不产生真实订单/退款 | `conversation_id`、首条 `trace_id`、状态时间 | 客户页和主管列表指向同一会话，租户范围一致 |
| 2. 坐席接入 | 合成坐席在线、允许接单且低于并发上限；收到指定 offer 后接单并回复 | 同一 `conversation_id`、`handoff_id`、offer/event ID、接单时间 | 服务端从 `waiting_human/agent_offered` 进入 `human_active`，坐席/客户消息可见；非目标坐席不能代发言 |
| 3. 主管定向派单 | 主管选在线且有资格的目标；目标端收到邀请并可接单；再用越权角色/无效目标验证明确拒绝 | `conversation_id`、`handoff_id`、目标 agent ID、`assignment_version`、事件/Trace ID、HTTP 状态与 detail | 合法目标收到可接单邀请；非法/超并发/跨租户/非主管请求分别被服务端拒绝；页面显示真实拒绝原因 |
| 4. 超时关单 | 另建专用会话不接单，等待正式 timeout/reaper；重复扫描只观察或通过获准测试入口触发 | `conversation_id`、`handoff_id`、单个 `ticket_id`、outbox/event ID、`trace_id` | 超时后会话关闭且恰有一张关联工单，客户能看到通知；重复调度不重复建单；摘要超时不阻止关单，后续回填同一工单 |
| 5. 退款审核申请 | 只用合成沙箱订单；提交一次后立即重复提交/重放同一操作 | 合成 `order_id`、`conversation_id`、`refund_request_id`、幂等键/请求结果、前后钱包余额 | 只有一条 `pending_review` 申请；余额不变；客户文案只说已提交审核，主管页能追溯同一申请；不做真实退款 |
| 6. 追溯与页面状态 | 客户、坐席、主管分别刷新相同会话；检查消息、工单、退款、QA/申诉和 Trace 的权限边界及窄屏反馈 | `conversation_id` → `handoff_id`/`ticket_id`/`refund_request_id` → `trace_id`，以及操作者角色/租户 | 各页状态一致；普通坐席只见本人范围且不能用主管动作；空/加载/失败/403/窄屏均给出正确提示；截图和服务端状态对应同一合成会话 |

- 当前没有经确认的共享合成账号/租户或已部署候选前端；以上为新版部署后可照着执行的验收顺序，不是已完成的线上结果。下一步需先有带 revision 的客服前端和后端候选、可登录合成三角色身份及安全隔离测试租户，然后按正式发布门禁部署，再逐项补线上证据；本轮不发布、不改配置、不上传资料。


---

## 2026-12-06 合成账号与客服数据交接清单

- 源码/SQL 离线审阅确认：`demo_sandbox.sql` 只有固定演示客户 ID 与 `DEMO-` 业务订单，不建账号/客服角色；`CS_DEMO_MODE` 只映射业务查询身份，作用于整个后端进程。`cs_demo_traffic.sql` 使用 `default` 租户和未绑定 auth 用户的静态坐席 ID，只有已关闭样例，且按前缀清理时没有租户过滤。`demo_showcase_users.sql` 的账号是默认租户客户样例、默认平台 `viewer`，没有坐席/主管身份；其演示凭据未在记录中复述。`demo_showcase_*` 与 `demo_sandbox` 两种用户/订单映射方式不能混用。
- 正常身份路径已查：客户账号经可信租户上下文正常注册/登录；客服员工由租户用户管理加入客服部，再由管理端“设置 → 访问控制 → 客服团队”以 RBAC 管理员配置 `agent` / `supervisor`、启用和接单状态；客服档案按 JWT 用户 ID + 租户反查，浏览器不能自选坐席 ID。验收专用租户应新建并隔离，不能拿 `default` 或 Demo Mode 代替三角色身份。
- 新增 [`DEMO-ACCEPTANCE-HANDOFF.md`](./DEMO-ACCEPTANCE-HANDOFF.md)：列出可借用的演示订单、禁止在共享/生产执行的 seed、正常账号/客服角色创建步骤、前后端/worker 制品要求、隔离服务器条件，以及排队/派单/超时工单/用户反馈/同键退款重放的逐步验收表与需保存的关联 ID。
- 离线运行 `test_demo_sandbox.py`，使用 `--confcutdir=backend/tests/customer_service`、不可达 PostgreSQL `127.0.0.1:1`，结果 `13 passed in 3.60s`；未成功连接数据库。所有 SQL seed 均未执行，未读取凭据/`.env`，未连接共享或生产服务，也未改产品代码/配置。
- 仍未核实服务器上实际账号、测试租户、任何 seed 是否已存在，以及候选版本和实时 WS/reaper/退款数据库去重；本轮只形成可安全执行的准备清单，不将其记作线上验收通过。


---

## 2026-12-07 发布拆分复核与产品定向回归

- 只读对照候选工作树中的 `RELEASE-SPLIT-20261207.md`；按要求把四域名浏览器构建/E2E 留在本批之外。原客服工作树为 `C:\Users\wh\.codex\worktrees\cs-closeout-progress\agent`，分支 `codex/cs-timeout-single-ticket-20261206`，HEAD `fe9b2dd24fab34cfc8e89aa52faa6319ce9c31cc`。本次禁止联网，因此没有 fetch；按本机已有 refs，`origin/main` 与当前分支从 `7d88a9a` 分叉，main 独有 `8b8903d`，客服分支独有 `5b8a90d`、`fe9b2dd`（`origin/main...HEAD` 计数 1/2）。候选 API-only 工作树则基于 `8b8903d`，仍有未提交文件；不能把这两处的测试结果当作一个已集成候选。
- 业务修复批（候选文件）：`backend/tests/customer_service/test_business_service_mock_flow.py`、`backend/tests/customer_service/test_reporter_facts.py`；`frontend/src/cs2/ConfirmCard.tsx`、`CustomerAnswerMarkdown.tsx`、`CustomerServicePage.tsx`、`customer-service-page.test.tsx`；`frontend-cs/src/app/cs/dashboard/page.test.tsx`、`src/app/cs/refunds/page.tsx`、`src/app/cs/refunds/page.test.tsx`、`src/cs2/ConversationsAdminPage.tsx`、`TicketsAdminPage.tsx`、`WorkstationShell.tsx`、`conversations-admin.test.tsx`、`nav.ts`、`nav.test.ts`、`workspace/use-agent-socket.test.tsx`、`workspace/workbench-page.test.tsx`、`workstation-shell.test.tsx`、`tickets-admin-page.test.tsx`。本工作树新增的主管 Trace 入口断言在 `frontend-cs/src/cs2/conversations-admin.test.tsx`；对应组件与候选工作树相同，但该断言尚未出现在候选工作树测试文件中，应在整合时带上。
- API-only 批：`backend/config/customer_service.py`、`backend/customer_service/handoff/dispatch/reaper.py`、`backend/tests/customer_service/test_timeout_ticket_summary_jobs.py`；`部署/cs-acceptance/API-ONLY.md`、`api-only-profile.example.json`、`api_only_preflight.py`、`api_only_runtime_preflight.py`、`api_only_smoke.py`、`create_api_only_conversation.py`、`docker-compose.api-only.yml`、`docker-compose.acceptance.yml`（API-only 覆盖层依赖）、`render_api_only_gateway.py`、`test_api_only_conversation.py`、`test_api_only_preflight.py`、`test_api_only_runtime_preflight.py`、`test_api_only_smoke.py`。Playwright、四个 HTTPS/WSS 主机、浏览器构建 workflow、E2E 与其 lockfile/配置仍单独放置，没有纳入本批。
- 候选前端测试（纯本机）：`cd frontend; npm.cmd test -- src/cs2/customer-service-page.test.tsx`，28 passed；`cd frontend-cs; npm.cmd test -- src/app/cs/refunds/page.test.tsx src/app/cs/dashboard/page.test.tsx src/cs2/conversations-admin.test.tsx src/cs2/nav.test.ts src/cs2/workstation-shell.test.tsx src/cs2/workspace/workbench-page.test.tsx src/cs2/workspace/use-agent-socket.test.tsx src/cs2/tickets-admin-page.test.tsx`，8 个文件、43 passed。原客服工作树另跑同一客户端页面 23 passed、客服端七个定向页面/工作台/重连文件 38 passed；其中新增 Trace 用例检查主管详情链接 `/observability/traces/synthetic-trace-123` 和“3 条”计数。Vite 仅打印现存 `configLoader: native` 兼容提示，退出码均为 0。
- 后端命令均加 `--noconftest -p no:cacheprovider --no-cov`：`--noconftest` 避免仓库根 `pytest_sessionfinish` 清理钩子连接 TaskService PostgreSQL；受测派单/reaper 用 fake session，RefundService 用进程内 FastAPI business mock，摘要队列用 `_SummaryDb` fake，未连共享数据库、Docker、模型或网络。原客服工作树服务层定向用例 10 passed；`backend/tests/api/test_cs_agent_offers_api.py` 路由直接调用 6 passed（覆盖主管角色和 403/409/404 错误映射）。候选工作树服务层同一派单/接单/超时集合 10 passed，退款幂等流与 `test_reporter_facts.py` 合计 7 passed。
- 摘要开关单独核验：无 `.env` 且环境变量未设置时配置输出 `default_enabled=True`；关闭环境下 `test_summary_switch_off_skips_model_scheduling` 与 `test_total_deadline_reuses_initial_handoff_ticket` 共 2 passed。前者证明两个摘要启动入口不建模型 task；后者在同一假事务中仍复用工单、保留原文描述、登记 `CSTimeoutTicketSummaryJob` 并写用户可见通知。默认开启时 retry/success/不覆盖坐席编辑用例所在的摘要定向集合 7 passed。代码核对确认 `_build_timeout_ticket` 创建/复用工单与持久任务不受该开关控制，开关只拦截事务提交后的摘要调度和后台续跑。这里的“持久”由 fake session 的同事务 `add` 断言；真实数据库 commit、后续 worker 扫描和真实通知推送仍未验。
- 候选源码与目标服务测试均有通过证据，但目前不建议进入生产发布审批：本机 refs 分叉、API-only/产品文件散落在两个 dirty worktree、API-only 工具还没有干净 main SHA 与对应四镜像清单。既有 `publish-images.yml` 仅 main push 构建；成功后会触发 `deploy-production.yml`，部署 job 使用 `production` environment。此前 `8b8903d` 部署预检失败且部署步骤跳过；本轮未联网确认新状态，也未触发 CI/审批。最短下一步是先在一个新的、从最新 main 出发的客服候选中整合 `5b8a90d`、`fe9b2dd` 与两批可发布文件，补入 Trace 断言、排除浏览器/Playwright 文件，复跑 PR 定向 CI；取得同 SHA 发布清单并通过服务器隔离资源预检后，再决定是否进入受保护的生产审批。不得拿旧清单或旧生产镜像代替。
- 本轮 `git diff --check` 通过；只有已有 CRLF/LF 提示。没有提交、推送、合并、部署、联网、启动 Docker 或接触真实退款。当前 branch 与 candidate 中的既有未提交/未跟踪文件均保留。

---

