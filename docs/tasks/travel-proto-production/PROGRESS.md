# PROGRESS: travel-proto-production（原型生产化）

> 2026-11-01 初始化（计划会话）· 尚未开工 · 下一会话从 TASK.md §4 D0 侦察定稿开始

## 初始化侦察记录（2026-11-01，计划会话完成）

### 真实前端现状盘点（main@921baf9+#217/#219/#220 之后）

- **路由**：/travel（TravelHome）、/travel/chat（TravelChatPage）、/travel/discover、/travel/itineraries、/travel/itineraries/[id]（+edit）、/travel/templates（+[slug]）、/travel/share/[share_id]。
- **组件现状核实**：
  - TravelV2Map：leaflet 动态 import + 高德瓦片（W14 基础已在，差多源回退/琥珀标记细节）。
  - TravelHome：TravelTopBar/BottomNav 已挂载（G2/G3 骨架在）；无 Hero/头像抽屉（H1/H2/G4 缺）；快捷查询 grid/模板 carousel/PlanCard 已有（H3-H6 形态对齐即可）。
  - TravelSearchPanel：美食选入带「加入日期+用餐时段」选择器（W7 核心已有）；酒店卡挂 BookingConfirmGate；车次走 12306 灰度。
  - TravelV2EditDialog：menu/add/search/activity/time/move/transport 多视图与原型编辑面板同构（W8 基本对齐）。
  - TravelTripRevisionActions：版本级 ICS 下载（downloadTravelTripRevisionICSv2）+ 分享创建/复制（W9 核心）。
  - travelV2WriteState 三态/UNKNOWN 重试/CONFLICT 刷新（W10 齐全）。
- **结论**：真实平台功能骨架覆盖原型约七成（W/W9/L 系列多为「形态对齐」），真正的新建量集中在：**视觉体系（G1 设计令牌）、首页 Hero+抽屉（H1/H2/G4）、概览卡统计块（W2）、生成流迁入工作台（F1，最重）**。

### 关键判断（供执行会话参考）

1. 交互流差异是体验重构核心：原型「首页输入→进工作台全程对话伴随生成」vs 真实「chat 页生成→保存→跳工作台」。P4 前先与用户确认 §5 决策点 5。
2. 视觉体系是用户「不是我的原型图」感知的主要来源：G1 设计令牌先行（P1），否则逐页改样式会反复。
3. 原型 `data-test` 锚点（opt/book/tz/convbad/ics/dayops 等）+ 悬浮窗场景按钮可作为点测驱动；HANDOFF §2 坑清单（可见性/tab.id/轮询断言）必读。
4. 原型 CSS 是自定义体系（~489→577 条规则基线），映射到 Tailwind 时以「设计令牌 + 逐组件类名」方式转换，不整段搬运 style 块。

### 环境备忘

- Worktree：`D:\Program Files\workplace\agent-wt-travel-proto`；frontend/node_modules Junction 指主仓库（已建，vitest 直接可跑）。
- 测试命令：`cd frontend && ./node_modules/.bin/vitest run src/components/travel src/api`；`./node_modules/.bin/tsc --noEmit`（16 错基线）。
- 后端零改动预期；共享栈 rebuild 用 `devctl.bat rebuild /y`（PowerShell 调用）；PG 一律 127.0.0.1:5433。
- rollinggo live 链路与跳转预订已上线（travel-v2-production 任务，见 docs/tasks/travel-v2-production/PROGRESS.md）——本任务前端重构不得破坏其前端消费面（AutoOptimizePanel/BookingConfirmGate/跳转预订链接）。

## 阻塞 / 下一步

- **待用户确认 TASK.md §5 六个决策点**（推荐项已给）→ 确认后执行会话从 D0 开始。
- D0 产出：差距矩阵 v1（锚点级）+ 决策结论回填本文件。

## 决策点更新（2026-11-01，用户回复后）

- **决策点 5 已定**：/travel/chat 独立页废弃，生成流全部迁入工作台（P4 执行时含旧链接重定向与测试迁移）。
- **决策点 6 事实修正**：本机 `TRAIN_MCP_ENABLED=true`、mcp-12306 为共享栈正式服务（healthy），运行态验证福州→厦门真实车次返回（D3333 等 3 趟）——**车次 Tab 当前可用**，此前「默认关」表述有误。「灰度」依据 = 上游 12306 非官方聚合无 SLA（train.py docstring），是部署策略不是本机现状。
- **12306 管理端配置现状**：走静态 Tool 直连通道（travel.train.search ToolSpec → 容器内直连 mcp-12306:8000），不经管理端能力中心；管理端仅有测试残留 12306-govtest（disabled），无正式连接。可选子项（用户定）：(a) 维持静态通道（推荐）；(b) 登记能力中心改走动态 capability；(c) 清理 govtest 残留。
- **仍待确认**：决策点 1/2/3/4（推荐项已给，执行会话开工前问询）。

### 运行态证据
- `search_trains(福州→厦门, +14天)` → count=3，D3333 06:43→08:20（agent-app 容器内验证，2026-11-01）。

---

# 总计划全景（2026-11-02 持续实施后接力更新——下一会话以此为准）

## 一、总计划与进度

| 阶段 | 内容 | 状态 | 产出/PR |
|---|---|---|---|
| 前置任务 travel-v2-production | P1–P5：rollinggo live 接线、F18 card、F04/F02/F05、F17 布局+原型对齐、跳转型预订 | ✅ 全部合并 | #205–#220 |
| 计划定稿 + D0 侦察定稿 | 差距矩阵 v1（锚点级，#220 后重核：首页/列表页/骨架大半已对齐）+ 决策点 1–6 全定稿 | ✅ 合并 | #222/#224/#235 |
| **T1 12306 迁管理端能力中心** | 动态 capability 通道（动态在场优先→撤销 fail-closed→静态回退→disabled 如实）+ 治理登记/黄金证据 + `TRAIN_MCP_ENABLED` 收窄 false | ✅ 合并 | #232 |
| **P1 全局骨架** | 底导「我的」接抽屉（共享组件向后兼容扩展）+ 旅游导航插槽（决策 4）；G1 令牌决策=按 travelTheme 增量收口不建第二套表 | ✅ 合并 | #236 |
| **P3 工作台功能块** | W2 概览统计块（六行，travelOverview 单一事实源）+ W3 天数 chip 主题；W7/W11 实测已对齐零改动 | ✅ 合并 | #240 |
| **P4a 生成流引擎抽取 + 工作台生成态** | `useTravelPlanGeneration` 单一实现 + `/travel/itineraries/new` 三列生成态（草稿概览/地图+生成面板+对话伴随）+ 后端冲突消息可读性修复 | ✅ 合并 | #246 |
| **P4b 入口切换 + chat 废弃**（分支 `feat/travel-proto-p4b-entry-switch`） | ① 首页输入卡 `action="/travel/chat"` → `/travel/itineraries/new`；② prompt 胶囊 href 同改；③ `/travel/chat` 路由改服务端重定向（保留 query：`trip_id` → 工作台 `travelV2WorkspaceHref`，其余 → `/travel/itineraries/new?prompt=…`，旧链接兼容）；④ 删除 TravelChatPage 组件与页面（工作台右列已内嵌 TravelV2TripConversation，移动端「对话」钮改指工作台）；⑤ 测试迁移：TravelChatPage.test 10 用例中仍有效的断言（UNKNOWN 同键重试/决策令牌持久化/澄清选项/tool.card）迁到 WorkbenchGenerate.test，其余随组件退役 | ✅ 已合并 | #254 + 决策 5 收口 |
| **T2 排程车程衔接修复**（后端确定性排程器） | 见下「T2 专项分析」 | ✅ 已合并 | #262，merge 7fc468f；三城保存全链通过 |
| P2 首页对照校对 | H1–H7 逐屏对照原型点测，只修真差异 | ✅ 对照完成，无需代码改动 | 见 P2/P5 续工记录 |
| P5 历史/列表/地图形态校对 | W9/列表已点测；响应式与地图修复有未提交代码，输入框随消息增长仍被裁切、只读咨询失败待查 | **PAUSED，未验收** | 续工见 HANDOFF-P5.md，未开PR |
| P6 总验收 | 原型全页面点测 + rebuild 全链（含生成→保存→跳转全链复验）+ 用户逐页验收 | ⬜ | 用户验收 |

**建议执行顺序**：P4b（前端最小收口决策 5）→ T2（planner 对齐，见下）→ P2/P5（校对类可穿插）→ P6（总验收，依赖 T2 落地后生成链路可用）。

### T2 专项分析：确定性排程器的车程衔接缺口（根因修正版）

**现象**：P4a 多轮真实生成后，保存被服务端以 `422 SCHEDULE_OVERLAP` 拒绝。相邻景点已取得 27 分钟车程，但下一站仍从上一站结束时刻开始。

**已定位根因**：`backend/travel/services/transit_service.py::schedule_day` 只将排程光标推进到 `cursor = end`，未计入已经生成的 `leg.minutes`。`start_time` 来自确定性排程器；LLM 的 `planning_agent.propose_day_plan` 负责候选分天，optimization_agent 无 LLM。因此旧提示词方案作废，不需要修改提示词、发布版本或 golden。

**修复**：将 leg 构造移到 start 计算前，`travel_minutes = max(0, int(est.get("minutes") or 0))`，`arrive_min = cursor + travel_minutes`，`start = max(arrive_min, open_min)`，`wait = start - arrive_min`。开门等待仅计算到达后的等待。首次排程、天气替换及 repair 均复用 `rebuild_days → schedule_day`，无需平行修复实现。

**validator 精确口径（只读未改）**：同天 items 按数组顺序，下一项 start 不得小于上一项 start + duration_min + 匹配 from/to 的 leg.duration_min；leg 仅在 reliability 为 verified/estimated 且 duration_min 非 None 时计入，无 start_time 的项跳过且不更新链条。前端映射 minutes>0 为 verified/estimated，其余 unavailable；排程对非正车程按 0，与校验器一致。SCHEDULE_OUT_OF_DAY、VERIFIED_CLOSED、VERIFIED_OPENING_HOURS 等既有硬门保持。

**回归证据（上会话）**：新增 `test_schedule_travel_buffer.py` 5 用例，修复前 4 红 1 绿、修复后全绿，包含直接调用 validator 本体验证排程产出；既有排程 73 passed；travel + travel_v2 定向回归 1569 passed、84 skipped、9 xfailed、零失败（39 分钟，既有门控与预期标记，本轮不重复运行）。

**收口验收**：重建后不同城市真实生成至少 3 次，全部经页面保存成功且自动进入工作台；validator、前端零改动。执行结果见本文件 T2 执行记录，未完成真机验证前不得标记验收通过。

## 二、工作树与环境

- **Worktree**：`D:\Program Files\workplace\agent-wt-travel-proto`（每阶段独立分支从最新 origin/main 建，独立 PR；当前分支 feat/travel-proto-t2-planner-schedule）。`frontend/node_modules` = Junction 指主仓库（vitest 直接可跑）。
- **共享栈**：`devctl.bat rebuild /y`（PowerShell 调用；`start/restart` 不换代码不换 .env）；改后端唯一生效路径 = rebuild。
- **PG**：一律显式 `127.0.0.1:5433`（5432 是宿主机另一套 PG，勿连）。
- **live 开关现状**：`TRAVEL_COMMERCE_PROVIDER_MODE=live` + `TRAVEL_COMMERCE_DEEPLINK_ALLOWED_HOSTS=rollinggo.cn`（保持）；**`TRAIN_MCP_ENABLED=false`（T1 已收窄，动态通道在场优先，勿改回 true——改回会让撤销/停用静默回退静态直连）**。两份 .env（主仓库+worktree）均已同步。
- **治理运行态**：连接 rollinggo（agent 授权）+ 12306（两工具 approved+agent 授权，capability `mcp.t12306__query_tickets`/`_query_ticket_price`）；`12306-govtest` 与 probe-rest×3 为 disabled 残留（保留态，勿动）。
- **凭据纪律**：临时账号用完即停用+吊销（本任务已形成脚本化流程：注册→提权（仅治理操作需要）→用→UPDATE status=0+吊销 sessions+删 refresh_tokens）；凭据不落盘不入文档。
- **网络坑**：github.com:443 间歇不可达（api.github.com 走 gh 正常）——push/fetch 带重试循环即可；管理端 API 全路由要 `X-API-Key`（主仓库 .env），治理写操作还要 `Idempotency-Key` 头。

## 三、测试纪律（各阶段底线）

- 前端：`cd frontend && ./node_modules/.bin/vitest run src/components/travel src/api` → **P4b 后基线 417 passed**（423 − TravelChatPage.test 10 退役 + 迁入 WorkbenchGenerate.test 4，每阶段只增不劣化、零删断言；`src/app/travel` 另有 7 passed，含 P4b 新增 chat 重定向 6 用例）；`./node_modules/.bin/tsc --noEmit` → **16 错 = main 既有基线**（travel 面零错误）。
- 后端：按风险最小充分（本次 T2 触及确定性排程器；trip 契约测试在 `backend/tests/travel_v2/test_api_contract.py`）；跑测前查并发 pytest（Pitfalls §三）。
- 浏览器点测（IAB）：**rAF 在 IAB 被挂起**——依赖 `nextPaint` 的写状态两段式会停在 VALIDATING，先垫片 `window.requestAnimationFrame = (cb) => setTimeout(() => cb(performance.now()), 16)` 再驱动流程；React 受控输入用 Playwright `fill()`（原生 value 赋值无效）；轮询断言非固定 sleep。
- 不跑全量 pytest/全量回归；提交前查并发会话。

## 四、验收总清单（P6 收口，T2 落地后执行）

1. 原型逐页面浏览器点测全 PASS（首页/生成态/工作台/模板/我的行程/编辑面板/历史/确认门/优选/查询四 Tab）；
2. 差距矩阵 v1 全项勾选回填 PROGRESS（排除项显式标注）；
3. 前端 423+tsc 基线全绿；后端触及面测试全绿 + rag_smoke CI 过；
4. `devctl.bat rebuild` 后运行态全链：登录→首页→**输入直达生成态→真实生成→保存成功→自动进工作台**（T2 验收的关键一段）→编辑→查询→优选→预订跳转/确认门→历史/ICS/分享；管理端治理视图（rollinggo+12306）与运行态一致；
5. `/travel/chat` 旧链接重定向兼容核对（带 trip_id 与带 prompt 两种）——**P4b 已真机核对通过（含裸访问），P6 复验**；
6. 移动端断点核对；已知边界如实标注（API 闭环预订 BLOCKED/机票契约位/天气契约位/notice-event 契约位）。

## 五、已知信息（执行会话开工前通读）

- **各阶段执行记录见本文件下方**（T1/P1/P3/P4a 四节，含全部坑与决策）；差距矩阵 v1 在 TASK §2；方案细节在 TASK §4/§4b；决策定稿在 TASK §5。
- **D0 头号发现**：#220 已把首页/列表页/骨架与原型双向对齐——校对类阶段（P2/P5）预期改动很小，先逐屏点测只修真差异。
- **P4a 关键决策**：生成引擎单例（hook）——P4b 删 TravelChatPage 时生成语义的回归网 = TravelWorkbenchGenerate.test + 迁移用例，勿在两处维护两份生成逻辑。
- 历史事故避坑（多会话并行/提交双路径限定/容器归属）：`.zcode/skills/agent-repo-pitfalls/SKILL.md` 必读。
- 原型点测：HANDOFF §2 坑清单 + data-test 锚点；`E:\.zcode\v2\visualizations\c052931e…\travel-platform-proto.html`（8124 静态服务）。

## T1 执行记录（2026-11-02，会话续工完成）

> 分支 `feat/travel-12306-dynamic-capability`（基于 main@7396c62 / PR #227 合并点）；改动未提交，待用户确认。

### 代码（5 文件）

- `backend/tools/travel/train.py`：抽出 `search_envelope_from_payload` / `price_envelope_from_payload`（四种实测契约的**单一解析事实源**，静态/动态通道共用）；静态封套 data 增标注 `channel: "static_direct"`。
- `backend/tools/travel/train_dynamic.py`（新建）：动态 capability 通道轻量 provider（参照 rollinggo_mcp 模式）——capability 解析（env 可覆盖 `TRAVEL_TRAIN_MCP_CAPABILITY`/`_PRICE_`）、三态判定 `train_channel()`、duck-typed 适配器（治理身份仍记 `travel_train_search_tool`/`travel_train_price_tool`，仅换数据源通道）。
- `backend/travel/services/live_search_service.py`：`search_trains`/`search_train_price` 通道选择（**消费方零改动**）；`_search_error_category` 补「未生效」→ disabled 类。
- `backend/tests/travel/test_train_dynamic_channel.py`（新建）：13 用例。
- `.github/workflows/rag_smoke.yml` + `.env.example`：定向清单登记 + 新配置项注释。

### 通道语义（关键设计决策，与 TASK §4b 的差异点）

1. **slug 实证**：连接名 `12306` 数字开头 → slugify 加 t 前缀，capability = `mcp.t12306__query_tickets` / `mcp.t12306__query_ticket_price`（计划初稿 `mcp.12306__*` 有误已修正；TASK §4b 已同步）。
2. **fail-closed 判别**：快照 connections 只含 enabled 连接，无法从快照区分「从未登记」与「整条连接被停用」。落地口径：
   - runtime 在场 → 动态（失败如实，**绝不回退静态**）；
   - 同址连接在场（base_url == TRAIN_MCP_BASE_URL，连接 id 为随机 uuid 不可推导）但工具 runtime 缺席（未审批/撤销/漂移）→ **如实拒绝不回退**；
   - 快照无同址连接（从未登记 或 连接被停用）→ 按 `TRAIN_MCP_ENABLED` 回退静态/如实未启用。
   - **运行态收口建议（待用户确认，未擅自改）**：本机 .env `TRAIN_MCP_ENABLED=true` 改为 `false`——语义收窄为「静态回退通道开关」后，连接停用等所有 runtime 缺席状态都如实拒绝（彻底 fail-closed）；未接入能力中心的部署保持 true 走静态（既有行为）。PROGRESS §2 旧的「勿回退」针对的是 T1 落地前其他会话勿动；T1 已落地，翻转属计划内收窄。
3. **授权边界**：mcp grants 门的是 agent 路由/治理面（test-invoke）；服务层内部数据通道不查 grants（与 rollinggo 同口径）——车次 Tab 是服务端数据集成不是 agent 能力调用。

### 测试证据

- 13/13 全绿（backend/tests/travel/test_train_dynamic_channel.py）：三态选择、configured_inactive fail-closed、动态执行失败不回退、四形态契约回放（成功/真无直达/坏站名/坏日期）、票价 data[] 同车次选取、车次/票价独立判定、静态通道回归（重构前后行为一致+channel 标注）；pg 用例为真 PG + mock FastMCP 12306 全链（登记→发现→审核→授权→服务层动态通道→撤销→denied→恢复）。
- 回归 41/41 全绿：test_train_mcp_tool / test_live_search_trace / test_auxiliary_tasks / test_tool_card_events。
- rag_smoke 定向清单已登记（CI 有 PG service + 迁移 114，pg 用例可真实执行）。

### 治理运行态（管理端登记，全部走 :9080 enforce 链路）

- 连接 `12306`（mcp_conn_eb2a8ea9d93d，connected，streamable_http/private/auth none）登记；discover 7 工具（其余 5 个保持 pending：search-stations/query-transfer/get-train-route-stations/get-train-no-by-train-code/get-current-time）。
- `query-tickets`(554) / `query-ticket-price`(555) approve（read/R1/无确认，domain 未分类）→ agent 授权（两工具）。
- **授权闭环黄金证据**：agent test-invoke 真实车次（福州→厦门 2026-11-16，**224 趟**，elapsed 1810ms）→ revoke 后 `product_capability_denied` → regrant 恢复成功。
- 治理视图对账：/admin/mcp/overview active_tools=3（rollinggo searchHotels + 12306×2）、grant_count=3，与库一致。

### rebuild 运行态验收

- `devctl.bat rebuild /y`（worktree 代码，钉住共享栈 agent）后 backend healthy。
- 车次 Tab API（POST /travel/v2/search/trains 福州→厦门）200 + 真实候选（source=12306，selection_id 形态 `12306:<hash>`）；**链账日志**：`[LiveSearch] train channel=mcp_dynamic capability=mcp.t12306__query_tickets` + `train_price channel=mcp_dynamic`（票价补全同走动态）。
- 域图 auxiliary query_train 与车次 Tab 共用 live_search_service 入口（同一代码路径，单测+运行态双覆盖）。

### 清理与残留

- 临时账号 7 个（t1_train_*）全部停用（status=0）+ 会话吊销（8 条）+ refresh token 删除；凭据/脚本临时文件已删（d:/tmp/t1_*）。
- `12306-govtest` 残留：保留 disabled 态——DELETE 引用保护要求清空全部工具行（无工具删除 API），不做共享治理库 DB 手术（TASK §4b 允许口径）。probe-rest×3 残留未动（非 T1 范围，顺手项待定）。
- 管理端 Idempotency-Key 为治理写操作硬要求（run_authenticated_mutation），脚本化操作需带该头。

### 提交与运行态收口（2026-11-02 用户确认后）

- **PR #232**：`feat/travel-12306-dynamic-capability` → main（c038cb4 feat + 8471ded docs）；**合并待用户确认**（CI 过后合）。
- **TRAIN_MCP_ENABLED 已翻转 false**（主仓库与 worktree .env 同步，用户确认）：语义收窄为「静态回退通道开关」落地。rebuild 后容器内验证：动态通道照常服务（车次 `channel=mcp_dynamic` 6 趟 D3333 06:43 席别中文化；票价 `channel=mcp_dynamic` D3333 二等座 100.0/一等座 160.0 真实票价）——所有 runtime 缺席状态今后一律如实拒绝，彻底 fail-closed。
- **决策点 1/2/3/4 已定稿**（2026-11-02 用户确认推荐项，TASK §5 已更新）：悬浮窗不落生产、撤销保留真实语义、照片先用 Unsplash、抽屉三项导航。D0 剩余范围 = 差距矩阵到锚点级 + TASK §2 升 v1。
- 验证方式备忘：容器内裸进程无快照，service 级验证前需 `asyncio.run(mcp_store.refresh())`（app 进程有 15s 轮询不受影响）；真实上游车次条目键为 `train_no`（无 `train_code`），取码逻辑用 `train_code or train_no`。

### D0 侦察记录（2026-11-02 完成，分支 docs/travel-proto-d0-matrix）

### v1 头号发现：v0 矩阵的首页/列表页判定已过时

v0（2026-11-01）把 Home Hero/快捷查询内嵌/模板照片卡/PlanCard/两列表页标为「新功能/形态对齐」，但 **#220（travel-proto-alignment）在 v0 侦察之后才合并**，且原型第 13–18 轮本身就是「向真实平台对齐」——两者已双向收敛。v1 逐项实测（原型 242KB 锚点提取 + 真实组件代码核对）结论：

- **已对齐（占多数）**：G2/G4、H1–H7 全部、W1/W4–W14、L1–L3——真实侧锚点全部核实（TravelV2Frame.tsx 四件套、TravelHome.tsx Hero+照片+胶囊、itineraries 红色删除钮+弹窗、TravelTemplateCatalog、TravelV2Map 琥珀标记+图例、HistoryPanel 恢复语义 :106）。
- **真差距（剩余新建量）**：
  1. **F1 生成流迁工作台**（P4，最重，L）——chat 页生成 → 工作台内生成+对话伴随（决策 5 含 chat 废弃重定向）；
  2. **W2 概览统计块**（P3，M）——现仅单行 brief，原型六行统计（天气/花费取数口径需设计）；
  3. **W3 天数条形态**（P3，S-M）——现为横向滚动日期卡，原型 segment 药丸+行内「＋增加一天」；
  4. **G3「我的」按钮接抽屉**（P1，S）——现跳 /settings，原型/决策 4=开抽屉；
  5. **G1 令牌微调**（P1，S）——色彩已同源 #2878f5 体系，补 Tailwind theme 高频值+工作台视觉校对。
- **新增排除项**：W14 三源 CDN 回退（原型单文件演示设施；真实 npm leaflet 打包无此需求）。
- **风险提示**：G4 头像抽屉=共享布局组件 MobileAssistantDrawer（layout/，其他域在用），P1 改动前必须查消费面；travelTheme.ts 青绿体系属行程概念页内部，与原型的蓝体系不冲突，不要误改。

### 设计令牌基础（P1 输入）

原型 CSS 实测：无 CSS 变量（扁平 tp-* class，~1245 规则块）；高频值 = 主蓝 #2878f5、深墨 #263b55/#344b66、软底 #f4f8fd、描边 #e4ebf3、圆角 12px/胶囊 9999/8px、字号 11px 基准（38/32px 标题档）。真实 Frame/Home 已用同色系——P1 做增量收口，不建第二套主题。

### 点测基建备忘

原型锚点：data-test 19 个（opt/book/tz/convbad/ics/dayops/gen/edit/leg/train/food/hotel/detail/reorder/add/rain/tzoff/undo/editcard）+ 页面容器 id（tp-pg-home/ws/its/tpl）+ 关键函数（renderOv/dayChipHTML/checkpointTrip/setupMap/downloadRevisionICS 等）。坑清单 HANDOFF §2/§7 必读（可见性置真、锁 tab.id、轮询断言、`:where(#travel-platform-proto) button` 特异性）。

## P1 执行记录（2026-11-02，分支 feat/travel-proto-p1-tokens-nav）

### 改动（v1 范围：G3 我的接抽屉 + G4 旅游导航插槽；G1 令牌按 D0 结论走增量收口）

- `components/layout/MobileAssistantDrawer.tsx`（共享组件，向后兼容扩展）：
  - 导出 `ASSISTANT_DRAWER_OPEN_EVENT` 全局开门信号（复用文件内 AVATAR_EVENT 的 CustomEvent 惯例），外部（底导「我的」）可开抽屉；
  - 新增可选 `navContent(close, interactive)` 插槽：缺省导航（返回门户/记忆）不变，chat 页等既有消费面零影响；interactive 跟随抽屉开合做焦点管理（沿用既有 tabIndex 约定）。
- `components/travel/v2/TravelV2Frame.tsx`：
  - TravelTopBar 传 `navContent=travelDrawerNav`：旅游首页/旅行灵感/我的行程 + 账号设置→/settings（决策 4 定稿口径）；
  - TravelBottomNav「我的」从 `/settings` 链接改为派发开门信号的按钮（原型/决策 4 语义），四项布局不变。
- **G1 令牌决策**：不建第二套 Tailwind 令牌表——D0 实测原型高频值与真实 Frame/Home 内联色值已同源（#2878f5 体系），无消费者的死配置违反删除原则；后续 P3/P5 校对产生的新值按既有 `travelTheme.ts` 增量模式收口。

### 验证

- 新增 `TravelV2Frame.test.tsx` 5 用例：BottomNav 四项布局（三链接+我的按钮）、点击派发开门信号、抽屉导航四项断言、关闭后 tabIndex 焦点管理、**默认导航回归**（无 navContent 时保持返回门户/记忆——chat 消费面保护）。
- `vitest run src/components/travel src/api` → **413 passed**（408 基线 + 5 新增，零回归）；`tsc --noEmit` → **16 错 = main 基线**（travel/MobileAssistantDrawer 相关零错误）。
- rebuild 运行态点测（:3100，移动视口 390×844 + 桌面 1280）：登录→/travel→BottomNav「我的」点击→抽屉滑出（截图留痕）→导航四项/用户名/换形象提示与原型抽屉形态一致；桌面 TopBar 头像钮开同一抽屉。验证账号用后即停（status=0+会话吊销），凭据临时文件已删。

## P3 执行记录（2026-11-02，分支 feat/travel-proto-p3-workbench）

### 范围修正（侦察实证）

- **W3「尾部＋增加一天」为 v0/v1 误读**：原型天数条（renderDayChips）只渲染天 chip，「＋添加一天」仅存在于编辑面板（ed-view data-day='add'）——与真实端现状一致。原型与真实的 chip 差异只在**主题显示**（`第 N 天 · 主题`）。按原型事实源收窄：本阶段只补 chip 主题，不发明行内加天。
- **W7/W11 实测已对齐，零改动**：车次候选卡已有 verificationLabel（可能延迟徽标）+ seatSummary/fareSummary/来源/观测时间；通知条「原始对话关联未验证」文案即验证失败变体。

### 改动

- 新增 `travelOverview.ts`：`buildTripOverview(trip)` 六行取数单一事实源（天数主题=days[].title / 安排=Σitems / 预算·节奏=budget+paceLabel / 预估花费=totals.estimated_cost 标注「未核验」/ 天气=契约位如实占位（当前无实时预报源，不伪造——红线 5）/ 住宿=lodgings[0] 或引导语）；`paceLabel` 从 Workspace 收口至此。
- `TravelV2TripWorkspace.tsx`：桌面概览卡替换为六行统计块（dl/dt/dd 语义结构）；桌面+移动两处天数 chip 补主题显示（truncate 防溢出）。

### 验证

- 新增 `travelOverview.test.ts` 8 用例（六行顺序/主题 join/求和/预算与花费 null 分支/契约位/住宿两态/paceLabel 三档）。
- `vitest run src/components/travel src/api` → **421 passed**（413 + 8，零回归）；`tsc --noEmit` → **16 错 = main 基线**。
- rebuild 运行态点测（模板复制行程：湖山人文/龙井茶乡 两天各 4 项）：六行统计实测 `2 天 · 湖山人文 + 龙井茶乡`/`8 个（跨 2 天）`/`¥4,000 · 轻松`/`¥1,280（未核验）`/契约位/引导语全对；chip 显示主题；截图留痕。验证账号（含孤儿 1330）用后即停，临时文件已删。

## P4a 执行记录（2026-11-02，分支 feat/travel-proto-p4a-generate-panel）

### 改动（生成流引擎抽取 + 工作台生成态）

- 新增 `useTravelPlanGeneration.ts`：V2 生成流引擎 hook（从 TravelChatPage 无行程分支逐行抽出）——SSE 消费/过程行/tool.card/澄清选项/草稿两段式/幂等保存（UNKNOWN 同请求重试）/决策令牌。**红线零复制**：写状态机与 SSE 契约只有一份实现。
- `TravelChatPage.tsx` 重构为消费该 hook：恢复流程/会话关联/时区披露等页面态留在页面，行为零变化——**既有 10/10 测试未改一行全过**（抽取忠实性的回归网）。
- 新增 `TravelWorkbenchGenerate.tsx` + 路由 `/travel/itineraries/new`（query: prompt/conversation_id）：三列生成态工作台——左列草稿概览+天数 chip+草稿地图（TravelV2Map 复用）、中列生成面板（过程行+逐日草稿卡+保存/再调整+写状态条）、右列助手对话全程伴随。保存经服务端确认后 `router.replace` 进正式工作台编辑态。
- **后端一行修复**（P4 迁移暴露的错误契约缺口）：`travel_v2/api/trips.py` `_error` 对 `TripWriteConflictError` 的 detail 从 dict 改为 `str(exc)`——全局 HTTPException 处理器会压平 dict detail 成通用「请求参数有误」，用户看不到冲突原因；str detail 被透传为可读冲突消息。契约测试钉住（test_create_schedule_conflict_returns_readable_message）。

### 验证

- 前端：新增 2 用例（空态骨架+initialPrompt 直达、SSE→草稿→保存→replace 断言）；`vitest run src/components/travel src/api` → **423 passed**；`tsc` → **16 错基线**。后端：契约+ai-edit+document 63 passed。
- rebuild 真机点测（4+ 轮真实链路）：prompt 直达生成态 → 真实 SSE 生成（过程行/工具过程）→ 逐日草稿卡+草稿地图+chip → 保存 → **服务端 SCHEDULE_OVERLAP 冲突如实拒绝且消息可读**（修复验证）→ 再调整撤下 → 对话继续 → 重生成 → 苏州轮触发结构化澄清（需要补充信息）。多轮全程会话稳定，两段式守卫（未确认不落库）全程成立。
- 点测环境备忘：IAB 的 rAF 被挂起（visibility=visible 仍不触发），`nextPaint` 依赖 rAF 的写状态两段式在自动化测试里会停在 VALIDATING——垫片 `window.requestAnimationFrame = setTimeout` 后恢复正常；真实浏览器不受影响（chat 页同款 nextPaint 此前已真实浏览器验收）。

### 已知发现（如实，待后续任务）

- **planner 生成排程反复触发服务端 SCHEDULE_OVERLAP**：真实 LLM 多次生成「柳浪闻莺 → 奥体博览城」相邻安排但未预留 27 分钟车程缓冲，服务端硬校验如实拒绝。这是 planner 提示词与写校验器的对齐缺口（生成面不知道校验面的硬约束），非 P4a 前端缺陷；频繁命中会影响生成流可用性，建议 planner 提示词补「相邻地点衔接时间 ≥ 路程耗时」约束（涉及规划链提示词与评测治理，独立任务）。
- 无冲突草稿的「保存→跳工作台」真机路径本轮未走到（每次生成均命中冲突/澄清）；该路径由新增单测的 replace 断言覆盖，P6 总验收复验。

### 下一步

- P4b：首页输入卡/模板卡/胶囊改指 `/travel/itineraries/new`；`/travel/chat` 废弃重定向（决策 5）；TravelChatPage 生成路径删除与测试迁移。

## P4b 执行记录（2026-11-02，分支 feat/travel-proto-p4b-entry-switch）

### 改动（入口切换 + chat 废弃，决策 5 收口）

- `TravelHome.tsx`：Hero 输入卡 `form action` + prompt 胶囊 href → `/travel/itineraries/new`（首页不再有任何 /travel/chat 引用）。
- `TravelTemplateCatalog.tsx`：空态「开始规划」链接 → `/travel/itineraries/new`。
- `app/travel/chat/page.tsx`：重写为服务端重定向路由（redirect()，决策 5 旧链接兼容）；目标映射抽为纯函数 `app/travel/chat/redirect.ts` 的 `travelChatRedirectHref`——**Next.js Page 文件不允许任意导出**（首版把纯函数放 page.tsx 导出，`next build` 报 "not a valid Page export field"，rebuild 失败后抽出独立模块修复）。
- 删除 `TravelChatPage.tsx`（455 行）+ `TravelChatPage.test.tsx`（10 用例）。
- `TravelV2TripWorkspace.tsx`：移动端顶栏「对话」钮 `travelV2ChatHref` → `travelV2WorkspaceHref`（/travel/chat 已废弃，改指工作台自身）。
- `travelV2Conversation.ts`：删 `travelV2ChatHref`（唯一产出 /travel/chat 的工具函数）；其单测断言行随语义退役。
- 注释同步：`useTravelPlanGeneration.ts`（消费方=工作台生成态、回归网=WorkbenchGenerate.test）、`travelLiveRuntime.ts`（草稿渲染方）、`ToolProcessRows.tsx`、`TravelWorkbenchGenerate.tsx`。

### 测试迁移（红线语义不丢）

- 迁入 `TravelWorkbenchGenerate.test.tsx`（断言逐条保留；保存成功入口断言按 WorkbenchGenerate 语义改为 `routerReplace`）：① UNKNOWN 同幂等键同 payload 安全重试（含二次成功后「行程已保存到 V2」）；② 澄清选项渲染+点击以该内容续聊；③ tool.card 渲染+「帮我排进行程」直通聊天管线（stream 2 次）；④ 决策令牌持久化不显示+刷新恢复后 actionPayload 自动提交。
- 随组件退役（语义已有覆盖，非删除覆盖）：SSE→草稿→保存核心（WorkbenchGenerate.test 既有 2 用例同语义）；5 个 trip 恢复用例（TravelV2TripWorkspace.test 已有等价红线覆盖：无关联不读 URL 对话/服务端权威替换/大写 UUID 规范化/关联失败停用对话）。
- 新增 `app/travel/chat/page.test.ts` 6 用例（trip_id→工作台透传 conversation_id/无会话裸路径/空白 trip_id 不进工作台分支/prompt 保留/prompt+conversation_id 同留/裸访问）。

### 验证

- `vitest run src/components/travel src/api` → **417 passed**（423 基线 −10 退役 +4 迁移，零回归）；`vitest run src/app/travel` → **7 passed**（+6 新增）；`tsc --noEmit` → **16 错 = main 基线**，travel 面零错误。
- `devctl.bat rebuild /y`（worktree 代码）→ frontend rebuilt + healthy（backend healthy 不受影响）。
- 真机点测（IAB，:3100，复用浏览器既有登录态，未新建账号）：
  - `/travel/chat?prompt=杭州慢游` → 最终 URL `/travel/itineraries/new?prompt=…`，生成态三列齐全、textarea 预填「杭州慢游」；
  - `/travel/chat?trip_id=<uuid>&conversation_id=travel-conv-x&prompt=忽略` → `/travel/itineraries/<uuid>?conversation_id=travel-conv-x`（prompt 按设计丢弃；假 trip_id 下工作台如实显示「请求的资源不存在」）；
  - 裸 `/travel/chat` → `/travel/itineraries/new`（conversation_id 由生成态 URL 同步 effect 补写）；
  - 首页 DOM 断言：`form[action="/travel/itineraries/new"]`×1、胶囊 `a[href^=/travel/itineraries/new?prompt=]`×3、旧 /travel/chat 引用×0；
  - 点击胶囊「杭州慢游」→ 生成态预填；输入卡填写「周末去苏州，想看园林」提交 → 生成态预填。
- 点测坑（与 P4a 一致）：IAB rAF 挂起使 Playwright click 的 actionability 轮询卡住（元素实际可见）——DOM `el.click()` 或坐标点击可用；React 受控输入用 prototype setter + input 事件。

### 已知边界（如实）

- `TravelLiveWorkspace.tsx`（V1 遗留孤儿组件，全库无消费方）内部两处 `/travel/chat` 引用未改——由重定向兜底可达生成态；建议后续清理任务整体删除该组件（本次不做范围外删除）。
- 移动端工作台顶栏「对话」钮现指工作台自身；移动端布局暂无内嵌对话区（对话组件仅桌面右列渲染），P5/P6 按 W15 断点校对时复核移动端对话入口形态。
- Next 15 对 server redirect() 的文档请求返回 200 + 内嵌 307 指令（客户端路由器执行跳转），非 HTTP 3xx——curl 直连看不到 Location 头，浏览器最终落点已验证正确。
- 「生成→保存→自动跳工作台」全链真机复验仍属 T2 验收范围（planner 排程冲突未解前保存会如实 422）。


1. **原型侧**：`E:\.zcode\v2\visualizations\c052931e…\travel-platform-proto.html` + 同目录 HANDOFF.md（§4 全功能清单/§5 用户已确认架构决策/§7 坑清单）；`data-test` 锚点可驱动场景（opt/book/tz/convbad/ics/dayops 等）。
2. **真实前端基线**：路由 11 个（app/travel/）；组件 45+ 文件（components/travel/ + v2/）；差距矩阵 v0 见 TASK.md §2（已对齐约七成，新建量集中在视觉令牌/Hero+抽屉/概览统计/生成流迁移）。
3. **后端契约（前端消费，不破坏）**：SSE 事件（stage.*/tool.*/tool.card/done）、V2 REST 17+ 端点、写状态机（UNKNOWN 安全重试）、ai-edit 状态机（pending_resolution）、会话关联校验、health.issues。
4. **12306 迁移（T1）关键事实**：
   - 上游响应契约已在 tools/travel/train.py docstring 固化（四种业务失败结构可区分，解析勿凭文档改）；
   - 唯一消费入口 = live_search_service.search_trains / search_train_price（车次/票价两上游工具 query-tickets/query-ticket-price）；消费方：TravelSearchPanel 车次 Tab、域图 auxiliary query_train、planning_agent 票价补全——**通道选择放 service 层，消费方零改动**；
   - 管理端登记参数（govtest 已验证可复用）：base_url=http://mcp-12306:8000/mcp、transport=streamable_http、auth=none、network_scope=private；治理库现有 `12306-govtest`（disabled 残留，DELETE 409 引用保护，T1 顺手处理）；
   - rollinggo 同类实现参照：backend/providers/travel/live/rollinggo_mcp.py（动态 capability 解析 + mcp_dynamic 执行核心 + resolve 函数模式）。
5. **治理运行态现状**（2026-11-01 核查）：连接 rollinggo（connected，searchHotels approved+agent 授权）/12306-govtest、rollinggo-govtest（disabled 残留）/probe-rest×3（enabled+error 残留，治理卫生可顺手清）；/capabilities count=20/routed=17 与库一致。
6. **历史事故避坑**：本仓库多会话并行——git add/commit 双路径限定、并发 pytest 冻结、容器/端口归属先查、admin 门禁与前端改道原子提交；详见 .zcode/skills/agent-repo-pitfalls/SKILL.md。
7. **未完成边界**（如实维持）：API 闭环预订 BLOCKED（上游 MCP 只读形态，跳转型已上线）；机票/notice/event 契约位无数据源；决策点 1/2/3/4 待 D0 问询。

## T2 执行记录（2026-11-02，分支 feat/travel-proto-t2-planner-schedule）

### 改动与范围

- 修复提交 `5c78453`：仅 `backend/travel/services/transit_service.py` 与新增回归 `backend/tests/travel/test_schedule_travel_buffer.py`。根因及精确修复见上方「T2 专项分析」。validator、前端、提示词及 golden 零改动。
- 本轮将旧提示词根因段整体替换为确定性排程器根因，回填执行证据；既有接力文档提交 `9f54d0a`、`e9220f5` 保留，不重写已推送历史。

### 实际验证

- **T0**：`git diff --check` 通过；`tsc --noEmit` 为既有 16 错（bff-proxy.test.ts 14、chat.test.ts 2），旅游面零新增；类型检查整体仍非全绿。
- **T1/T2（上会话证据，本轮不重复）**：新增排程回归 5 passed，先红后绿；既有排程 73 passed；`pytest backend/tests/travel backend/tests/travel_v2 -q`：1569 passed、84 skipped、9 xfailed，零失败（39 分钟）。
- **前端复核（本轮）**：`vitest run src/components/travel src/api src/app/travel`：48 文件、424 passed = 417+7，20.97 秒。
- **重建（本轮）**：PowerShell 在本任务工作树执行 `devctl.bat rebuild /y`，退出 0。用户已确认覆盖原 ci-blindspots 工作树共享运行态。后端、worker、前端健康；容器 working_dir 指向本任务工作树，容器源码含 `arrive_min = cursor + travel_minutes`，`TRAIN_MCP_ENABLED=false`。
- **T3 定向真实链路（本轮，IAB :3100，真实 LLM/Provider，不使用 mock）**：下列三城均在 `/travel/itineraries/new` 输入需求，真实 SSE 生成、点击「保存为正式行程」、自动跳转 `/travel/itineraries/{trip_id}`，正式工作台加载成功。后端日志恰有三次 `POST /travel/v2/trips → 201 Created`，无 422；PG 127.0.0.1:5433 核对三条正式行程 revision=1/status=active。

| 城市 / 出行日期 | trip_id | 排程衔接实测 |
|---|---|---|
| 杭州 / 2026-11-16（2天） | 6261c828-35bc-54cd-895b-ceb0a3b6c316 | 湘湖 08:30+120min → 45min 车程 → 太子湾 11:15 |
| 苏州 / 2026-11-18（2天） | 48e5d957-9361-51df-9749-0d185216633f | 苏博 09:00+120min → 拙政园 11:05；第二日甪直 08:30+120min → 狮子林 11:58 |
| 福州 / 2026-11-20（2天） | 9035f689-cc37-57ce-9017-790e8a3c0670 | 三坊七巷 08:30+120min → 森林公园 11:03 |

- **清理**：临时账号 id=1333 已 status=0；1 条会话吊销，3 条 refresh token 删除；认证 Redis 中该账号的会话闸键/索引定向清除。核对 active_sessions=0、refresh_tokens=0；凭据未写入文件或文档，登录未开启记住密码。
- **未计入验收的尝试**：重建前端结束前提前发起一轮杭州请求，被容器切换中断（network error），未保存；重建完成后新页面重新进行以上三轮，全部通过。本轮 IAB 保存与跳转正常，无需 rAF 垫片。Playwright MCP 缺其指定 Chrome，直接复用内置浏览器，无安装。

### 已知边界与后续

- **T2 本地状态 PASS**：排程缓冲修复及三城「生成→保存→跳转」完成；PR/CI/合并结果以交付简报为准。未做全仓回归，不把局部通过等同 P6 总验收完成。
- 范围外实测发现：苏州（11/18）与福州（11/20）的助手文案中酒店 deeplink 日期均为 11/16–11/18，与行程日期不一致；「无儿童」仍被解析为亲子偏好。根因未定位，未修改，建议后续针对日期透传及否定槽位单独排查。
- 目的地时区仍显示 UTC 未确认披露；苏州/福州 12306 失败如实降级，远期天气未检查如实披露。天气/机票契约位、API 闭环预订 BLOCKED 等原边界沿用。
- 下一阶段仍为 P2/P5 校对，再做 P6 总验收，本轮不扩大范围。
## 生成输入修正续工（2026-11-02，codex/travel-proto-generation-input-fixes）

- 基点 main@7fc468f（T2 #262 已合并），复用干净的 agent-wt-travel-proto 工作树；修复范围为 T2 真机发现的酒店日期错位与否定儿童语境误识别，前端、validator 不动。
- 酒店根因已确认：rollinggo 适配器缓存键/本地报价记录含请求日期，但 `_mcp_args` 漏传 `checkInParam.checkInDate`。PG 5433 的管理端已登记 schema 与真实样本 fixture 均支持该字段；修复为透传已有请求日期，不改写供应商链接。缓存键加入 provider 与版本，隔离旧的错误日期报价。
- 儿童语境根因已确认：关键词命中未排除「无儿童/不带孩子」等否定表达，连带亲子偏好、轻松节奏和同伴人数推断。复用同一局部屏蔽函数后再走既有规则，不改变其他正向人群与显式节奏；覆盖「10/20个儿童」不被误当0人，以及独立正向亲子意图保留。
- 新增回归首轮 7 failed、13 passed、1 live smoke skipped，精确复现缺陷。修复后输入/住宿/排程边界定向 125 passed、1 skipped；口语 Golden 与酒店服务回归通过。补充缓存测试一度因测试漏传 observed_at 失败，已修正后 20 passed、1 skipped；追加数字边界后否定语境 13 passed。py_compile、git diff --check 通过。真实出网测试尚待重建后验收，不把本地回放当真实链路通过。
- 新测试已加入 rag_smoke 定向清单；依赖未变，无新增安装。
- **运行态验收 PASS**：PowerShell `devctl.bat rebuild /y` 退出0，后端/worker/前端健康；镜像内已核对 checkInDate 透传，TRAIN_MCP_ENABLED=false。首页输入→生成态→真实SSE→保存201→自动正式工作台走通，trip_id=8ca00536-ac45-5fec-bedd-d37f80427d02；PG 127.0.0.1:5433 核对 brief.start_date=2026-11-20、interests=[自然,人文]、adults=2、children=0、pace=balanced（无亲子误识别）。
- **真实酒店来源核对 PASS**：同一城市苏州两组日期 11/20–11/22（9条，来自本轮生成写入的新缓存）和11/24–11/26（10条，现场真实 MCP 调用），共19条 booking_deep_link 的 checkInDate/checkOutDate 与请求和报价日期全部相同。未修改供应商链接、未用 mock。
- **已合并 #263**：fix 3ca0e5d、docs 3fb5841，merge 775cf74；免费 CI 与 secret-scan 通过，自动 Code Review completed/no findings。
- **P2 对照进展**：原型8124与真实3100桌面1280宽的Hero/文案/输入卡/胶囊/照片模板卡形态对照；快捷酒店面板就地展开；移动390×844首页无横向溢出、模板横滚和底导可见；新账号空态及首页输入直达生成态验证通过。真实目录当前3个模板，原型6个为演示数据差异，不补假数据。最近行程态和完整P5仍待后续校对，不标整阶段完成。
## P2/P5 续工（2026-11-02，codex/travel-proto-p5-responsive）

- 基点 main@775cf74（含 #263）；REUSE=现有 TravelV2TripConversation、父级 conversation 状态、地图与查询组件；FIX=窄屏对话不可达与中屏三列溢出；BUILD=无新增组件、依赖或独立会话；BLOCKED=无。
- **P2 H1–H7 对照完成**：桌面1280宽与原型Hero/文案/照片/输入卡形态对照；酒店/美食/动车三个快捷面板均在首页内展开；胶囊链接与首页输入均直达生成态（前者沿用 #254 真机证据，后者本轮真实生成保存）；真实模板照片卡桌面三列、手机横滚；新账号空态→保存后最近行程卡（日期/版本/照片/归档入口）均核对。移动390×844无横向溢出。目录现有3个真实模板，原型6个为演示数据，不为数量对齐补假数据。本阶段零前端改动。
- **P5 实测问题**：390宽工作台「对话」跳回自身、助手不可见；1024宽页面 scrollWidth=1156，三列最小宽度挤出助手。根因是助手被包含在仅桌面可见的三列容器，且三列在1024过早启用。
- **运行态发现并继续修复**：首次响应式验收发现手机输入框底部837px落入固定底栏；根因是页面被应用父级flex布局压到视口高度，改为flex-none后页面按内容自然增高（实测1779px），输入框底部741px，顶栏与底栏均不遮挡。断点恢复还暴露隐藏地图的零尺寸初始化问题：补ResizeObserver，仅对非零尺寸 invalidateSize 并无动画 fitBounds，日期更新/卸载时 disconnect；不新增地图实例或加载路径。地图最终重建后已验证四断点2个标记均在可视范围；消息增加后的输入高度与只读咨询仍失败，见接力稿。
- **最小修复**：同一助手实例在手机排到行程下方，顶栏对话使用原生页内锚点；目标可聚焦且预留sticky顶栏间距，无新增动画，减弱动态偏好下同样即时定位。821–1279使用两列（助手占整行），1280起维持三列；中屏页面正常纵向滚动，不缩小三列硬塞。沿用原型≤820单列与中屏两列方向，宽屏阈值按真实三列最小可用空间收口。
- **T0/T1/T2**：新增入口回归修复前1 failed/26 passed，修复后 `vitest run src/components/travel src/api src/app/travel`：49文件、426 passed（21.44秒）。断言同页唯一助手、未发送草稿和服务端可信会话保留，以及地图隐藏恢复、最新点位重算、观察器释放；既有权限/UNKNOWN/恢复等测试未改且全过。tsc仍为既有16错（bff-proxy.test.ts/chat.test.ts），旅游面零新增；diff --check通过。
- **收尾状态 PAUSED**：426个定向用例通过，最终PowerShell rebuild退出0且healthy；四断点无溢出/单助手/草稿/地图位置局部通过。但消息增加后输入框bottom=860px、子区617px超出约428px包装层；只读咨询返回暂不可用（ai-edits HTTP200不等于答复成功），PG revision仍1。P5未验收、未提交、未开PR；P6未完成。
- **交接**：[HANDOFF-P5.md](HANDOFF-P5.md)包含总计划、工作树/HEAD/7个未提交文件、进度、测试、真实测量、剩余施工顺序和已知信息。用户要求本会话收尾，未再修复或测试。临时账号1334已停用，活动会话/refresh token均0；原型8124服务与7个验收标签页已清理，共享栈保持healthy。

## P5 续工修复（2026-11-03，codex/travel-proto-p5-responsive）

- **P5-A 输入框裁切修复**：根因是 Workspace 包裹 TravelV2TripConversation 的 `<div class="min-h-0 flex-1">` 缺 `flex flex-col`（block 容器使组件根的 flex-1/overflow-hidden 全部失效），消息增多后 section 被内容撑到 617px 溢出 aside 的 overflow-hidden 裁切区；初始消息少不溢出所以首轮验收未暴露。补 flex 列容器后实测：12 条消息时 form top=634/bottom=735 完整在 390×844 视口内且不与底栏重叠（修复前 812/860 落入底栏外）；布局契约断言进 TravelV2TripWorkspace.test.tsx（jsdom 不算布局，锁定 flex 高度约束链不被回归删除）。
- **P5-B 只读咨询两层根因修复**（后端日志 trace 定位 + 容器内真实 checkpoint state 复现）：
  1. 通道层 422：`POST /travel/v2/plan/stream` 的 `TravelPlanRequest.message` max_length=2000（V1 时代 bdc9d64 设定），而 V2 只读 prompt 拼入行程事实 JSON（前端 08c3b70 起设计预算 6500 字符+指令+问题）——实测两天行程 prompt 2206 字符必超限，只读通道从未通过过。放宽到 20000（对齐同文件 TravelConversationMessage.content 上限），V1/V2 共用模型仅放宽不改变既有合法请求。
  2. 图执行层 IndexError：限长修复后暴露 `requirement_agent.extract_destination` 的「换目的地」剔除——当消息中上一轮目的地多位置重复出现（facts JSON 的 brief 与地点地址前缀）且候选全部是该城市时，剔除后成空列表取 [0] 崩溃。修法与同函数既有 `kept or candidates` 同款非空兜底（全部为上一轮目的地时视为重申保留）。
  3. 前端 `answerReadOnly` catch 补 `console.error` 记录 cause（原先吞异常细节，只能靠后端日志反查）。
- **P5-B 运行态验收**：真实账号→苏州生成→保存 201→工作台 390 发送「请确认行程天数和成人数量，只回答，不修改行程。」：plan/stream 返回 200 真实流式答复（不再"暂不可用"），PG 复核 Trip revision=1/status=active 未被改写。**已知边界**：图对 mode=chat 的既有意图路由会把只读 prompt 判为 plan 并返回整份行程报告（含天数人数信息）而非简短直接回答，并附带查询结果卡——属 chat 轮既有路由行为，本轮不改意图路由/提示词，留待后续评估。
- **回归与类型**：backend `test_travel_turn_contract.py`（+限长回归，8 passed）、`test_intent.py`（+2 个 extract_destination 回归，68 passed）、关联方 `test_handoff_contract`+`test_stop1_acceptance`（27 passed）；py_compile 通过。前端 vitest 旅游面 49 文件 **427 passed**（基线 426+新增「只读流失败保留证据」回归）；tsc 仍 16 既有错误（bff-proxy/chat）零新增；diff --check 通过。
- **断点复核（真实页面）**：390/820/1024/1280 唯一助手实例、草稿跨断点保留、无横向溢出；820 单列地图 790px 可见、1024 两列地图 464px、1280 三列地图 442px；390 终态截图确认输入框含草稿完整可见。
- **验收环境坑**：IAB 渲染节流下 rAF 冻结使保存流程 `nextPaint()` 永不返回（VALIDATING 卡死、保存请求不发）——自动化环境现象非业务 bug，页面内注入 rAF→setTimeout 垫片后保存 201 正常；真实前台浏览器不受影响，业务代码未改。
- **清理**：临时账号 13900001103（id=1335）status=0、会话全吊销、refresh_tokens=0、Redis 会话索引键清零；验收标签页已关。共享栈 rebuild 退出 0 healthy（backend/frontend 均含本轮全部修复，容器内已核对 max_length=20000）。
- **P5 状态**：用户确认后已提交（fix 8f3e7fa + docs 8384983），PR #266 免费档 CI 三项 SUCCESS、自动 Code Review completed/no findings，**已合并 main（merge e6dc26b）**。P6 进入机器侧总验收。

## P6 机器侧总验收（2026-11-03，codex/travel-proto-p6-acceptance）

- **分支**：从 main（e6dc26b，含 #265 其他会话测试修复）新建；运行栈与 main 内容等价（#265 仅测试）。
- **验收通过项（真实账号 13900001104 全程真实链路）**：
  1. 独立页面：列表页空态、模板目录（3 卡 3 照片）、发现页均无溢出；旧 `/travel/chat?prompt=` 重定向进生成态（#254 契约保持）。
  2. 生成→保存→工作台：厦门三天真实生成、保存 201、自动进工作台。
  3. 查询 Tab：酒店 `POST /travel/v2/search/hotels 200`（真实通道）；车次查询走 12306 MCP 动态通道（`tools/list ok 7 tools`，TRAIN_MCP_ENABLED=false 仅关静态回退）。
  4. 备选地点替换：二次确认流（确认态→再点提交）成功，v1→v2 `structured_edit` 落库。
  5. 历史抽屉与恢复：版本列表/摘要/每版本 ICS+分享入口完整；恢复确认框明示「服务端会创建新的 v3」，恢复后 v3 `restore_revision` 落库。
  6. 自动优选：建议生成（真实餐饮数据+「未提供有效入住/退房日期，未查询住宿」如实披露）→ 确认并逐条选入 → v4–v6 三条 `structured_edit` 幂等落库。
  7. 编辑面板：地点操作菜单（替换/时间与停留/同日移动/跨天/删除）完整。
  8. ICS：转换器对带日期文档输出 12 个 VEVENT；无日期行程如实拒绝（「此版本缺少日历所需的有效日期或时刻」）。
  9. 分享：创建 201（幂等/哈希派生/到期选项）、验证端点 200、撤销入口；`TRAVEL_V2_SHARE_TOKEN_SECRET` 缺失时 fail-closed 503（已补配置）。
  10. 降级披露：时区未确认 note、天气未做检查、住宿未查询、预算未核验、地图数据说明、AI 修改失败 UNKNOWN 安全重试语义均如实展示。
- **BLOCKED（环境配置，非代码缺陷）**：AI 对话修改的 LLM 候选路径——`bind_llm_for_role("main")` 绑定 `doubao-seed-2.0-mini`，该模型未在管理端 LLM 注册表登记（provider 判定走错端点 + ollama 客户端不接受 temperature），3 次修改请求全部如实「未保存：模型没有返回可用的结构化修改候选」，Trip 无变化、失败处理链路合规。**需管理端把 main 角色绑定到已登记模型**；不依赖 LLM 的结构化写路径（替换/优选选入/恢复）已全部验证可用。
- **环境配置变更**：本机 `.env` 追加 `TRAVEL_V2_SHARE_TOKEN_SECRET`（随机生成，仅本地部署）并 rebuild 生效；分享创建由 fail-closed 503 转为可用。
- **验收环境限制（非业务缺陷）**：IAB goto 丢弃 URL fragment 导致分享页拿不到 `#token`（真实浏览器保留 hash 不受影响）；分享端点用完整 token 复验 200（revision=6、内容完整）。ICS Blob 下载事件在 IAB 不触发，改用端点直验。
- **临时账号清理**：13900001104（id=1336）status=0、会话吊销、refresh_tokens=0、Redis 索引清零；验收标签页关闭。
- **P6 状态**：机器侧验收完成；**待用户逐页人工验收**后收口。

## 生成页按原型复刻收口（2026-11-03 用户反馈驱动）

- **用户反馈**：规划页 `/travel/itineraries/new` 没有按原型替换成功——原型生成完成态的中列是「结构化摘要卡 + 逐日富卡片 + 交通行」，真实实现只有「时间/名称/时长」纯文本行。
- **对照确认**（原型 8124 服务 + 真实页面同流程截图）：三列骨架/助手在右/天数 chips/真实地图均已对齐（P4a 即按原型做）；缺失的是草稿完成态的渲染层——①摘要卡（住宿建议/预算求解/节奏校验/天气与风险）②富卡片（编号圆点/评分/门票/来源标签/地址/营业）③卡片间交通行（方式+耗时+费用）。**数据层完整无缺**：PlaceFactsV2（rating/ticket_price_cny/avg_cost_cny/open_time_today/source/verification）、TripLegV2（mode/duration/cost）、lodgings/totals/health 全在草稿 document 里，纯渲染层未消费。
- **修复**（`TravelWorkbenchGenerate.tsx` 渲染层重构，零后端改动、保存链路不动）：新增 `draftSummaryRows`（摘要卡四行：需求/住宿建议/预算求解/天气与风险，缺数据如实显示"未安排——对话或备选确认后选入"、预算"未核验"）、`draftItemRow`（富卡片：评分/门票 0=免费/餐饮人均/来源标签带核验色/地址/营业；交通行 `legLabel` 含"耗时未知"降级）、`draftDayCard`（天数+安排数+逐卡片）。
- **验证**：组件测试 7 passed（+1 富卡片/摘要卡回归：评分 4.8/门票·免费/门票 ¥40/amap.live/地址/交通·步行·8 分钟/摘要如实文案）；旅游面 49 文件 **428 passed**；tsc 16 既有错误零新增；rebuild 退出 0 healthy；真实页面福州生成→新形态截图与原型对照一致→保存 201 自动进工作台（链路无损）。
- **遗留差异（次要形态，本次未动）**：过程行在生成面板内（原型在助手气泡内折叠，功能等价）；顶部条徽章/保存按钮位置微差（信息等价）。如需进一步对齐再单独评估。
- **清理**：13900001105（id=1338）status=0、会话吊销、refresh_tokens=0；8124 原型服务停止；验收标签页关闭。
## 会话移交接手：对话窗口三件套 + 助手列四件套 + run_id 真机修复（2026-11-03）

- **交接核对**：用户将本任务从上一会话移交；本地分支 0 领先 origin/main 21 提交（P1–P5 已全部合入远端），唯一独有内容为上节未提交的富草稿卡改动——审读完整后 ff 到最新 main 保留续用。vitest 421 passed、tsc 16 既有错误，基线干净。
- **PR-1 对话窗口三件套（原型 C1/C2/C3）**：新增 `TravelProcessInline.tsx`（过程行进气泡：运行中单行替换显示当前阶段，结束折叠「✓ 已完成 N 个步骤」可展开阶段清单+Tool 耗时；后端图节点名→原型中文标签映射）+ `TravelMessageMarkdown.tsx`（复用主聊天 MarkdownContent，作用域收排版 13px）；`TravelWorkbenchGenerate` 接入打字机（复用 V1 `useTypewriter`，仅本轮新回复启用，历史直显）与 markdown 渲染（此前 `#`/`**` 裸奔）；助手气泡对齐原型（14px 圆角/描边/92% 宽/去逐条头像）；澄清 chips 内嵌气泡（C7）；自动滚底（新消息强制/流式贴底跟随，原型 logBottom）。
- **真机 Bug 修复（SSE 归并 run_id 失配）**：后端每个事件盖服务端 `run_id`（travel.py:1105/1136，`travel-{uuid}`），前端归并层误与 `clientRunId` 比对 → **真机上全部 stage/tool 事件被静默丢弃**，中列阶段徽章/工具行自 P4a 起从未在真机显示过。修复：`TravelProcessState` 增 `serverRunId`，首事件绑定为本轮事实源，后续异源事件仍拒绝（防串台语义保留）；轮次键（runId=clientRunId）不变，tool 卡索引不受影响。回归测试覆盖「异源首绑+迟到拒绝」。
- **PR-2 助手列四件套（C4）+ 页头（G1）**：生成页助手列补齐原型四件套——上下文 banner（brief/需求解读驱动，全程披露查询不入行程）、快捷查询三格（草稿期点击提示「生成完成后即可使用查询。」= 原型 2194-2197 行口径，走共享 useToast）、查询过程·Tool 状态箱（运行中跟随当前轮、空闲显示最近一轮、最新 5 条）、放大对话（右列宽度切换）；页头补紫色「草稿·未保存」胶囊+页头保存主钮（与中列并存=原型 ws-draftsave）；中列 stage 徽章同步中文标签映射。
- **PR-3 字号规范（U1）**：本页 8/9/10px 共 26 处统一抬至 11px（规范禁止 8-10px 承载业务含义；11px 为原型自身小字基准）。
- **验证**：旅游面 47 文件 **425 passed**（基线 421 + 新增 4：过程行/markdown/四件套/run_id 回归）；tsc 16 既有错误零新增；`docker compose -p agent` 从本工作树 rebuild frontend 三轮均 healthy；真机全流程四轮点测（福州/杭州/厦门/成都）——过程行实时阶段、折叠摘要展开（10 阶段+7 Tool 耗时）、markdown 结构化渲染、页头动作、放大对话全部通过；保存→replace 进工作台链路无损。
- **已知边界**：三类契约位（机票/节事/公告）按纪律如实降级，不伪造数据；打字机动画在测试环境经 matchMedia stub 固定 reduced-motion 口径。

## 热门城市推荐迁常量清单（2026-11-03 用户追加需求）

- **需求**：欢迎语「热门城市：厦门/杭州/福州」让用户误以为只能规划三个城市。根因：推荐池取本地种子池（poi_seed 仅 3 城），而 POI 候选自 live 模式起已全国覆盖（TRAVEL_POI_SOURCE=live，识别名录 120+ 城）。
- **实现**：`backend/travel/recommend.py` 重写——新增 `HotCity` + `HOT_CITIES` 常量清单（10 城：北京/上海/西安/成都/厦门/重庆/长沙/三亚/杭州/福州，含亮点与偏好标签），`recommend_cities` 改为对常量清单按偏好标签命中数打分（稳定排序保确定性）；清单城市全部在识别名录 CITY_DIRECTORY 内（chips 重发可回填 destination 的前提），docstring 记录维护约定。偏好个性化保留（命中 →「根据你的偏好」前缀 + 贴合标注）。追问文案行升为 5 城、destination chips 升为 6 个；slot_filler DISCOVER 与 GET /travel/recommend 口径不变。
- **测试**：定向 62 passed（test_p0_mvp 3 个推荐用例改写为常量语义 + 新增清单覆盖种子三城回归；test_clarification_plan 新增 chips 含种子外城市回归，可路由性由既有逐项断言自动覆盖）；全 travel 域 1470 passed / 8 skipped / 9 xfailed，2 个 booking 生命周期用例（b13/b20）在整包负载下失败、单跑均通过——墙钟 TTL 敏感 flake，booking 目录零改动与本变更无关。
- **真机**：`docker compose -p agent` rebuild app healthy；新会话发「帮我规划个行程」→ 欢迎语展示 5 城示例 + 6 chips；点击「规划成都」→ 重发回填 destination=成都 → 下一轮按 P0-11 只追问天数，banner 同步「已识别：成都」。

## 对话窗减法与回车发送（2026-11-03 用户口径）

- **用户反馈**：①生成页助手窗的上下文 banner（「先告诉我目的地…」）与酒店/美食/动车三按钮不要显示；②对话输入框回车应直接发送而不是换行。
- **实现**：`TravelWorkbenchGenerate` 移除 banner 与快捷查询三格（保留 Tool 状态箱与放大对话；banner 派生量与 useToast 依赖一并清除）；两处对话输入框（生成页 + `TravelV2TripConversation` 工作台对话）加 Enter 即发送——Shift+Enter 保留换行，输入法组词中的回车不误发（`nativeEvent.isComposing` 守卫），placeholder 标注「Enter 发送，Shift+Enter 换行」。
- **测试**：vitest 426 passed（四件套用例改写为「不渲染 banner/三按钮 + Tool 箱/放大对话/页头动作保留」+ 新增回车发送用例：Enter 调 stream 一次、Shift+Enter 不调）；tsc 16 既有错误零新增。
- **真机**：frontend rebuild healthy——空态确认 banner/三按钮消失、仅剩 Tool 状态箱；真实键盘事件按 Enter 直接发送（用户消息上屏、过程行实时阶段、中列过程面板同步）。注：自动化工具 `locator.press("Enter")` 不派发 keydown 属 IAB 工具实现限制，真实键盘无此问题（CUA keypress 同路径验证通过）。

## 日期追问槽 + 草稿自动保存 + 地图按天分色连线（2026-11-03 用户需求四连）

- **需求补全（用户委托设计）**：①行程生成后没有日期——采用「前置追问」而非事后选日期组件：日期影响天气/排程/预算，事后改=重规划，越早问越省；②对话优先产品形态下不建独立日期选择器（生成后改日期在对话里说「改成 11 月 10 号出发」走既有重规划链路，比前端改字段诚实——改日期=天气/风险/价格全变必须重算）。
- **实现（后端）**：`start_date` 升为第三必填槽（destination→days→start_date，P0-11 一次只问一个）；`_date_options` 四枚快捷 chips（今天出发/明天出发/这周末出发/先不定日期，label 即 message 全部可重解析）；「先不定日期/日期没定」显式放弃表达 → `TravelBrief.start_date_flexible`（粘滞置位，追问链收口，行程按「第 N 天」排；不参与排程指纹，对已有行程置位不触发重排）；SLOT_QUESTIONS 日期话术补全（顺带修复该字典 start_date 重复键的历史笔误）。日期解析词表既有能力直接复用（今天/明天/周末/周X/具体日期，验收 #63/#64）。
- **实现（前端）**：澄清 chips 自动渲染新日期选项，零改动。
- **③ 自动保存（用户口径：保存后也能调整，确认门多余）**：`useTravelPlanGeneration` 生成完成即自动保存（幂等键 + 服务端写状态机不变，UNKNOWN「同一请求安全重试」保留；补挂 pendingPlanWriteRef）；移除「保存为正式行程/再调整一下」按钮族与页头紫色草稿胶囊；中列预览改为「行程已生成 · 正在保存为正式行程」（保存窗口内可见），保存成功自动 replace 进工作台。
- **① 地图按天分色连线（用户口径）**：`TravelV2Map` 重写为全天数视图——同天标记按动线顺序折线相连（L.polyline），不同天不同色（DAYCOLORS 清单，>6 天循环），图例按天显示色点；核验信息（已核验/估算/未知）从标记配色改为 tooltip 承载；「查询候选」保持独立灰底形态。`travelV2MapData` 新增 `TRAVEL_MAP_DAY_COLORS`/`travelMapDayColor`/`getAllTravelMapPoints`（候选挂当前选中天）。生成页左列与工作台地图列（桌面+移动）三处调用点同步。
- **测试**：前端 vitest **427 passed**（自动保存/预览窗口/UNKNOWN 同键重试/回车发送/地图全天数取点等用例改写与新增）、tsc 16 既有错误零新增；后端定向 44+57 passed（澄清计划/日期选项可路由性/弹性收口/端到端与 turn_decision 补弹性标志或「先不定日期」）。全 travel 域套件在途（日期升必填对存量流程测试的波及修复进行中）。
- **真机**：全链点测通过——「帮我规划个行程」→ 城市 chips → 天数 chips → **日期追问 chips（今天/明天/这周末/先不定）** → 点「明天出发」→ 生成（左列天数卡显示 2026-11-04/05/06 真实日期）→ **地图三天分色连线 + 天色图例** → 自动保存中 → 自动 replace 进工作台。

## 续工收口：日期槽全量波及修复 + 预算口径 + 评测基线升级（2026-11-03 续）

- **全量波及修复**（日期升必填后首跑 79 failed → 逐文件修复）：slot_llm_golden 数据集 42 条 plan 用例按规则抽取重算 missing/ask 基线（黄金基线跟随产品语义升级）；test_travel_graph 9 处、test_scenarios 8 处、test_run_context 6 处、test_turn_decision/test_slot_filler/test_intent/test_requirement_agent_contract/test_llm_slot_enrichment/test_checkpointer/test_booking_candidate/test_stop1/test_stop3 逐处补「先不定日期」弹性表达或 `start_date_flexible=True` 基底（对应用户真实状态）；test_slot_llm_golden 的 complex 用例保持原话断言不改消息。定向复验：四文件 192 passed、checkpointer 18 passed、stop3 7 passed、slot_filler/intent/contract/enrichment 全绿。
- **评测数据集走守卫合规路径**：cases.jsonl 被 DATA-01 hash 守卫锁定，首次原地修改被 fail-fast 拦截（符合设计）；改为规范升级——23 条 ready 期望用例的问题句统一补「12月5号出发」（ready 语义 = 完整需求，日期现为需求的一部分，比弹性路径保持更高评测强度；固定远期周六避免时钟敏感），manifest content_hash 用 loader 同一 `file_content_hash` 重算（5adaad807a033162），notes 记录变更理由，PR review 承担审核。test_travel_dataset 19 passed。
- **② 预算高的既有机制（用户问"有什么办法降预算"）**：后端已有完整预算协商链——①生成时超预算：comfortable 档自动降 economy 并明示（budget_expert_node M3-f）；②经济档仍超：输出「最低可行预算+缺口」缺口卡供协商；③对话改预算：「预算砍到 1200」→ calculate_budget 全量重算 + 改写建议；④档位关键词：说「经济/实惠/性价比」即 economy 档（默认），「舒适/住好点」升 comfortable。结论：无需新功能，用法 = 在需求里给预算数字（硬约束）+ 说「经济实惠」，行程自动按经济档排（餐饮人均 0-80 带lodging 快捷连锁、每日 ≤4 点、公交优先），超支时缺口卡给出最低可行预算。

## 续工终收：全量套件全绿 + quality_golden 根因定界（2026-11-03 终）

- **全 travel 域最终回归**：**1472 passed / 8 skipped / 9 xfailed**，仅余 quality_golden 与 1 个 booking ERROR，逐一排查定界。
- **quality_golden 两层问题、均已收口**：①超时（pytest-timeout 300s 掐断）根因 = 本机 `.env` `TRAVEL_CHECKPOINTER_ENABLED=true` 使单跑时域图带 PostgresSaver，卡 `psycopg wait_conn`（`TRAVEL_CHECKPOINTER_ENABLED=false` 时 41s 跑完）——环境因素非代码回归，与本任务改动无关；②契约失败（7 例 turn1 无行程）：travel_v2 数据集 8 条「turn1 要求出行程但顶层无 ready 期望」的用例（D 组预算不可能/G 组金标/B04/F02）漏在首轮 ready 筛选外，同守卫合规流程补「12月5号出发」并同步 manifest hash（2bf38964690b1bf1）；travel v1 数据集同型扫出 5 条漏网一并补齐（271b00be2ff9b44e）。**quality_golden 2 passed（39s）、test_travel_dataset 19 passed**。
- **booking stop_e ERROR**：单跑 passed（120s）——与前述 b13/b20 同型负载 flake（墙钟敏感），booking 目录零改动。
- **最终状态**：travel 域全部测试文件在本机环境口径下全绿；前端 vitest 427 passed、tsc 16 既有错误零新增；真机全链（澄清四轮→日期→自动保存→分色地图→工作台）截图验证通过。

## 会话收尾（2026-11-03）

- **提交与 PR**：用户确认后 3 个 commit 推送并创建 **PR #286**（https://github.com/Jayus-07/agent/pull/286，`codex/travel-proto-p6-acceptance` → `main`）：`5cac42f` 前端原型复刻收口（13 文件）、`f12d043` 后端日期槽+推荐池+评测基线（24 文件）、`ddd2221` 任务文档。工作树干净。
- **容器终态**：`agent-app-1`/`agent-frontend-1` 均为本工作树构建、healthy（7h+），供用户验收使用；未动共享栈其他服务。
- **验收账号交接**：测试账号 `13800130266` / `test12345`（本会话注册，走正常注册流程）保留供用户逐页验收登录；验收完成后可按上会话同款口径清理（status=0、会话吊销、refresh_tokens 清零）。
- **待办交接**：①PR CI 与 review 通过后合并 main（历史惯例 merge commit）；②用户逐页人工验收（原型对照清单见本文件 2026-11-03 各段与 TASK §2 矩阵）；③验收后的账号清理与（如需）下一轮迭代。
- **临时产物**：pytest 全量日志在 `d:/tmp/travel_full_*.log`、`d:/tmp/quality_golden*.log`（临时目录，不入库）。

## 回车发送"失效"排查定界与容器恢复（2026-11-03 晚，用户反馈驱动）

- **用户反馈**：合并后真实键盘 Enter 仍是换行不发送。
- **排查定界**（分层二分）：①容器 bundle 化验——3100 前端容器在 11:39 被并行会话（agent-cs-fix-entry，客服域任务）从其工作树重建，**构建时该工作树尚未合入 PR #286**（合并 11:33、其 pull 在构建后），travel chunk 无 `isComposing`/「Enter 发送」文案——用户浏览器加载的是无回车功能的旧 bundle，Enter 走 textarea 默认换行，行为完全成立；②代码层——最新 main 构建的 bundle 中 `travel/itineraries/new/page` 与共享 chunk `8361-*` 均含回车代码，React fiber 化验 `onKeyDown` 绑定正常；③功能层——新容器下生成页（真实键盘 CUA 路径）与工作台（dispatchEvent 探针，React 委托对 untrusted 事件同样触发）Enter 发送双双验证通过（消息上屏、输入框清空）。
- **处置**：frontend 容器已从最新 origin/main（ed905de，含 PR #286 与后续 #288-#292）重建并 healthy；重建前核查 cs-fix-entry 工作树——其未提交改动全在 backend（客服域），frontend 与 main 一致，重建无覆盖；期间 agent-app-1 出现短暂 Bad Gateway 为该会话重建窗口，已自行恢复 healthy，未动其容器。
- **用户侧动作**：**刷新浏览器（F5/Ctrl+F5）** 即可——旧标签的 SPA bundle 不自刷新，刷新后加载新代码回车即发送。
- **运维教训（建议后续补入 agent-repo-pitfalls）**：共享栈容器的并行重建会让其他会话已合并的功能静默回滚——rebuild 前应确认 base 包含全部已合并 main 的改动（`git fetch && git merge-base --is-ancestor origin/main HEAD`），或构建后对关键功能 bundle 做特征校验。

## 首页真实数据改造 + 工作台助手列减法补齐（2026-11-03 晚，用户反馈驱动）

- **用户反馈**：①工作台对话框仍有酒店/美食/动车三按钮（上轮只删了生成页的同款）；②首页「精选旅行模板」是种子演示数据（固定文案+估算预算），与「已保存行程」混排有误导——要求真实数据，并用规划页真实生成三条行程替换。
- **代码改动**：①`TravelV2TripWorkspace` 助手列删除上下文 banner 与 aside 快捷三按钮（保留 Tool 状态箱；与生成页口径一致）；②`TravelHome` 删除「精选旅行模板」区块与相关状态（模板列表仅保留行程卡封面映射用途），空态文案改为「规划完成后自动保存到这里」。vitest 275 passed；tsc 17 错（新增 1 条在 cs2 客服端，其他会话 PR 引入的既有基线，非 travel 域）。
- **真实数据生成（生产环境全链实测）**：北京 3 天（故宫/长城·2 人·¥5000·12-05 出发）、西安 3 天（兵马俑/大唐不夜城·2 人·¥3000·12-06 出发）、厦门 2 天（鼓浪屿/环岛路·3 人·¥4000·12-13 出发）——三条均经四要素完整需求 → SSE 全流程 → 服务端自动保存 → 工作台跳转，URL 与 v1 版本可查。期间发现西安首轮落在旧容器窗口（用户标签旧 bundle），换新标签+新 bundle 后全部正常。
- **首页终态截图验证**：「精选旅行模板」区块消失；「我的最近行程」显示厦门 2 天/北京 3 天/杭州湖山慢游（用户自建）三条服务端真实行程，各带封面/日期/vN；西安已入库在「全部行程」可见。首页不再存在任何演示/估算性质的假数据。

## 会话收尾二（2026-11-03 晚）

- **PR #299**（https://github.com/Jayus-07/agent/pull/299）：工作台助手列减法补齐 + 首页下线种子模板区块，已推送待用户确认合并；三条真实行程（北京/西安/厦门）经服务端保存入库，首页截图验证全真实数据。
- **下一轮需求（用户 2026-11-03 口径，已复述确认后实施）**：恢复上一版首页的「推荐行程」照片卡区块（见会话截图：大图封面+城市+天数/人数/预算+标题摘要形态），数据源改为**服务端真实生成行程**（fetchTravelTripsV2，禁止种子演示数据），并增加「经济 / 风格」维度区分（分类方案待用户确认：建议 档位=brief.tier 经济/舒适 + 风格=brief.preferences 偏好标签聚合，空组合如实空态）。

## P6 交付验收续工（2026-12-06）

- 最新基线核对为 origin/main@8b8903d；旧 HANDOFF-P5 的未提交状态已过期，P5 输入布局与只读咨询修复均已在当前主线。没有重做已合入改动。
- 在专属隔离工作树 codex/travel-delivery-acceptance-20261206 做只读检查。前端 8 个核心测试文件 89 项通过；入口/旧路由 3 个文件 13 项通过。
- 后端选中的 4 条只读咨询/请求长度/目的地回归断言通过；但测试器后台尝试默认 PostgreSQL 5432 且认证失败，没有连接成功或写数据。后续数据库测试必须使用隔离库与显式 5433。
- 浏览器在 390px 视口对一个已存在合成行程做只读打开与 F5 刷新：Trip/Revision/Conversation/messages GET 均 200，刷新仍是 v1，文档宽 386px。正常退出接口 200，账号 active session/refresh token 归零；没有生成、编辑、分享、预订或模型调用。当前共享前端来自客服移动卡片工作树（HEAD 5333463），后端镜像 revision c7d6729，不是本次验收 HEAD。
- 只读打开/刷新不等于新版验收：当前容器不是 origin/main；P5-A 多消息输入区边界、P5-B 真实 SSE 咨询及 P6 生成/修改/确认/撤销/分享/导出仍 UNVERIFIED。为避免付费模型调用，本轮没有触发任何模型请求。因共享栈和业务数据约束，本轮未 rebuild。详见 [P6-acceptance-20261206.md](P6-acceptance-20261206.md)；下步先准备主线代码的隔离服务与临时账号，再做浏览器全链验收。
- 5433 的只读 SQL 确认该合成账号有 3 条 active 行程、3 条会话关联、没有有效分享；测试行程 Revision 与版本行数均保持 1。退出后账户 session 与 refresh token 均为 0。
- 收尾 `worktree_lifecycle.ps1 -Action Audit -RefreshRemote` 已执行，日志在 `D:\tmp\travel-acceptance-audit-end-20261206.log`。本任务 worktree `codex/travel-delivery-acceptance-20261206` 的 HEAD 与 origin/main 均为 `8b8903d`；根目录本地 main `157e24d` 落后 origin/main 11 个提交，且有其他会话未跟踪文件，不能作为构建源。
- 本轮新增 [P6 接力计划](HANDOFF-P6-20261206.md)，详细列出总阶段状态、工作树、测试证据、验收阻塞及续工步骤。当前 P6 状态仍是 BLOCKED/UNVERIFIED；文档仅在专属工作树未提交，未开 PR/合并/部署。

## P6 合成浏览器续工（2026-12-06）

- 继续使用专属工作树 `codex/travel-delivery-acceptance-20261206`（HEAD/origin/main `8b8903d`）。没有操作共享 Docker、真实数据/模型或用户日常浏览器。
- 仓库没有安装的 `@playwright/test` 直接依赖；唯一 E2E 是客服场景，不覆盖旅游。没有下载/新增依赖。
- 静态核对发现当前 V2 助手只有 `pending_resolution` 冲突处理卡提供明确确认；通用草案前后差异面板只存在于无页面引用的旧 `ItineraryView.tsx`。这是待浏览器/契约确认的候选产品缺口，不能只凭源码推断已复现。
- 本机合成 Node loopback fixture 脚本 `D:\tmp\travel-p6-synthetic-fixture.mjs` 语法检查通过；fixture 进程已停止。启动 Next dev 的命令被执行策略以 `blocked by policy` 拒绝，没有通过其他方式绕过；因此没有运行浏览器、请求计数或 Active/Revision 实测。该项保持 **UNVERIFIED**。下次先在策略允许的环境启动独立本地 app，否则记录阻塞并请求环境支持。
- 本轮无业务代码和依赖改动，也没有提交/推送/PR/合并/部署；Vitest 临时失败回归及随后两项既有测试结果见下节。接力细节见 [HANDOFF-P6-20261206.md](HANDOFF-P6-20261206.md) §6。

## P6 V2 AI 草案/Revision 契约离线核对（2026-12-06）

- 从 `/travel` 最近行程卡进入 `/travel/itineraries/[id]` 后，普通 AI 修改由助手调用 `POST /travel/v2/trips/{trip_id}/ai-edits`。`TripAIEditService.edit()` 生成和校验候选，得到 `proposed`、`change_summary`、`diff` 后直接调用 `TripEditService.apply_operation()`；API 返回的 diff 属于保存后的回执。只有出现 TripWriteValidator 冲突时，服务才保存 `pending_resolution` 并等待服务端解决选项确认。普通写与冲突卡必须区分。
- 前端 `TravelAIEditResponseV2` 没有 `diff` 字段；普通 `saved/succeeded` 路径会查操作账本、读取正式 Trip/Revision 并展示“已保存”，不会渲染普通草案差异/二次确认。工作台结构化编辑是用户自己填写后点击“应用并保存”，也不等于 AI 提案。旧 `ItineraryView` 的差异面板不属于当前 V2 路由。
- 临时失败回归证明：普通对话提交后没有“正式版 v1 → 草案 v2”差异文本或“确认应用”按钮，`applyTravelTripAIEditV2`、`fetchTravelTripV2` 与 `onTripSaved(2)` 已各调用一次。回归用例已撤回，未留失败测试；随后运行原有相关测试，1 文件 2 项通过（普通 AI 写入回执核验、Pending 用户确认）。Vitest 有 `configLoader: 'native'` 警告。
- 因当前接口没有写入前的持久草案，不能只改前端安全补齐。建议增加独立 `pending_confirmation` 生命周期：持久保存候选 operation/base revision/change summary/before-after diff；普通 edit 不提交；confirm 重新校验 owner、过期与 Revision 并经现有 validator/幂等/CAS 写入；cancel/expire 不写入。同步迁移 request status 约束、仓储、confirm/cancel API、V2 类型与 UI。冲突 `pending_resolution` 保持单独语义。
- 没有启动服务/浏览器、没有触发模型、没有运行后端/DB 集成测试；这个契约缺口是静态源码 + Vitest DOM 合成响应证据，不代表真实服务器验收。P6 仍 **BLOCKED / UNVERIFIED**。没有业务代码/授权/validator/依赖改动，也没有提交或部署。

## P6 接手实施计划收尾（2026-12-06）

- 对照原总计划核实：D0、T1、P1/P2/P3、P4a/P4b、T2、生成输入修正、P5 均按历史记录完成；#236/#240/#246/#254/#262/#263/#266 已合并。P6 仍未完成，TASK 状态和阶段表已同步，避免把 2026-11-03 旧运行态验收当作当前主线通过。
- 本轮唯一新增结论是普通 V2 AI 修改当前在明确确认前直接写正式 Revision。静态调用链与临时 DOM 失败回归可复现；该临时回归已撤回，相关原有两项测试随后通过。没有改业务代码，没有新运行测试、重建、数据库/模型操作、提交或推送。
- 下一会话的实施授权、隔离工作树、后端优先方案、状态机/幂等崩溃窗口、前端草案恢复、测试矩阵和真实验收边界详见 [HANDOFF-P6-NEXT-20261206.md](HANDOFF-P6-NEXT-20261206.md)。该文件优先于旧 HANDOFF-P6 末尾的下一步说明。
- 当前工作树 branch 为 codex/travel-delivery-acceptance-20261206，检查时 HEAD/origin/main 为 8b8903dcc5952ab503a72231f31bb87ccc707802；只保留任务文档的未提交修改。当前容器来自其他工作树，Next 服务启动被执行策略拒绝，所以新功能真实浏览器、真实后端和数据库验收仍 BLOCKED / UNVERIFIED。
- 末尾再次执行 scripts/worktree_lifecycle.ps1 -Action Audit -RefreshRemote；日志 D:/tmp/travel-p6-handoff-audit-end-20261206.log 将本任务树列为 DIRTY_OR_IGNORED（TASK/PROGRESS 修改、三份未跟踪任务文档和 55 个 ignored 项）。未清理工作树；origin/main 刷新后仍为 8b8903dcc5952ab503a72231f31bb87ccc707802。

## P6 普通 AI 草案闭环首轮实现（2026-12-06 续工）

- 在既有专属工作树 `C:/Users/wh/.codex/worktrees/travel-delivery-acceptance/agent`、分支 `codex/travel-delivery-acceptance-20261206` 继续施工；本轮开始时 HEAD 为 `8b8903dcc5952ab503a72231f31bb87ccc707802`，没有切换或覆盖其他工作树。
- 后端普通 AI 修改现在先落入 `travel_v2.ai_edit_requests` 的 `pending_confirmation` 状态，保存服务端 operation、基准 Revision、15 分钟有效期、摘要及最小真实差异；候选校验和草案保存不会调用 `apply_operation`，也不写 Trip/Revision。无实际差异时不创建草案。
- 新增确认/取消接口。确认时先锁定用户范围内的 Trip 与草案，在同一事务重新校验有效期、基准版本和 `TripWriteValidator`，通过现有 CAS 更新、Revision 与 operation ledger，并用同事务状态转换保证重复确认只写一次；取消/过期/版本冲突不写正式行程。冲突流程仍保留 `pending_resolution` 单独处理；未修改 `trip_write_validator.py`。
- 新增候选迁移 `160_travel_v2_ai_edit_pending_confirmation.sql` 并登记到 `scripts/init_db.py` 与迁移顺序测试。迁移只写入工作树，未执行。
- 将新迁移明确归入 RAG smoke 的 non-AI 分类，并把草案生命周期、AI 编辑与迁移登记测试加入 PR 免费定向清单，避免迁移分类守卫漏拦或误触发付费评测。
- 同步更新 `docs/domains/travel-v2/product-design.md`：普通 AI 持久在线草案和显式确认是本轮确认的新契约；手动保存、选入和冲突 `pending_resolution` 的语义保持区分。
- V2 助手增加真实差异卡片、应用/取消动作与回执处理；对话已有 `operation_key` 恢复机制可在刷新后重读草案，不重发模型请求。只有确认后查询到成功账本才刷新正式 Trip/Revision；取消不刷新。手动编辑、只读咨询、冲突卡和 `/restore` 未改。
- 新增服务层内存替身测试，覆盖草案不写正式版本、确认仅写一个 Revision 且重复确认重放、取消/过期不写、旧基准版本拒绝。AI 层新增真实 before/after 回归和 no-op 草案拒绝回归；前端新增首次确认与刷新恢复/取消的 DOM 流程测试。
- 验证结果：
  - `D:/Python/python.exe -m py_compile backend/travel_v2/api/trips.py backend/travel_v2/repositories/ai_edit_request_repository.py backend/travel_v2/services/trip_ai_edit_service.py backend/travel_v2/services/trip_edit_service.py scripts/init_db.py .github/scripts/rag_smoke_path_filter.py`：退出码 0。
  - `D:/Python/python.exe -m pytest backend/tests/travel_v2/test_ai_edit_drafts.py backend/tests/travel_v2/test_trip_ai_edit.py backend/tests/travel_v2/test_migration_registration.py --confcutdir=backend/tests/travel_v2 -q`：50 passed。`--confcutdir` 用于不运行会触发数据库访问的父目录全局收尾钩子；这些是离线测试，不是 PostgreSQL 集成测试。
  - `D:/Python/python.exe -m pytest tests/test_rag_smoke_path_filter.py tests/evaluation/test_rag_ci_workflow_contracts.py --confcutdir=tests -q`：43 passed，确认迁移分类与 CI 合同。
  - `npm test -- src/components/travel/v2/TravelV2TripConversation.test.tsx`：22 passed；Vitest 打印既有 Vite `configLoader: 'native'` 警告。
  - `npx tsc --noEmit`：退出码 0。
- Ruff 对本轮业务 Python、测试与路径分类脚本检查通过。单独检查 `scripts/init_db.py` 仍报原有 `path_display`、`targets` 两条未使用局部变量警告；本轮只改迁移登记/顺序，没有改这两处，也没有扩大清理范围。
- 一次未隔离的 no-op 用例初跑让服务默认 helper 尝试连接 `localhost:5432`，因未提供密码认证失败；连接没有建立、没有写库。随后在用例中隔离该 helper，最终定向套件 50 项通过。之后未再触发数据库连接。项目容器 PostgreSQL 仍只使用 5433，当前没有运行数据库集成测试。
- 本轮未启动服务/浏览器/Docker、未运行迁移、未访问真实 Trip/模型/预订，也未提交、推送、开 PR、合并或部署。完整页面、真实 API/DB、窄屏交互与权限验收仍 **UNVERIFIED**；总体 P6 不能标完成。
- 下一步：复核本轮 diff 和工作树归属；补足并发/异常回滚、跨 owner/tenant 负向用例及 API 路由级离线测试；获允许且有隔离版本明确环境后再做端到端真实链路。提交与 PR 仍需独立按仓库门禁办理，不能从其他批次的确认推定授权。

## P6 会话收尾与下轮实施顺序（2026-12-06）

- 本会话结束时仍在专属工作树 codex/travel-delivery-acceptance-20261206、起始 HEAD 8b8903dcc5952ab503a72231f31bb87ccc707802；普通 AI 持久草案/确认首轮实现、测试、迁移登记和 CI 定向门禁均为未提交改动。没有新增 commit、PR、push、merge 或 deploy。
- 已校订 [HANDOFF-P6-NEXT-20261206.md](HANDOFF-P6-NEXT-20261206.md)：区分实现前只读验收史与本轮代码状态；把原始契约缺口标为已实现、运行态未验；列出当前工作树、最新离线回归、环境限制和下一会话执行顺序。
- 下一会话从该工作树恢复：先重读仓库规则/避坑 Skill、刷新 origin 并审 diff；随后以离线定向方式审查 migration 160、API 范围授权、confirm/cancel 并发与写入中断恢复、回滚，以及前端过期/版本冲突/刷新恢复反馈。只针对发现的缺口补回归并最小修复。
- 最新授权边界：不要启动任何服务或浏览器，不碰 Docker、数据库或真实数据/模型，不提交、推送、开 PR、合并或部署。真实运行链路与 P6 全量页面/权限验收仍为 BLOCKED / UNVERIFIED；取得安全隔离环境及后续授权前保持该状态。
- 本节为文档收尾记录，没有改变业务实现；最新离线测试证据见紧邻上节“P6 普通 AI 草案闭环首轮实现”。

## P6 独立复查与定向回归（2026-12-07）

- 继续在原工作树 C:/Users/wh/.codex/worktrees/travel-delivery-acceptance/agent、分支 codex/travel-delivery-acceptance-20261206 工作；HEAD 与刷新后的 origin/main 均为 8b8903dcc5952ab503a72231f31bb87ccc707802。没有改业务服务实现，新增的是独立复查回归：迁移兼容、事务替身并发/回滚、前端版本冲突反馈。
- migration 095 已先把 ai_edit_requests.status 从 VARCHAR(16) 扩至 VARCHAR(32)；migration 160 将既有合法状态全集保留并加入 pending_confirmation，新增状态长度不超 32。静态回归覆盖状态集包含关系。迁移兼容性源码检查通过，但未在任何数据库执行，DDL 原子性/数据约束兼容仍无真实库证据。
- 确认与取消实现均先按服务端 owner/tenant/trip 读取并锁 Trip，再锁所属草案；确认在同一连接依次 CAS 更新 Trip、插入 Revision 和 operation ledger、转草案终态；取消只转草案终态。PostgreSQL memory_connection 在异常时 rollback。新增内存事务替身测试覆盖两个 confirm 并发只提交一次、confirm/cancel 只有单一终态胜者，以及终态更新抛错后恢复 Trip/Revision/ledger/draft 原状。它模拟串行事务，不证明 PostgreSQL 锁或数据库故障恢复。
- 前端新增 Revision 变化回归：confirm 收到冲突后从原操作账本读取失败终态、提示不自动重放并刷新行程，不触发 onTripSaved。原有同文件测试也覆盖草案刷新恢复和过期不显示应用动作。
- RAG Smoke 检查：160 迁移为 non_ai，且 is_pr_static_only=true；改动 .github/workflows/rag_smoke.yml 本身也触发 PR 静态预检。PR 路径是无付费 API 的静态/离线 job，真实 Provider 评测仍只由 workflow_dispatch 显式 run_live_eval 开启。workflow diff 只增加三条 pytest 路径，没有删测试、降低阈值或改条件；RAG smoke path filter 与 workflow 合同 43 passed。GitHub 远端 CI 尚未运行。
- 实际验证：backend 3 个定向文件 54 passed；tests/test_rag_smoke_path_filter.py + tests/evaluation/test_rag_ci_workflow_contracts.py 43 passed；TravelV2TripConversation.test.tsx 23 passed；相关 9 个 Python 源/测试/路径过滤文件 Ruff 通过；frontend npx tsc --noEmit 通过。Vitest 有既有 configLoader native 警告。
- 尚无证据：真实 PostgreSQL migration、confirm/cancel 多连接并发/真实回滚、跨 owner/tenant API 负向请求、真实 HTTP API、真实浏览器、服务重建。后续先补离线路由身份范围测试；任何真实联调都必须有主线版本明确、隔离且无外部费用的数据/服务环境与后续授权。按本轮指令不启动服务或浏览器、不碰 Docker/DB/模型、不提交/推送/PR/合并/部署。

## P6 隔离 PostgreSQL 用例准备（2026-12-07）

- 在原旅游工作树的 `backend/tests/travel_v2/test_trip_ai_edit_postgres.py` 新增 4 条真实数据库集成场景：普通 AI 草案持久化但不写正式 Revision、并发确认只提交一次、确认与取消竞争只产生一个终态、确认中途数据库异常回滚 Trip/Revision/操作账本/草案状态。用例使用合成行程和 monkeypatch 候选生成，不调用模型；普通草案采用独立夹具，与冲突裁决 `pending_resolution` 用例区分。
- 复用模块 `TRAVEL_V2_TEST_POSTGRES=1` 显式 opt-in 跳过门和 `assert_isolated_travel_postgres()` 连接前保护；启用时还要求 12 位实例 ID、匹配的动态 loopback 端口、实例专属数据库/用户及临时密码。离线验证时显式设为 `0` 并清除实例/端口变量。
- 实际验证：`pytest ... --collect-only -q` 收集 55 项（新增 4 项均出现）；opt-in 关闭执行为 55 skipped；Ruff、`py_compile`、`git diff --check` 均通过。首次静态复核发现并已修正辅助夹具类型、JSON 路径和确认/取消 HTTP 状态断言后重新验证。
- **真实 PostgreSQL 用例没有运行，也未探测或连接 localhost/共享数据库**；因此数据库锁行为、并发结果与实际事务回滚仍为 UNVERIFIED。本轮未启动服务、Docker 或模型，未执行迁移，也未提交、推送、开 PR、合并或部署。跨 owner/tenant 路由负向用例已在下节用离线 TestClient 与内存仓储覆盖；真实浏览器/服务器验收仍未完成。

## P6 离线草案 owner/tenant 授权回归（2026-12-07）

- 在 `backend/tests/travel_v2/test_ai_edit_drafts.py` 补真实 Travel V2 API 路由与草案服务的离线授权契约测试；仅把持久层换成按 trip、owner、tenant 过滤的内存仓储。正常 owner 能读出 `pending_confirmation` 草案并确认后只生成一次 Revision；同租户非 owner 和跨租户请求读取/确认均返回 404，且 Active 行程、Revision、operation ledger 和草案状态保持原样。
- 请求身份由合成 `X-User-Id` / `X-Tenant-Id` 头提供，测试没有运行网关/JWT 验签。测试文档索引已加入 `docs/auth/authorization-standard.md` §4；这组证据说明路由到应用服务的范围传递和拒绝契约，不证明真实 PostgreSQL SQL/RLS 或网关认证。
- 实际验证：`D:/Python/python.exe -m ruff check backend/tests/travel_v2/test_ai_edit_drafts.py`、`py_compile` 通过；`D:/Python/python.exe -m pytest backend/tests/travel_v2/test_ai_edit_drafts.py --confcutdir=backend/tests/travel_v2 -q`：11 passed。未连接数据库，未启动服务、Docker 或模型。
- 真实数据库中的 owner/tenant 过滤、API Gateway 身份验证、并发/回滚、真实浏览器和 P6 全链仍为 UNVERIFIED；下一步先在允许且隔离的 PostgreSQL 环境运行 opt-in 集成用例，否则继续保持未验收状态。

## P6 本机隔离 PostgreSQL 联调尝试（2026-12-07）

- 按用户授权做运行前核对：现有 `agent` 栈为 13 个运行容器，Windows 可用内存约 4.15 GiB；本地已有 `postgres:16-alpine`，未拉镜像。相关 schema 依赖已按 084 → 085 → 086 → 094 → 095 → 160 核对。
- 使用随机 12 位实例、独立 internal 网络、CPU 1 核/内存 384 MiB、无 bind mount、`127.0.0.1` 动态端口发布参数创建了临时容器。Docker 实际状态显示 `5432/tcp: []`，`docker port` 未返回映射端口；隔离守卫要求的可用 loopback 端口无法成立，因此立即停止，未应用任何迁移、未连接数据库、未运行四条 PostgreSQL 用例，也未尝试固定端口或其他替代写法。
- `postgres:16-alpine` 自动生成了仅由该临时容器挂载的匿名数据卷。核对容器/网络实例标签及该卷唯一消费者后，逐一删除了本次容器、该匿名卷和专属网络；随后核对原有 13 个容器的 ID、名称、镜像和端口映射不变，`docker compose ls` 项目状态不变。清理日志：`D:/tmp/travel-p6-isolated-pg-20261207.log`。
- **本轮真实 PostgreSQL 验收 BLOCKED / UNVERIFIED**：阻塞点是 Docker 没有生效的动态 loopback 端口发布。当前运行环境未提供满足该隔离守卫的连接端点；本轮按要求停止，不绕过或重试。迁移、数据库级并发/回滚及四个集成场景仍待可用的隔离端点后续验证。

## P6 隔离 PostgreSQL 端口未发布根因（2026-12-07）

- 只读复核上次 PowerShell 参数构造与失败现场：`docker run` 参数数组把 `--publish` 和 `127.0.0.1::5432` 作为两个独立参数传入，Docker CLI 返回容器 ID；随后容器 `NetworkSettings.Ports` 是 `{"5432/tcp":[]}`，`docker port` 无映射。失败后的 PowerShell `.Trim()` 空值异常只是次生错误，不是容器未发布端口的原因。
- 根因是该容器只连到 `docker network create --internal` 的内部 bridge。Docker 文档说明 internal 网络没有默认路由并阻断网络外流量；Moby 维护者说明端口发布要经默认网关网络，只有 internal 网络时没有网关，因此 Docker 接受配置并启动容器，但不会设置主机端口。Docker 官方文档也明确 `127.0.0.1` 发布仅供 Docker 宿主访问；本次 loopback + 动态端口格式不是应改写或放宽的安全门禁。参考：[Docker internal network](https://docs.docker.com/reference/cli/docker/network/create/)、[Moby 维护者说明](https://github.com/moby/moby/discussions/53256)、[Docker port publishing](https://docs.docker.com/engine/network/port-publishing/)。
- 没有发现系统策略拒绝证据：CLI 正常创建并启动容器，输出没有 `blocked by policy`/拒绝信息；失败对象状态与 internal 网络语义吻合。保存日志未包含 `HostConfig.PortBindings` 的单独快照，因此参数接受情况以原命令和 Docker 创建成功为据，不声称有该字段的现场证据。没有必要增加离线 CLI 构造测试，也没有重试 Docker、改端口、探测数据库或操作共享栈。
- **下一会话单一修正方向（尚未实施/验证）**：保留 PostgreSQL 与无外部路由的唯一 `--internal` 网络，不发布任何宿主机端口；把定向 pytest 放进同一临时隔离网络里的短命测试运行器容器，通过该网络内唯一 PostgreSQL 服务名和 5432 连接。对现有 `postgres_test_support.py` 增加显式 runner 模式；仍强制 opt-in、12 位随机实例 ID、实例专属数据库/用户/临时口令。启动包装器须先检查 PG 与 runner 都带本次实例标签、仅加入本次 internal 网络、无 PublishedPorts/共享挂载/共享数据卷，未满足即停止；运行器只读挂载当前工作树测试代码，PG 使用本实例临时数据资源，完成后只回收本实例对象。若无法使用已有离线测试依赖构造运行器，则保持 BLOCKED，不改为非 internal 网络或放开外部访问。
- 这是一项需要后续代码/运行前授权的测试基础设施调整，不是本轮已验证结果。本次未运行代码测试；真实 PostgreSQL migration、授权 SQL、并发/回滚仍为 UNVERIFIED。

## P6 隔离 runner 离线预检与接手计划（2026-12-07）

- 本节更新上一节当时的建议：为保留 `postgres_test_support.py` 原有 `127.0.0.1 + 随机端口` 守卫，当前候选 runner 使用 `--network=container:<本次 PostgreSQL>` 共享网络命名空间；PG 在该命名空间 loopback 上监听随机端口。PG 加入独立 `--internal` 网络，不发布 host 端口；runner 无网络挂载、数据卷或发布端口。源码通过临时包复制进容器，不使用 bind mount。旧文字“通过服务名连接/只读挂载”已被最新接力计划替代。
- 新增 `scripts/travel_v2_postgres_runner.py`、`backend/tests/travel_v2/postgres_test_runner.py` 和 `backend/tests/travel_v2/test_postgres_runner_isolation.py`。执行前断网预检仅收集四个固定 PostgreSQL 用例；仅在依赖收集成功后才创建临时 PG、唯一卷和 internal 网络。脚本要求 `TRAVEL_V2_RUN_ISOLATED_POSTGRES=1` 执行 opt-in，且保留原 guard 不变。
- 验证：新隔离静态回归 15 passed；Ruff、py_compile、`git diff --check` 通过。`--preflight-only` 用本机固定镜像 ID 检查通过：internal=true、host publish=none、runner volume=none、PG 卷唯一。
- 两次 `--network=none` 依赖预检均自动清理本次临时容器和 staging。第一次发现镜像默认 `appuser` 无权写 `/opt`，已把临时源码包/解压目录改至实例专属 `/tmp`；第二次成功解压，但失败于镜像中 `pytest` 不存在。只读本机 pip wheel cache 仅有 `code_review_graph`、`jieba`，没有 pytest。没有安装或下载依赖，没有创建 PG/network/data volume，没有执行迁移或连接数据库。
- 本机共享 Compose `agent` 栈核验为 13 个运行容器；本轮未对共享栈执行修改。运行器镜像 `codex-evaluation-v2:test` 默认用户 `appuser`，没有 pytest。没有借用其他 app 镜像或真实凭据。
- **结果：隔离 PostgreSQL T3 BLOCKED / UNVERIFIED**。下一会话需先取得明确批准、依赖齐全的本地 Linux/Python 3.10 测试镜像或可信完整离线 wheel bundle；没有就停止数据库验收，不联网、不切非 internal 网络、不放宽 guard。详细总计划、工作树、已完成验证与下一步见 [HANDOFF-P6-NEXT-20261207.md](HANDOFF-P6-NEXT-20261207.md)。

## P6 T02/T03/T04 离线场景补齐（2026-12-07）

- 工作树：C:/Users/wh/.codex/worktrees/travel-delivery-acceptance/agent；分支 codex/travel-delivery-acceptance-20261206。开始核对的 HEAD 与 origin/main 为 8b8903dcc5952ab503a72231f31bb87ccc707802。当前所有 P6 修改仍未提交。
- T02：新增第二天 14:00 改为 15:00 的确认场景；断言第一天、住宿安排保持规范化前置快照，正式 Revision 只新增一次。合成地点夹具遵守 TripDocumentV2 必填字段。
- T03：取消和过期后比较整份正式 Trip 未变化；前端双击确认只发一次请求，且等权威成功状态后才刷新。旧 Revision 冲突仍提示冲突、刷新正式行程、不触发保存成功回调。
- T04：恢复 v1 后新增 v3；重挂载模拟刷新后，版本历史显示 v3 当前、恢复摘要正确，并且不显示旧撤销入口。
- 验证：D:/Python/python.exe -m pytest backend/tests/travel_v2/test_ai_edit_drafts.py --confcutdir=backend/tests/travel_v2 -q，12 passed；在 frontend 目录运行 npm test -- --run src/components/travel/v2/TravelV2TripConversation.test.tsx src/components/travel/v2/TravelV2TripWorkspace.test.tsx，2 files / 61 tests passed；Ruff、py_compile、git diff --check 通过。Vitest 有既有 Vite configLoader native 警告。
- 本轮只改测试及任务文档，没有改业务服务实现。没有运行 PostgreSQL、HTTP、真实浏览器或候选服务，没有启动 Docker/模型、下载依赖或提交推送。上面是离线内存服务与 DOM 合成 API 证据，不证明真实 DB 并发、网关身份或部署状态。
- 当前最新接手计划见 HANDOFF-P6-NEXT-20261208.md；本计划优先于较早的 P6 handoff 执行顺序。P6 总验收保持 BLOCKED / UNVERIFIED。

## P6 T05 地图、分享与导出离线验收（2026-12-07）

- 在原旅游 P6 隔离工作树继续；只改 Travel 地图 UI、相关离线测试与任务验收文档。没有操作其它工作树、共享 Docker、数据库、正式行程或外部服务。
- 检查发现地图空态条件把“整份行程没有有效坐标点”当成“行程没有地点”。带地点但经纬度缺失时，页面确实误显示“这一天还没有行程地点”。先新增回归确认，再改 TravelV2Map 的空态判断：有正式地点但无有效坐标时说明无法定位；确实没有地点时才显示无地点提示。未改变点位生成、保存行程或候选点行为。
- 分享/导出新增两条访客 DOM 回归：服务端 404（按契约合并表示无效/已撤销/已过期）不泄露快照且不显示 ICS 按钮；匿名访客 ICS 503 显示失败反馈，不执行文件保存。已有用例继续覆盖有效快照/token 清理、地图真正空行程，以及 owner 固定 Revision 分享创建/撤销和 ICS 成功。
- 验证：frontend 中运行 npm test -- --run src/components/travel/v2/TravelV2Map.test.tsx src/components/travel/v2/TravelV2PublicShare.test.tsx src/components/travel/v2/TravelTripRevisionActions.test.tsx：3 files、12 tests passed。只跑新增地图回归时曾红 1 项，原因如上；修复后同场景通过。frontend 本地 tsc --noEmit --pretty false 退出码 0。Vite 有既有 configLoader native 警告。
- 用户角色/桌面约 1280px/窄屏约 390px 的应出现/不应出现清单及边界已加到 P6-acceptance-20261206.md。该清单是验收标准；实际窄屏/真实浏览器、瓦片服务、HTTP/API、真实匿名访客和真实分享/导出仍未验。
- 收尾工作树审计：D:/tmp/travel-p6-audit-end-t05-20261207.log；P6 工作树 DIRTY_OR_IGNORED（22 modified / 10 untracked / 81 ignored），HEAD 和 origin/main 均为 8b8903dcc5952ab503a72231f31bb87ccc707802。根 main 工作树保留原有未跟踪和 ignored 内容，未触碰或清理。
- 最新接手实施计划见 HANDOFF-P6-NEXT-20261208.md。不要重做 T02–T04 或本轮离线用例；P6 仍为 BLOCKED / UNVERIFIED。

## P6 T05 候选版浏览器条件核对（2026-12-07）

- Playwright MCP 现有页为 `about:blank`；本机未发现候选 Next/Vite 进程或对应监听端口。已查到的 8000/8090 监听者是 Docker Desktop 后端，不能作为候选版本证据。未导航、未发 HTTP/API 请求，未连接用户 Edge 窗口。
- 既有 Next 启动曾被执行策略拒绝。本轮遵守该限制，没有改用其他工具或 shell 重试，也没有启 Docker、服务、数据库、模型或下载依赖。因此位置无坐标、匿名失效/有效分享、导出失败、刷新、桌面和 390px 都没有真实浏览器证据；该验收保持 **BLOCKED / UNVERIFIED**。
- 一次性合成 API fixture 保存在 `D:\tmp\travel-p6-synthetic-fixture.mjs`，本轮只确认文件存在、未运行；此前记录有语法检查和停止 fixture 进程的证据。接手流程及 T05 整页应出现/不应出现清单见 HANDOFF-P6-NEXT-20261208.md 与 P6-acceptance-20261206.md。只有获准且能明确归属当前候选代码的隔离前端/API环境可用时才继续；否则停止并保留此阻塞，不绕过启动拒绝。
- 工作树开始/结束审计日志：`D:\tmp\travel-p6-audit-start-t05-browser-20261207.log`、`D:\tmp\travel-p6-audit-end-t05-browser-20261207.log`。结束时 HEAD 与 origin/main 均为 8b8903dcc595；P6 工作树 22 modified / 10 untracked / 81 ignored，所有修改保留。

## P6 窄屏整页体验与联调准备（2026-12-08）

- 工作树 `C:/Users/wh/.codex/worktrees/travel-delivery-acceptance/agent`，分支 `codex/travel-delivery-acceptance-20261206`，HEAD 为 8b8903dcc5952ab503a72231f31bb87ccc707802。开工时 24 个已跟踪修改、14 个未跟踪文件全部保留；本轮只动 Travel 前端与旅游任务文档，收尾为 25 modified / 15 untracked / 81 ignored。
- 复现并最小修正两处窄屏误导，均在 `frontend/src/components/travel/v2/TravelV2TripWorkspace.tsx`（改 3 行、加 11 行）：
  - 时间轴天气位写死「多云 18℃~25℃ · 降水概率 15% · 舒适宜人」。后端 `travel_v2` 没有任何天气数据源，`TripDocumentV2` 也没有预报字段，属于无源假数据，违反设计 §6.3「unavailable 如实说明」与 §11.1「不在正式页面兜底虚假数据」。改为桌面与窄屏共用一个 `DayWeatherNotice`，只显示「天气 · 暂无行程日期的预报数据」。桌面时间轴是同一根因的同一份写死文本，一并替换；如只想动窄屏，回退 `<DayWeatherNotice className="px-3 py-2 …"/>` 那一处即可。
  - 窄屏摘要卡眉题「正式行程 · 自动保存」是旧 D-03 口径。现行 D-03 为普通 AI 改稿先存 `pending_confirmation` 草案、用户确认后才新增正式 Revision。改为「正式行程 · 修改确认后保存」，与桌面胶囊「V2 正式行程 · vN」口径一致。
- 新增定向用例 `frontend/src/components/travel/v2/TravelV2TripWorkspace.narrow.test.tsx`（6 条）：天气位不出现固定天气（有 / 无出发日期两例，窄屏块与桌面时间轴分别断言）；摘要卡不声称自动保存；待确认与刷新恢复、应用失败 503 后再成功、刷新后版本已前进按过期收口三个状态下，窄屏摘要卡始终是正式版本。上一轮的 drafts / draftUndo 回归未改动。
- 验证，均在 `frontend` 目录执行：
  - 改动前基线：`npm test -- --run src/components/travel/v2/TravelV2TripConversation.test.tsx src/components/travel/v2/TravelV2TripWorkspace.test.tsx src/components/travel/v2/TravelV2TripConversation.drafts.test.tsx src/components/travel/v2/TravelV2TripWorkspace.draftUndo.test.tsx src/components/AuthGate.test.tsx src/components/travel/v2/TravelV2PublicShare.test.tsx src/components/travel/v2/TravelV2PublicShareRoute.test.tsx src/components/travel/v2/TravelV2Map.test.tsx src/components/travel/v2/TravelTripRevisionActions.test.tsx`，9 files / 100 tests passed，exit 0。日志 `D:\tmp\travel-p6-baseline-before-20261208.log`。
  - 复现：只跑新用例，修正前 6 failed / exit 1；失败输出即窄屏块文本「…🌤️多云 18℃~25℃舒适宜人 · 适宜户外漫步…」与摘要卡「正式行程 · 自动保存…」。日志 `D:\tmp\travel-p6-narrow-red-20261208.log`。修正后 6 passed / exit 0，日志 `D:\tmp\travel-p6-narrow-green-20261208.log`。
  - 回归：上述 9 个文件加新用例文件，10 files / 106 tests passed，exit 0。日志 `D:\tmp\travel-p6-regression-after-20261208.log`。
  - 兜底：`npm test -- --run src/components/travel src/app/travel`，36 files / 324 tests passed，exit 0。日志 `D:\tmp\travel-p6-travel-suite-after-20261208.log`。
  - `node_modules/.bin/tsc --noEmit --pretty false` 退出码 0；`git diff --check` 退出码 0。
  - 以上均为离线 Vitest（happy-dom）+ 合成接口；Vitest 有既有 Vite configLoader native 警告。不是真实浏览器、HTTP 或数据库证据。
- 按正常 / 待确认 / 过期 / 失败 / 刷新恢复检视整页后，用临时探针取证三项现存缺陷，均未修、待用户决定：
  - P1：V2 工作台窄屏底导「我的」点击无反应。`TravelBottomNav` 派发打开事件，但个人侧栏抽屉只随 `TravelTopBar` 挂载，该页不渲染顶栏。对照挂一个顶栏实例后同一按钮可打开抽屉。
  - P2：草案待确认时同页手动编辑把正式版本从 v7 推到 v8，草案卡仍写「正式行程 v7 尚未改变」、「应用」仍可用，且未重新查询状态。服务端确认时会按版本冲突拒绝（源码推导），数据不受影响，但文案不属实。上一轮只修了「刷新后」。
  - P3：应用草案遇 503 明确失败后，助手没有 alert、没有「失败 / 未保存 / 重试」字样，卡片原样回到「待你确认」。不报成功，但用户无从得知发生过失败。取消与冲突解决的失败路径是同一写法。
  - 探针已移出仓库；留证 `D:\tmp\travel-p6-probe-20261208.test.tsx`、`D:\tmp\travel-p6-probe-20261208.log`（3 passed，输出为上述取证）。
- 验收清单追加到 `P6-acceptance-20261206.md` 的「窄屏整页与双标签草案真浏览器验收准备（2026-12-08）」：1280 / 390px 分视口的该有 / 不该有 / 证据等级；两个标签确认同一份草案与两份草案版本竞争分别列界面、写入、Trace 取证；访问日志不当作管理端业务 Trace；真模型夹具用快照已有地点；过期 POST 重放语义保持不变。相关后端语义只读核对源码（确认 / 取消路由、`confirm_ai_edit_draft`、`_replay`、`_validate_scope`、迁移 094 / 095 / 160、`_error` 映射），未改后端，未做真实 HTTP 验证。
- 收尾审计：`scripts/worktree_lifecycle.ps1 -Action Audit`，本轮未带 `-RefreshRemote`（会执行 `git fetch`，与「不接网络」冲突），origin/main 为本地引用未刷新。日志 `D:\tmp\travel-p6-audit-end-narrow-20261208.log`，exit 0。
- 本轮没有启动 Docker、服务或浏览器，没有连接数据库、网络或模型，没有安装依赖，没有读取密钥、.env 或真实行程；没有提交、推送或部署，没有改权限，没有修改其它工作树。P6 仍为 BLOCKED / UNVERIFIED。

## P6 整页验收前修三个卡点（2026-12-08）

- 同一工作树与分支（`codex/travel-delivery-acceptance-20261206`），HEAD 仍为 8b8903dcc5952ab503a72231f31bb87ccc707802。上一条的 25 modified / 15 untracked 全部保留，本轮收尾 27 modified / 19 untracked / 81 ignored。只动旅游前端、一个只有旅游在用的共用布局组件（`MobileAssistantDrawer`）和旅游任务文档；后端、SQL、迁移未改。
- P1 窄屏底导「我的」无反应：已修。V2 工作台不渲染顶栏，页面里没有抽屉实例。工作台现在自己挂一份旅游个人侧栏（新增 `TravelPersonalDrawer.tsx`，顶栏与工作台共用同一组件和同一份导航，工作台不渲染默认头像按钮）；底导「我的」派发开门事件时带上自己，抽屉关闭后把焦点还给它。没有新增顶栏或第二个入口。个人侧栏内的 Tab 焦点循环原本就没有，未改。
- P2 同页正式版本前进后草案不失效：已修。助手监听页面行程的 Revision，越过草案的 `base_revision` 时立即按过期收口（依据正式版本，不重新查询）。确认进行中、回执待核实两种过渡不判过期，交给权威状态查询收口。
- P3 应用 / 取消 / 冲突处理失败没有反馈：已修。动作回执不能证明结果时只读一次权威状态再收口，不重发写请求：条目仍未提交则保留并写明「这次「…」没有成功（后端文案）」与下一步；权威状态也读不到则显示「结果待核实」、保留草案或冲突内容、不给任何提交入口、只有「继续查询原操作」；过期、被拒绝、已取消按后端契约说明并给下一步；成功仍只在权威状态证明后显示。
  - 文案沿用既有标签「结果待核实」，没有改成字面的「结果待确认」：产品设计 §3.2 把「待确认」留给草案状态，上一轮 drafts 用例也断言这个标签。
  - 这条路径不再自动触发「状态查询 404 时同键重放 POST」；重放只保留在提交通道轮询和用户显式点「继续查询原操作」之后。服务端重放语义未动。
- 新增用例三个文件：`TravelV2TripWorkspace.personalDrawer.test.tsx`（3 条）、`TravelV2TripConversation.staleDraft.test.tsx`（3 条）、`TravelV2TripConversation.actionFailures.test.tsx`（13 条）。既有测试文件未改。
- 验证，均在 `frontend` 目录执行，全部为离线 Vitest（happy-dom）+ 合成接口：
  - 修复前复现：`npm test -- --run` 上述三个文件，11 failed / 1 passed，日志 `D:\tmp\travel-p6-fix3-red-20261208.log`。P1 的 3 条当时因夹具把会话设成未关联而没进到断言；修正夹具并临时撤掉修复后重跑，3 failed、dialog 数量为 0，日志 `D:\tmp\travel-p6-fix3-p1-red-20261208.log`。
  - P2 在不加保护的版本判定下，「确认成功的过渡」用例失败，日志 `D:\tmp\travel-p6-fix3-naive-guard-20261208.log`；放开「回执待核实」的判定后另一条用例失败，恢复后通过，日志 `D:\tmp\travel-p6-fix3-mutation-unknown-expire-20261208.log`。
  - 最终回归：`npm test -- --run src/components/AuthGate.test.tsx src/components/travel/v2/TravelV2Map.test.tsx src/components/travel/v2/TravelV2PublicShareRoute.test.tsx src/components/travel/v2/TravelTripRevisionActions.test.tsx src/components/travel/v2/TravelV2PublicShare.test.tsx src/components/travel/v2/TravelV2TripConversation.drafts.test.tsx src/components/travel/v2/TravelV2TripConversation.test.tsx src/components/travel/v2/TravelV2TripWorkspace.narrow.test.tsx src/components/travel/v2/TravelV2TripWorkspace.draftUndo.test.tsx src/components/travel/v2/TravelV2TripWorkspace.test.tsx src/components/travel/v2/TravelV2Frame.test.tsx` 加三个新文件，14 files / 130 tests passed，日志 `D:\tmp\travel-p6-fix3-final-regression-20261208.log`。
  - 兜底：`npm test -- --run src/components/travel src/app/travel`，39 files / 343 tests passed，日志 `D:\tmp\travel-p6-fix3-travel-suite-20261208.log`。
  - `node_modules/.bin/tsc --noEmit --pretty false` 退出码 0；`git diff --check` 退出码 0。
- 文档：`P6-acceptance-20261206.md` 的助手表与 390px 表按修正后的行为重写；原「双标签 / 刷新 / 撤销」检查项改写为 U1–U5 逐步用例（谁 / 动作 / 期望界面 / 请求与写入 / Trace），原矩阵保留作对照；「检视发现（未修，待决）」改为「检视发现与修正」。
  - 更正一处前提：`sessionStorage` 是本地会话缓存，但同一 Trip 的稳定 conversation ID 在服务端会话关联验证后会通过 `getTravelConversationMessages` 拉取服务端历史；源码注释将其作为跨设备历史权威来源。复制标签仍适用于同草案双标签测试，全新浏览器上下文也应能从同一 Trip 的服务端历史恢复原 operation key。无关联的新 conversation ID 不自动搜索旧草案。此前“全新上下文不会出现草案卡”的描述已被当前源码和本轮合成回归证伪，真实浏览器/API/DB 仍待验。
- 收尾审计：`scripts/worktree_lifecycle.ps1 -Action Audit`，未带 `-RefreshRemote`（会执行 `git fetch`）；origin/main 本地引用仍为 8b8903d。日志 `D:\tmp\travel-p6-audit-end-fix3-20261208.log`，exit 0。
- 本轮没有占 Docker，没有读取真实数据、凭据或 .env，没有安装依赖、联网、提交、推送或部署，没有修改其它工作树。真实浏览器与数据库验收仍待用户安排，P6 保持 BLOCKED / UNVERIFIED。

## P6 本会话收尾：隔离真库证据与 Next 启动烟测（2026-12-08）

- 补正较早“pytest 镜像缺失、PostgreSQL 未运行”的历史状态：后续已用既有镜像、隔离临时 PostgreSQL 和候选应用代码应用 migration 160，四个真库场景通过。证据：D:\tmp\travel-v2-realdb-qa-20261208\evidence\real-flow-verification-20261208.json。测试级别为 FastAPI TestClient + 真实隔离 PG，不含 APISIX、真实 HTTP 或浏览器；场景为草案未确认不写正式版、并行/重试确认只写一次、恢复刷新一致、旧版本草案冲突不写入。
- 数据库计数为 trips=3、revisions=6、edit_operations=3、ai_edit_requests=3、trace_records=0；当前没有业务 Trace 证据。
- 临时 PG 资源已清理。before/after 容器快照均 44 条、增减 0；共享栈 13 个运行容器、网络和卷均未变。新会话仍须重新检查当前 Docker 归属，不可照搬旧快照。
- 候选前端白名单 242 文件哈希对账后，在 D:\tmp\travel-v2-frontend-qa-server-20261208 完成 Next 15.5.28 普通生产构建。仅临时 QA 配置去掉 output:standalone；package-lock SHA256 为 342FA6C6B586E132EE97F8FADD17A9F1044F663A226E5A2DCD7EF6AD2AE0CDC3；BUILD_ID=8ZqUrOqzUDEPk-U-h0PBV。
- next start 绑定 127.0.0.1:65344 后，/travel、/travel/itineraries/new、build manifest 和静态 JS 返回 200。PID 14808 已停、端口无 listener；证据 D:\tmp\travel-v2-frontend-qa-server-20261208\start-smoke.json。这是 Next 启动/HTTP smoke，不是 Playwright 或业务链路通过。
- 源码 auth_local._trusted_tenant_id 要求网关注入合法 X-Tenant-ID；缺失时拒绝登录/注册。隔离 APISIX 如何安全注入合成租户头、正常登录是否可走通仍未实测；禁止客户端伪造头、直连后端或关闭守卫。
- 详细总计划、工作树、测试边界、下一步真实整页流程见 [P6 会话收尾接手计划](HANDOFF-P6-CLOSEOUT-20261208.md)。P6 仍 BLOCKED / UNVERIFIED；未提交、推送、开 PR、合并或部署。

## TRV-09b/09c/11a/11b 定向候选复核（2026-12-08）

- 候选仍为 `C:/Users/wh/.codex/worktrees/travel-delivery-acceptance/agent`，branch `codex/travel-delivery-acceptance-20261206`，HEAD `8b8903dcc5952ab503a72231f31bb87ccc707802`。保留既有未提交改动；本轮仅增补前端回归与接力记录，没改产品实现、远端或共享数据。
- 09b 两标签回归改为先建立同一 pending 记录，再模拟复制两份消息快照；断言同一 operation key/pending ID/diff、确认前正式 Revision 仍为 `r`。离线 1 passed。
- 09c 当前源码保证在同 Trip conversation 关联验证后读取服务端对话历史；空 `sessionStorage` 新上下文可恢复操作标记、再以状态 GET 恢复相同差异，不重发生成请求、正式 Revision 未变。合成回归 1 passed。产品未承诺新建另一 conversation ID 时自动找回草案。
- 11a 手工把蓝窗馆从 14:00 改到 16:00，UI 收起旧确认草案；正式版本只到 `r+1`。stale-draft 文件 3 passed；补入页面 16:00 断言后受影响用例单独再过 1 次。
- 11b A 仍在 `r` 且按钮可点，B 已保存 `r+1` / 16:00；模拟 409 + `VERSION_CONFLICT` 后刷新至唯一 `r+1`，不报成功/不写第二版。离线 1 passed。
- `frontend/node_modules/.bin/tsc --noEmit --pretty false` 退出码 0。所有新增结论为 Vitest/happy-dom 合成回归；没有重复 TRV-09a，没有真浏览器、真实 HTTP、PG 并发或业务 Trace 验收。下一步按 HANDOFF-P6-CLOSEOUT-20261208.md §5 开真实同版环境，优先跑 09c 新上下文和 11b 真实服务端冲突。

## P6 本机真实验收运行时门禁（2026-12-09）

- 候选工作树 `C:/Users/wh/.codex/worktrees/travel-delivery-acceptance/agent`，分支 `codex/travel-delivery-acceptance-20261206`，HEAD `8b8903dcc5952ab503a72231f31bb87ccc707802`；工作树保留既有未提交改动。本地 `.next/BUILD_ID` 不存在，候选前后端代码改动尚无对应共享运行版本。
- 只读运行时检查：Compose `agent` 当前 15 个容器运行，用户前端 `GET /travel` 为 HTTP 200，容器 BUILD_ID=`wBKu0T1DZsn3ZbFiVTGkR`，镜像 revision 是干净的 `8b8903d`。后端健康接口为 HTTP 200，镜像 revision=`8b8903d`、`dirty=false`，迁移最高 `159_cs_timeout_ticket_summary_jobs.sql`；候选带迁移 160。因此实际前后端不是本次未提交候选版本，schema 也未到候选迁移状态。健康与 OpenAPI GET 200 只证明服务响应，不是旅游业务验收。
- Docker 另有 7 个 `eval-acc-b1` 容器运行及评测候选 `agent-frontend-admin-1`；本机可用内存约 1.66 GiB。本轮未构建/替换共享容器、未接触评测管理端、未向共享库迁移 160。
- 正式台账 `C:\Users\wh\Documents\Agent Platform 验收台账.xlsx` 以只读方式核对：28 项中 TRV-09a/10/11b 当前为“受阻”，TRV-11a 与 TRV-23a 为“待复验”，其余为“待验”；没有改台账。第 70 行 TRV-09c 要求全新会话确认前正式版仍为 `r`、蓝窗馆仍为 14:00；仅在另有明确产品契约承诺跨会话找回草案时，才把草案恢复纳入通过判据。这条正式台账标准覆盖本进度较早记录的更强恢复预期；源码支持恢复不等于验收承诺。
- 本轮真实业务测试停在候选版本/迁移门禁：没有打开旅游业务页、登录、确认角色、发业务请求、读写行程/数据库或产生 Trace。浏览器清单中的 Edge 为评测管理页，Chrome for Testing 为 `about:blank`，都未操作。台账仍由其既定 Dot 审核流程写入。
- 恢复下一轮的条件：共享服务窗口无并行变更、资源达到安全构建门槛、同版旅游前后端可由本候选构建；另需明确获准的迁移/数据库目标（当前 `devctl rebuild backend` 会重建多项后端服务并通过依赖链运行 `db-migrate`，不是单独重建 app）、正常合成 owner 会话、可丢弃 F1 Trip 及无账单模型。前置满足后先从 TRV-01 开始，逐项按台账留整页、请求/操作 ID、正式版本、必要数据库读回及适用 Trace。P6 当前 `BLOCKED / UNVERIFIED`，未产生任何新用例通过结论。

## 接手复核：离线回归重跑（2026-12-19，ZCode）

- 按 AGENTS.md 长任务续工规则恢复。分支 `codex/travel-delivery-acceptance-20261206`，HEAD `8b8903d`（2026-12-19 核对仍等于远端 main）；工作区保持未提交，没有推送、合并、构建镜像或部署，没有连接 Docker、数据库、服务器或模型。
- 后端重跑（主仓库 `.venv`；进程内设 `PGHOST=127.0.0.1 PGPORT=1 REDIS_URL=redis://127.0.0.1:1/0`，沿用 `--confcutdir`）：`backend/tests/travel_v2/test_ai_edit_drafts.py`、`test_trip_ai_edit.py`、`test_migration_registration.py` 共 `58 passed`（12-07 记录为 54，其后追加的用例一并通过）；`tests/test_rag_smoke_path_filter.py` 与 `tests/evaluation/test_rag_ci_workflow_contracts.py` `43 passed`（与记录一致）；`backend/tests/travel_v2/test_trip_ai_edit_postgres.py` 在 `TRAVEL_V2_TEST_POSTGRES` 未启用时 `55 skipped`（与记录一致；真实库场景本轮未运行，12-08 的隔离真库四场景证据不在本轮重跑范围）。
- 前端重跑（`frontend`）：`npx vitest run src/components/travel src/app/travel` 为 `39 files / 344 tests passed`（12-08 记录 343，含其后 11b 追加用例）；`tsc --noEmit --pretty false` 退出码 0。已改 Python 文件 `py_compile` 与 `git diff --check` 通过。Ruff 对改动文件报 2 条 F841，均位于 `scripts/init_db.py`（781、1155 行），在干净 main 上同样存在，不是本候选引入。本轮未修改任何源码或测试。`frontend/node_modules` 为指向主仓库的目录联接，属忽略文件，不作为版本证据。
- 未完成项不变：迁移 160 与另外两个候选任务的迁移编号冲突（`mcp-enterprise-hardening` 的 `160_mcp_local_oauth_authorization_server.sql`、`agent-enterprise-fullpage-qa` 的 `161_agent_failed_attempt_history.sql`），进 main 前须由维护者确定编号顺序并同步 `scripts/init_db.py` 登记与迁移顺序测试；真实浏览器经 APISIX 鉴权的整页链路、游客分享、1280/390px 角色验收与业务 Trace 对账均未执行，需隔离候选链路。
- 状态：`BLOCKED`（外部阻塞：P6 总验收需隔离候选链路与获准的迁移落库目标）。离线部分就绪，等待维护者确认迁移编号、提交与 PR。

## 接手收尾：迁移改号、提交与 PR（2026-12-20，ZCode）

- 按维护者指示接手旧工作树处理（只保留 `enterprise-p0` 在途树）。本树改动按关注点分为 7 个提交推送到分支 `codex/travel-delivery-acceptance-20261206` 并开 PR：https://github.com/Jayus-07/agent/pull/630 。未合并 main、未构建镜像、未启动容器、未连接共享栈、数据库或模型。
- 迁移改号：候选迁移由 `160_travel_v2_ai_edit_pending_confirmation.sql` 顺延为 `162_travel_v2_ai_edit_pending_confirmation.sql`（160、161 分别被 `codex/mcp-prod-idp-source-check` 与 `codex/enterprise-fullpage-qa-20261206` 占用）。改号前核对：该迁移只在 2026-12-08 的一次性隔离库里按 160 应用过，共享库最高仍是 159，没有需要保持旧编号的持久库。同步修改了文件名、`scripts/init_db.py` 的登记与压后执行列表、迁移登记测试、`.github/scripts/rag_smoke_path_filter.py` 及其单测、`scripts/travel_v2_postgres_runner.py`；三份交接稿（NEXT-20261206、NEXT-20261207、CLOSEOUT-20261208）顶部加了更正说明，历史正文未改写。
- 提交拆分：`e43164f` 后端草案/确认与迁移 162；`3eeeec2` 隔离 PG 运行器与真库场景；`301c363` rag-smoke 免费清单；`31a9f53` 工作台草案差异、确认/取消/恢复与冲突处理；`fde9e70` 游客分享路由与授权绑定；`f82680d` E2E 准备脚本与 QA 栈草稿；`0a3b8ed` 交接稿、验收清单与进度。
- 被 `tmp/` 忽略的 QA 栈草稿：`tmp/travel-p6-qa/` 下有一套从未被文档提及的隔离 QA 栈（compose、运行脚本、确定性零计费模型桩、合成行程造数），2026-12-08 22:18 创建；Docker 中没有项目 `tv2-p6-qa` 的任何容器或网络残留，说明从未运行。它正好是 HANDOFF-P6-CLOSEOUT §5.B 所缺的隔离候选链路，随工作树消失可惜，因此移入 `qa-stack/` 并标注“未验证草稿”。入库时做了三处修正：compose 的绝对挂载路径改为相对仓库根目录；`run-qa-stack.ps1` 的前端构建目录由写死路径改为 `-FrontendDir` 参数并声明需要 PowerShell 7；`seed_synthetic_trip.py` 的入口地址限定为回环 HTTP 且不跟随重定向（安全钩子要求）。静态核对：`docker compose config` 退出码 0，8 个服务中只有 APISIX 发布 `127.0.0.1:29080`，其余全部在 internal 网络，相对挂载路径解析到仓库内对应文件；PowerShell 7 语法 0 错误；Python 编译通过；回环校验 7 组输入全部符合预期。
- 另一处修正：`frontend/e2e/run-travel-v2-draft-workbench.ps1` 原稿在 Windows PowerShell 5.1 下有 3 个语法错误（无 BOM UTF-8 含中文，5.1 按 ANSI 读取），PowerShell 7 下正常。已加 `#Requires -Version 7.0` 与说明，5.1 现在给出明确的版本提示。
- 本轮验证（2026-12-20 重跑）：后端 `58 + 11 + 15 + 43 = 127 passed`（其中 `test_ai_draft_confirm_undo.py` 与 `test_postgres_runner_isolation.py` 为 12-19 漏跑、本次补跑）；`test_trip_ai_edit_postgres.py` 55 skipped；前端 `src/components/travel`、`src/app/travel` 加 `AuthGate.test.tsx` 共 40 个文件 353 passed；`tsc --noEmit --pretty false --incremental false` 退出码 0；`py_compile`、`node --check`、夹具 JSON 解析、`git diff --check` 通过；ruff 仅 `scripts/init_db.py` 2 条，与 main 相同。新增内容密钥形态扫描与 GitHub secret scanning 无告警。
- 仓库外证据目录（未动，不在工作树范围内）：`D:\tmp\travel-v2-frontend-qa-server-20261208`（候选前端构建与启动烟测）、`D:\tmp\travel-v2-realdb-qa-20261208`（隔离真库四场景证据）。本机镜像 `agent-eval-browser-qa:targets-dec07-v2` 是 QA 栈草稿的依赖，是否与候选同版未核对。
- 未完成项（不变）：P6 总验收仍为 `BLOCKED / UNVERIFIED`——真实浏览器经 APISIX 鉴权的整页链路、草案确认/撤销、游客分享、1280/390px 角色验收与业务 Trace 对账均未执行；台账 TRV-01～TRV-23c 状态未变。
- 状态：`BLOCKED`（外部阻塞不变）。已开 PR，等待评审、合并顺序与合并确认。
