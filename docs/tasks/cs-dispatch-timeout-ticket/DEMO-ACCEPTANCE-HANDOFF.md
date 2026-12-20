# 客服新版服务器验收：合成账号与数据交接清单

本清单只基于当前客服工作树的源码、SQL 和离线单测整理。未连接共享/线上数据库，未读取真实凭据，未执行 seed、改配置、构建或部署。它是下一位执行人的安全操作顺序，不代表线上已有合成账号或数据。

## 结论先看

- 仓库里的 Demo 数据可以提供订单和统计展示样例，但**没有一套现成、同租户、能正常登录的客户 + 普通坐席 + 主管账号**。没有从数据库确认任何账号或租户当前存在。
- Demo Mode 只把客服业务查询用的用户 ID 映射到固定演示客户；它不创建账号、客服档案、会话、handoff、超时工单、反馈或退款申请，也不改变登录、租户和权限。
- `default` 是现有样例写死的租户值，不能当作独立验收租户。`CS_DEMO_MODE` 是整套后端进程的开关，会让该进程处理的客户业务查询共用演示客户；只可在独立测试服务启用。
- 目前可安全做的只是：在独立验收环境复用经检查的演示订单内容；通过产品正常账号和客服团队管理流程建立新身份；用客服页面/API 创建实时状态。三份 SQL 本轮都没有运行。

## 现有夹具核对

| 文件/能力 | 可以借用什么 | 不足与安全边界 |
| --- | --- | --- |
| [`demo_sandbox.sql`](../../../backend/sql/seeds/demo_sandbox.sql) | 15 笔带 `DEMO-` 前缀的订单和商品；`DEMO-1002` 是可退款演示订单。可作为独立业务库的测试订单来源。 | 只有业务表，没有 auth 用户或客服角色。固定客户 ID `99001`、固定商品 ID；会先删除 `customer_id=99001`、`DEMO-SKU-%` 和全部 `DEMO-%` 订单。它不是租户隔离脚本；只可在专用、可丢弃的业务库运行，不能在共享/生产业务库运行。 |
| [`cs_demo_traffic.sql`](../../../backend/sql/seeds/cs_demo_traffic.sql) | 有历史会话/消息/评分，可供独立数据库上的统计页样例参考。 | 写死 `tenant_id='default'`、用户 `99001` 和坐席 ID `cs_wire_e2e`；坐席 ID 没有 auth 用户绑定。handoff 样例都是 `closed`，不会覆盖实时派单或超时；没有真实超时工单通知链。清理 `DEMO-CONV-%`/`DEMO-MSG-%`/`DEMO-HANDOFF-%` 时没有租户条件，不能在共享/生产 memory 库运行，也不能当成同租户角色夹具。 |
| [`demo_showcase_users.sql`](../../../backend/sql/seeds/demo_showcase_users.sql) | 代码展示了 demo 客户用户与客服会话、投诉、画像的关系。 | 通过 SQL 写入 `default` 租户账号，平台角色默认 `viewer`、部门不是客服部，也没有 `customer_service.cs_agents` 身份；静态演示凭据不在此复述、不得复用。`ON CONFLICT DO NOTHING` 也不能保证已有用户的状态/凭据符合本次验收。它不创建坐席或主管。 |
| [`demo_showcase_business.sql`](../../../backend/sql/seeds/demo_showcase_business.sql) | 以 auth 用户 UID 生成 `DEMO-SHOW-` 订单，能给 per-user 客户样例准备业务数据。 | 依赖先运行 users SQL 并跨 `agent_memory`/`agent_business` 两库传 UID；与 `demo_sandbox.sql` 是不同身份映射方案，勿混用。样例也不是同一隔离验收租户的账号和员工角色。 |
| [Demo Sandbox 说明](../../../docs/customer-service/demo-sandbox.md) / [`demo_mode.py`](../../../backend/customer_service/service/demo_mode.py) | `CS_DEMO_MODE` 开启时，仅客服业务数据层将客户 ID 映射到 `CS_DEMO_CUSTOMER_ID`；关闭后回到登录用户本身。 | 认证与客服会话仍使用登录用户的真实 UID 和可信租户。此开关是整个后端进程级配置，不能在生产或混有真实用户请求的共享服务开启。 |

当前没有证据证明这些演示行已经部署在任意服务器上；本轮没有查库。SQL 文件存在只代表仓库有样例脚本，不代表线上账号、订单或租户可用。

## 正常登录与角色创建路径

1. 先准备一个专用、隔离的验收环境，并通过正常租户管理流程取得独立租户上下文。不要沿用 `default`，不要从客户端伪造 `tenant_id`。
2. 在该可信租户下用正常注册/账号管理流程创建一个客户用户。源码中的 `/sys/users/register` 依赖可信租户和验证码并将平台角色设为 `viewer`；登录按可信租户和账号查找。客户用户不需要客服档案。
3. 用同一租户的正常用户管理流程创建两名员工，把账号放入启用的 `customer_service` 部门并启用账号。再以**另一个获准的租户 RBAC 管理员**打开管理端“设置 → 访问控制 → 客服团队”，将一名配置为 `agent`、另一名配置为 `supervisor`，设置接单状态和并发容量。管理员仅用于配置，不是本次验收的三种业务身份之一。客服角色由 `customer_service.cs_agents` 单独绑定；不要把员工提升为平台 `admin` 来代替客服角色。
4. 坐席端身份由已登录用户 UID + 可信 tenant 在服务端反查已启用的 `cs_agents.auth_user_id`。浏览器不能提交一个自选 `agent_id` 来获得坐席身份。主管派单仍需要主管角色；目标坐席还必须在同租户、启用、在线、允许接单且未达并发上限。
5. 在验收记录中只写角色别名（客户/坐席 A/主管）、隔离租户代号和生成的合成业务 ID。不要写口令、token、Cookie、验证码或任何真实客户资料。

## 新版验收环境与制品前置检查

- 使用独立服务器/Compose project、独立 PostgreSQL 数据库与数据卷、独立 Redis/队列命名空间和测试域名；共享栈和生产均不符合本清单的数据前提。给测试租户、会话、工单和申请使用唯一运行批次标记。
- 逐项记录实际运行 revision：后端 API、dispatcher、maintenance/reaper worker、客户前端 `frontend`、坐席/主管前端 `frontend-cs`、网关/WS。它们必须是同一候选版本或明确兼容的一组制品；只看 `/health` 或旧 `frontend` 页面能打开不算完成。确认所需 schema/migration 已随正式发布流程就绪，不在验收时手工迁移。
- 要测转人工/退款卡但不能产生模型费用时，只走已证实不调用付费 Provider 的确定性产品路径。若该候选版做不到，不要用假 API 伪造线上通过，也不要触发模型调用；把相关项记为 `UNVERIFIED`，改用获准的无费用测试制品后再验。
- 若使用 `demo_sandbox.sql`，只在隔离 `agent_business` 库运行，且只给这个隔离后端启用 `CS_DEMO_MODE=true`、设置对应演示客户 ID。先核对 SQL 当前 diff、删除范围和数据库确属本次隔离环境；绝不在生产或共享业务库执行。不要同时再播 `demo_showcase_*` 账号方案。
- 测超时必须确认同版本 maintenance/reaper worker 正常、正式 timeout 调度正在运行；不直接插入 handoff 状态、不在生产调用内部扫描函数。外部通知改为测试接收端/本地 WebSocket 身份，不发给外部真实对象。

## 可执行演示步骤

| 步骤 | 操作 | 最小样本与通过证据 |
| --- | --- | --- |
| 1. 客户业务样例 | 在独立业务库准备一笔可退款 `DEMO-` 订单；客户账号正常登录并由 Demo Mode 映射订单归属。 | 客户页能查到演示订单，明确显示沙箱；同时确认会话所有者仍是客户真实 auth UID + 测试租户，而不是演示客户 ID。 |
| 2. 人工排队与接入 | 客户通过实际客服页面的确定性转人工入口创建全新会话；主管列表观察；坐席 A 在线/可接单后收到定向邀请并接单，再给客户回一条合成消息。 | 一组新 `conversation_id`/`handoff_id`；客户、主管、坐席看到同一条状态变化；确认 `waiting_human → agent_offered → human_active`，记录 offer 事件/WebSocket 与 API 补拉结果。 |
| 3. 主管定向派单边界 | 对新的专用会话由主管将邀请派给坐席 A；让目标坐席接单。随后用非主管角色、未知/停用/不接单坐席、并发已满情形做拒绝验证。 | 合法目标收到可接单邀请；非法目标/角色返回服务端拒绝原因，租户和并发判定不变。保存 `conversation_id`、`handoff_id`、目标别名、`assignment_version`、状态、HTTP 状态/detail 与事件 ID。 |
| 4. 超时关单建单 | 再开一条独立会话并触发人工排队，不由任何坐席接单；等待该隔离服务的真实 timeout/reaper 扫描。重复扫描通过等待下次调度观察，不手工改状态。 | 只生成一张关联工单；会话关闭；客户能看到系统通知；记录 `conversation_id`、`handoff_id`、唯一 `ticket_id`、outbox/event ID、Trace 和创建时间。摘要失败时仍关单/建单，恢复后同一工单补写摘要。 |
| 5. 客户反馈 | 在已完结的专用会话上由客户页面提交评分/文字反馈，再由坐席/主管相应页面刷新。 | 反馈仍关联同一 `conversation_id`，员工视角按角色显示，不用 `cs_demo_traffic.sql` 的静态评分冒充刚发生的反馈。 |
| 6. 沙箱退款与重复提交 | 客户在合成订单上发起退款提案，只点“提交审核申请”，主管只查看申请，不审批、不执行退款。验证一次正常响应后，在隔离环境重放同一确认请求。 | 重放必须保留原 `Idempotency-Key` 和原 body（含 `proposal_id`、版本与 action ID）；前端每次新调用会生成新键/ID，不能把两次普通点击误当同键重放。核对只存在一条退款案件/申请、状态仍为待审核、钱包余额不变、客户收到正确回执；保存 `refund_request_id`、会话/订单 ID 和两次响应。 |
| 7. 权限与窄屏复核 | 客户、坐席 A、主管分别刷新同一会话；测试加载、空列表、服务失败、403、窄屏；直接访问坐席无权页面。 | 截图及状态记录必须对应同一批次的合成 ID；坐席看不到主管入口，403 不能显示旧数据或旧按钮；客户看不到内部 Trace/来源字段；不能把 390px 浏览器模拟写成实体手机键盘验收。 |

## 本轮离线证据与未验事项

- 阅读了上表的种子文件、Demo Mode、登录注册、客服团队 RBAC、坐席身份反查、订单/退款确认路径；未读取 `.env` 或其他凭据文件。
- 运行纯逻辑定向测试：`python -m pytest --confcutdir=backend/tests/customer_service backend/tests/customer_service/test_demo_sandbox.py -q --no-cov -p no:cacheprovider`，结果 `13 passed in 3.60s`。进程将 PostgreSQL 指向不可达的 `127.0.0.1:1` 和测试库名；没有连接数据库。此测试仅证明 Demo Mode ID 映射和 Mock 轨迹行为，不证明真实账号、seed、数据库或服务器链路。
- 三种服务器账号是否已存在、同租户角色配置、线上制品 revision、派单 WS、reaper/工单唯一性/通知、退款实际去重，均未连接服务器检查，仍未验。当前没有对产品代码或 SQL seed 做修改；新建本清单也没有包含账号、口令、token 或真实业务资料。

## 2026-12-06 客服候选离线证据用例

候选基于 `8b8903dcc5952ab503a72231f31bb87ccc707802`（已合并 #624）。只把经文件差异核对后仍未进入 main 的客服/坐席界面改动放入独立候选工作树；没有搬运旧分支的后端超时修复，因为这些后端文件在 #624 后与 main 内容一致。候选只覆盖 `frontend` 客户客服窗口与 `frontend-cs` 坐席/主管页面；后端、dispatcher、reaper、迁移和发布制品均来自基线 `8b8903d`，本轮没有生成新镜像或服务器版本。

### 证据用例 A：知识命中回答排版

- 固定问题：**“客服接待的等待时间有明确的固定承诺吗？”**。使用合成历史会话和确定性答案夹具，不调用线上客服接口、RAG 或模型。
- 在桌面视口 `1440px` 与窄屏视口 `390px` 各跑一次页面组件回归。预期回答保留标题、有序步骤和可读来源标签（例如“客服服务说明”）；正文不显示原始 Markdown 标记、`[E#]`、内部来源路径/文件名、文档引用 ID、相关度分数或 `[已过滤]`。
- **本机证据边界**：这是 jsdom/Vitest 下设置视口宽度的 DOM 内容检查，不是带 CSS 的真实浏览器截图，也不代表手机实体键盘体验；没有证明在线检索实际命中或正式知识答案仍与夹具一致。候选复验后把命令和结果附在本节。

### 证据用例 B：#624 超时单号贯通

- 在线验收时从正常客服页面/API 创建专用合成会话和投诉工单，再让同一会话进入人工接入并自然经过 timeout/reaper。记录初始投诉 `ticket_id`、`conversation_id`、`handoff_id`、超时关闭事件/通知 ID 和 Trace；刷新客户工单列表、打开主管工单页，确认均展示同一个 `ticket_id`。重复扫描后仍只有这一张关联工单，通知与会话关闭原因中的 ID 一致。
- 候选基线已有 `backend/tests/customer_service/test_dispatch_reaper.py::test_total_deadline_reuses_complaint_ticket_without_overwriting`，可离线验证 timeout 不覆盖原投诉工单、不会新增重复工单，且同一 ID 进入关闭原因和系统通知。运行时应把 PostgreSQL 指向不可达的测试端口并限定 pytest 配置目录；若该测试的导入钩子尝试数据库连接，必须如实记录。
- **覆盖边界**：这个后端用例不覆盖客户页面刷新、主管 UI、正常三角色登录或真实 WebSocket；这些仍需同一候选服务器和隔离测试库的端到端验收。不得拿旧共享栈或旧生产版代替。候选复验后补记实际 pytest 输出和退出码。

### 候选离线复验记录

- 候选分支 `codex/cs-acceptance-candidate-20261206`，基线/HEAD `8b8903dcc5952ab503a72231f31bb87ccc707802`。源代码/测试指纹为 `bdb55c0efbe1a6ccd554ba76e54dd6a9f1a4163a0c67d580e02dcf822dfaf615`：对 14 个前端源代码/测试文件逐个算 SHA-256，按相对路径排序后与基线 SHA 一起计算 SHA-256；该指纹不含本交接文档、本机依赖联接或未跟踪浏览器证据。
- `frontend/src/cs2/customer-service-page.test.tsx`：25 项通过；包含桌面 1440px 和窄屏 390px 的合成知识命中用例。
- `frontend-cs` 六个客服页面/导航测试文件：21 项通过。
- `frontend`、`frontend-cs` 各自 `tsc --noEmit -p tsconfig.json`：退出码 0。
- #624 定向回归 `test_total_deadline_reuses_complaint_ticket_without_overwriting`：1 项通过。pytest 使用不可达 PostgreSQL 目标 `127.0.0.1:1` 和独立测试库名；结果是离线夹具/模拟行为验证，不是数据库集成通过。
- 两个前端依赖目录从原客服工作树以本机目录联接复用；两个 `package-lock.json` SHA-256 与候选相同。没有安装依赖、执行 seed、调用付费模型或连接线上服务。

生产正式验收仍要求后端、dispatcher/reaper、客户前端、坐席/主管前端的实际 revision 可核对，三角色通过正常登录，且数据处于专用隔离测试租户/数据库；这些前置条件本轮均未执行。客户刷新与主管页查看相同 `ticket_id` 仍是线上端到端待验项；本机不运行共享旧栈。
