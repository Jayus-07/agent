# P6 下一会话实施计划（2026-12-07 收尾版）

本文是当前最新交接，优先于 HANDOFF-P6-NEXT-20261207.md 中较早的执行顺序。接手前仍须现场复核，不能只依赖本文。总任务仍未完成：P6 普通 AI 草案代码和离线回归在隔离工作树中，真实 PostgreSQL 与真实浏览器/HTTP验收未完成。

## 一、原总计划及阶段状态

总目标：把 travel-platform-proto.html 的页面形态和交互落实到真实 React 旅游平台；页面形态以原型为参照，数据、身份、权限、写入状态、幂等、持久化以真实后端为准；不得把演示数据、前端快照或模拟成功带入产品。

| 阶段 | 当前结论 | 证据/下一步 |
| --- | --- | --- |
| D0 原型锚点盘点和范围定稿 | 完成 | TASK.md 与历史 PROGRESS.md |
| T1 12306 能力中心迁移 | 完成 | 历史治理验收记录 |
| P1 导航与“我的”抽屉 | PR #236 已合并 | 阶段记录 |
| P2 首页对照校对 | 完成，无额外代码差异 | 原型桌面/移动对照记录 |
| P3 工作台概览和天数条 | PR #240 已合并 | 阶段记录 |
| P4a 生成态、保存和自动进入工作台 | PR #246 已合并 | 历史真实链路证据 |
| P4b 入口切换、chat 兼容 | PR #254 已合并 | 历史记录；417 测试是当时基线，不代表当前分支全量状态 |
| T2 排程车程衔接 | PR #262 已合并 | transit_service.schedule_day 排程光标漏计车程；不是提示词问题 |
| 生成输入日期/否定儿童语境修正 | PR #263 已合并 | 历史记录 |
| P5 历史、列表、地图、窄屏和只读咨询 | PR #266 已合并 | 历史记录 |
| P6 全页与关键链路总验收 | 未完成 | 本接手计划的唯一主线 |

P6 的完成条件包括：候选版本可追溯；生成、保存和跳转；AI 草案差异、确认/取消/过期/冲突/刷新；撤销恢复和刷新；地图、分享、导出；角色和租户边界；桌面与 390px 的整页检查。每个适用页面需按角色和正常、空、加载、失败、无权限等状态记录应出现/不应出现内容，记录路由、版本、视口、证据和未测项。真实浏览器、HTTP、PostgreSQL 与离线合成证据分开报告。

## 二、工作树、分支和文件保护

- 唯一允许施工的工作树：C:\Users\wh\.codex\worktrees\travel-delivery-acceptance\agent
- 分支：codex/travel-delivery-acceptance-20261206
- 最近核对的 HEAD 和 origin/main：8b8903dcc5952ab503a72231f31bb87ccc707802；接手时重新 fetch/audit，不假定远端没变化。
- 收尾生命周期审计日志：D:\tmp\travel-p6-audit-end-t02t04-20261207.log。目标 P6 工作树为 DIRTY_OR_IGNORED：HEAD 仍是 8b8903dcc5952ab503a72231f31bb87ccc707802，19 个已跟踪修改、10 个未跟踪文件、81 个 ignored 项；远端 origin/main 也为 8b8903dcc5952ab503a72231f31bb87ccc707802。全部既有内容均保留，没有执行 Remove。
- 同一审计发现根工作树 D:\Program Files\workplace\agent 的本地 main 为 157e24de469c、32 个未跟踪项及 893 个 ignored 项；它不是本任务工作树，未触碰。其它并行任务工作树也有 dirty 状态；具体路径和分类见审计日志，接手时只操作 Travel 专属目录。
- 根目录 D:\Program Files\workplace\agent 不是本任务工作树；不要在那里切分支、构建或清理。
- 当前工作树有既存 P6 产品、迁移、测试、CI 清单及文档改动，未提交且均须保留。不要 reset、stash、clean、删除旧文件或忽略依赖；先看 git status、git diff、untracked 文件及生命周期审计。
- 收尾审计前一轮日志位置为 D:\tmp\travel-p6-audit-start-t02t04-20261207.log；本轮结束审计结果应保存到 D:\tmp\travel-p6-audit-end-t02t04-20261207.log（若实际命令使用其他文件名，以命令回执为准）。
- 新增/调整的离线回归在 backend/tests/travel_v2/test_ai_edit_drafts.py、frontend/src/components/travel/v2/TravelV2TripConversation.test.tsx、frontend/src/components/travel/v2/TravelV2TripWorkspace.test.tsx。产品实现、validator 和共享运行环境没有因 T02/T03/T04 修改。
- 不提交、不推送、不创建 PR、不合并、不部署。任何后续授权按当时最新指令重新判断。

## 三、当前已完成的 P6 实现与 T02/T03/T04 进度

普通 V2 AI 局部修改现有候选实现采用 pending_confirmation：先保存服务端候选 operation、owner/tenant/trip 范围、base revision、过期时间、摘要和真实 diff；草案生成不写 Active Trip 或正式 Revision。用户确认时重新校验身份、版本、有效期和 validator，再经事务/CAS、Revision 与 operation ledger 写入；重复确认按原操作账本幂等重放。取消/过期不应改正式行程。pending_confirmation 与旧冲突处理 pending_resolution 分开；手动保存、只读咨询和 restore revision 语义应保持原样。

本轮的指定离线场景已补齐：

- T02：第二天 14:00 项改至 15:00；新增服务测试断言第一天和酒店安排保持规范化前快照、正式 Revision 只新增一次。服务先按 TripDocumentV2 规范化文档，所以对比基线使用同一模型的 JSON 规范输出，避免默认字段产生误报。
- T03a：草案取消以及过期确认后，测试现在比较整份 Trip 对象完全不变，并确认没有 Revision/operation ledger 写入。
- T03b：前端双击 AI 草案“应用”只请求一次确认；确认请求回执返回还不够，必须等待服务端权威状态成功才刷新行程。已有旧 revision 冲突测试也确认冲突提示、刷新最新行程但不触发成功回调。
- T04：恢复历史 v1 后新增 v3；页面重挂载模拟刷新后，v3 仍显示当前、历史摘要显示恢复来源，旧撤销入口不再出现。当前页面的即时反馈和刷新后来自 Revision 历史的显示分别断言。

本轮实际测试结果：

- T02 / T03a：D:/Python/python.exe -m pytest backend/tests/travel_v2/test_ai_edit_drafts.py --confcutdir=backend/tests/travel_v2 -q：12 passed。
- T03b / T04 与关联回归：在 frontend 目录运行 npm test -- --run src/components/travel/v2/TravelV2TripConversation.test.tsx src/components/travel/v2/TravelV2TripWorkspace.test.tsx：2 个文件、61 tests passed。Vitest 输出已有 Vite configLoader native 配置警告。
- Python Ruff、py_compile、git diff --check 均通过。
- 测试执行环境是内存仓储和 DOM + 合成 API。双击、取消、恢复与组件行为已离线验证；不等同真实 DB 并发、真实 HTTP、真实浏览器或候选服务验收。
- 没发现需要产品实现修复的缺口；本轮只补回归与交接文档。

已有其它离线证据见 docs/tasks/travel-proto-production/PROGRESS.md 的 P6 记录：后端草案/API/迁移相关测试之前 54 passed，owner/tenant API 合同 11 passed，RAG smoke 路径与 workflow 合同 43 passed，隔离 runner 门禁测试 15 passed；这些是各自当时结果，不要不复核就拼成当前全量基线。当前新增测试复核后草案文件为 12 passed、两个前端文件合计 61 passed。

## 四、真实 PostgreSQL 当前阻塞与安全边界

- backend/tests/travel_v2/test_trip_ai_edit_postgres.py 已有四条隔离 PostgreSQL 场景：草案不改正式 Trip、并发确认只生成一个 Revision、确认/取消竞争只有一个终态、确认中途异常回滚所有写入。此前主机只收集 55 项并在 opt-in 关闭时跳过；四条真库场景没有执行，migration 160 没有在数据库应用。
- scripts/travel_v2_postgres_runner.py 和 backend/tests/travel_v2/postgres_test_runner.py 已加入隔离 runner。守卫测试 15 passed，预检确认 internal network/no published ports/no runner volume。测试镜像 codex-evaluation-v2:test 本地没有 pytest；离线容器预检因此停在依赖检查，未创建数据库或运行迁移。
- 早先直接 publish 到 internal 网络不生效；不要复用或尝试换端口的路径。最新 runner 是 PG 与短命 runner 共用临时网络命名空间、容器处于 internal 网络、无宿主发布端口；源代码经容器内复制而非共享挂载。任何隔离检查失败必须停止。
- 当前收尾授权限定为离线验收，不下载依赖，不重启服务，不启动 Docker/共享库/模型/浏览器，不连接 localhost 或共享数据库。下一会话只有在出现新的、明确授权的环境和已存在可信离线依赖时，才能重新评估真库运行；没有条件就保持 BLOCKED / UNVERIFIED，不绕过守卫，不联网装 pytest。
- postgres_test_support.py 的原 loopback 守卫和 backend/travel_v2/services/trip_write_validator.py 均保持不动。

## 五、下一会话执行顺序

1. 先读全局和仓库 AGENTS.md、D:\Program Files\workplace\agent\.zcode\skills\agent-repo-pitfalls\SKILL.md、TASK.md、PROGRESS.md、本接手计划；在专属工作树核验 HEAD/分支/完整 status/diff/untracked/ignored 与最新 origin/main，并跑 scripts/worktree_lifecycle.ps1 -Action Audit -RefreshRemote。发现冲突先保留、分类、报告。
2. T02/T03/T04 离线场景已完成，不重复造测试；若相关源码有新变化才重跑相应定向测试。
3. 不启用 Docker 或下载依赖。先仅只读确认测试镜像/runner 依赖是否已由环境提供；若仍无 pytest，记录阻塞原因后跳过真实数据库，不运行 localhost 探测、不连接共享 DB、不改网络或守卫。
4. 只有策略允许且明确提供与候选代码同版本的隔离 API/浏览器环境后，验收当前候选版，而非旧共享栈。曾有 Next 启动被策略拒绝的记录，禁止换 shell 或工具绕过。
5. 合法隔离环境可用时按 P6 矩阵顺序做真实链路：生成并保存跳转；草案创建/真实 diff/确认/取消/过期/版本冲突/刷新/UNKNOWN；restore 与刷新；只读咨询和手动编辑；地图坐标/无坐标/估算；分享创建、匿名只读、撤销拒绝；ICS 导出与 Revision 一致；错误会话、非 owner、跨 tenant 拒绝。
6. 做整页检查，不只看局部组件：导航、主内容、助手、操作区、弹窗与反馈；按适用角色和正常/空/加载/失败/无权限、桌面与 390px 列出应显示与不应显示内容。每条证据注明路由、候选版本、角色、状态、视口、真实/合成环境和未测项。演示 fixture 不得冒充真实后端。
7. 只跑差异对应的定向验证；若候选后端代码需重建，应先做 Docker 归属/可用内存检查，并仅使用本工作树代码。在当前限制未解除前不构建、不重建。
8. 更新 PROGRESS 与本计划，写明确切命令、exit code、证据等级和遗留；收尾再次执行工作树 Audit 并保留日志，不运行 Remove，不清理。
9. P6 总体验收仍为 BLOCKED / UNVERIFIED，直到真实数据库/浏览器/API 和逐页双清单的缺口都有合格证据。按最新授权决定后续提交或 PR；当前不得提交、推送或合并。

## 六、必须保留的已知信息

- T2 排程根因及修复已进 PR #262，根因是排程光标漏计车程，不是提示词；validator 不动。
- 当前工作树中 P6 持久草案实现和 migration 160 仍未提交，存在潜在集成风险；CI 尚未验证这批未提交 diff。
- 合成身份 API 测试不证明网关 JWT；内存事务测试不证明 PostgreSQL 行锁；Vitest DOM 不证明真实浏览器；历史 390px 检查和共享栈旧 bundle 不代表当前候选版本。
- 本轮没有运行真实 PostgreSQL、HTTP、浏览器、服务重建、模型调用、外部预订；没有提交或推送。

## 2026-12-07 本会话补充：T05 地图、分享、导出

- 已复核地图、公开分享页、版本分享/导出实现与当前测试；原有地图“空行程”用例不覆盖“有地点但无坐标”的 UI 文案。
- 新增离线回归确认空态误报后，最小修复 TravelV2Map：若正式行程包含 place 项但没有任何有效坐标，显示缺少有效坐标、暂时无法定位；只有确实没有 place 项才显示无地点提示。测试先失败后修复，同一测试通过。
- 分享新增合成 API 404 回归：显示通用无效/撤销/过期提示，不展示行程标题、Revision、地点或导出入口；匿名分享 ICS 503 回归只显示不可下载提示、不触发文件保存。既有测试覆盖分享有效页、fragment token 清理、owner 创建/撤销和指定 Revision ICS 正常下载。
- 命令：frontend 目录的 npm test -- --run src/components/travel/v2/TravelV2Map.test.tsx src/components/travel/v2/TravelV2PublicShare.test.tsx src/components/travel/v2/TravelTripRevisionActions.test.tsx，3 files / 12 tests passed；本地 tsc --noEmit --pretty false 退出码 0。含既有 Vite configLoader native 警告。
- 用户视角矩阵（owner / 匿名分享访客，1280px / 390px，应出现/不应出现）写在 P6-acceptance-20261206.md 的 T05 节；它是下一轮验收标准，不能说已进行真实桌面/手机验收。
- 本轮无真实浏览器、后端 HTTP、地图瓦片或数据库证据；无 Docker/服务/模型启动，没改正式行程，没有提交、推送或部署。下一会话只需补真实候选版本的浏览器/API验收，不能把上述离线回归当真实匿名访问权限证明。
- 2026-12-07 随后核对候选版 T05 浏览器条件：Playwright MCP 当前页是 `about:blank`；未发现候选 Next/Vite 进程或监听端口。已查到的 8000/8090 监听者为 `com.docker.backend.exe`，不能证明运行的是当前候选版。未导航、未发 API 请求，也未连接用户 Edge 窗口。此前 Next 启动曾被执行策略拒绝；本轮没有换工具或 shell 重试。真实浏览器 T05 保持 **BLOCKED / UNVERIFIED**，桌面、390px 和刷新均未实测。
- 一次性合成 API fixture 仍在 `D:\tmp\travel-p6-synthetic-fixture.mjs`（本轮只确认文件存在，未启动；此前记录为 loopback fixture，语法检查通过且进程已停止）。缺少策略允许且明确归属当前候选代码的隔离前端/API环境。该环境获准可用后，才启动 fixture 并按 P6-acceptance-20261206.md 的 T05 矩阵验位置无坐标、匿名失效/有效分享、导出失败；逐项检查整页并在桌面/390px刷新，留页面和请求证据。若启动仍被拒绝就停止，不换启动方式；合成接口结果也不能写成真实后端/DB验收。
- 本轮开始/结束生命周期审计日志分别为 `D:\tmp\travel-p6-audit-start-t05-browser-20261207.log`、`D:\tmp\travel-p6-audit-end-t05-browser-20261207.log`。结束状态 DIRTY_OR_IGNORED：本工作树 branch/head 为 codex/travel-delivery-acceptance-20261206 / 8b8903dcc595，origin/main 为 8b8903dcc595，22 个已跟踪修改、10 个未跟踪文件、81 个 ignored 项；均保留。根 main 为 157e24de469c、0 个已跟踪修改、32 个未跟踪项和 893 个 ignored 项，没有触碰。

## 2026-12-07 接力校准：六项合成验收与真实契约边界

本节按当前候选源码、真实路由和 P6 既有记录校准 ZCode 的六项用例；这是只读分析，不是执行证据。本轮未启动应用、浏览器、容器、数据库、模型或 HTTP 请求。下面列出的数据库变化是由服务/仓储源码推导的待核断言；migration 160 尚未应用，真 PostgreSQL 用例尚未运行。候选基点仍是本工作树 `codex/travel-delivery-acceptance-20261206@8b8903dcc595`，不是共享栈旧版本。

### 角色和页面入口先校准

- `/travel/itineraries/new` 与 `/travel/itineraries/{trip_id}` 都受根 `AuthGate` 保护；业务身份按服务端验证后的 `user_id + tenant_id` 确定，当前用户只能读写自己租户下 owner 范围内的 Trip。测试用 `X-User-Id` 等合成头不能证明真实网关 JWT。
- **公开分享存在实现冲突**：`/api/travel/v2/shares/{share_id}` 是仅凭 `X-Travel-Share-Token` 读取的公开 API，但根 `AuthGate` 只放行门户、登录/注册和 SSO 回调，没有放行 `/travel/share/{share_id}`。因此没有登录态的访客进真实分享页面会被带回门户，尚不能把“匿名访客页面”列为当前已支持角色。持有有效分享 token 的非 owner 按 API 契约属于有权访客；不能因为其不是 owner 就预期拒绝。若产品要求匿名网页可见，需先由后续实施授权修正路由守卫；修正前只能分别验公开 API 和登录访客页面，并将匿名整页验收标为阻塞。
- `PlaceSnapshotV2.lat/lng` 可空，但 `TripWriteValidator` 对缺坐标的活动地点与相邻路线有约束：端点无坐标时，路线必须是 `unavailable`，且不能带行程时长、距离或费用。成功用例须服从这个规则；不合规夹具应按真实校验拒绝记录，不能修改 validator 来强行保存。
- 整页验收统一在桌面约 1280px 与窄屏 390px 检查导航、主内容、操作区、弹窗/反馈和横向溢出。窄屏按当前页面可切换/滚动到的视图逐项验，不要求桌面多列在 390px 同时可见。记录网络请求类别、业务终态、Trip/Revision/operation/share 标识与前后 DB 快照；令牌只在运行内存中使用，不写日志。不要把固定按钮文字或某个 HTTP 数字当作行为证据，重点断言数据、权限、副作用与可理解反馈。

### 六项逐一接手

1. **新建两日行程，含一个无坐标地点**
   - 入口/角色：已登录旅客打开 `/travel/itineraries/new`；生成经 `streamTravelPlanV2` 返回后自动保存，创建接口为 `POST /api/travel/v2/trips`，需保留同一个 `Idempotency-Key` 做未知结果安全重试；服务端确认后进入 `/travel/itineraries/{trip_id}`。
   - 成功追踪：保存响应与随后按 owner 读取的 Trip 一致；两天结构和无坐标地点均保留；地图只呈现有效坐标点，无坐标点说明无法定位，不伪造位置。故障/拒绝追踪：未登录不得进入；保存回执未知时不得报成功，重试同一键/同一 payload；不合规路线按 validator 拒绝，不能把拒绝归为产品故障。
   - DB 待核：首次创建应在同一事务形成 `travel_v2.trips` active/revision 1 与 `travel_v2.trip_revisions` revision 1，快照保留空坐标；同键同 payload 重放不多建 Trip/Revision。前后查 owner/tenant、revision、快照和会话关联。
   - 页面：桌面查看两天内容、保存反馈与工作台；390px 检查天数/地点可读、地图空态和继续操作可达。应出现正式地点及无法定位提示；不应显示假地图点、固定城市或“没有地点”的误导空态，也不应在确认前说已保存。
   - 已覆盖/缺口：`TravelWorkbenchGenerate.test.tsx` 覆盖模拟自动保存/跳转与 UNKNOWN 同键重试；`TravelV2Map.test.tsx` 覆盖无坐标地点文案。没有一条当前证据把“两天生成→真保存→无坐标快照→工作台”连起来；真 DB、真实生成流和两个视口未验。

2. **AI 局部改稿只生成草案，不写正式行程**
   - 入口/角色：owner 在 `/travel/itineraries/{trip_id}` 的助手提交局部修改。跟踪 `POST /api/travel/v2/trips/{trip_id}/ai-edits`（预期 Revision、会话和幂等键）及 `GET .../ai-edits/{operation_key}` 的权威状态。
   - 成功追踪：返回真实 before/after 差异并处于待确认业务状态；故障/拒绝追踪：非 owner/跨租户不能读写；模型不可用、超时、版本冲突或无可用差异要如实显示失败/未知/冲突，不能当作已保存。记录 operation key 与终态，不以 DOM 卡片单独证明后端结果。
   - DB 待核：`travel_v2.ai_edit_requests` 留下 owner/tenant/trip、基准 Revision、过期信息、diff/operation metadata 与 pending 状态；生成前后 `trips.revision/document`、`trip_revisions` 行数和 `edit_operations` 均不变。
   - 页面：1280px 检查工作台正式快照与助手草案并列时能区分；390px 检查切到助手后完整看清差异和反馈。应明确正式版仍是基准版本；不应有未确认写入、虚假保存提示或不适用的冲突处理动作。
   - 已覆盖/缺口：`test_ai_edit_drafts.py::test_persist_ai_draft_does_not_write_active_trip_or_revision` 是内存替身服务测试；`TravelV2TripConversation.test.tsx` 覆盖 DOM + 合成响应。`test_trip_ai_edit_postgres.py::test_ordinary_ai_edit_draft_is_durable_without_writing_formal_revision` 已准备为 opt-in 真库用例，但没有执行。真实模型/HTTP/数据库/浏览器未验。

3. **重复确认只产生一次正式提交**
   - 入口/角色：同一 owner 在两个独立客户端（建议桌面与 390px 各一）打开同一个 pending 草案；并发调用 `POST /api/travel/v2/trips/{trip_id}/ai-edits/drafts/{pending_id}/confirm`。此 confirm 路由本身没有新的幂等键头；服务端以锁、草案终态和既有 operation ledger 保证只消费一次。
   - 成功追踪：记录两个独立请求的开始/完成、各自响应终态，再重读 Trip 与 Revision 历史；两客户端最终都应收敛到同一正式结果。故障/拒绝追踪：用不同 owner/tenant 或已过期/已消费的 pending ID 时不应用；事务异常时正式行程和账本应整体回滚。仅在一个页面双击被 `working` 状态拦成一个请求，不算服务端去重证据。
   - DB 待核：Trip revision 只增加一次、只新增一条 Revision 与一条对应 `edit_operations`；原 `ai_edit_requests` 进入成功终态。校验结果内容与草案一致且不是第二个独立修改。
   - 页面：两视口均只显示同一权威版本/成功结果；不应出现两个新 Revision、重复副作用或某个客户端在仍 pending 时误报成功。
   - 已覆盖/缺口：前端“双击只发一次”是单客户端 DOM 测试；`test_ai_edit_drafts.py::test_concurrent_duplicate_confirm_commits_one_revision` 是内存 fake 并发。真库屏障并发测试 `test_trip_ai_edit_postgres.py::test_pending_confirmation_concurrent_confirm_commits_one_revision` 已存在但未运行。必须另做双端/双请求轨迹；不得用前端拦截代替。

4. **取消草案后刷新，正式版仍不变**
   - 入口/角色：owner 在 `/travel/itineraries/{trip_id}` 先持有未过期草案，再调用 `POST .../ai-edits/drafts/{pending_id}/cancel`，随后硬刷新同一路由。对话经已验证的 Trip 会话关联恢复，服务端与当前浏览器 sessionStorage 会合并消息；不重发原 AI 生成请求。
   - 成功追踪：取消成为可恢复的终态；故障/拒绝追踪：若取消响应或刷新状态查询不确定，应显示待核状态，不伪称取消/保存成功。与确认并发时以服务端唯一终态为准。
   - DB 待核：草案 request 行状态应持久化为 cancelled；Trip revision/document、Revision 行数与 edit ledger 保持基线。取消后的 assistant 终态标记会令 UI 把该 operation 视为已结束，刷新不保证再次请求 operation-status；因此要分别核对对话记录、`ai_edit_requests` 行，并由独立只读查询确认两者一致。只读查询不应增加行程版本。注意：`operation_status` 对“过期时间已到但还未执行终态操作”的 pending 草案可返回派生 expired；单次 GET 的 expired 不能证明数据库状态行已变更。要测持久化过期，应调用实际终态路径并再查行。
   - 页面：1280px 与 390px 刷新后都应显示与服务端终态一致的反馈，不再给已取消草案可应用状态；不应恢复成可提交草案、写入 Revision 或出现保存成功。
   - 已覆盖/缺口：内存服务测试覆盖取消/过期不写正式 Trip；DOM 测试覆盖重挂载恢复有效草案以及取消不触发正式 Trip refresh。它们没有证明真库取消后硬刷新恢复，也没有浏览器证据。

5. **分享过期与无权访问**
   - 入口/角色：拟验匿名访客时入口为 `/travel/share/{share_id}#token=...`；另以无 token/错误 token 请求 `GET /api/travel/v2/shares/{share_id}`，header 为 `X-Travel-Share-Token`。需把“持有有效 token 的非 owner”（按分享设计有权）与“无有效 token 的访客”（无权）分开。非 owner 读取 owner 私有 Trip 的 `/api/travel/v2/trips/{trip_id}` 应被拒绝且不泄露；不能因为有效分享访问者不是 owner 就期待分享内容被拒绝。
   - **整页前置阻塞**：匿名页面被全局 `AuthGate` 拦截，与 `P6-acceptance-20261206.md` 预期匿名分享页冲突。真库/API可先验证 token 权限；匿名整页只有在获准修正公开路由守卫后才能测。修正前不要把“登录访客打开分享组件”报告成匿名访问通过。
   - DB 待核：`travel_v2.trip_shares` 仅保存 token 的 SHA-256、固定 Revision、过期和撤销状态；公开读取连接 Trip 的指定 Revision，要求 Trip active 且 token 匹配、未撤销、未过期。有效读取只回白名单快照；过期/撤销/错误 token 不回快照且不写 DB。受控隔离库可将测试分享的 `expires_at` 设为过去；token 明文不可入日志。
   - 页面：有效分享应只显示白名单快照和日历能力；不出现 owner 导航、助手、修改/预订、私有字段、令牌或其它 Revision。无效分享只给通用拒绝反馈，不暴露标题、天数/地点或导出入口。1280/390 均检查可读、无溢出；匿名 UI 可达性仍未验。
   - 已覆盖/缺口：`TravelV2PublicShare.test.tsx` 覆盖合成有效分享/token 清理、缺 token、404 不泄露；`test_trip_share_export_api_postgres.py::test_fixed_revision_share_export_and_owner_tenant_permissions` 包含真库 opt-in 的无/错 token、撤销、过期、固定 Revision 与 owner/tenant 边界，未运行。当前组件测试没有包住 `AuthGate`，全页匿名冲突未被覆盖。

6. **分享日历导出失败**
   - 主要入口/角色：先有有效分享，再从 `/travel/share/{share_id}` 调用 `GET /api/travel/v2/shares/{share_id}/export.ics` 并传 token。另一个不同契约是 owner 在 `/travel/itineraries/{trip_id}` 对选定 Revision 调用 `GET /api/travel/v2/trips/{trip_id}/revisions/{revision}/export.ics`；不要把 owner 与分享访客路径混为一个角色用例。
   - 故障追踪：用受控合成 API 或隔离服务替身制造导出不可用，记录请求/响应类别、页面反馈和浏览器下载事件数；可另验无有效日程的业务拒绝。期望失败无本地文件保存、无成功反馈；分享快照仍可读。不能仅凭出现错误文本断定请求失败处理正确。
   - DB 待核：导出从指定 Revision/分享快照读取并转换 ICS，不应改变 Trip、Revision、分享过期/撤销字段或新增业务行。API/转换器错误后再次读这些值应相同。
   - 页面：桌面和 390px 都应能看见失败归属和可恢复反馈；公开访客失败时仍只见公开快照。不可出现下载成功、伪造文件、隐藏原快照或改变正式行程。具体控件文案/布局不是契约。
   - 已覆盖/缺口：`TravelV2PublicShare.test.tsx` 对分享 ICS 503 用合成响应断言保留快照且不调用本地保存；`test_trip_share_export_api_postgres.py` 覆盖真库 opt-in 固定 Revision 的成功分享/owner 导出，但未运行。真实后端故障、浏览器下载、390px 和 owner 导出失败都未验。

### 真 PostgreSQL 优先顺序（有合格隔离环境后）

1. 在显式 opt-in 的专用隔离 PostgreSQL 从迁移头应用 migration 160；先验证新建两日 Trip/Revision 1、空坐标快照和同幂等键重放，并确认路线 validator 约束。查询前后 `trips`、`trip_revisions`，留 owner/tenant/Trip ID 的脱敏证据。
2. 先跑现有草案真库用例：草案持久化但不写正式版、两个真实并发 confirm 只落一次、confirm/cancel 竞争、过期/版本冲突不写、异常事务全回滚；比前端 UI 更优先，因为这里跨行锁、Revision 与 operation ledger。使用两个独立 DB/API 请求，记录 `ai_edit_requests`、`edit_operations` 与 Revision 计数。
3. 再跑固定 Revision 分享/导出与 owner/tenant 权限用例：有效/无效/过期/撤销 token，后续修改后旧分享仍指向旧快照，owner 私有接口跨用户拒绝，导出失败无写入。API 的真库结论与匿名网页 `AuthGate` 缺口分开；网页只有在公开路由问题解决且浏览器环境获准后另验。

以上仍是下一轮执行计划，不是已执行结果。当前真实 DB、候选服务、真实浏览器和跨设备验收均未完成；继续按本计划的隔离/权限门禁执行，不连接共享数据库，不以模拟响应或 UI 单击次数替代真库证据。

## 2026-12-07 AuthGate 公开分享页可达性修复

- 根因为全局 `AuthGate` 只放行门户/登录/注册/SSO 回调；实际 Next 页面 `/travel/share/{share_id}` 也受它包裹，未登录用户在分享组件读取 fragment token 前就被重定向。后端公开分享 API 的 token 校验没有问题，权限缺口发生在前端页面路由。
- 新增 `TravelV2PublicShareRoute.test.tsx`，在离线环境把真实 `AuthGate` 和 `TravelV2PublicShare` 组件按根布局顺序组合，模拟 API 回执。修改前该回归 5 项中 3 项失败：有效令牌、缺令牌、错误/失效令牌场景均触发静默续期；相邻私有路径 2 项仍被守卫拦截。失败能复现分享页在组件前被挡住的问题。
- 最小修复位于 `frontend/src/components/AuthGate.tsx`：仅精确放行 `/travel/share/{单一路径段}`（允许末尾斜杠），不放行 `/travel/share`、分享子路径或其它 `/travel` 页面。注释注明该例外只放开页面壳；分享内容仍须后端 `X-Travel-Share-Token` 验证，未改 API、token、固定 Revision、过期/撤销和白名单投影。
- 同场景复验：在 frontend 目录运行 `npm test -- --run src/components/AuthGate.test.tsx src/components/travel/v2/TravelV2PublicShare.test.tsx src/components/travel/v2/TravelV2PublicShareRoute.test.tsx`，3 files / 19 tests passed；覆盖有效 token 只渲染分享快照、缺失/错误 token 不显示行程、私有行程与 `/travel/share/{id}/nested` 仍受登录保护。`frontend/node_modules/.bin/tsc.cmd --noEmit --pretty false` 退出码 0；`git diff --check` 通过。Vitest 有既有 Vite `configLoader: 'native'` 警告。
- 这只是 `AuthGate + 分享组件 + 合成 API` 的离线 UI/路由组合证据，不是 Next 真实浏览器、HTTP、后端 token 验证、数据库或窄屏验收。真实浏览器/真库仍待策略允许且有当前候选隔离环境时完成；没有启动 Next、浏览器、Docker、数据库或模型。
- 本任务工作树 branch/head/origin/main 为 `codex/travel-delivery-acceptance-20261206` / `8b8903dcc595` / `8b8903dcc595`；收尾审计 `D:\tmp\travel-p6-audit-end-authgate-public-share-20261207.log` 显示 P6 工作树 `23 modified / 11 untracked / 81 ignored`。既有改动全部保留，本轮未提交、推送或部署。

## 2026-12-07 AuthGate 同实例客户端导航复核

- 对同一个 `AuthGate` 实例做离线客户端导航：先未登录打开有效分享页，再导航到 owner 私有行程；模拟 refresh pending 后拒绝。修改前新增测试失败在私有子组件函数已被调用，虽然 DOM 尚未提交；因此确认存在认证 effect 之前的私有子组件 render 窗口。该次失败没有证明真实网络请求已经发出，修复目标同时断言私有组件 render 与加载 effect 都不发生。
- 最小加固：`AuthGate` 以 `{pathname, accessToken}` 保存当前授权凭据；页面只有在 grant 路径和当前 session token 同时匹配时才渲染。私有路由切换期间先返回 `null`，token refresh pending/失败时不挂载私有子组件；token 变化会触发重新校验。分享页仍按上一节精确公开，后端 token 授权未改。
- 新增同实例导航回归覆盖：未登录 refresh pending/拒绝期间私有子组件不 render、不执行 loader；同一导航在当前有效 access token 下允许私有子组件加载。既有测试继续覆盖有效/缺失/错误分享 token、分享页不泄露、私有行程和嵌套路由守卫及其它公开入口。
- 验证：`npm test -- --run src/components/AuthGate.test.tsx src/components/travel/v2/TravelV2PublicShare.test.tsx src/components/travel/v2/TravelV2PublicShareRoute.test.tsx`，3 files / 21 tests passed；`frontend/node_modules/.bin/tsc.cmd --noEmit --pretty false` 退出码 0；`git diff --check` 通过。Vitest 的 Vite `configLoader: 'native'` 提示为已有配置警告。
- 证据等级是 AuthGate/分享页组件 + 合成 API 的离线回归，不是 Next/浏览器实测，也不证明真实账号 token、接口请求、DB 或跨设备行为。没有启动服务、浏览器、Docker、数据库或模型；没有提交、推送、部署。

## 2026-12-07 真浏览器与真实隔离库开跑门禁

**结论：BLOCKED / UNVERIFIED。** 本节是只读预检；没有启动服务、浏览器或 runner，没有连数据库，也没有读取账号凭据或真实行程。以下离线组件测试不算真实浏览器/后端验收。

| 检查项 | 已核实证据 | 缺件与下一步 |
| --- | --- | --- |
| 候选源码与基线 | 工作树 `codex/travel-delivery-acceptance-20261206`，HEAD=`8b8903dcc5952ab503a72231f31bb87ccc707802`；本地 `origin/main` 引用相同。当前有 24 个已跟踪修改、11 个未跟踪文件、81 个忽略项；AuthGate 补丁仍未提交。 | 这是含未提交改动的候选源码，不是可识别构建。环境获准后需为这份精确工作树生成并记录源码差异/构建标识，不能只记录基线 commit。此次未 fetch，未核实远端最新状态。 |
| 前端候选 | 运行中的 `agent-frontend-1` 镜像 ID=`sha256:60354b60ecfe…`，Compose 工作目录 `D:\Program Files\workplace\agent-cs-mobile-card-stack` 当前 HEAD=`53334638a4bac8c425529eef0df64148e9ffcef9`，镜像无源码 revision 标签；只监听到共享前端 `127.0.0.1:3100`。本机旅游前端镜像标签 `agent-wt-travel-proto-frontend:latest` 的 ID=`sha256:845fe9dcc07d…`，创建于 2026-11-02，无源码 revision/source 标签，未运行。 | 两者都不能证明包含当前 AuthGate 补丁。缺当前候选前端实例及浏览器实际加载版本；需获得单独授权的候选环境，再核对构建来源和页面版本。 |
| 后端候选 | 运行中的 `agent-app-1` 镜像 ID=`sha256:06ee1b609a88…`，revision 标签=`c7d6729`；Compose 源工作树当前分支 `fix/cs-sandbox-customer-copy`，HEAD=`759437bc09937968196ffc9fea61cb703bc4c2de`。 | 与当前旅游候选源码不匹配。缺当前候选 API 实例及其 revision/build 标识；不能把共享后端接口结果计入 P6。 |
| 浏览器与角色 | P6 既有记录显示 Playwright 页面为 `about:blank`，没有旅游候选 Next/Vite 实例；本次端口清单只见共享前端、API、RAG 与共享 PostgreSQL。没有可用的合成 owner 账号、游客分享链接或测试行程记录。 | 缺当前候选页面、明确的合成 owner/tenant/行程与有效/失效分享身份。不得用真实用户、真实行程或共享栈代替。新安全环境获准后再启动浏览器并记录版本、账号角色、路由与视口。 |
| 隔离 PostgreSQL | 当前运行库只有共享 `agent-postgres-1`（`127.0.0.1:5433`）；没有运行中的旅游隔离库。P6 既有预检记载测试镜像 `codex-evaluation-v2:test` 缺 pytest，migration 160 未应用，四条真库用例未执行。 | 缺带现成依赖的隔离 runner 和一次性专用数据库。本轮不重跑 runner、不下载依赖、不连接共享库。只有隔离检查通过后才在全新测试库执行 migration 160 与真库用例。 |
| 回退边界 | 本轮未创建容器/数据库、未应用迁移、未改运行服务；共享栈未被触碰。 | 真实测试应只写合成数据到本次新建的可丢弃数据库；回退边界是删除本次明确创建的隔离库和临时资源，并吊销/停用本次合成身份与分享。禁止在共享库上试迁移或回滚，也不清理其他会话的停止容器。 |

### 游客分享整页检查

入口 `/travel/share/{share_id}`；角色为未登录游客，使用隔离环境中新建的合成有效、过期/撤销分享。每个状态分别检查桌面和 390px 窄屏的导航、正文、地图/地点、操作区、弹窗和反馈。

- **该出现：** 有效分享直接展示 token 所固定的公开快照；过期/撤销/无效分享显示不泄露行程内容的不可用反馈。桌面布局完整；窄屏内容可读、操作可用且无横向溢出。
- **不该出现：** 有效分享被误送登录；游客看到私有导航、编辑/AI/保存操作、非分享版本或所有者/租户信息；无效分享仍露出行程；页面文案、Trace 或截图记录暴露访问凭据。

### 登录用户行程整页检查

入口 `/travel/itineraries/{id}`；角色为该合成行程的 owner（记录合成 tenant），对照桌面和 390px 窄屏，检查导航、行程正文、助手、操作区、确认/历史弹窗及成功/失败反馈。

- **该出现：** AI 修改先显示可恢复草案和真实差异；确认前正式行程与当前 Revision 不变；用户明确确认后才显示成功。刷新后草案/正式版本与服务端一致；取消不改正式版。撤销沿用现有历史恢复路径，并显示恢复结果和新版本；窄屏不裁掉差异、确认或反馈操作。
- **不该出现：** 未确认草案写入 Active/正式 Revision；取消被报成正式撤销；重复确认多写版本；失败或超时显示成功；游客/非 owner/跨 tenant 显示行程或写操作；窄屏按钮被裁切、状态误导用户以为已保存。

### Trace 与数据库对账

每个合成场景保留非敏感的 `trace_id`、`operation_key`、`trip_id`、`pending_id`、确认前后 Revision 编号，以及 API 结果和测试库行状态：草案阶段确认 Active/Revision 未变；确认（含重复提交）只有一次正式版本变更；刷新读取与数据库一致；取消不产生正式版本；历史恢复按现有契约产生一个恢复版本。失败场景核对界面反馈、API 终态和数据库无部分写入。访问/刷新/分享 token、密码及真实个人数据不得进入日志、Trace 附件或手册。

**解除门禁顺序：** 先提供获准且与本工作树精确差异一致的前后端候选构建及版本标识；再提供具备本地依赖的隔离 PostgreSQL 和合成 owner/游客身份，并确认仅本次资源的回退边界；最后在该环境实测两类整页（桌面、390px）、草案/确认/刷新/取消/恢复，并对齐 Trace、API 与数据库证据。在这些条件到齐前，P6 保持 **BLOCKED / UNVERIFIED**。

## 2026-12-08 窄屏整页修正与双标签验收准备

本轮只做离线工作：两处窄屏误导的最小修正、定向用例、基于源码的真浏览器验收清单。真实浏览器、HTTP、PostgreSQL 与模型仍未验，开跑门禁与上一节相同。

### 本轮改动（未提交）

- `frontend/src/components/travel/v2/TravelV2TripWorkspace.tsx`：时间轴天气位不再写死「多云 18℃~25℃」，桌面与窄屏共用 `DayWeatherNotice`，只显示「天气 · 暂无行程日期的预报数据」；窄屏摘要卡眉题由「正式行程 · 自动保存」改为「正式行程 · 修改确认后保存」。
- 新增 `frontend/src/components/travel/v2/TravelV2TripWorkspace.narrow.test.tsx`（6 条）。上一轮的 drafts / draftUndo 用例原样保留并通过。
- 验证：回归 10 files / 106 tests passed；旅游前端全目录 36 files / 324 tests passed；tsc 退出码 0；`git diff --check` 通过。命令与日志见 PROGRESS.md 同日条目。

### 验收清单在哪

`P6-acceptance-20261206.md` 的「窄屏整页与双标签草案真浏览器验收准备（2026-12-08）」。要点：

- 1280 / 390px 分视口的该有 / 不该有，每行带证据等级。第二轮已按修正后的行为重写，不再有「当前不满足」的行。
- 两个标签确认同一份草案：两侧都收敛到 v{base+1}，只新增一个 Revision、一行 `edit_operations`。第二个标签必须在草案生成后复制标签页得到，理由见下面的「接手注意（第二轮）」。
- 两份草案版本竞争：后确认的一侧 HTTP 409 `VERSION_CONFLICT`，其 `ai_edit_requests` 行落为 `failed`，正式行程不包含它的内容。先刷新再操作时界面按过期收口，但账本行仍是 `pending_confirmation`：界面收口不等于账本终态。
- Trace：只有草案生成（模型调用）有业务 Trace，存于 `ai_edit_requests.metadata.trace_id`；确认 / 取消 / 状态查询不调用模型，没有业务 Trace。访问日志（网关 access log、后端 `[Access]` 行）不当作管理端业务 Trace。
- 真模型夹具必须用快照已有地点：`_validate_scope` 只接受当前 Trip 内的行程项，替换也只能换成快照内地点。单测的「临澜博物馆 → 临澜美术馆」在真后端会被 `AI_EDIT_CANDIDATE_REJECTED` 拒绝。
- 过期 POST 重放语义本轮未改，验收时按清单「保持不变」一节核对。其中「草案过期后 POST 重放仍返回 `pending_confirmation`、GET 才派生 `expired`」是源码推导，真实 HTTP 未验。

### 当日检视发现的三项缺陷

已于同日第二轮修正，见下一节「三个卡点已修」。下面保留发现时的原始描述，供对照修前行为。

- P1 窄屏底导「我的」无反应：V2 工作台没有挂载个人侧栏抽屉。
- P2 同页版本前进后草案卡不失效：在 `TravelV2TripConversation` 监听 `trip.revision`，大于 `pendingConfirmation.base_revision` 时复用 `loadPendingConfirmation` 里已有的过期收口。
- P3 应用 / 取消明确失败无反馈：`confirmDraft`、`cancelDraft`、`confirmResolution` 的 catch 只重查状态；状态仍为待确认时卡片原样回到「待你确认」，不提失败。

### 接手注意（第一轮）

- 探针留证在 `D:\tmp\travel-p6-probe-20261208.test.tsx`。它是取证脚本，不是回归用例；三项缺陷的回归已写成正式用例（见下一节），不要把探针并入仓库。
- `frontend/node_modules` 是指向主仓库 `D:\Program Files\workplace\agent\frontend\node_modules` 的既有符号链接（2026-12-06 建立，已被忽略）；本轮只读取，没有安装。
- 收尾审计未带 `-RefreshRemote`，origin/main 为本地引用未刷新。
- 仍不提交、不推送、不合并、不部署；P6 保持 BLOCKED / UNVERIFIED。

## 2026-12-08（第二轮）三个卡点已修

本轮只做离线工作：按「先复现、再修」处理上一节的三项缺陷，补回归用例，把验收清单改写为可执行步骤。只改前端，后端契约未动。真实浏览器、HTTP、PostgreSQL 与模型仍未验，开跑门禁不变。

### 改了什么（未提交）

- **P1 底导「我的」**：`frontend/src/components/layout/MobileAssistantDrawer.tsx` 加 `hideTrigger` 属性，并在开门事件带上触发按钮时把焦点还给它。新增 `frontend/src/components/travel/v2/TravelPersonalDrawer.tsx`（原 `TravelV2Frame.tsx` 里的抽屉导航上提成组件），顶栏与 V2 工作台共用；工作台渲染 `<TravelPersonalDrawer hideTrigger />`。该布局组件只有旅游在用，没有其它使用方。
- **P2 旧草案立即过期**：`TravelV2TripConversation.tsx` 监听页面行程的 Revision，越过草案的 `base_revision` 时立即按过期收口。确认进行中（`busyRef`）与回执待核实（`unknown`）两种状态不判。
- **P3 失败收口**：`TravelV2TripConversation.tsx` 新增 `settlePendingAction`：确认 / 取消 / 冲突处理的回执不能证明结果时只读一次权威状态再收口，不重发写请求。待核实状态保留草案或冲突内容但不给提交入口；终态说明集中到 `terminalNotice`，按后端契约区分过期 / 已取消 / 版本冲突 / 其它失败并给下一步。
- 新增用例：`TravelV2TripWorkspace.personalDrawer.test.tsx`（3）、`TravelV2TripConversation.staleDraft.test.tsx`（3）、`TravelV2TripConversation.actionFailures.test.tsx`（13）。既有测试文件未改。
- 验证：定向 14 files / 130 tests、旅游全目录 39 files / 343 tests、tsc 退出码 0、`git diff --check` 退出码 0。命令与日志见 PROGRESS.md 同日最后一条。

### 接手注意（第二轮）

- 文案沿用「结果待核实」，没有改成字面的「结果待确认」（设计 §3.2 与上一轮 drafts 用例都把「待确认」留给草案状态）。要改名是 `TravelV2TripConversation.tsx` 里的一处常量。
- 确认 / 取消 / 冲突处理失败后的路径不再自动触发「状态查询 404 时同键重放 POST」，只在用户显式点「继续查询原操作」或提交通道轮询时才重放。服务端重放语义未动。
- **旧假设已被当前源码复核修正**：`sessionStorage` 是本机会话缓存；同一 Trip 的固定 conversation ID 在服务端关联验证后会从服务器读取历史，因此全新浏览器上下文也应恢复该 Trip 对话中的 operation key。复制标签仍用于 U1 同草案竞争，但不是跨设备恢复的必要条件。真实浏览器验收仍待进行；详见最新 `HANDOFF-P6-CLOSEOUT-20261208.md` 与 P6 acceptance 中的 09c 变体。
- 共用抽屉没有 Tab 焦点循环（遗留），390px 真机的抽屉宽度、层级、安全区与软键盘未验。
- 选入、恢复、冲突刷新让版本前进时旧草案同样失效，与手动编辑走同一机制，离线只对手动编辑取了证。
- 可执行用例 U1–U5 在 `P6-acceptance-20261206.md` 的「可执行用例：双标签 / 刷新 / 撤销」。其中 U1-c、U3 对照 b、U5-a 需要故障注入，环境不具备时记「未验」。
- 仍不提交、不推送、不合并、不部署；P6 保持 BLOCKED / UNVERIFIED。
