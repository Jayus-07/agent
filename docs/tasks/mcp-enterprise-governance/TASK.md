# 企业级 MCP 全量治理改造

状态：进行中 \
启动日期：2026-11-30 \
起始基线：main `d947438adb6d10062e1645131b64261443457154` \
改造基线：PR #610（核心 MCP 改造）、PR #613（离线基准修复）和 PR #614（生产验收记录）均已合并；本工作树最近同步到 `7d88a9a`，当前 HEAD 为 `34312c79bb8ecf87395917ec26df80969a69a2c3`。远端 `origin/main` 为 `8b8903dcc5952ab503a72231f31bb87ccc707802`，当前分支相对其领先 5、落后 1 个提交；本批次不做同步、提交、推送或合并。
工作树：`C:\Users\wh\.codex\worktrees\mcp-enterprise-hardening\agent` \
当前续工分支：`codex/mcp-prod-idp-source-check`（继续完成项目本地 MCP OAuth 授权及后续交付验收）。

## 目标

按用户提供的三张企业级 MCP 设计图，完成适用于 Agent Platform 的完整改造：统一能力治理、按需工具发现、Schema 与描述契约、输出与错误契约、写操作状态与幂等、身份委托、企业 Gateway、防投毒、观测和按业务域部署，并同步维护长期架构/开发文档。

本任务包含两条调用方向：

身份来源以本项目为准：复用 Agent Platform 已有本地账号、HttpOnly 登录会话和用户权限，在项目内提供 MCP OAuth 授权端点；不假设公司外部 IdP 存在，也不把 `JWT_SECRET` 当作 OAuth 客户端密钥。

1. 平台把已治理的内部能力通过 MCP 提供给外部 Host/Agent。
2. 平台把经审核的外部 MCP 能力接入内部 Router/Skill/Tool Runtime。

两条路径共用现有 Capability Registry、ToolSpec、GovernanceRuntime、SafeToolExecutor、审批、幂等、Trace 和结果引用能力。MCP 只承担协议与传输适配，不新增平行工具注册表或副作用执行链。

## 设计图要求与验收映射

| 设计点 | 本项目落地目标 | 验收方式 |
| --- | --- | --- |
| 判断何时使用 MCP | 内部固定、低延迟流程使用现有 Tool/Skill；跨 Agent、跨团队、远程客户端或动态能力使用 MCP Adapter | 能力清单记录入口选择及理由；无重复包装的内部调用链 |
| MCP 与 Skills 分工 | Skill 承载 SOP/业务步骤，MCP Tool 暴露边界清楚的业务动作 | 工具描述不承载整篇业务流程；业务动作可由对应 Skill 编排 |
| 业务意图聚合 | 按 outcome 设计工具，禁止机械 1:1 镜像 REST；必要时用 action 枚举合并简单 CRUD | 工具目录评审；无重复端点型工具且风险策略按 action 区分 |
| 单 Server 工具规模 | 目标每个对外业务 Server 5–15 个，硬上限 15；不得造假或复制接口凑数 | `backend/tests/test_mcp_server_domains.py` 守卫 knowledge/data 各至少 5 且每 Server 不超过 15，并核对部署指南数量与真实注册目录一致；当前 knowledge/data 各 5 个。results 是共享结果引用基础服务，保留单一分页工具，不视为业务 Server。按 MCP 与 Skill 分工，Travel 当前是平台内部产品流程，由 Travel Skill/Tool 和独立确认链承载，没有跨团队或远程 MCP 消费场景，因此不属于本次对外 MCP Server 目录；`MCP_SERVER_DOMAIN=travel` 必须拒绝，防止误开放。未来若出现明确外部消费场景，再单独满足供应商许可、独立 `mcp:travel` scope、产品/租户授权、报价写操作确认/幂等和至少 5 个真实业务工具后准入。 |
| 动态搜索/延迟加载 | Planner、计划复核和计划修订先看授权工具名称/短描述，再按 Router Top-K 加载完整 Schema；复核/修订额外保留当前计划已用工具。工具量超过 20 必须启用。外部 MCP `tools/list` 按 cursor 完整读取 | `backend/evaluation/run_mcp_context_eval.py` 对照当前目录与 24/32/100 项压力目录；`backend/tests/test_planner_tool_search.py` 覆盖 Planner/修订，`backend/tests/agents/test_planner_critique.py` 覆盖复核的授权延迟加载；分页、重复游标/名称、目录总量上限测试；`backend/evaluation/run_router_candidate_eval.py` 调用真实 `HierarchicalRouter.route()` 并忽略固定候选快照。2026-12-02 在隔离 pgvector 与本机真实 Embedding 服务上复测：29 条实际工具路由的 Top-3 命中 29/29（100%），此前 TS-007 日报与 TS-031 网上搜索两条错分已纠正；18/47 正向样本走澄清或固定流程，故全体样本 Top-3 仍为 29/47（61.7%），不能把这项比例当线上任务成功率。没有调用 Tool Selector 模型、执行用户授权或业务工具；Selector、授权和端到端成功率仍待独立验收。固定候选 Selector 评测另报选择器入口调用尝试数、Provider 响应报告 Token 和用量完整度，不把这些字段冒充上游实际请求数或账单。 |
| 承重描述与 Schema | 100% 描述包含动作/对象/适用时机/不适用边界；范围内完整保留 JSON Schema 约束，超大或过深 Schema 在存储前拒绝 | 描述覆盖守卫；源 Schema 与 MCP `tools/list` 结构对账；8 KiB/16 层/2048 节点及发现批次预算测试 |
| 输出瘦身/分页 | 默认请求 limit=20；服务端按整份结果确定所有页面共用的实际页大小，并统一预留引用元数据空间，使省略后续页 `page_size` 时仍不改变页码偏移；保留字段原值，单条超限时明确失败；最终结果页连同引用元数据或错误说明不超过 16 KiB；文本页按 JSON 编码后的字节数留有安全余量；外部 MCP 与 HTTP API 动态工具响应流均受解压后字节上限保护；大结果走共享持久化、用户/租户绑定的限时结果引用 | 各工具输出边界测试；异构长行全量分页无重复/遗漏、字段值完整；省略 `page_size` 的引用分页完整性；引用/错误包装与控制字符的最终页字节上限；单条超限修复提示；外部 MCP 与 HTTP API 的 Content-Length、chunked 与压缩响应超限拒绝；新进程读取与跨用户/租户拒绝；代表性高结果对照 Token 与数据完整性；调用日志/连接错误不包含渲染 URL 和异常原文 |
| 自愈错误 | 统一机器可读错误、可修复原因、下一步建议和 trace_id；不泄露异常原文。未分类内部故障固定使用 `internal_error`、禁止盲目重试，并确保能用响应 trace/关联 ID 定位安全日志 | 业务失败、拒绝、重试、超时、输入错误及内部异常脱敏契约测试 |
| 无状态与幂等 | 服务进程无业务会话状态；所有写操作有幂等键；超时未知结果进入核对，禁止盲重试。动态 MCP 的子键按请求、工具、操作和参数识别同一写入；结果未知后必须先查上游状态，参数变化视为新操作 | `backend/tests/mcp_registry/test_persistent_state.py` 在隔离 PostgreSQL 上验证跨 Store 实例重放、重复消费和同键不同参数冲突；`backend/tests/mcp_registry/test_runtime_merge.py` 验证动态 MCP 同参重放不重复出网、未知结果阻止原调用重试；业务状态核对需按生产目标验收 |
| REST MCP 线程池超时 | 调用方超时不能证明工具已停止；响应必须附 `trace_id`、标记 `retryable=false`，提示先核对业务状态再决定后续操作 | `backend/tests/test_mcp_returnfix_acceptance.py` 验证线程在超时响应后仍可完成、响应不建议自动重试且 trace 与日志一致；缺失工具和非法 trace 同样返回可检索的安全关联号 |
| 对外静态 MCP 写操作 | 当前标准 MCP 目录只开放 R0/R1 只读工具；注册时拒绝写工具。动态 MCP 调入平台的写调用才使用当前持久确认/幂等链。若未来新增对外写工具，必须先把 prepare/confirm、可信 actor/tenant 与幂等链接入 MCP 协议边界 | `backend/tests/test_mcp_server_domains.py` 校验静态写工具启动拒绝；新增写能力需补协议级跨 Worker/重放验收 |
| 零密钥上下文/OAuth | 凭据不进 Prompt；远程用户调用绑定用户/租户/域级作用域；支持时对上游执行 OBO，且只申请显式最小 scope；长任务用独立密文委托凭证，不写任务输入或图检查点 | knowledge/data/results 各自要求独立 scope；错误 issuer/audience/跨域 scope/tenant 在协议边界拒绝，工具和租户限流均不执行；OBO 只接受 access-token 类型、短期 Bearer 和不宽于申请值的 scope；异步任务凭证绑定 task/user/tenant、最长 JWT 剩余有效期 30 分钟；Worker 和每次 OBO 出站重验 Redis 会话，凭证写入/刷新通过任务行锁与状态变更串行化，终态触发器清理，5 分钟 maintenance 任务清理其余过期密文；暂停任务所有者可携带新有效令牌恢复并更新密文，状态竞争返回 409；跨租户隔离；凭据不出现在 prompt/log/trace；隔离 PostgreSQL 用例验证跨进程读取、错误用户/租户读写拒绝、非 Agent 长任务及终态写入拒绝、刷新和过期清理，以及 SUCCESS/FAILED/CANCELLED 终态触发器清除；真实 Celery Worker 集成测试在任务运行中删除 Redis 会话，随后通过 MCP registry 的 OBO 头解析入口确认在出网前拒绝。 |
| HITL | 高危、不可逆、外发、配置和计费写操作强制用户确认/管理员审批；低风险例外必须登记审核；审批写入要求持久存储 | 确认绑定 actor/tenant/参数指纹/过期；REST MCP、标准 MCP 与普通/流式聊天均能传递已确认编号；图节点可读取但 checkpoint 不保存编号本身，后台任务移交清除确认引用，过期引用 fail-closed；两个独立 Store 并发消费时仅一个成功，后续重放拒绝；`test_tool_approval.py` 验证持久库故障后重试恢复、内存审批不授权副作用；`test_operator_role_rbac.py` 验证批准/驳回在存储不可用时返回 503；聊天头与 checkpoint 边界由 `test_chat_tool_confirmation.py`、`test_request_context.py` 和 `test_chat_plan_handoff.py` 覆盖 |
| Gateway/防投毒 | MCP 外部入口集中；Schema/描述变更锁定并重审；生产/预发出站白名单使用精确 Host；SSRF、完整 DNS 地址校验并固定实际 TCP 目标；传输层再次按审核的 `network_scope` 校验拨号 IP；重定向检查 fail-closed；工具返回视为不可信输入；APISIX MCP 调用入口限制请求体为 1 MiB | APISIX 路由、请求体上限与 Compose 不发布 8091 的回归守卫；当前源码经 APISIX 的隔离运行 smoke（默认与 knowledge/data/results 路由，目录数 11/5/5/1，initialize/tools/list 200、匿名 401、错误 Origin 403）；Schema drift、恶意描述/结果注入测试；`test_mcp_pinned_transport.py` 用真实 HTTP 服务验证只连接已校验 IP、私网默认拒绝、显式私网授权、原域名 Host 不变及错误 Host 被拒；`test_mcp_probe_redirect.py` 验证探活不跟随跳转；生产 Release Gate 13 逐项比对运行中 MCP 服务与 Agent Platform 本地 OAuth 授权服务的资源/issuer 元数据，验证授权端点、匿名拒绝和无效 Bearer introspection（授权服务不可用必须 fail-closed）。真实用户/租户授权通过项目本地会话与隔离测试身份验收 |
| stdio 日志边界（条件适用） | 当前平台 MCP 按 ADR-0011 只提供 Streamable HTTP，不开放 stdio；如未来经需求评审增加 stdio 入口，stdout 仅输出 JSON-RPC、所有日志写入 stderr | 通过 ADR-0011 的传输决策核对当前适用范围；新增 stdio 入口时必须补 stdout/stderr 纯净性测试 |
| 可观测性 | 统一记录 actor/tenant/client/domain/tool/schema/risk/approval/idempotency/output/latency/trace，不记秘密和敏感原文；租户限额跨域共享 | 工具审计脱敏断言、Trace 响应头、`test_mcp_tenant_rate_limit.py` 验证租户窗口隔离、生产 Redis 故障拒绝，以及 CI 专用 Redis（6380）和显式本机隔离 Redis（6381）上的真实 Lua 跨实例共享；网关 IP 限流与服务租户限流分别验收 |
| 业务域 Server 集群 | 按当前真实 MCP 能力拆知识检索（RAG）、业务数据（SQL）、结果分页（results）；生产及生产验收必须运行三个独立域服务，兼容单体只用于本地或受控回退；域边界、授权和工具数由代码守卫，未来新能力按真实业务归域 | Compose/APISIX 分域部署拓扑与当前源码运行 smoke 已覆盖各域路由和目录；生产预检拒绝单体拓扑，发布工作流必须拉取并启动三个域服务；发布切换先启动目标服务并逐个等待健康，再更新网关。Gate 默认严格；发布脚本只在切换窗口允许旧兼容服务与三域共存并只检查目标三域，Gate 通过后停止旧服务并二次核对最终拓扑恰好为三域，异常时尝试恢复兼容入口；分域 OAuth 真实用户授权、租户限流、4C8G 资源容量及生产回滚还需按目标环境验收；不复制 Endpoint 或制造工具 |

### 动态 MCP 数据库 E2E 的 CI 归属

`backend/tests/test_mcp_dynamic_e2e.py` 运行在 `rag_smoke` 的临时 PostgreSQL 服务和完整迁移之后，使用本机随机端口的 Mock MCP Server，覆盖工具发现、重复发现、Schema 漂移待重审、未审核/跨租户拒绝、停用后的即时拒绝、凭据不泄漏，以及“销售查询→库存查询→补货写入”的真实 HTTP Mock 上游路径和撤权后的写入拦截。测试夹具生成临时 Fernet 密钥，避免依赖开发机或 CI 密钥；直接调用动态工具适配器的写入用例显式绑定可信租户、用户与幂等键。它是动态 MCP 能力中心数据库链路的 PR 回归，不替代真实上游、真实 OAuth/OBO 或生产路由验收；`tests/evaluation/test_rag_ci_workflow_contracts.py` 守卫该测试仍在工作流清单中。路径过滤器将 MCP 治理源码与回归归入 PR 免费预检；`mcp_servers/servers/rag.py` 仍保留主分支 RAG 评测触发。

任务委托凭证写入和刷新运行在 `autocommit=True` 的连接池上，因此必须显式开启 PostgreSQL 事务，让 `SELECT ... FOR UPDATE` 的任务行锁一直覆盖后续凭证写入。`backend/tests/test_mcp_task_delegation.py::test_terminal_transition_cannot_leave_task_delegated_credential` 使用隔离 PostgreSQL 并发执行取消状态更新，检查它确实等待任务行锁，随后确认终态触发器已清除密文；该用例已加入 `rag_smoke` 中既有的委托凭证测试文件。

真实 Router 召回评测还要求 PostgreSQL 主机为 loopback、库名以 `_test` / `_eval` 结尾且显式传入 `--allow-index-mutation`，防止把索引初始化误跑到远程数据库。

图片中的 85–95% Schema Token 节省和 75%+ 结果 Token 节省作为基准集性能目标；必须实测且同时保持工具选择、输出完整性和业务成功率。图中案例数量/统计不直接当作项目既有事实。

离线 Schema/输出基准的 Token 数需标记计数器是否为估算值；合成扩容、预置候选命中和模拟结果存储只用于工程基准，不能替代真实 Router、Provider usage、数据库和跨 Worker 验收。

## 实施顺序

### 阶段 0：事实盘点与方案冻结

- 盘点静态能力、动态 MCP 工具、管理入口、标准协议入口、权限、身份、Schema、失败契约和容器部署。
- 标注工具所属业务域、业务意图、只读/写操作、风险、HITL、幂等要求、上游身份支持、最大结果规模和 Owner。
- 确认配置事实源、数据库迁移方式、环境变量和多 Worker 行为；在实现前确认现有持久幂等和审批组件的可复用范围。
- 输出本任务的架构 ADR、任务清单、可判定验收和当前基线，不重复逐会话解释图片。

### 阶段 1：统一能力契约

- 扩展并守卫 ToolSpec/动态 MCP governance 元数据：业务意图描述、Schema、风险/操作、确认策略、幂等、返回上限和可修复错误；负责人沿用现有 Capability manifest 与 MCP 连接登记，不在 ToolSpec 再造一份。
- MCP Schema Adapter 保留完整支持的 JSON Schema；无法表达的约束必须由执行前校验补足。
- 建立按业务域的 MCP Server 目录；工具数上限与授权策略由自动检查保护。

### 阶段 2：Host 上下文与动态发现

- 将 Planner、计划复核和计划修订从全量工具 Schema 改为名称摘要 → 授权 Router Top-K → 候选 Schema 延迟加载；复核/修订保留当前计划已用工具。
- 复用已有权限过滤、Discovery 策略和候选收敛，工具搜索不得扩大授权范围。
- 外部 MCP Host 使用稳定的域 Server、协议分页和短描述；不依赖非标准 Host 行为。
- 建立 token、命中率、误选率、延迟和任务成功率基准。

### 阶段 3：统一 MCP Gateway 与身份

- 标准 Streamable HTTP 入口经 APISIX；APISIX 做统一路由/IP 级保护，MCP OAuth 资源服务验证用户身份；服务按共享 Redis 租户限流，后端仅内部可达。管理 API 继续独立路由，但沿用平台身份与审计策略。
- 远程用户先用 Agent Platform 现有账号登录并明确同意授权，再使用项目本地 OAuth 2.1 授权服务签发的短期令牌；MCP 域校验 issuer/audience/expiry/scope，可信身份由服务端上下文注入。
- 每个分域入口校验本域 scope，拒绝全域 `mcp:tools` 和其他域的基础/子 scope；生产预检同样拦截错误配置；`all` 兼容入口仍以显式 `mcp:tools` 表示完整工具面。
- 上游支持时使用 OBO/token exchange；不支持时使用最小权限服务凭据并将执行主体标为服务身份。
- 动态 MCP 的 OBO 仅在目标上游授权服务信任平台签发方并支持 Token Exchange 时启用；必须显式登记最小权限 scope，响应必须声明签发类型为 OAuth access token、Bearer 且短期有效，若回传 scope 则不得超出申请范围。没有可用上游授权服务时不冒称用户委托，使用已审核的受限服务凭据。
- Origin/Host 校验在所有 HTTP 环境开启；生产 allowlist 未配置时 fail-closed。
- 动态 MCP 出站主机白名单设为生产必需，连接登记和每次调用均检查 URL、DNS 解析及重定向。

### 阶段 4：写操作安全闭环

- 复用 `backend/shared/idempotency.py`、`ai.idempotency_records` 和现有运维裁决流程，不建第二份幂等账本。
- 复用 `ai.tool_approval_requests` 和现有审批 API；确认如需要跨 Worker 的 prepare/confirm 状态，扩展现有确认契约，不保留只在进程内生效的确认事实源。
- 把 MCP 调用的可信 actor、tenant、capability、业务操作、请求指纹和幂等 key 传入现有账本；返回既有结果、冲突或 IN_DOUBT 语义。
- 写工具在发生外部副作用前先完成权限、审批、幂等 claim；没有可信幂等上下文时拒绝执行。

### 阶段 5：输出、错误与提示词注入防护

- 把现有 BaseSkill 大结果引用能力扩展到 MCP 对外响应；默认分页 20 条，裁剪为 3–5 个决策字段，完整数据通过授权的结果引用获取。
- 建立稳定错误契约：机器码、可安全显示原因、是否可重试、下一步建议和 trace_id。
- Tool descriptions、Schema、网页/文档内容和工具结果均作为不可信数据；不能改变 System Prompt 或授权边界。
- Planner、Critique、Router、工具选择器、计划修订和 Reporter 必须由代码在可发布 Prompt 后追加固定数据边界；数据库发布不能移除。以 `backend/tests/test_mcp_prompt_policy.py` 验证各入口、system/user 角色边界及代码策略 Trace 版本。
- 对本地文件类能力做路径规范化与目录边界检查；不执行工具返回的任意命令。

### 阶段 6：业务域部署

- 按真实能力将 MCP Server 分成独立业务域；每个域复用同一 Registry/Governance，支持独立资源、凭据、限流、健康检查和回滚。
- 所有 Server 无状态；Redis/PostgreSQL 只承载明确登记的共享状态、幂等账本、审批和结果引用。

### 阶段 7：分批发布与最终验收

- 先发布只读域 Server，经 Gateway 灰度；身份、授权、审计确认后切换客户端。
- 再逐批开放写操作，先在隔离测试域验证幂等、审批和未知结果裁决，再进入生产。
- 旧 API Key 仅作迁移期凭据；客户端迁移完成后撤销，不长期保留远程共享密钥入口。
- 最终依据本表一次性完成全量验收；所有偏离需要写明代码证据、影响、Owner 和关闭条件。

生产验收单独记录，不以本地或预生产证据替代：获批部署后记录目标 Commit、镜像版本、迁移、Gate 13、knowledge/data/results 三个域服务健康、项目本地 OAuth issuer/resource、现有账号登录后的专用测试用户和租户授权、Redis 限流、审计与 Trace，并附 4C8G 峰值负载和宿主余量证据；容量不足时先扩容或迁至专用节点，不能退回单体拓扑后记为通过。另须确认生产/预生产的静态 Bearer 与 OBO 上游目标均使用 HTTPS，并验证明文 HTTP 凭据目标在登记和运行边界都会被拒绝。生产只读 canary 使用专用测试账号和合成/专用数据；生产写 canary 仅在另有明确批准的测试目标时执行，核对用户确认/审批、一次性消费、幂等重放和结果未知裁决。没有获批部署或安全写目标时，对应生产项标记 `UNVERIFIED` 并保留为发布门禁，不得记作通过。

生产切换顺序要求先启动非网关目标服务并逐个等待 knowledge/data/results MCP 健康，再更新 APISIX 路由；目标 MCP 不健康时，发布脚本必须在网关切换前退出。Gate 默认严格核对拓扑；发布脚本仅在过渡窗口允许旧兼容服务与三个目标域共存并验收目标域，Gate 通过后停旧服务并复核最终拓扑必须恰好为三个域，失败时保留或尝试恢复兼容入口。

## 总体完成标准

- 上表所有目标均有实现及对应验证，或有用户明确接受的已论证豁免；本任务本身不擅自把图片原则标为不适用。
- 无 P0/P1 身份、租户授权、写操作重复执行、密钥泄露、Origin/DNS rebinding、工具投毒风险未处理。
- 完成相关单测、契约测试、跨 Worker/持久化验证、协议验收和配置校验；真实上游未接通时明确标记未验证。
- 更新 ADR、开发规范、运维手册、环境变量/部署说明和本任务进度。
- 展示完整 diff、HEAD、定向测试结果、Docker/健康状态、未验证项和风险后，等待用户决定是否提交；不擅自提交、合并或清理工作树。

## 变更范围控制

其他会话提出的新建议，只有在它能指向本验收表的未满足项，或有新出现的回归/安全事实时才进入本任务。经验建议需给出测量证据；不因工具数量、集群拆分或 token 百分比的单一数字而制造无效工具或重复运行时。
