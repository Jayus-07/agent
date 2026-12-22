# P6 下一会话接手实施计划（2026-12-06）

> 后续状态：本文件 §7 中“通过网络服务名连接/只读挂载”的初始 runner 方向已由 [2026-12-07 接手计划](HANDOFF-P6-NEXT-20261207.md) 更新为共享 PostgreSQL 网络命名空间、loopback 连接、源码临时复制（无 bind mount）。当前镜像缺 pytest，真实 DB 仍未启动。

> 2026-12-20 更正：本文提到的候选迁移 `160_travel_v2_ai_edit_pending_confirmation.sql` 入库时已顺延为 `162_travel_v2_ai_edit_pending_confirmation.sql`（160、161 被并行候选占用），以仓库为准。最新状态见 [HANDOFF-P6-CLOSEOUT-20261208.md](HANDOFF-P6-CLOSEOUT-20261208.md)。

> 状态：**P6 持久草案/确认链路已完成离线实现与定向回归，改动仍未提交；真实 PostgreSQL、网关身份和运行态验收仍 UNVERIFIED。** 下方 §0 于 2026-12-07 续工更新，并覆盖后续旧计划中的过期描述。本文优先于旧 [HANDOFF-P6-20261206.md](HANDOFF-P6-20261206.md) §4 和 §6；共享 Docker、共享数据库、真实模型和浏览器限制未解除前，不做运行态验收。

## 0. 最近一轮续工更新（2026-12-07）

- 工作树：`C:/Users/wh/.codex/worktrees/travel-delivery-acceptance/agent`；分支：`codex/travel-delivery-acceptance-20261206`；本轮起始 HEAD `8b8903dcc5952ab503a72231f31bb87ccc707802`，尚未创建新 commit。恢复时重新核对 HEAD、`origin/main`、`git status` 和 diff；不 rebase/reset、不动主工作树。
- 后端已实现：普通 AI 编辑把结构化候选和差异持久化到原 AI 请求账本的 `pending_confirmation`；confirm/cancel 新 API；Trip 行锁 + 草案行锁 + 一事务 CAS/Revision/operation ledger/状态转换；版本变化、过期、无实际差异不会写正式 Trip；重复确认走已有操作账本重放。
- 数据库候选迁移：`backend/sql/migrations/160_travel_v2_ai_edit_pending_confirmation.sql`，已登记 `scripts/init_db.py` 与迁移顺序测试，**没有在任何数据库执行**。
- 前端已实现：V2 工作台从服务端草案显示字段差异和确认/取消；确认后才刷新正式行程；原对话 `operation_key` 刷新恢复会重新查草案，不重发模型请求。冲突 `pending_resolution`、普通问答、手动保存和 `/restore` 未改。
- 当前改动文件（还需逐项 diff 自查）：
  - 后端：`backend/travel_v2/api/trips.py`、`backend/travel_v2/repositories/ai_edit_request_repository.py`、`backend/travel_v2/services/trip_ai_edit_service.py`、`backend/travel_v2/services/trip_edit_service.py`。
  - 测试/迁移：`backend/tests/travel_v2/test_ai_edit_drafts.py`、`backend/tests/travel_v2/test_trip_ai_edit.py`、`backend/tests/travel_v2/test_migration_registration.py`、新迁移 `160_travel_v2_ai_edit_pending_confirmation.sql`、`scripts/init_db.py`。
  - 前端：`frontend/src/api/travelV2.ts`、`frontend/src/components/travel/v2/TravelV2TripConversation.tsx`、`frontend/src/components/travel/v2/TravelV2TripConversation.test.tsx`。
  - PR 定向门禁：`.github/workflows/rag_smoke.yml`、`.github/scripts/rag_smoke_path_filter.py`、`tests/test_rag_smoke_path_filter.py`。
  - 业务契约：`docs/domains/travel-v2/product-design.md` 已同步普通 AI 草案/确认要求；`docs/auth/authorization-standard.md` 已链接 owner/tenant 授权回归。
  - 任务记录：`TASK.md`、`PROGRESS.md` 已更新；旧三份接力/验收文档仍保留。禁止用 `git clean`、强制删除或清理忽略依赖目录。
- 已验证：6 个 Python 业务文件 py_compile 退出码 0（此前实现轮）；backend 定向 3 文件 54 passed；RAG smoke 路径分类/工作流合同 43 passed；前端会话组件 23 passed；owner/tenant 草案 API 合同 11 passed；Ruff 本轮相关文件通过；npx tsc --noEmit 退出码 0。Vitest 有既有 Vite native loader 警告。backend 离线测试绕开 DB 收尾钩子，不是 PostgreSQL 集成验证。
- Ruff 对本轮业务 Python/测试/path filter 文件通过；`scripts/init_db.py` 有两处原有 F841（`path_display`、`targets`），位置不在本轮改动范围内，未顺带修改。
- 离线 TestClient 已覆盖 owner 读取/确认及同租户非 owner、跨租户拒绝，拒绝均为 404 且不写正式行程；这使用合成身份头和内存仓储。真实浏览器、真实 HTTP/网关身份、数据库迁移/查询过滤、多连接并发与事务回滚仍未验证。一次用例的默认持久化 helper 曾尝试连接 localhost:5432 并因认证失败停止，未连上/未写入；之后后端验证均避开数据库钩子。没有容器、服务器、模型、真实用户数据或预订操作。
- 下一会话先做：
  1. 检查 P6 worktree 状态、HEAD、远端和 diff；确认本轮没有其他会话改同文件。
  2. 已补 owner/tenant 草案 API 路由合同：正常 owner 可读并确认；同租户非 owner 与跨租户读取/确认收到 404，正式行程、Revision 和 operation ledger 不变。测试使用内存仓储，只证明路由身份范围传递和应用拒绝合同，不证明真实 SQL 过滤或网关验签。PostgreSQL 集成用例已收集 55 项，但显式关闭 opt-in 时 55 skipped；真实 migration、多连接并发/回滚仍待隔离 PostgreSQL 环境验证。
  3. 前端 DOM 用例现已覆盖刷新恢复、过期无应用按钮、confirm 遇 Revision 冲突不报保存成功并刷新行程；23 项通过。仍未在真实浏览器验证窄屏交互或真实 API 回执。pending_resolution /问答/手动保存/restore 原语义回归继续保留。
  4. 只有当运行策略允许、有隔离且版本明确的 app/API/DB 环境时，才补真实链路；不得碰共享 Docker/库，不能绕过已拒绝的服务启动。否则继续保持 P6 总体验收 UNVERIFIED 并申请环境支持。
  5. 完成 diff 自查后按仓库规则展示证据，再获取本批次明确的提交授权；PR/合并也要遵守现行门禁。不得把本轮曾经对其他批次的提交确认扩展到本批次。

## 1. 原总计划与阶段全景

原任务是把 travel-platform-proto.html 的真实产品形态和交互迁入 React 页面，同时保留真实后端 API、状态机、授权和持久化作为数据事实源。原型只作 UI/交互参照，不能把本地演示数据、URL 参数或模型提案当作正式授权/保存结果。总计划详见 [TASK.md](TASK.md) §2–§4。

| 阶段 | 目标 | 当前结论 |
|---|---|---|
| D0 | 逐锚点对照原型与真实页面，确定执行清单/决策 | 完成，记录在 PROGRESS |
| T1 | 12306 动态能力中心接入、授权撤销 fail-closed | 已完成；以 TASK/PROGRESS 历史记录为准 |
| P1 | 旅游导航与底部“我的”抽屉 | PR #236 已合并 |
| P2 | 首页按原型逐屏对照 | 已完成；无须为追求改动而制造代码差异 |
| P3 | 工作台概览、天数 chip 等 | PR #240 已合并 |
| P4a | 生成流程并入新工作台，保存后进入正式行程 | PR #246 已合并 |
| P4b | 入口切到 /travel/itineraries/new，旧 /travel/chat 兼容跳转 | PR #254 已合并 |
| T2 | 修复 transit_service.schedule_day 排程光标漏计车程 | PR #262 已合并；真根因不是提示词，旧推断作废；validator 和前端未改 |
| 生成输入修正 | 酒店日期透传/旧缓存隔离、否定儿童语境 | PR #263 已合并 |
| P5 | 历史/列表/地图/响应式校对；修复输入区裁切与只读咨询失败 | PR #266 已合并；旧 HANDOFF-P5 的补丁状态已过期 |
| P6 | 以当前主线版本完成页面、权限、响应式及关键链路验收 | 尚未完成。2026-11-03 旧机器验收不是当前主线运行版本证据；2026-12-06 共享容器版本也与验收 HEAD 不匹配。另定位到普通 V2 AI 编辑缺少持久在线草案/显式确认的契约问题，需先修复再做最终验收 |

不要重做 T2、生成输入修正或 P5 已合入修复；若新证据显示回归，先在当前代码复现再处理。旧 T2 记录中的 417+7 / tsc 16 错属于旧基线，不能直接充当当前回归结果。

## 2. 当前工作树与现场

- 任务专属工作树：C:/Users/wh/.codex/worktrees/travel-delivery-acceptance/agent
- 分支：codex/travel-delivery-acceptance-20261206。
- 本轮检查 HEAD：8b8903dcc5952ab503a72231f31bb87ccc707802；与当时 origin/main 一致。下次仍须重新核对并检查主线新提交。
- 工作树状态（本轮续工后）：业务代码、定向测试、候选迁移、迁移注册、RAG smoke CI 清单与旅游 V2 产品契约均有未提交改动；另有迁移 160、草案服务测试及三份 P6 接力/验收文档未跟踪。没有本地任务 commit、PR、push、merge 或 deploy。逐项文件清单见 §0；不得 reset、clean 或删除 ignored 依赖。
- frontend/node_modules 是指向根工作区依赖的 ignored junction；不清理，也不能把它当作当前代码版本证据。
- 根工作树在 D:/Program Files/workplace/agent；本轮检查时本地 main 落后 origin/main 11 个提交，且有其他会话未跟踪文件。禁止在那里施工、构建、清理或切分支；所有任务修改留在上述 travel 工作树。
- 本轮收尾审计：scripts/worktree_lifecycle.ps1 -Action Audit -RefreshRemote 已执行，日志在 D:/tmp/travel-p6-audit-end-20261207.log。目标树 DIRTY_OR_IGNORED：branch codex/travel-delivery-acceptance-20261206、HEAD 8b8903d、16 个修改文件、5 个未跟踪文件、77 个 ignored 项；没有清理。刷新后的 origin/main 与 HEAD 相同。ignored 缓存/依赖须保留。
- 仓库根目录的 .zcode/skills/agent-repo-pitfalls/SKILL.md 存在，但该目录未出现在 travel 工作树中；本会话已从根目录只读读取。若下一会话需要操作 Docker、数据库或 git add/commit，重读该 Skill。它要求检查容器归属、项目 PostgreSQL 固定使用 5433，提交使用路径双重限定；不要把 .zcode 从根目录拷入工作树。

## 3. 已有测试与验收证据

### 离线测试

- 实现前只读基线（历史背景，不代表当前代码改动后的回归）：8 个工作台/生成/会话/地图/分享/Revision/API 测试文件 89 项通过；门户/旧路由/Showcase 3 个测试文件 13 项通过。本轮草案闭环回归为后端 54、RAG smoke 合同 43、前端会话 23 项通过。历史浏览详情见 [P6-acceptance-20261206.md](P6-acceptance-20261206.md)。
- 后端选中的 4 条只读咨询、请求长度、目的地回归断言通过；辅助 schema 检查误访问默认 localhost:5432 并认证失败，未连接成功、未写库。因此这不是数据库集成验证。项目 PostgreSQL 宿主映射端口是 5433；下一轮不得连接共享数据库。
- 临时 DOM 回归证明普通 AI 修改当前缺少保存前差异预览与明确应用：1 项测试失败，另有 5 个软断言失败；没有差异文案/确认按钮，且已调用 apply、fetchTrip、onTripSaved。该临时失败测试随后已撤回，不能报告为现有用例；撤回后相关原有用例 1 文件 2 项通过。Vitest 有 Vite configLoader native warning。
- Node loopback fixture 脚本 D:/tmp/travel-p6-synthetic-fixture.mjs 只通过 node --check，未与页面联调；fixture 进程已停止。

### 浏览器与运行态

- 390×844 上对既有合成行程做过只读打开/刷新：Trip、Revision、Conversation、messages GET 为 200，刷新仍为 Revision 1；退出后 session 与 refresh token 归零，没有改行程。
- 上述历史只读浏览不是本轮代码或当前主线验收：当时共享前端来自其他工作树 HEAD 53334638a4bac8c425529eef0df64148e9ffcef9，后端镜像 revision 是 c7d6729，不是当时的 8b8903d。
- Next dev 启动被执行策略明确拒绝（blocked by policy）。没有换 shell/路径绕过，没有页面请求、视口或 UI 实测。不得重试变体绕过；若下一会话仍无法在策略允许的独立环境启动 app，就把浏览器部分留为 BLOCKED / UNVERIFIED，并请求环境支持。
- 上述只读浏览阶段没有调用模型、付费 Provider、真实数据或预订，也没有 rebuild、迁移、重启数据库或业务数据写入。本轮随后完成了离线业务实现，但同样没有启动服务/浏览器/Docker、连接数据库、运行迁移或触发真实模型/行程写入；其他会话的共享运行态授权不适用于本 P6 改动。

## 4. 已证实缺口与本轮实现状态

已证实的原始缺口是：普通 AI 局部修改经 POST /travel/v2/trips/{trip_id}/ai-edits 进入 TripAIEditService.edit() 后会直接调用 TripEditService.apply_operation() 写正式 Revision，前端没有普通改稿的持久在线差异预览或二次确认。本轮已在该真实 V2 路径实现服务端 pending_confirmation 草案、confirm/cancel 和前端差异卡/刷新恢复；当前状态是“代码与离线回归已完成首轮”，不是运行态验收通过。

现有 pending_resolution 仍是写校验冲突处理流程，与新加的普通 AI pending_confirmation 草案分离。实现保持手动结构化编辑“应用并保存”语义及 /restore 通过新 Revision 表达撤销/恢复的语义；新建行程生成后自动保存语义也未改。下一会话应通过差异审查与定向回归确认这些边界仍成立。

- 复用后端 travel_v2.ai_edit_requests 请求账本（原迁移 094/095）；本轮扩展候选状态并增加 migration 160（096–159 已被当前主线占用），只在工作树中登记，未在任何数据库执行。需静态审阅它对 fresh DB、既有 pending_resolution 状态及状态约束的兼容性；不要在共享库运行。实现与测试事实以 §0 和 PROGRESS 最新记录为准。

## 5. 原始施工计划（以 §0 当前进度为准）

以下 B–D 是发现缺口时编写的原施工计划；后端、前端和离线验证已完成首轮实现，恢复任务时不要按旧文字重做。优先执行 §0 所列剩余审查和测试。

### A. 恢复现场与边界

1. 重读仓库 AGENTS.md、根目录 .zcode/skills/agent-repo-pitfalls/SKILL.md，以及本文件、TASK.md、PROGRESS.md、HANDOFF-P6-20261206.md、P6-acceptance-20261206.md。
2. 仅在 travel 工作树核对 git status、branch、HEAD、origin/main、现有 diff/untracked 文档，并执行 scripts/worktree_lifecycle.ps1 -Action Audit -RefreshRemote。先看主线新提交是否改变 AI edit 契约；保留所有已有文档，不 reset/rebase 覆盖内容。
3. 当前范围是离线实现和定向测试。不要启动共享/隔离 Docker 栈、连接数据库、迁移、触发真实模型/数据、使用日常浏览器或重试被拒绝的服务启动方式。若项目要求的运行态重建只能影响共享服务，停止并记录 BLOCKED，等待安全隔离环境。

### B. 先后端，补持久草案和一致性测试

1. 先追读 AIEditRequestRepository 的状态转换/重放/过期与 stale processing 处理；TripAIEditService 的 _status_for_request、_replay、_blocked_or_pending、冲突流；TripEditService 的 _commit_locked、operation ledger 和幂等提交；以及 trips.py 的授权路由。重点查清确认先 claim 后写 Revision 之间的崩溃窗口，不能让草案卡死或重复创建 Revision。
2. 先补失败回归，再改实现。普通 edit 只生成并持久化候选 operation、owner/tenant/trip scope、base revision、operation key、expiry、change summary 和基于正式/候选文档计算的最小 before/after diff；返回 pending_confirmation，不调用 apply_operation，不改变 Active Trip / Revision。
3. 增加显式 confirm/cancel 接口。沿用现有认证 scope；confirm 校验同一用户/租户/行程、有效期和 base revision，再由现有 validator 与 apply_operation 完成一次提交。重复 confirm 必须幂等；cancel/expiry 不写 Active/Revision；旧 revision 按现有冲突策略返回可恢复结果。处理确认与取消的并发 CAS，以及 claim 成功但写入前进程中断后的安全重试。
4. 新增候选迁移 160 扩展状态约束，已登记但未在任何 DB 执行。before/after diff 只返回提案改动字段，不泄漏无关行程内容。
5. pending_resolution 冲突卡保持原语义；普通问答、手动编辑/保存、读接口和 /restore 撤销语义保持不变。不得改 trip_write_validator.py、授权语义或模型计费链。

### C. 接前端 V2 工作台

1. 扩展 TravelAIEditResponseV2 状态类型与 API client；让 pending_confirmation 成为实际持久草案状态。
2. 在当前工作台显示服务端返回的真实 before/after 差异、摘要、当前版本、确认与取消动作，以及明确失败反馈。只有确认接口权威返回成功后才刷新正式行程/Revision 和 onTripSaved。
3. 刷新/恢复对话后按 operation key 从服务端恢复未决草案；取消、过期、版本冲突及网络 UNKNOWN 不冒充成功。
4. 不改普通问答、手工结构化编辑、pending_resolution 冲突处理和撤销路径，避免静态假预览。

### D. 最小充分离线验证

后端增加/更新 service 与 route 测试；前端用当前 Vitest/DOM 测试锁定：

- 普通 AI edit 返回真实 pending draft，正式 Trip 和 Revision 未变；确认前不触发正式 trip refresh / onTripSaved。
- 草案只允许同一 owner/tenant/trip 读取和操作；其他主体不可读、确认或取消。
- 确认成功只新增一次 Revision；重复 confirm 返回一致终态，不重复写。
- cancel、expiry 不改 Active/Revision；确认与取消竞态只有一方成功。
- base revision 已变化时遵守原冲突规则，不覆盖新版本；confirm 中断后可安全重试/恢复，不重复提交。
- before/after diff 与 candidate operation 一致，且不带入无关行程数据。
- 前端确认后才更新正式行程；刷新可恢复 pending 草案；服务端失败与 UNKNOWN 有清楚反馈。
- pending_resolution、只读问答、手动保存和 /restore 既有用例维持原语义。

按 Python Skill 执行相关 Python lint/py_compile 与 focused pytest；运行受影响的前端 Vitest 定向文件和 TypeScript 基线检查。不要默认全仓测试。记录命令、退出码、数量和环境警告；不执行数据库集成测试来证明共享库安全。

### E. P6 实际验收与收口条件

离线实现和测试通过只代表实现层通过，不等于完整 P6。完整验收仍需经允许、隔离且版本明确的运行环境，之后覆盖：

- /travel → 新建生成/服务端保存/自动跳工作台；既有行程普通 AI 草案→差异→确认/取消→撤销→刷新。
- 地图有坐标/缺坐标/估算；分享创建/匿名只读/撤销拒绝；ICS 导出与行程/Revision 对齐；跨账号与错误会话不能读取/写入。
- 桌面与 390px 等适用窄屏；正常、空、加载、失败、无权限。整页按角色、路由、场景写两份结论：**应该出现**（内容/动作/反馈）与**不应该出现**（无关、重复、误导、敏感或未授权信息）。每条列版本、角色、路由、视口、证据与未测项。
- 真实浏览器和真实后端/数据库分别标注；合成响应/离线 DOM 用例不能冒充真机或数据库验证。若策略/环境阻塞，保留 UNVERIFIED，不扩大环境操作。

## 6. 会话结束与交付门槛

- 本轮已经修改后端、前端、迁移注册、CI 定向清单与测试，并完成离线定向验证；没有重建、运行数据库迁移、真实 API/浏览器验收、模型请求，也没有 commit、push、PR、merge 或 deploy。
- P6 总验收仍未完成：真实浏览器、隔离 PostgreSQL 迁移与事务边界、并发/异常回滚/跨主体路由负向验收均未执行。不得把模拟和离线测试报告为运行态通过。
- 下一会话按 §0 列出的未覆盖项续工；若后续需要提交，先审查完整 diff、保留任务文档和 ignored 项，取得本批次明确授权再按仓库门禁开 PR。PR 合并且证据保留、确认无人使用后，才执行 worktree lifecycle Remove/VerifyCloseout。
- 不保存账号口令、token 或用户行程信息到本接力稿。

## 7. P6 PostgreSQL 隔离端口故障根因与续工方向（2026-12-07）

### 已证实的根因

- 上次 PowerShell `docker run` 以参数数组分别传入 `--publish` 与 `127.0.0.1::5432`，Docker CLI 成功创建并启动了 PostgreSQL 容器；现场 `NetworkSettings.Ports` 是 `{"5432/tcp":[]}`，`docker port` 没有映射。
- 容器仅加入 `--internal` bridge。Docker 文档说明内部网络没有默认路由并阻断网络外流量；Moby 维护者的说明指出，端口发布依赖默认网关网络，只有 internal 网络时没有默认网关，所以请求的发布配置虽被接受却不会建立主机映射。CLI 不是已证实根因；后续 PowerShell 对空输出调用 `.Trim()` 是次生异常。没有系统策略拒绝信号。
- 官方参考：[Docker network create / internal](https://docs.docker.com/reference/cli/docker/network/create/)、[Moby 维护者说明](https://github.com/moby/moby/discussions/53256)、[Docker port publishing / loopback](https://docs.docker.com/engine/network/port-publishing/)。

### 唯一建议的修正方向（未实施、未验证）

保留唯一 `--internal` 网络和无宿主机发布端口，让短命的隔离测试运行器与本次 PostgreSQL 容器加入同一网络；pytest 在运行器内通过本次 PostgreSQL 服务名:5432 访问。为适配现有 `postgres_test_support.py` 的“宿主机 loopback + 动态端口”守卫，应新增显式 runner 模式，而不是降低守卫：继续要求 `TRAVEL_V2_TEST_POSTGRES=1`、12 位随机 instance、唯一 DB/user/临时凭据；运行前由包装器检查 PG/runner 实例标签、两者只连本次 internal 网络、没有 PublishedPorts、没有共享挂载或数据卷，不符合即停止。代码以只读方式提供给运行器，PG 数据存于本次隔离临时资源；运行完成只清理由本实例创建且确认归属的对象。若本机没有可离线运行所需的测试依赖，则保持 BLOCKED，不接非 internal 网络、不改端口、不探测共享库。

此方案需要后续针对守卫与运行器的实现授权，并需单独执行静态门禁和隔离 PostgreSQL 验证；本轮没有修改业务代码、运行 Docker/测试、访问数据库或共享服务。Docker 创建成功且无策略拒绝，所以无需按策略拦截而中止；仍须等该隔离 runner 方案本身能被静态核验后才进入真实 DB 验收。

