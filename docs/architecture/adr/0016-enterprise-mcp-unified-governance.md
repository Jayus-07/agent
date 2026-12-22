# ADR-0016：企业级 MCP 统一接入、治理与业务域部署

状态：Accepted（实施中） \
日期：2026-11-30 \
关联：ADR-0011（动态外部 MCP 能力中心）

## 背景

平台同时包含内部 Tool/Skill、向外提供能力的 MCP Server，以及接入外部 MCP Server 的动态能力中心。企业级使用要求统一身份、授权、人工审批、幂等、输出控制、Schema 审核、防投毒和审计；同时降低 Planner 与 Host 的工具上下文开销。

本决策依据企业级 MCP 设计图和现有代码。图中工具数、Token 节省率和案例规模用于设计目标及评测，不作为未经测量的现状事实。

## 决策

### D1. 一个能力事实源，两类 MCP 适配入口

- 内部 Agent 的固定流程继续使用 Router / Skill / Tool Runtime。
- 平台向外提供工具时，由 MCP Server/Gateway 适配现有能力。
- 平台消费外部 MCP 时，沿用 ADR-0011 的动态注册、审核、授权和 `mcp_dynamic_skill`。
- 两类路径最终使用既有 Capability Registry、ToolSpec、GovernanceRuntime、SafeToolExecutor、审批、幂等、结果引用和 Trace；禁止 MCP 创建平行工具目录或绕过副作用治理。

### D2. 工具按业务意图和业务域组织

- 工具描述业务结果和操作，不机械映射成 1:1 REST Endpoint。
- SOP/流程放在 Skill；工具描述提供动作、对象、触发场景、适用边界及参数契约。
- MCP Server 按业务域拆分；每个域工具目标为 5–15 个、上限 15 个。不得为满足数量目标制造或复制工具。
- 2026-12-01 起 knowledge 与 data 业务 Server 各有 5 个真实、只读且按业务意图设计的工具，满足 5–15 个目标：knowledge 包含知识问答、原文来源检索、授权知识库目录、文档目录和管理员统计；data 包含自然语言查询、可见表目录、表结构说明、受限查询范例和只读 SQL 预检。新增能力复用现有 RAG/SQL 授权源，预检不执行 SQL，范例逐条经过 SQL 策略校验。
- results 域是跨业务域共享的结果引用基础服务，当前保留 1 个 `get_result_page` 工具；5–15 的目标针对业务 Server，不拆分分页动作凑数，也不在 knowledge/data 重复注册同一工具。
- 静态路由 manifest 的 routed 能力按 business/communication/data/knowledge/report/travel 分别为 1/3/4/2/1/5 项；它们是内部 Router/Skill 能力数，不等于公开 MCP 工具数。Travel 仍是平台内部产品流程，按 D1 继续由 Travel Skill/Tool 编排；当前没有跨团队或远程 Host 的消费场景，因此不属于本次公开 MCP 目录。`MCP_SERVER_DOMAIN` allowlist 必须拒绝 `travel`，避免把内部路由能力误开放。若未来出现明确外部消费场景，须先完成独立 scope、产品/租户授权、供应商许可、输出边界和报价写操作的确认/幂等，再单独评审真实工具目录；非官方且标注不商用的 12306 上游不得进入企业生产目录。
- 出站 Schema 保留完整可执行约束；上游 Schema、描述或版本变化触发现有审核和漂移保护。

### D3. Host 侧渐进发现，MCP 列表保持标准兼容

- Planner、计划复核和运行中计划修订先读取工具名与短描述，按授权 Router Top-K 只加载候选完整 Schema；复核/修订额外保留当前计划已使用的工具。授权目录超过 20 个时启用延迟加载，阈值以内保持现有完整 Schema 行为。
- 工具超过 20 个必须启用搜索/延迟加载，并按固定评测集测量 Token、选中质量和延迟。
- 标准 MCP 客户端使用按域 Server 与 `tools/list` 分页；不假设任意客户端实现私有的按提示动态筛选协议。
- 外部 MCP 工具发现必须跟随标准 cursor；重复游标/工具名、超过 500 个工具或 2 MiB 累计元数据时整批拒绝。单个 input/output Schema 限制为 8 KiB、16 层、2048 节点，超限契约不能写入快照；描述上游输入限 16,384 字符，审阅和模型可见内容限 500 字符，指纹仍绑定完整描述。

### D4. MCP Gateway 是远程调用唯一入口

- Streamable HTTP 生产入口经 APISIX；后端协议服务不直接对外发布。APISIX 负责统一路由、IP 级反滥用限流、连接数保护，并将默认及分域 MCP 调用请求体限制为 1 MiB，避免协议审计在鉴权前缓冲不受限的大请求。
- MCP OAuth 资源服务要求 introspection 响应包含 `iss` 且与配置的 issuer 完全匹配，同时验证 audience、短期有效期、租户、用户和作用域；缺失或不匹配的 issuer 必须拒绝。验证后的身份绑定到现有授权上下文；不能把 APISIX 的 IP 限制误当成用户认证。
- 平台对外签发的 MCP 令牌由 Agent Platform 自己的 OAuth 授权端点签发，复用现有本地账号和登录会话；不假定组织另有外部 IdP。OAuth 客户端密钥只用于 MCP 域访问本地 introspection，必须随机生成并与 `JWT_SECRET` 分开；授权码和令牌只以哈希保存，用户授权需绑定现有账号、租户、域资源、scope 和原登录会话。
- OAuth 登录和扫码回调可能在 URL 中携带一次性 `state`、PKCE 参数或授权码：应用/APISIX 对授权查询串脱敏，生产 Nginx 访问日志只记录路径；主登录页和 SSO 回调页返回 `Referrer-Policy: no-referrer` 与 `Cache-Control: no-store`，不转发含授权参数的来源地址，也不缓存一次性授权页面。
- 分域 MCP 资源服务分别要求 `mcp:knowledge`、`mcp:data`、`mcp:results`（可按部署配置收窄或细分）；令牌不能同时携带本域与全域 `mcp:tools`，也不能携带其他域的基础 scope 或子 scope。兼容 `all` 入口的 `mcp:tools` 代表完整工具面，不作为分域服务的回退 scope；运行配置和生产预检也拒绝将全域或其他域 scope 配给分域服务。
- MCP 服务使用认证控制面 Redis 按已验证租户执行跨域共享滑动窗口限流；生产 Redis 不可用时拒绝工具调用。可信身份由服务端注入，不能来自模型参数或客户端自报头。
- MCP 服务在工具边界记录身份、Schema、风险、审批、结果尺寸、耗时和 Trace 审计；租户限流由共享 Redis Lua 原子计数并使用 Redis 服务端时间，避免 Worker 时钟偏差；APISIX IP 限额与 MCP 租户限额分层工作，不替代彼此。
- 对上游支持委托授权的连接使用 [RFC 8693 Token Exchange](https://www.rfc-editor.org/rfc/rfc8693.html)；连接必须登记明确的最小 scope，响应必须声明签发类型是 OAuth access token、Bearer 且短期有效；若上游授权服务返回实际 scope，其权限不能宽于申请值。不支持委托的上游使用明确受限的服务主体。所有秘密均通过凭据存储/运行时注入，不得进入 Prompt。
- staging/production 中，只要 MCP/HTTP API 上游请求携带静态 Bearer 或 OBO access token，目标就必须是 HTTPS。登记/更新入口和每次实际出站都校验；存量明文 HTTP 配置 fail-closed。仅开发/测试环境保留本地 HTTP 联调。
- Agent 长任务需要跨 Worker 继续执行时，原始平台 access token 只放入独立的 `task_delegated_credentials` 密文表，按 task/user/tenant 绑定，保留至 JWT 原始 `exp`（最长 30 分钟）；不放进 `tasks.input`、LangGraph checkpoint、日志或 Trace。Worker 读取时重新验签并检查 Redis 会话闸，每次 OBO 出站前再次检查会话；任务进入 SUCCESS/FAILED/CANCELLED 时由数据库触发器删除密文。凭证首次写入和暂停任务刷新前先锁定任务行，与任务状态迁移串行化，避免终态触发器先于未提交凭证执行。`tasks.delegated_credential_cleanup` 由 maintenance 队列每 5 分钟清理尚未到终态但已过期的密文。不开存 refresh token；到期、登出或会话状态不确定时 OBO fail-closed。用户本人恢复暂停/等待任务时可用新登录令牌更新短期委托凭证；恢复期间状态竞争返回 409，已终结任务需要新建。
- 任务连接池使用自动提交；委托凭证的首次写入和暂停任务刷新必须用显式事务包住“锁定任务行→写入密文”，让行锁覆盖完整状态检查与写入。隔离 PostgreSQL 并发回归覆盖保存、刷新与 CANCELLED 状态竞争，并确认终态触发器最终清除凭证。
- Streamable HTTP 对每个请求校验 Origin/Host；生产的安全配置缺失时 fail-closed。生产/预发的 MCP 出站白名单使用精确 Host，拒绝通配符；开发/测试仍可使用后缀通配。第一方 MCP 客户端（动态与静态）、HTTP API、OAuth OBO 和连接探活在每次出站前校验企业白名单（注册连接适用）与完整 DNS 结果，再把这些已校验 IP 固定到实际 TCP 连接；传输层再次拒绝未经 `network_scope=private` 明确授权的私网地址，云元数据地址始终拒绝。静态内网 MCP 必须显式声明网络范围。HTTP Host 和 TLS SNI 仍使用原域名，客户端不跟随重定向。适配层依赖锁定的 HTTPX/httpcore 传输池契约，并由本地真实 HTTP 服务回归测试守护。普通 `assert_url_allowed()` 仍只是校验函数，不能单独作为“已消除 DNS rebinding”的证据。
- 工具目录和工具结果均属于不可信输入；审核确认描述与 Schema 指纹后才可以投入运行，变化后重新审核。工具返回不改变模型系统指令或授权边界。
- Planner、Critique、工具选择器、Router、计划修订和 Reporter 在活跃 Prompt 后追加代码固定的不可信数据边界；数据库 Prompt 发布不能删除该规则。实现与回归由 `backend/security/mcp_prompt_policy.py` 和 `backend/tests/test_mcp_prompt_policy.py` 守护，Trace 记录代码策略版本。

### D5. 写操作复用持久幂等账本和审批系统

- 复用 `backend/shared/idempotency.py`、`ai.idempotency_records` 和既有 IN_DOUBT 运维裁决；不新增 MCP 专属幂等账本。
- 每个副作用操作使用可信 actor/tenant、业务操作、请求指纹和幂等键；缺少键时 fail-closed。明确处理同键冲突、运行中重放、结果未知和人工 reconciliation，不能盲重试。
- 动态 MCP 按 `operation_by` 得到 action 的实际读写类型；写动作通过现有
  `run_idempotent_side_effect()` 进入 PostgreSQL 账本。子键由请求幂等键、
  capability、operation 和参数派生；相同输入重放命中原账本记录，不同参数
  属于新操作。同键不同参数会冲突；上游请求已发出但结果不确定时进入
  IN_DOUBT，阻止再次出网。结果未知后必须先核对上游状态，不能改参数后把
  新调用当作原调用重试。上游若支持幂等键，适配层自动通过
  `Idempotency-Key` 请求头发送，并覆盖同名的不可信输入。
- 复用 `ai.tool_approval_requests` 与现有管理员审批 API；用户确认以 `kind=user_confirmation` 持久化，绑定 actor/tenant/参数/ToolSpec 版本，10 分钟过期并原子消费一次。审批和确认写入都要求持久库，存储不可用时 fail-closed 并让 API 返回 503；数据库恢复后重试初始化并清除降级状态，故障期间的内存记录不迁移。
- 高风险、不可逆、外发、配置和计费操作强制 HITL；低风险例外必须有显式审核记录。
- 当前对外静态 MCP Server 仍只开放 R0/R1 只读工具，并在注册阶段拒绝写操作；动态外部 MCP 调入平台的写路径已接入持久确认和幂等账本。未来要把内部写能力通过标准 MCP 对外公开，必须先把同一 prepare/confirm、actor/tenant 绑定和幂等执行链接入协议边界。

### D6. 结果输出和错误自愈

- 列表默认 page size 20，只返回决策必要字段；大结果存入共享 `ai.task_result_refs`，通过带权限、租户隔离和期限的结果引用访问。结果页不依赖某个 Worker 的进程内状态；MCP 读取同时校验原用户与租户。
- 行式/列表结果在整个结果集上确定固定 `page_size`，并为结果引用元数据统一预留 4 KiB；因此首屏与省略 `page_size` 的后续页会算出同一页宽。客户端显式指定页宽时，必须沿用首屏返回的实际值。字段原值完整返回；若单条记录仍超过 16 KiB，明确失败并要求缩小查询字段或拆分内容，不静默截短。
- 外部 MCP `tools/call` 在 HTTP 流阶段按解压后字节限制响应，默认 8 MiB（`MCP_UPSTREAM_MAX_RESPONSE_BYTES` 可配置 1 KiB–64 MiB）；目录发现单页上限 3 MiB，累计目录元数据上限仍为 2 MiB。超限响应在 SDK 解析前关闭；若写请求已发出，按结果未知进入现有核对路径，不盲目重试。
- 外部 HTTP API 动态工具复用同一 8 MiB 配置，在读取响应流时限制解压后字节；超限读操作给出分页/裁剪修复提示，写操作按结果未知处理。此适配器的成功日志与连接错误不写完整 URL 或原始异常，避免把路径/查询参数带入日志或用户错误。
- 复用 BaseSkill 的 >8KB 结果引用基础并扩展到 MCP 外部响应；对指定基准集测量结果 Token 缩减目标（75%+）和数据完整性。
- 成功与失败均使用稳定结构化契约。失败至少包含安全错误码、可修复原因、是否可重试、建议下一步和 trace_id；不得透出异常原文或敏感字段。
- 未分类内部异常用固定 `internal_error`，不按 Python 异常类名动态生成错误码；没有可证明安全的恢复动作时标记不可自动重试，并通过 trace_id 转人工排查。
- REST MCP 调用超时只表示调用方停止等待，执行线程可能仍在运行；该结果标记为不可自动重试并附带 trace_id，先核对业务状态再决定是否重发。

### D7. Server 运行隔离及业务域部署

- 当前可公开 MCP 能力按知识检索（RAG）、业务数据（SQL）和结果分页（results）编组；通过 `MCP_SERVER_DOMAIN` 选择域，APISIX 提供 `/mcp/domains/{domain}` 入口并转发到域服务内部 `/mcp`。Travel 流程继续留在内部 Skill/Tool Runtime；`MCP_DOMAIN_NAMES` 显式白名单拒绝未经外部接入评审的旅游域。
- 单体兼容和分域 MCP 服务的 8091 端口只在 Docker 网络内部开放，不映射到宿主机；客户端只能从 APISIX 9080 入口访问。CI 守卫禁止给 MCP 服务重新添加宿主机端口映射。
- 平台 MCP 按 ADR-0011 只提供 Streamable HTTP，不开放 stdio；若后续经需求评审增加 stdio 入口，stdout 只输出 JSON-RPC，所有日志必须写入 stderr。
- Compose 的 `mcp-domains` profile 部署 knowledge/data/results 三个独立服务；本地可使用单体兼容入口，生产预检和发布工作流强制分域拓扑。容量评估未通过时先扩容或迁到专用节点，不得把兼容拓扑当作生产设计验收通过。
- 域服务复用同一治理事实源；服务进程无业务会话状态，持久状态显式存储。每个域最多 15 个真实工具，不为达到建议范围复制 Endpoint 或造占位工具。
- 集群资源、凭据、限流与健康检查按域配置，可独立停用和回滚。

## 验证与发布

- 工具目录与 Schema 一致性、描述完整性、最大工具数和危险治理规则由自动检查守卫。
- 覆盖远程身份/Origin/跨租户、Schema 漂移和恶意内容、低/高风险写审批、跨 Worker/重启幂等、IN_DOUBT、分页/大小上限、错误修复提示、审计脱敏和 Trace 关联。
- 先灰度只读域，再在持久幂等和审批验收后开放写工具；旧共享 API Key 仅用于迁移，迁移后撤销。
- 设计图全部适用项在统一验收矩阵完成一次最终签收；Token 与延迟目标只报告实测值。

## 后果

- 保留现有 Tool/Skill 和动态 MCP 能力中心投资，避免第二套治理运行时。
- Planner Top-K Schema 加载、标准 MCP OAuth 用户身份绑定、动态连接 OBO 代码路径、输出分页/引用、结构化错误和持久幂等/确认已落地代码；本地 MCP 授权端需用现有登录会话、隔离数据库和生产 Gate 验收。OBO 只有在目标上游确有可信授权服务时才做真实 Token Exchange 验收。
- 长任务的用户委托凭证使用独立密文表和原 JWT 到期时间，不进入任务 JSON 或图检查点；Redis 会话校验、事务内任务行锁与终态触发器共同限制可用期。隔离 PostgreSQL 跨进程用例、保存/刷新与终态更新并发用例，以及真实 Celery Worker 的撤销用例已通过；`TaskGraphExecutor.execute()` 执行期间撤销 Redis 会话后，MCP OBO 头解析会在出网前拒绝。外部 Token Exchange 仍需按具体上游另行验收。
- 业务域选择、公开路径、APISIX 路由和 Compose profile 已实现；当前源码的隔离 APISIX 运行 smoke 已验证默认及 knowledge/data/results 路径、Host 改写、401/403 和 11/5/5/1 工具目录。生产与生产验收固定使用 knowledge/data/results 三个独立服务；预检和发布工作流拒绝单体拓扑。4C8G 的真实资源峰值、OAuth 用户授权及预发/生产回滚仍需在目标环境实测，容量不足时先扩容或将 MCP 域服务部署到专用节点。
- OBO 取决于上游授权能力；不支持时需显式采用受限服务身份，不能假称用户委托。
- 逐域部署和工具数量必须根据现有真实能力编组，禁止为符合经验数量范围而制造工具。
