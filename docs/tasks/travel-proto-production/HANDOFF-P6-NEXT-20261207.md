# P6 下一会话实施计划（2026-12-07）

> 本文接续 `HANDOFF-P6-NEXT-20261206.md`，是当前最新现场。P6 尚未完成；本轮只完成离线隔离运行器和预检，真实 PostgreSQL 因测试镜像缺少 pytest 停在建库前。所有结论以本文件、最新 `PROGRESS.md`、当前代码和下一会话重新核对的 Git 状态为准。

> 2026-12-20 更正：本文提到的迁移 `160_travel_v2_ai_edit_pending_confirmation.sql` 入库时已顺延为 `162_travel_v2_ai_edit_pending_confirmation.sql`，以仓库为准。本文之后的状态见 [HANDOFF-P6-CLOSEOUT-20261208.md](HANDOFF-P6-CLOSEOUT-20261208.md)。

## 1. 总计划与完成标准

原任务是把 `travel-platform-proto.html` 的真实页面形态与交互迁入 React，同时保留服务端 API、状态机、身份/租户授权和持久化作为数据事实源。原型中的演示数据、前端快照和模拟成功不能进入真实业务。

| 阶段 | 状态 | 记录 |
| --- | --- | --- |
| D0 原型逐锚点侦察与范围定稿 | 完成 | `TASK.md` §2、`PROGRESS.md` |
| T1 12306 能力中心接入 | 完成 | `TASK.md` §4b、历史进度 |
| P1 导航与底部“我的”抽屉 | PR #236 已合并 | `TASK.md` 阶段表 |
| P2 首页对照校对 | 完成，无需制造代码差异 | `PROGRESS.md` |
| P3 工作台概览和天数条 | PR #240 已合并 | `TASK.md` 阶段表 |
| P4a 工作台生成态和保存 | PR #246 已合并 | `TASK.md` 阶段表 |
| P4b 入口切换与旧 chat 兼容 | PR #254 已合并 | `TASK.md` 阶段表 |
| T2 排程车程衔接 | PR #262 已合并；根因是 `transit_service.schedule_day` 光标漏计车程 | `PROGRESS.md` T2 执行记录 |
| 生成输入日期/否定儿童语境修正 | PR #263 已合并 | `PROGRESS.md` |
| P5 历史、列表、地图、窄屏/输入区/只读咨询 | PR #266 已合并 | `PROGRESS.md` 2026-11-03 记录 |
| P6 全链路与整页总验收 | **未完成：代码有未提交改动，真实 DB/浏览器验收未通过** | 本计划 §4–§7 |

P6 完成需同时具备：当前候选版本可追溯；普通 AI 改稿先形成持久草案、显示真实差异、用户确认后才写正式行程；生成/保存/自动跳工作台、取消、撤销/恢复、刷新、地图、分享、导出等链路经适用角色和状态验证；按整页、角色、正常/空/加载/失败/无权限/窄屏场景分别记录“该出现”和“不该出现”；真实浏览器、真实 API、真实 PostgreSQL 与离线/合成证据分开标注。

## 2. 工作树与 Git 现场

- 专属工作树：`C:\Users\wh\.codex\worktrees\travel-delivery-acceptance\agent`
- 分支：`codex/travel-delivery-acceptance-20261206`
- 本轮 HEAD：`8b8903dcc5952ab503a72231f31bb87ccc707802`。开始时 `origin/main` 与 HEAD 相同；下一会话仍须刷新远端并核对，不要假定远端未变。
- 收尾审计 `scripts/worktree_lifecycle.ps1 -Action Audit -Path <本工作树> -RefreshRemote`：`origin/main` 仍为同一 SHA；结果 `DIRTY_OR_IGNORED`，18 个已跟踪文件修改、9 个未跟踪文件、81 个 ignored 项。日志 `D:/tmp/travel-p6-audit-end-20261207.log`。没有清理工作树；审计也指出当前提交未证明进入 `origin/main`（没有 PR）。
- 根工作树 `D:\Program Files\workplace\agent` 不属于本任务施工目录；其本地 `main` 曾落后远端且有其他会话文件，禁止在那里构建、切分支、清理或复制工作树代码。
- 当前 P6 产品实现、迁移、测试、CI 清单和任务文档仍是未提交修改；本轮没有 commit、push、PR、merge、部署。不要 reset、stash、clean 或删除 ignored 依赖。`frontend/node_modules` 是指向根目录依赖的 ignored junction，须保留。
- `backend/tests/travel_v2/postgres_test_support.py` 是既有宿主机 loopback 安全守卫，本轮确认未修改。`trip_write_validator.py` 也未修改。
- 本轮新增运行器相关文件：`scripts/travel_v2_postgres_runner.py`、`backend/tests/travel_v2/postgres_test_runner.py`、`backend/tests/travel_v2/test_postgres_runner_isolation.py`。它们目前未提交。
- 本轮没有创建数据库、迁移、模型/服务、浏览器或 API 写操作；只启动过两次无网络依赖预检容器，运行器均报告只清理由本次实例创建的对象。仍需收尾核验容器、网络、卷和共享栈基线。

## 3. 已实现的 P6 草案闭环

普通 V2 AI 局部修改现走 `pending_confirmation`：先存服务端候选 operation、owner/tenant/trip 范围、基准 Revision、过期时间、摘要和真实差异，不在生成草案时写正式 Trip/Revision；提供确认和取消接口。确认复查身份/版本/有效期/validator，并在现有事务路径写 Trip、Revision、operation ledger 与草案终态；幂等重放只提交一次。普通 `pending_confirmation` 与冲突解决 `pending_resolution` 分开，手动编辑、问答、`/restore` 既有语义不应被改。

相关产品改动与测试、迁移 `160_travel_v2_ai_edit_pending_confirmation.sql`、迁移注册、RAG smoke 免费定向清单、产品契约和授权文档均在当前未提交工作树。详见 `PROGRESS.md` 最近的“P6 普通 AI 草案闭环首轮实现”“P6 独立复查与定向回归”及 owner/tenant 授权段。实现层的离线测试通过，不等于数据库或运行态通过。

## 4. 本轮隔离 PostgreSQL 运行器与真实结果

### 设计与安全边界

- 原 guard 保持 host=`127.0.0.1`、显式随机端口、实例 ID、专用 DB/user 和非空临时密码要求。新 runner 另要求 `TRAVEL_V2_TEST_POSTGRES_RUNNER=1` 与原 `TRAVEL_V2_TEST_POSTGRES=1` 双 opt-in，并校验环境、导入后的 `MEMORY_DB_CONFIG` 和实例身份一致。
- PostgreSQL 使用唯一 `--internal` bridge、唯一标记卷、随机高位端口但只监听所在网络命名空间的 `127.0.0.1`；不发布宿主端口。短命 pytest runner 采用 Docker `container:<postgres>` 网络命名空间共享模式，故测试仍通过 loopback:随机端口连接且不需要降低原守卫。runner 无挂载、卷或发布端口；当前 worktree 源码打包后 `docker cp` 到临时容器，不挂主机目录。
- 建库前先在 `--network=none`、无挂载/卷/端口的容器里离线收集四条指定集成用例。依赖预检不通过时不创建 PG/network/data volume。迁移顺序固定为 `084 → 085 → 086 → 094 → 095 → 160`；随后检查实际 `listen_addresses`、端口与 160 状态约束，最后只运行四个固定测试节点。
- 脚本用唯一 12 位随机 ID、独立资源标签、资源 inspect 校验和任务内定向清理；不使用 `pull`、共享数据库、共享卷、默认网络、外部网络、真实凭据或旧 app 容器。任何隔离核对不通过即停止，不改成 published port/非 internal 网络。

### 本轮实际核验

| 项目 | 结果 |
| --- | --- |
| 轻量命令计划 `--preflight-only` | PASS：本地镜像 ID 可用；计划是 internal 网络、无 host publish、PG 唯一卷、runner 无卷、`container:postgres` 网络模式 |
| runner 静态隔离回归 | **15 passed**：命令无发布参数、预检容器断网/无挂载、inspect 拒绝发布端口/意外卷/网络成员、唯一身份和双 opt-in |
| Ruff / py_compile / `git diff --check` | PASS；`git diff --check` 仅报告既有 CRLF→LF 提示，无空白错误 |
| 第一次断网依赖预检 | 失败后清理完成：镜像默认用户 `appuser` 无权写 `/opt`。修复为按实例写入 `/tmp`，保持网络和卷限制不变 |
| 第二次断网依赖预检 | **BLOCKED**：成功解压后 `ModuleNotFoundError: No module named 'pytest'`；唯一预检容器和 D:/tmp staging 由脚本清理 |
| 本机 pip wheel cache | 只读 `pip cache list` 仅有 `code_review_graph`、`jieba`，没有 pytest wheel。没有安装、联网下载或替换镜像 |
| PostgreSQL 创建/迁移/四条 DB 测试 | **未发生**：预检失败后脚本没有创建 PG 容器、internal 网络或数据卷；没有连接任何数据库 |

目标 runner 镜像为本机 `codex-evaluation-v2:test`（镜像 ID `sha256:70cfc61b704e685336038e2a4452af083879f10651203f7e84efe7551c809b44`），其默认用户 `appuser`、工作目录 `/app`，未声明 Docker 卷，但没有 pytest。本机 Docker 是 `desktop-linux`，版本 29.9.2。之前 `docker compose ls` 显示共享项目 `agent` 运行 13 个容器；本轮没有触碰它们。Docker 用户缓存另有旧 app/test 镜像，但本任务没有拿旧 app 镜像替代缺少依赖的 runner。

四条待跑真实 PostgreSQL 场景（目前仅代码已写，当前容器未收集/未运行）：

1. 普通 AI 草案持久化且正式 Revision 不变。
2. 两个并发确认只提交一个 Revision。
3. 确认与取消竞争只有一个终态胜者。
4. 确认事务异常回滚 Trip、Revision、operation ledger 和草案状态。

脚本失败 traceback 是本轮证据；不要把 “runner 自身收集失败”描述成四项数据库测试失败或通过。

## 5. 已有离线测试证据

以下是工作树之前记录的定向结果，下一会话若其依赖或代码又变化，应针对变化复跑，不要改写成当前真实后端验收：

- 后端草案/API/AI 编辑/迁移注册：54 passed；草案 owner/tenant API 合成身份合同另有 11 passed。
- RAG smoke 路径过滤与 workflow 合同：43 passed；迁移 160 分类为 non-AI 静态 job，没有降低付费/实时评测门禁。
- `TravelV2TripConversation.test.tsx`：23 passed；包含草案刷新恢复、取消/过期及确认版本冲突反馈。
- `npx tsc --noEmit`：退出码 0。历史 Vitest 曾有 Vite `configLoader: 'native'` 警告。
- 本轮新运行器隔离回归：15 passed；Ruff、py_compile 通过。
- PostgreSQL 测试文件在此前主机 pytest 中收集过 55 项，但 opt-in 关闭时是 skipped；这不是这四项真实 PostgreSQL 证据。migration 160 从未在数据库执行。

前述 owner/tenant 测试使用合成 identity 头和内存仓储，证明 API 路由把身份范围传到应用拒绝合同；不证明 gateway JWT 验签、真实 SQL 过滤或 RLS。

## 6. 下一会话执行计划

### 第一步：恢复并审查现场

1. 重读 `AGENTS.md`、`.zcode/skills/agent-repo-pitfalls/SKILL.md`、`TASK.md`、本文件与 `PROGRESS.md`；从本工作树检查 branch/HEAD/status、最新 `origin/main`、完整 diff 和忽略项；执行 `scripts/worktree_lifecycle.ps1 -Action Audit -RefreshRemote`。有新提交或同文件冲突先分类，不覆盖旧改动。
2. 保持既有业务 diff，检查运行器脚本/测试是否只涉及本任务。确认 loopback guard 和 `trip_write_validator.py` 未变。不可清理、重置或切换根主工作树。

### 第二步：先解除离线测试依赖阻塞，再考虑真库

1. 先取得一个**明确批准、Linux/Python 3.10、已含当前业务测试依赖与 pytest**的本地离线测试镜像，或由环境提供完整可信的 wheel bundle。检查镜像/依赖身份、用户、卷、环境变量和来源；不要用共享 `agent-app`、服务容器或旧工作树 app 镜像。
2. 不下载、不联网安装、不用宿主共享库；没有这样的离线依赖就到此为止，将数据库验收标 BLOCKED。不要改 host loopback guard，也不要把测试改写成手工 SQL 来冒充 pytest 用例。
3. 有合适离线依赖后，在唯一已批准 Docker 时段重新核对 `docker compose ls`、运行容器和可用内存；先跑脚本 `--preflight-only`，再运行 `--execute`。它会先在断网容器收集四个固定节点，成功后才建临时 DB。
4. 若资源 inspect、internal 网络、唯一卷、无发布端口、namespace 或实例凭据任何一项不匹配，立即停止；不得重试不同网络/端口。成功时保留 runner 输出，核对 migration 160 状态约束、四项测试结果、临时资源回收和共享 13 容器前后 ID/配置完全不变。

### 第三步：完成 P6 当前候选版本的页面与 API 验收

只有获得策略允许且与当前工作树版本一致的隔离前后端/浏览器环境后再做；旧共享容器、旧 bundle、当前生产用户和真实预订均不可作为证据。此前 Next dev 启动曾被执行策略明确拒绝，不得换 shell/路径绕过；若仍没有策略允许的环境，保留 BLOCKED/UNVERIFIED 并请求环境支持。

至少覆盖：

- 正常生成：`/travel` → `/travel/itineraries/new` → 真实后端生成 → 保存 → 自动跳 `/travel/itineraries/[trip_id]`。
- 普通 AI 草案：已有合成行程上生成提案 → 实际差异 → 确认；另测取消、过期、base Revision 变化、刷新恢复、网络 UNKNOWN 与重试。确认前 Trip/Revision 不变；确认后只写一次。
- 撤销/恢复、刷新保存一致性；只读咨询与手动编辑仍保持原义；冲突 `pending_resolution` 不误显示成普通草案。
- 地图有坐标/无坐标/估算；分享创建、匿名只读、撤销后拒绝；ICS 导出和 Trip/Revision 一致；错误会话/非 owner/跨 tenant 不泄漏数据。
- 全页检查导航、主内容、助手区、操作栏、弹窗和反馈；分别列“该出现/不该出现”，至少覆盖桌面与 390px，以及适用的正常、空、加载、失败、无权限状态。每条记版本、路由、角色、状态、视口、证据和未测项。

真实浏览器、真实 API、真实数据库分别写证据等级；离线 DOM、内存替身和 synthetic fixture 不等于真实环境。不得调用付费模型或真实预订。

### 第四步：收口

- 只跑与差异匹配的定向测试、静态检查和必要的候选服务重建；不要全量回归或重建共享栈，除非另有明确安全环境与授权。
- 对所有原有与新增 diff 做自查，维护任务进度与这份交接稿。当前授权明确要求不提交、不推送；先交付结果，不创建 PR/merge/deploy，也不清理工作树。任何后续提交/发布须按最新用户指令单独确认。
- 收尾前再跑 `scripts/worktree_lifecycle.ps1 -Action Audit -RefreshRemote`，列清每棵工作树与未提交状态；不运行 Remove，不删除 ignored 依赖。

## 7. 禁止误报与硬边界

- 当前 **P6 总体验收 BLOCKED / UNVERIFIED**。隔离运行器本身 15 项离线守卫 PASS，不等于 PostgreSQL 或浏览器 PASS。
- `postgres_test_support.py`（原宿主机 loopback 安全守卫）、`trip_write_validator.py`、共享 Docker/数据库、真实用户/行程、模型、浏览器策略均不得为跑测试而放宽或绕过。
- 真实 DB、迁移 160、四个并发/事务场景、当前候选版 HTTP/浏览器全链和逐页双清单都尚无证据。任何失败按实际阶段报告，不把计划、模拟或尝试写成通过。

