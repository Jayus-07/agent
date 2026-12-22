# P6 会话收尾与下一会话实施计划（2026-12-08）

> 截至 2026-12-08 的最新状态。本稿更新旧接力稿中过时的“真库未运行”和“Next 构建被阻断”描述；其隔离、凭据、无外网和不碰共享栈规则仍有效。
>
> 2026-12-20 更正：本稿中的“migration 160 / 迁移 160”指 `travel_v2_ai_edit_pending_confirmation.sql`，入库时已顺延为 `162_travel_v2_ai_edit_pending_confirmation.sql`（160、161 被并行候选占用）。12-08 的隔离真库证据是在一次性数据库里按 160 应用的，共享库从未应用过该迁移。
>
> **P6 尚未完成。** 草案/确认代码、离线回归、隔离 PostgreSQL 四场景，以及候选 Next 生产构建与 loopback 启动烟测均有证据。真实浏览器经正常 APISIX 鉴权完成整页链路、游客分享、桌面/窄屏角色验收和业务 Trace 对账仍未完成。

## 1. 原总计划进度

| 阶段 | 状态 | 说明 |
|---|---|---|
| D0、T1、P1/P2/P3、P4a/P4b、输入修正、P5 | 完成并合入 | PR/合入记录见 TASK.md、PROGRESS.md。P4b #254、输入修正 #263、P5 #266 已合入。 |
| T2 排程车程衔接修复 | 完成并合入 #262 | 根因是 transit_service.schedule_day 排程光标没有计入车程；修复按车程推进时刻后再叠加开门等待，5 条回归。不是提示词问题。不要重开旧 HANDOFF-T2，不改 trip_write_validator.py 或前端。 |
| P6 普通 AI 草案/确认 | 已实现，候选分支未提交 | AI 编辑先写 pending_confirmation 与真实差异，不改正式 Trip/Revision；明确确认后以 owner/tenant、有效期、版本、validator、CAS 和幂等路径写一次；取消/过期/旧版本冲突不写正式行程。冲突 pending_resolution、普通问答、手动保存及恢复语义应保持。 |
| P6 离线与隔离真库 | 有限范围通过 | 四项隔离 PostgreSQL 场景已过，级别为 FastAPI TestClient + 真隔离 PG；不含 APISIX、真实 HTTP 或浏览器。 |
| P6 真实浏览器整页 | 未完成，UNVERIFIED | Next 构建和 HTTP smoke 已过；没有浏览器登录、草案确认/撤销、游客分享或视口验收。 |
| 提交/PR/CI/合并/部署 | 未完成 | 工作树有大量未提交改动；没有 P6 commit、PR 或部署。 |

总目标仍是页面/交互以原型为准、数据/权限/状态以真实后端为准。页面或单个 API 返回 200 都不能代替整条链路验收。

## 2. 工作树与代码状态

### 继续施工的唯一工作树

- 路径：C:\Users\wh\.codex\worktrees\travel-delivery-acceptance\agent
- 分支：codex/travel-delivery-acceptance-20261206
- HEAD：8b8903dcc5952ab503a72231f31bb87ccc707802；本地缓存的 `origin/main` ref 也是该 SHA。本会话未 fetch，不能据此声称远端最新仍相同。
- 收尾审计显示 27 个已跟踪修改、20 个未跟踪文件、81 个忽略项；其中包括之前其他轮次保留的任务内容。未暂存改动为主。不要 stash/reset/clean、覆盖或重建工作树；开始时逐文件查看最新 diff 与状态。
- 主要代码范围：草案 API/仓储/事务服务和 migration 160；PG runner/用例；V2 草案差异/确认/取消/恢复；AuthGate 与游客分享；窄屏抽屉/失败反馈；rag_smoke 静态门禁；旅游产品、授权和任务文档。

### 不得用于本任务的主工作树

- D:\Program Files\workplace\agent，main，当前只读核对 HEAD 8b8903dcc5952ab503a72231f31bb87ccc707802；本会话生命周期审计为 modified=0、untracked=0、ignored=893。
- 不要从主工作树构建旅游候选：未提交的候选实现只在上述隔离工作树；不要清理主树的忽略内容。

## 3. 可复用的候选构建与真库证据

### 前端构建

- 目录：D:\tmp\travel-v2-frontend-qa-server-20261208
- 候选前端白名单 242 个文件的源/快照/manifest 哈希一致；未复制 .env 或凭据。临时 QA 配置相对候选只移除了 output:standalone，未改工作树。
- package-lock SHA256：342FA6C6B586E132EE97F8FADD17A9F1044F663A226E5A2DCD7EF6AD2AE0CDC3；Next 15.5.28，React 19.3.0。
- next build 成功，BUILD_ID 为 8ZqUrOqzUDEPk-U-h0PBV。next start 绑定 127.0.0.1:65344 后，/travel、/travel/itineraries/new、build manifest 和静态 JS 都返回 200。
- PID 14808 已停、65344 无 listener；证据 D:\tmp\travel-v2-frontend-qa-server-20261208\start-smoke.json。它是 Next 生产模式启动及 HTTP smoke，不是 Playwright/业务链路通过。候选输入未变时先复核后复用 .next，勿重复安装或构建。

### PostgreSQL 四场景

- 目录：D:\tmp\travel-v2-realdb-qa-20261208
- 报告：evidence\real-flow-verification-20261208.json；清理/基线见 evidence\baseline-*-before.txt、baseline-*-after.txt、stack-down.log。
- candidate migration 160 应用后，四项真实库场景通过：确认前草案不改正式版；并行/重试确认只写一次；恢复/刷新一致；旧版本草案冲突不写入。
- 等级：候选应用 + FastAPI TestClient + 新隔离 PostgreSQL；不是 APISIX、真实网络、浏览器或完整用户身份链。
- 库计数：trips=3、revisions=6、edit_operations=3、ai_edit_requests=3、trace_records=0。业务 Trace 无记录；不能以访问日志代替。
- 测试栈已清。基线前后均为 44 个容器，增减均 0；旧共享栈原 13 个运行容器未变，网络/卷 before/after 相同。新会话仍需重新只读核对，不可把旧快照当作当前状态。
- “runner 缺 pytest / internal 网络没发布端口”是较早的真实失败；后续隔离 runner 路径已跑完以上四场景。不要重复那条失败路径，也不要重复四项已通过用例。

## 4. 测试与验收等级

| 项目 | 证据 | 边界 |
|---|---|---|
| 后端离线 | 普通草案/AI/迁移相关 50 passed；RAG smoke 路径和 workflow 合同 43 passed；owner/tenant 离线授权 11 passed | 不是网关身份或真 DB 并发。 |
| 前端离线 | 定向 14 files / 130 tests；旅游目录 39 files / 343 tests；tsc 退出码 0；git diff --check 通过 | Vitest + 合成接口，不是浏览器/真实账号。日志：D:\tmp\travel-p6-fix3-final-regression-20261208.log、D:\tmp\travel-p6-fix3-travel-suite-20261208.log。 |
| AuthGate/分享离线 | 3 files / 21 tests passed；分享页放行，分享→私有页会重新鉴权，refresh pending/拒绝时私有组件不挂载 | 不证明真实 JWT、APISIX、分享 token 或 DB。 |
| 真 PostgreSQL | migration 160 + 4 场景通过 | TestClient，不证明 HTTP 经网关、页面或 Trace。 |
| Next 构建/启动 | BUILD_ID 8ZqUrOqzUDEPk-U-h0PBV，页面与静态资源 smoke 200 | 不证明浏览器交互、用户会话或业务写路径。 |
| 真浏览器 + APISIX + 候选 API + PG | 未运行 | owner/游客、桌面/390px、草案状态、分享/导出和 UI/API/DB 对账仍 UNVERIFIED。 |
| 业务 Trace | 当前真库记录 0 | 草案生成 Trace 未经浏览器/网络实测；确认、取消、刷新本身不调用模型。 |

页面清单与 U1–U5 继续使用 P6-acceptance-20261206.md 的“该出现/不该出现”。复制标签仍可检验同一份草案；当前实现也会在 Trip 会话关联验证后拉取服务端对话历史。同一 Trip 的全新浏览器上下文应恢复历史里的 operation key 并只读查回原草案；不同或未关联的会话不自动搜索草案。真实浏览器/服务端链路仍待验。

## 5. 下一会话实施顺序

### A. 恢复与安全门禁

1. 重读仓库 AGENTS.md、TASK.md、PROGRESS.md、本稿与 P6-acceptance-20261206.md；避坑 Skill 的规范副本位于 `D:\Program Files\workplace\agent\.zcode\skills\agent-repo-pitfalls\SKILL.md`（候选树内没有该文件），执行 Git 提交、容器或 PostgreSQL 操作前按对应章节复读。
2. 核对当前目录、branch、HEAD、diff、暂存/未跟踪/忽略文件；运行 scripts/worktree_lifecycle.ps1 -Action Audit -RefreshRemote。只在旅游候选树续工，记录新 origin/main，不自动同步或清理。
3. 只读检查 docker compose ls、docker ps -a、docker stats --no-stream、可用内存、端口、容器镜像/挂载/网络归属。上次 07:35 可用内存约 2.74 GiB，构建期间最低约 2.19 GiB，均是历史值；新会话必须重测。低于 2 GiB 不开隔离栈。确认旧 13 容器身份无变化，变化先停查归属。
4. 核对两个 D:\tmp 证据目录、真实库 stack-down 和 Next PID/端口/build ID。源/lock 未变则复用构建；不联网、不装依赖。临时证据只写 D:\tmp。

### B. 仅建立隔离候选链路

1. 用唯一随机 QA 标签、internal 网络、专属临时 PG（tmpfs 或本实例资源）、Redis、候选 app、确定性无计费模型候选和 APISIX。除 APISIX 绑定 127.0.0.1 的新动态端口外不发布端口；Next 绑定 127.0.0.1。禁止复用共享数据、网络、卷、凭据；不启动付费/真实模型。
2. 复用现有 app 镜像前核对 digest、源码/服务 hash、挂载和命令。此前镜像 agent-eval-browser-qa:targets-dec07-v2 的 digest 是 sha256:42c96595d47d4bf43275e22b4463ed9df61867bc4d30a30c737b55a8753cbf1e；标签和 revision 不足以证明匹配当前未提交候选，必须对账；不匹配则停，不把旧镜像当候选。
3. API_KEY、JWT_SECRET、GATEWAY_TRUST_SECRET、账号密码只在当前进程/容器内生成传递，不打印、不落盘、不进入命令历史。网关保持正常 enforce/session 检查；不关闭鉴权、不切 shadow/off、不用真实凭据。
4. 源码 auth_local._trusted_tenant_id 要求网关注入合法 X-Tenant-ID，缺失即拒绝登录/注册。先核对隔离 APISIX 的公开 auth 路由能否剥除客户端同名头并注入测试租户头。正常路径走不通时停下报告，不从浏览器伪造可信头、不直连后端、不降级身份守卫。
5. Next BFF 的 API_URL 指向新 APISIX loopback 地址，合成 API_KEY 只在 Next 服务端环境。Redis/JWT/网关信任密钥在本次隔离范围内配套生成。
6. AI 草案的 main model role 仍走应用现有 provider 注册/绑定。模型可由同 internal 网络的确定性候选响应；其余 API、仓储、事务、权限和持久化不 mock。候选 operation 必须针对合成 Trip 中已有地点，避免越出 scope 被拒。

### C. 浏览器 owner 主链路

1. 用 Playwright 真浏览器打开本机 Next，核对 BUILD_ID 和前后端候选标识。先 1280px 桌面，条件允许时同场景 390px；不把 HTTP smoke 或 DOM 测试称浏览器通过。
2. 通过正常注册/验证码/登录或现成的本次合成账号取得 owner 会话。创建最小合成行程后走真实工作台 AI 编辑，生成持久草案。凭据不进截图/日志。
3. 草案期核对 UI/API/PG：草案及真实 diff 存在；正式 Trip 和 Revision 未变化；页面不显示“已应用/已保存”。
4. 明确确认后只写一个 Revision 和 edit_operations；重试/草案后复制标签的重复确认不多写；刷新从后端恢复一致状态。再走现有历史恢复路径撤销本次变更，刷新核对最终状态（恢复一般追加新 Revision，不删除历史）。
5. 对每步记录安全的 trip/pending/operation 标识、HTTP 状态、Revision 与账本行数；不记录凭据。按验收文档记录整页导航、正文、助手、地图、操作区、弹窗、反馈的“该出现/不该出现”，注明未覆盖状态。

### D. 游客分享、地图/导出与 Trace

1. 在同一隔离数据中建固定 Revision 的合成分享；匿名浏览器访问 /travel/share/{share_id}。有效分享只显示公开快照且无需登录；过期/撤销/错误 token 不泄露行程或 owner。桌面和 390px 检查整页。
2. 检查无坐标地图空态，不出现假 marker/假天气；导出失败要显示真实失败反馈，不能报成功或伪造下载。无法安全触发的故障态标未验。
3. 对齐前端请求、网关/应用响应与数据库事实。按现有契约核对 AI 草案生成业务 Trace；不要要求确认/取消/刷新产生 AI Trace。访问日志不是业务 Trace；缺失或无法对账时标 UNVERIFIED。

### E. 清理与交付

1. 停止本次 Next 和带本次唯一标签的容器；只清本次实例资源，不用 prune、down -v，不动旧 13 容器或其他 QA 资源。核对 session/refresh token 已撤销，或记录临时库销毁边界。
2. 以 ID、标签、端口、网络 before/after 核对旧共享栈原样、本次资源归零；再次运行 worktree_lifecycle.ps1 -Action Audit -RefreshRemote 并留日志。
3. 仅修真实复现的问题；先补回归，再定向复验。若改代码/前端源，重建候选版本并更新哈希/BUILD_ID 证据。无改动时不重跑整套回归或已通过四真库场景。
4. 回填 PROGRESS、更新 TASK 与本稿证据。分别报告角色/页面、T0–T3、Trace/DB 对账、未验证项；未覆盖不标 P6 完成。
5. 当前没有 P6 commit/PR/CI/merge/deploy。先整理完整 diff、验证与风险，遵守仓库 Git 并行规范及提交门禁；不要从其他批次的确认推定本批已获提交/合并授权。未获授权保留工作树。

## 6. 停止与通过标准

- 浏览器链路通过：真实 Playwright 实际加载本 BUILD_ID，经 Next → APISIX → 候选 API → 隔离 PG 的正常身份链；草案、确认、刷新、撤销的 UI/API/DB 相符且有脱敏证据。
- P6 总验收通过：除 owner 主链路，还需游客分享、适用的地图/导出状态、角色与桌面/窄屏整页清单、Trace 对账和失败反馈有真实证据；未覆盖项单列。
- 内存不足、归属不清、候选镜像不符、必须改共享服务、只能绕过授权、模型会计费/外连、隔离不成立或策略拒绝时，停在首个实证阻断并报告最短解决动作，不改走被拒路径。

## 本会话补充：TRV-09b/09c/11a/11b（2026-12-08）

- 只在本候选树补充前端回归，无产品代码变更、无 Docker/浏览器/真实数据库操作，也未触碰 TRV-09a 用例。
- 09b：合成服务器先建立 pending 草案，再以两份相同会话快照模拟复制标签。两标签用同一 operation key 读取同一 pending ID 和差异；确认前正式 Revision 仍为 `r`，确认竞争只提交一次。不能证明真实浏览器复制 sessionStorage 或数据库持久化。
- 09c：当前工作台用固定 Trip conversation ID；身份/租户关联验证后 `useTravelConversation` 会请求服务端会话历史，源码注释描述了跨设备历史恢复能力。合成新上下文从空 sessionStorage 读取已保存操作标记，恢复同一差异；仅执行 operation status GET，正式 Revision 仍为 `r`。这是代码/UI 合成证据，不是浏览器、API 或数据库证据。注意：正式验收台账第 70 行只要求新会话确认前正式行程仍为 `r`、蓝窗馆仍为 14:00；只有另有明确产品契约承诺跨会话草案找回时才将恢复能力列为通过判据。
- 11a：同页手工编辑将蓝窗馆由 14:00 改到 16:00，正式版只前进至 `r+1`；工作台读到新 Trip 后旧草案卡、确认和取消动作收口。无旧草案确认请求。
- 11b：A 保留 `r` 的旧视图，B 将蓝窗馆保存到 16:00 / `r+1`。A 的确认按钮仍可用时，合成确认回执为 409，状态查询返回 `VERSION_CONFLICT`；前端触发刷新，显示服务端当前 `r+1` / 16:00，Revision 列表无 `r+2`，不报成功。该用例模拟旧视图条件，不证明真实 HTTP/PG 竞争。
- 定向 Vitest：09b 1 passed；09c 1 passed；11a 所在 stale-draft 文件 3 passed（补入 16:00 页面断言后该用例又单独 1 passed）；11b 1 passed。`frontend/node_modules/.bin/tsc --noEmit --pretty false` 退出码 0。Vite 仍打印 `configLoader: 'native'` 配置提示。
- 下一会话仍先按 §5 检查候选身份、容器归属与资源；09c 先按正式台账核对新会话中的 `r` / 14:00 未变，仅在有明确产品契约时再判草案恢复。随后同版真浏览器验证复制标签、确认/刷新/撤销和适用的服务端冲突。以同一操作 ID 对账页面、HTTP、PG Revision/操作账本和适用业务 Trace；真实 Trace 记录目前为 0。前述真实浏览器、APISIX/候选 API 与 09b/09c/11a/11b 场景仍标 `UNVERIFIED`。

## 本会话补充：TRV-09b/09c/11a/11b 浏览器批次准备（2026-12-08）

- 本轮只增加三份旅游 E2E 准备文件：frontend/e2e/travel-v2-draft-workbench.mjs、frontend/e2e/travel-v2-draft-workbench.fixture.json、frontend/e2e/run-travel-v2-draft-workbench.ps1。夹具是两日 synthetic Trip 契约（第二天蓝窗馆 14:00），不写数据库；脚本经正常 /login 表单认证，首个只读核验失败即停止；只允许 loopback 浏览器请求，凭据在 PowerShell 进程内输入，关闭“记住账号”，不写文件。
- 09b 使用 Chromium 同源 window.open opener 检查 sessionStorage 克隆、并发应用、刷新与撤销；它不等价于浏览器菜单原生“复制标签”。09c 使用全新 BrowserContext、无 travel sessionStorage、同一 owner 正常登录，核对服务端历史恢复相同 operation key 与只读状态 GET、不再 POST 草案。11a 从工作台 V2 正式编辑弹窗保存 16:00，核对旧确认被移除或禁用且没有旧确认请求。11b 仅当 A 的旧按钮仍可点时发确认并要求真实 HTTP 409/VERSION_CONFLICT；若前端先阻断，只记 FRONTEND_BLOCKED_SERVER_CONFLICT_UNVERIFIED。
- 输出为 D:\tmp\travel-p6-draft-workbench-<QA session>-<timestamp>，含 1280×900 与 390×844 截图（对话消息区域遮挡）、无请求/响应正文的安全网络摘要、operation/pending ID 与页面 Revision。数据库和业务 Trace 明确保持 UNVERIFIED；仍需按 P6-acceptance-20261206.md 的只读 SQL 在每次写入前后对账。只有草案生成核业务 Trace；confirm/cancel/status/manual edit/restore 以账本行为证，access log 不算 Trace。
- 该批最多新增 6 个正式 Revision；成功路径会把 Trip 正式内容恢复到初始值，但保留 Revision、operation ledger 与 AI 请求行，11a/11b 的旧草案还可能在库中 pending/过期。因此仅对可整体丢弃的隔离 synthetic DB/Trip 运行；异常中断后如 evidence 显示已有 POST，先只读核对当前数据库状态，不能直接复跑同一 Trip。脚本不自动补偿或清库。
- 调用入口（只填已经就绪、已隔离的候选环境信息；脚本不会启动任何服务）：
  Set-Location 'C:\Users\wh\.codex\worktrees\travel-delivery-acceptance\agent\frontend'
  .\e2e\run-travel-v2-draft-workbench.ps1 -BaseUrl 'http://127.0.0.1:<loopback-port>' -QaSession 'tv2qa-<yyyymmdd>-<unique-id>' -TripId '<synthetic-trip-id>' -WebBuildId '<candidate-BUILD_ID>' -ApiImageDigest 'sha256:<64-hex>' -ConfirmSyntheticData -ConfirmNoBillingModel
  QaSession、Trip、前端 BUILD_ID、候选 API 不可变 digest 必须先与本轮隔离环境核实；无账单确定性模型与合成数据由调用者确认。运行时提示输入 owner 名称与 SecureString 密码，凭据不进入日志或证据文件。
- 本轮仅静态核验：node --check frontend/e2e/travel-v2-draft-workbench.mjs、夹具 JSON parse、PowerShell AST parse 全部通过；Playwright/Chromium 和业务场景均未启动。候选 frontend/node_modules/playwright 当前不存在（Test-Path=False）；不安装、不下载。真实前端/API/APISIX/PG 隔离栈、符合夹具的合成 Trip、无账单模型、浏览器依赖与真实 owner 凭据是开跑前置，缺任一项保持未验。
- 工作树仍为 codex/travel-delivery-acceptance-20261206，HEAD 8b8903dcc5952ab503a72231f31bb87ccc707802；既有脏改动完整保留。本轮只新增上述三个 E2E 文件并追加本节；没有提交、推送、PR、合并、部署、Docker、数据库或模型操作。

## 本轮补充：09b/09c/11a/11b 原生浏览器取证与依赖核对（2026-12-08）

本节为下一次真实浏览器验收提供手工入口和记录格式；本轮没有启动浏览器、服务、数据库或模型，也没有运行既有合成回归。不得把下面的步骤或旧版/合成证据记为真实浏览器通过。

### 本机浏览器依赖状态（只读）

- 候选 `frontend/package.json` 没有直接依赖 `playwright` / `@playwright/test`；`package-lock.json` 里只有 Next 的可选 peer 声明 `@playwright/test: ^1.51.1`，没有锁定可安装的 Playwright 测试包。候选 `frontend/node_modules` 下 `playwright`、`@playwright/test`、`playwright-core` 均不存在。
- 项目 Python 锁文件 `requirements-lock.txt` 与 `requirements-lock-runtime.txt` 固定为 `playwright==1.64.1`；本机项目 `.venv` 实际是 Python Playwright `1.61.0`，其打包 driver 为 `1.61.1-beta-1782139630000`，期望 Chromium revision `1228`（`149.0.7827.55`），与锁定版不匹配。
- npm 本地缓存可见 `playwright` / `@playwright/test` `1.61.0`，以及 `playwright-core` `1.59.1`、`1.60.0`、`1.61.0`；这些不由候选 Node lockfile 锁定，不能据此认定为旅游项目认可的匹配运行时。Python pip cache 查询未列出本地构建 wheel；这不等于穷尽证明所有缓存形式均不存在。
- `ms-playwright` 缓存里有 Chromium revision `1228`、`1243`、`1248`。revision `1228` 可对应到上述不匹配的项目 Python venv；`1243`、`1248` 在本轮没有确认到属于旅游候选的依赖来源，不作为可用候选浏览器证据。
- 本机 Edge 文件版本为 `158.0.4370.45`，可以在隔离环境就绪后作为人工验收浏览器；本轮没有启动它。当前没有确认到与旅游候选锁文件匹配、且可直接运行的 Playwright/Chromium 自动化组合。

### 09b：用 Edge 菜单实际复制标签

现有 `frontend/e2e/travel-v2-draft-workbench.mjs` 的 `window.open(..., opener)` 仅模拟同源新窗口继承 `sessionStorage`；它不是 Edge 浏览器菜单的“复制标签”，原自动化结果不能代替本项。隔离环境和正常 owner 登录就绪后，按以下人工步骤取证：

1. 先核对当前 Next `BUILD_ID` 与本轮旅游源代码、候选 API 不可变 digest 相符，打开合成 Trip 工作台 `/travel/itineraries/{trip_id}`。在 1280×900 的 A 标签生成一份普通 AI 草案；记下 `operation_key=K`、`pending_id=P`、草案 `base_revision=r` 和页面时间，不截图账号资料或凭据。
2. 在 Edge 的 A 标签页签上点右键，实际选择浏览器菜单“复制标签/复制选项卡”（按本机 Edge 中文菜单显示为准）；不要调用 `window.open` 或脚本创建第二页。新标签 B 先维持桌面宽度，核对它加载同一 Trip 后的草案与差异。再将 B 浏览器内容区调整为约 390×844，记录窄屏观察；不要把响应式模拟写成真手机验收。
3. 在 A、B 分别记录页面展示的 K、P、base/current Revision、草案差异和待确认状态，并从脱敏后的正常请求摘要核对 B 只读恢复同一个 P/K，没有第二个 `POST .../ai-edits` 或第二次模型生成。记录复制时刻与读回时刻；不保存 HAR，不复制 Cookie、Authorization、请求正文或 sessionStorage 原值。仅当应用本身不能显示 K/P 时，才从已授权的测试记录/数据库账本对照，不从浏览器导出敏感存储。
4. A、B 各确认同一 P。记录两个实际 confirm 方法/路径/状态及 `replayed`、返回 Revision；两侧刷新后核对同一正式 Revision、草案已消费。然后只撤销一次并刷新，记录恢复内容和新增 Revision。DB 每次动作前后核对 `trips.revision`、`trip_revisions`、`edit_operations`、`ai_edit_requests`；预期是只确认一次、撤销追加一次 Revision，不删除历史。
5. 屏幕证据至少包括 A/B 草案页、确认后的状态、撤销刷新后的状态，分别标注桌面或窄屏。浏览器 DevTools 只摘录方法、脱敏路径、HTTP 状态、业务 ID 与 Revision；不得导出含令牌的完整网络档案。

### 09c/11a/11b 与相关动作的证据入口

| 用例 | 真实浏览器步骤与必须区分的结论 | 记录的页面/API/数据库证据 | 本轮状态 |
| --- | --- | --- | --- |
| 09b 原生复制标签 | 使用上节 Edge 标签菜单复制；核对同一个 Trip 的 K/P/差异以及复制后无第二次草案生成。复制标签 storage 行为以观测结果记录，不预设成功。 | A/B 截图；K、P、base/current revision；复制后实际 GET/POST 摘要；confirm 两次回执；刷新及单次撤销；DB 前后快照；适用 Trace。 | `UNVERIFIED`；现有 window.open 合成测试不等价。 |
| 09c 全新浏览器会话 | 按正式验收台账第 70 行：用无原标签存储的新会话、同一合成用户打开 F1；无论是否恢复草案，确认前正式版必须仍为 `r` 且蓝窗馆为 14:00。仅当另有明确产品契约承诺跨会话找回草案时，才把恢复同一 K/P 作为通过判据；未承诺时不把找回缺失算缺陷。 | 新上下文和窄屏截图；正式 revision/地点时间；发生读回时记录实际 GET/POST 摘要及相同 K/P。后台持久化只按有契约的判据核对。 | `UNVERIFIED`；台账状态为待验，真实浏览器仍未执行。 |
| 11a 已知版本前进 | 有待确认草案时，在同一工作台用产品正式手工编辑把蓝窗馆从 14:00 改为 16:00；等页面真实读到 `r+1` 后检查旧草案操作。若应用禁用/移除确认入口，记录“前端已阻止”并结束此分支。 | 保存手工编辑回执；旧卡/确认按钮状态；不应出现旧草案 confirm 请求；刷新后页面为 `r+1`/16:00；DB 仅有手工编辑对应新 Revision。 | `UNVERIFIED`；既有合成 UI 回归只证明模拟行为。 |
| 11b 旧视图冲突 | A、B 都从 `r` 打开，A 保留旧草案，B 正常保存蓝窗馆 16:00 到 `r+1`。只有当 A 尚未获知新版本且旧确认按钮仍可点时才点击；必须观察真实 confirm HTTP `409` 和业务码 `VERSION_CONFLICT`。如 A 已禁用/移除按钮，记“前端已阻止，服务端冲突未触发”，不要报 409 通过。 | A/B 前后页与 revision；确有点击时记录同一 confirm 请求的状态和冲突码；刷新 A 后为 `r+1`/16:00；DB 不得出现 `r+2` 或额外成功 edit operation。 | `UNVERIFIED`；此前 409 是合成回执，不是真实 HTTP/PG 冲突。 |

每条证据使用相同记录字段：`case_id`、路由、角色（合成 owner/游客）、桌面或窄屏 viewport、标签/独立上下文方式、截图文件名、`operation_key`、`pending_id`、base/current/final Revision 与地点时间、请求方法/脱敏路径/状态、数据库操作前后行数及状态、业务 `trace_id` 与适用性、最终分类（成功/前端阻断/服务端拒绝/故障/未触发）。仅草案模型生成应有一条业务 Trace；确认、取消、状态查询、手工编辑、会话恢复、撤销不应额外产生模型 Trace。Trace 内容、访问日志和网关请求 ID 不能互相冒充。只记录必要的合成标识，不留 owner 凭据、令牌、完整响应正文或真实个人信息。

### 运行入口与仍缺的前置

- 原自动化入口仍是上一节的 `frontend/e2e/run-travel-v2-draft-workbench.ps1`；它要求可用的 Playwright/Chromium，并由调用者提供已经核验的本机 loopback `BaseUrl`、唯一 QA session、synthetic Trip、前端 BUILD_ID 与 API digest，且脚本不会启动服务。现有 `frontend/node_modules` 没有所需 Playwright 包，因此这不是当前可直接运行的自动化入口。
- 当前可执行的人工入口是本节“09b：用 Edge 菜单实际复制标签”和表格。开跑前还缺：同一候选前后端版本和 BUILD_ID/digest 对账；隔离 loopback Next→APISIX→候选 API→独立 PostgreSQL；合成 owner、可丢弃 Trip/数据库；确认零账单、确定性模型；正常登录与租户身份链；每步只读 DB 查询/受控 Trace 对账权限；按用例隔离或重置数据的方案。缺项时保持 `UNVERIFIED`，停在首个门禁，不连接旧共享服务或真实数据。
- 除本轮只读版本核对外，浏览器/业务执行均未发生；本轮未重跑既有六项合成回归、静态检查、组件回归、四项真 PG 场景，也没有改业务代码、启动 Docker、登录、触碰数据库/模型、提交、推送或部署。候选仍为 `codex/travel-delivery-acceptance-20261206`、HEAD `8b8903dcc5952ab503a72231f31bb87ccc707802`；该树原有未提交/未跟踪内容均保留，本轮只追加本交接文档，未暂存。`worktree_lifecycle.ps1 -Action Audit -RefreshRemote` 已执行并退出码 0；仅做盘点，没有删除或清理工作树。

## 2026-12-09 真实验收运行时门禁

- 只读核对的当前旅游前端为容器 `agent-frontend-1`，镜像 revision `8b8903dcc5952ab503a72231f31bb87ccc707802`、镜像 digest `sha256:4a3bb554b32b0fd201d272c4c59db15dc653f8c13efcfa7e0569947811ce057c`、Next `BUILD_ID=wBKu0T1DZsn3ZbFiVTGkR`，`GET /travel` 返回 HTTP 200。当前候选工作树 HEAD 虽同为 8b8903d，但有未提交前后端改动，且本地没有与这些改动对应的 `.next/BUILD_ID`；因此容器不是该脏候选的同版前端。
- 当前后端 `agent-app-1` 镜像 digest 为 `sha256:d152b09d1c7b21b16ff40b6418cb96c57f2abb973af97744e167d81da4779ed1`，OCI revision `8b8903dcc5952ab503a72231f31bb87ccc707802`、`dirty=false`；健康接口返回 `build.commit=8b8903d`、`dirty=false`。已应用迁移最高为 `159_cs_timeout_ticket_summary_jobs.sql`，候选包含迁移 160；当前后端 schema 也不是候选预期状态。
- 容器盘点：共享 Compose 项目 `agent` 有 15 个运行容器；另有 `eval-acc-b1` 7 个运行容器及 `agent-frontend-admin-1`（评测候选，未接触）。宿主可用内存约 1.66 GiB。按共享资源门禁，本轮没有重建或替换任何容器，也没有向共享数据库应用迁移 160。
- 已读正式台账 `C:\Users\wh\Documents\Agent Platform 验收台账.xlsx` 的“用例台账”页，范围 TRV-01 至 TRV-23c 共 28 项；文件保持只读。台账现状：TRV-09a、TRV-10、TRV-11b 为“受阻”，TRV-11a 与 TRV-23a 为“待复验”，其余为“待验”。台账第 70 行的 09c 判据仅要求新会话确认前正式行程维持 `r` 和 14:00；草案找回仅在明确产品承诺时考核，按本条优先于较早交接中的强制恢复表述。
- 首项实际验收停在同版/迁移门禁，未打开旅游业务页、未登录、未创建或修改行程、未触碰数据库/模型。当前浏览器清单中的 Chrome for Testing 是 `about:blank`；Edge 打开的是评测管理页，本轮均未操作。
- 恢复验收的最短条件：获得不再与评测并行的共享服务窗口且宿主资源门槛满足；确认从旅游候选工作树生成的前后端版本及迁移 160 有经过授权的落地数据库，并与合成 Trip/正常 owner 会话匹配；提供不需要读取或转交口令的现成合成 owner 会话。门禁满足后，先跑 TRV-01 并留页/API/DB 证据，再按台账顺序执行其余可运行项；涉及任何共享数据库 schema 变更前先明确批准目标和范围。评测管理端、服务器、GitHub 和台账写入保持未触碰。
