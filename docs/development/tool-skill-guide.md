# Agent、Skill、Tool、Workflow 与 MCP 开发规范

本文件是新增和修改这些运行资产的主要开发入口。实际接线以当前代码和声明文件为准；禁止照搬已过期文档中的旧注册步骤或代码模板。

## 职责边界

| 资产 | 责任 | 事实源或入口 |
| --- | --- | --- |
| Domain Agent / Domain Graph | 承载一个业务域的状态、路由和结果契约 | backend/domains/__init__.py、域内注册模块与图构建器 |
| Capability | 表达可路由、可调度的业务能力及其治理元数据 | backend/orchestration/router/capabilities.yaml |
| Skill | 组合业务规则并在 Runtime 中执行 Capability | backend/skills/、backend/skills/registry.py |
| Tool | 封装单一外部操作或原子动作 | backend/tools/、backend/tools/tool_registry.py |
| Workflow | 执行预定义的多步流程 | backend/orchestration/workflows/ |
| MCP | 暴露平台 Tool，并消费外部 MCP 数据源；MCP 仅作协议/传输适配 | mcp_servers/servers/、mcp_servers/protocol_app.py、backend/app/api/routes/mcp.py；外部客户端为 backend/infra/mcp_client.py |

依赖方向遵循现有分层。Tool 不承载跨业务流程；MCP 不复制 Tool 的业务实现；新增资产优先扩展现有注册和路由机制。

## 新增或修改流程

1. 先查找现有 Skill、Tool、Domain Graph、Workflow 与契约，确认没有重复能力。
2. Tool 保持原子职责，定义明确参数与结果，按现有方式注册；不要把 Tool 放在 Skill 目录，也不要从编排代码绕过 Tool 执行入口。
3. Skill 复用 BaseSkill 和当前能力执行适配器。修改参数、输出类型或 Capability 时，同步核对调用方和实际校验逻辑。
4. Capability 及其风险、操作、参数 Schema、确认策略与负责人维护在现有 manifest；`owner`（负责人团队）在 domains 与 capabilities 每条必填，缺失或空白启动即炸（manifest fail-fast），经 `/capabilities` 与管理端 /skills 页「负责人」列对账展示。派生注册表和 lock 文件通过仓库生成器更新。
5. Workflow 复用现有 workflow registry；Domain Graph 使用现有 Domain Registry 并遵守 Router 预过滤接线；不要在主图 builder 手写自动发现节点。
6. 平台 MCP Server 在 `mcp_servers/servers/` 实现并由 register_all() 登记，启动入口见 `backend/app/server.py`；参数 Schema 从 Tool 派生，适配器见 `mcp_servers/schema_adapter.py`。部署域由 `MCP_SERVER_DOMAIN` 选择（`knowledge`、`data`、`results`），默认 `all` 仅用于兼容集成部署；Server 工具总数不得超过 15，不复制 REST Endpoint 或制造占位工具。域服务分别校验独立 OAuth scope（默认 `mcp:knowledge`、`mcp:data`、`mcp:results`），运行时和生产预检均拒绝全域 `mcp:tools` 与其他域 scope；细粒度 scope 可按域配置。兼容 `all` 入口必须显式要求全域 `mcp:tools`，启动时拒绝更窄的 scope 配置，避免令牌 scope 看似受限却可调用完整工具面。内部 Tool/Skill 不会因已注册就自动对外公开：新增 MCP 暴露前必须核实负责人、商业使用许可、域级 OAuth scope、产品/租户授权、Provider 配置和输出边界；写操作还必须通过 MCP 边界的确认、审批与持久幂等验收。外部 MCP 消费走 `backend/infra/mcp_client.py`。两条通路都复用既有 Tool、鉴权和错误契约，不创建第二套 Tool 注册表。
7. 为新增或变化的失败、拒绝、降级和输出行为添加针对性断言，选择范围见 testing-guide.md。

### MCP 工具 Schema 与描述

- MCP `tools/list` 暴露的 `inputSchema` 必须保留源 JSON Schema 的约束，包括枚举、数值/长度范围、正则、数组项和嵌套对象；不能只复制类型、必填和默认值。
- 服务端注册时校验 Schema 本身；`tools/call` 用同一 Schema 校验原始参数。发现面和执行面不得各自维护参数规则。
- 外部 MCP `tools/list` 必须跟随标准 cursor 读完目录；重复游标、重复工具名、超过 255 字符的工具名或超过 500 个工具/2 MiB 总元数据时，整次发现失败，不得用部分列表更新注册表。单个输入/输出 Schema 上限 8 KiB、嵌套深度 16、节点 2048；超过限制在写入快照前拒绝。上游描述最多 16,384 字符，数据库审核快照和模型可见描述最多保存/暴露 500 字符，漂移指纹仍基于完整上游描述。
- 描述按“动作 + 对象 + 适用场景 + 不适用边界”写；业务 SOP 留在 Skill，工具描述不放整篇流程，也不照搬 REST 路径。
- knowledge/data 业务 Server 各有 5 个真实工具。增加 RAG 原文检索时必须复用 RAG 授权与审核可见性，并把原文作为不可信资料、限制片段长度；增加 SQL 辅助工具时必须复用 `SQLPolicyGuard` 当前可见表/列范围，预检只能校验不得执行或回传改写 SQL/绑定参数。`results.get_result_page` 是跨域基础能力，不拆成多个分页工具，也不复制到业务域凑数。
- 参数错误返回稳定错误码和不含用户输入值的修正提示。Schema 改动要覆盖 `tools/list` 与无效调用两类断言。
- Planner、计划复核和运行中计划修订的授权能力超过 20 个时，先展示名称/短描述，只为 Router Top-K 加载完整 Schema；复核/修订额外保留当前计划已使用的工具。候选始终与授权可见集求交集，阈值以内保留完整 Schema 行为；没有授权 Router 候选时不回退到全量 Schema。

### MCP 输出分页与完整性

- 行式/列表结果每页最多 20 项；服务端按整份结果选择一个能保证所有页面都低于响应上限的固定 `page_size`，首屏返回实际页大小，后续页必须传回同一个值。页码偏移不能按当前页结果临时改变。
- 分页保留字段原值，不得只截短长字段后将其当成完整成功结果。单条记录经降页后仍超过 16 KiB 时，返回 `result_item_too_large` 和缩小查询字段/拆分内容的建议；完整结果不会作为超限页面输出。
- 对分页验收要遍历全部页，检查行顺序、无重复、无遗漏、字段值完整，以及单条超限时错误可操作；仅检查首屏条数不足以证明结果完整。
- 外部 MCP 每次 tools/call 的解压后 HTTP 响应默认最多 8 MiB（`MCP_UPSTREAM_MAX_RESPONSE_BYTES` 可设为 1 KiB–64 MiB）；目录发现每个响应页最多 3 MiB，累计元数据仍最多 2 MiB。超限在 JSON/Schema 解析前中止读取；写调用按结果未知处理并禁止盲目重试。
- HTTP API 动态工具也使用 `MCP_UPSTREAM_MAX_RESPONSE_BYTES`，在流式读取时按解压后字节计数；超限写响应转为结果未知。调用日志和连接错误不得包含渲染后的 URL 或异常原文，因为路径和查询参数可能带有用户数据。

企业级统一治理和迁移目标见 [ADR-0016：企业级 MCP 统一接入、治理与业务域部署](../architecture/adr/0016-enterprise-mcp-unified-governance.md)。实施进度、三张设计图逐条验收映射和停止条件见 [MCP 全量治理改造任务](../tasks/mcp-enterprise-governance/TASK.md)。

## 动态 MCP 工具（MCP 能力中心）

外部 MCP Server 的接入走**配置级集成**（ADR-0011），不改代码、不重新部署：

- 连接、凭据引用、工具快照、审核状态与产品授权的事实源是数据库
  （迁移 114 的 `ai.mcp_*` 表）；进程内快照每 15s 轮询刷新（与 LLM
  registry 同契约），管理端写操作后本进程立即生效。
- 撤权/停用/漂移的时效：写操作工具（operation != read）在出网前由
  `mcp_registry.store.verify_write_authorization()` 按事实源强一致复核，
  即时拦截（fail-closed）；读操作走快照，其他 worker 最迟 15s 收敛。
- 新发现的工具默认 `pending`（不可执行）；审核通过（approve 时落库治理
  配置与 ≥2 条路由示例）并授权给产品入口（agent / customer_service）
  后，才进入 `all_tool_specs()` 与 `effective_manifest()` 的合并视图，
  经唯一的 `mcp_dynamic_skill` 节点按既有 GovernanceRuntime 执行。
- 上游 Schema/描述变化 → `schema_changed=true`，工具立即退出运行时，
  重新审核后才恢复（审核写入带 content_hash CAS，发现并发改写时拒绝
  旧审核）；上游消失 → `retired`；停用连接/工具对写调用即时拦截。
- `capabilities.yaml` 只静态声明一次 `mcp` 粗域；**禁止**把动态工具逐个
  登记进 yaml 或环境变量。上游工具名/描述/Schema 全部是不可信输入，
  进入 Planner prompt 的描述由审核者确认并截断。
- MCP 工具名、描述、参数 Schema、示例和工具结果进入 LLM 前均按不可信数据处理。Planner、Critique、Router、工具选择器、计划修订和 Reporter 由代码在可发布 Prompt 后追加固定安全边界；普通 Prompt 数据库发布不能移除。改动边界时同步维护 `backend/tests/test_mcp_prompt_policy.py`。
- 管理端入口：`/api/admin/mcp/*`（admin 门禁 + 幂等键 + SSRF 校验 +
  security_events 审计）；前端 `/mcp` 页面（连接 → 发现 → 审核 → 授权 →
  只读测试调用）。写操作工具不能通过测试调用裸测，必须走真实业务链的
  确认/审批/幂等机制。
- `/api/admin/mcp/tools/{id}/test-invoke` 只接受只读工具，继续复用
  GovernanceRuntime；通过执行前检查后会创建平台 Trace。工具结果（包括业务失败、
  治理拒绝和部分降级）以 `tool_status` 与 `trace_id` 一起返回；意外执行异常保留
  HTTP 500，并在安全错误详情中返回 `trace_id`。执行阶段事件只记录尝试序号、
  状态、错误码和退避等白名单字段；测试请求参数及原始异常文本不写入此 Trace。
  Trace 的重试、备用路径和降级原因与最终结果关联在同一 Trace 下。管理端失败
  反馈按错误码给出下一步，并跳转现有 Trace 详情；原始返回默认折叠。Trace
  仍按现有 Trace 资源授权和脱敏规则访问。
- 远程用户调用可配置 `oauth_on_behalf_of`：短期平台 access token 需经签名、用户和租户比对后，按请求 Trace 暂存；连接必须登记明确的最小 `scope`，执行时按 [RFC 8693](https://www.rfc-editor.org/rfc/rfc8693.html) Token Exchange 向审核配置的 IdP 换取指定 `audience` / `scope` 的短期上游 token。响应必须声明 `issued_token_type=access_token`、Bearer 和不超过 1 小时的期限；Bearer token 按 [RFC 6750](https://www.rfc-editor.org/rfc/rfc6750.html) 格式校验；若返回实际 scope，只接受其不宽于申请值。IdP 必须信任平台 access token 的签发方；没有可信用户 token、客户端密钥或有效交换响应时 fail-closed。客户端密钥仍加密存于凭据分表，令牌不进入图状态、Prompt、日志或 Trace。Agent 长任务跨 Worker 执行时，平台令牌会额外保存在独立密文表中，仅绑定任务、用户和租户，最长保留到原 JWT 到期（最多 30 分钟）；凭证写入和刷新先锁定任务行，与状态迁移串行化；Worker 读取和每次 OBO 调用前均校验 JWT 与 Redis 会话。终态触发器立即清除密文，未终态但过期的密文由 maintenance 每 5 分钟清理；不保存 refresh token。到期或登出后拒绝委托；任务所有者恢复暂停/等待任务时可用新的有效登录令牌更新凭证，若状态发生竞争返回 409 并提示刷新后重试。不能执行 OBO 的上游继续使用权限受限的静态服务凭据，并在目录中标明服务主体。
- OBO 连接的 token endpoint 与业务 MCP endpoint 都受出站白名单、DNS/IP SSRF 校验；生产/预发白名单使用精确 Host，开发/测试可用后缀通配；后台健康巡检不使用共享身份探测 OBO 连接。管理端“测试/发现”由当前管理员用户令牌执行委托。
- staging/production 中，任何携带静态 Bearer 或 OBO 令牌的 MCP/HTTP API 上游连接都必须使用 HTTPS；连接创建、更新、测试/发现和运行时出站均会校验。旧配置也会在运行时 fail-closed。开发/测试环境允许本地 HTTP 联调，但不能把该配置带入部署环境。
- 标准 MCP 默认兼容入口为 `/mcp`；可扩容环境按域使用 `/mcp/domains/knowledge`、`/mcp/domains/data`、`/mcp/domains/results`，APISIX 会将域路由改写到服务内部 `/mcp`。域服务的 `MCP_OAUTH_RESOURCE_URL` 必须与域路径匹配，Host 白名单需包含 APISIX 发给对应服务的内部 Host；部署步骤见 [分域 MCP 部署说明](../../部署/prod-4c8g/README.md#mcp-按业务域部署)。
- 标准 MCP OAuth `tools/call` 按已验证租户通过认证控制面 `auth-redis`（noeviction）限流；生产 Redis 不可用时拒绝调用。调用审计记录 actor/tenant/client/domain/tool、Schema 指纹、风险/审批、结果尺寸、耗时和 trace ID，不写参数/结果正文。运维与发布验收见[标准 MCP Server 运维说明](../operations/mcp-server-governance.md)。

### MCP 出站 DNS 固定

第一方 MCP 客户端（动态与静态）、HTTP API、OBO Token Exchange、工具发现和连接探活
在真正出站前都要重新解析并检查全部 A/AAAA 地址，然后通过固定目标
HTTPX Transport 连接到这组 IP；请求 URL 仍保留原域名，因此 TLS 证书校验、SNI
和 HTTP Host 不变。禁止在校验后只把 URL 交给会再次解析域名的普通客户端，
也禁止自动跟随重定向。固定传输层会再检查拨号 IP；只有连接审核范围明确为
`network_scope=private` 时才接受 RFC1918 IPv4（10/8、172.16/12、192.168/16）和
IPv6 ULA（fc00::/7）；环回、链路本地、组播、未指定、保留和云元数据地址仍拒绝。
不要只在 URL 守卫处检查一次后，假设下游传输会替调用方保留这项策略。固定传输适配依赖锁定版本 `httpx==0.28.1` 与
`httpcore==1.0.9`；升级任一项要运行 `test_mcp_pinned_transport.py` 并检查
`requirements-lock.txt` 与镜像依赖是否一致。其他出站调用仅使用
`assert_url_allowed()` 时仍有 DNS 校验与连接间隔，不能宣称已完成 IP 固定。

## 域清单协议（domain capability inventory，G5）

域图域（customer_service / travel / 未来新域）对外提供**意图级能力目录**的统一形状，
供运营视图与治理对账消费；主图不走本协议——主图 capability 清单即主图目录
（`GET /capabilities`，B13 形状），两者映射为「主图条目 = capability，域条目 = 意图」。

约定（新域照抄，禁止私搭平行形状）：

- 端点：`GET /<domain>/capabilities/inventory?range=today|d7|d30`，全部只读。
- 响应形状：`{domain, range, total, stats_available, intents:[{intent,
  description, stats:{calls, handoff_rate, unresolved}}], totals?}`；
  `range` 非法值回退 `d7`（静态清单无窗口语义时可整段降级）。
- **意图清单与描述是代码唯一事实源**：与意图枚举/路由定义同文件声明
  （参照 `backend/travel/core/intent.py::INTENT_DESCRIPTIONS`），禁止
  端点内手写第二份清单或从前端透传。
- **权限**：跨坐席运营视图 ≥ supervisor 口径（cs 域为 supervisor-only，
  `AgentContext.is_supervisor` 判定；无运营角色的域对齐该域 REST 只读
  身份闸）；租户闸必须收口——统计 join 不得跨租户。
- **统计诚实降级**：域无数据面（无意图打点/dashboard）时
  `stats_available: false` + `stats_note` 说明，`calls=0 / handoff_rate=null /
  unresolved=0`——不伪造数值、不假装有统计。补齐数据面后翻正
  `stats_available` 并保持形状不变（契约只追加）。
- 参照实现：cs 域 `backend/app/api/routes/cs_inventory.py`（运行时统计，
  G4）、travel 域 `backend/app/api/routes/travel_inventory.py`（静态清单 +
  降级标注，G5）；管理端 `/capability-inventory` 页消费。

## Tool 与 Skill 输出契约及大结果落盘解耦

每个 Skill 都要显式声明 `text` 或 `structured` 输出类型，并与其实际 Tool 结果保持一致：

- `text` 用于 Markdown/纯文本结果，直接作为模型可读内容传递，不包装成 JSON。
- `structured` 用于程序消费的 JSON 结果。成功封套为 `{"status":"success","data":...}`，失败封套为 `{"status":"failed","error":...}`。
- **大结果受控落盘解耦（决策 #25，迁移 122 `ai.task_result_refs`）**：在多步复杂任务或长时间后台作业中，Skill 输出在 `BaseSkill` 边界序列化后若超过阈值（默认 >8KB），整包 Payload 自动落盘至 `ai.task_result_refs` 表，`step_results` 与 LLM 上下文中仅保留轻量引用对象（`ref_id + 摘要 + 行数 + schema 概要`）；真实数据仅在下游步骤参数注入等受控解引用点按租户校验取出，过期由 `cleanup_expired()` 兜底清理，彻底防止大体积 JSON 打爆大模型上下文或 Celery 状态。
- **工具语义契约与发现治理（迁移 118–121）**：系统已将工具语义契约（`tool_semantic_contracts`）、动态发现策略（`tool_discovery_policies`）、失败分析归因（`tool_failure_analyses`）以及 MCP 实例探活与健康监控（`mcp_health_monitors`）全量纳入数据库持久化治理，支持在出网执行前对写操作进行强一致复验拦截。
- Skill/Workflow 边界负责解包和失败判定。成功只向 Reporter 传业务数据；失败必须保留失败语义，不能作为成功内容展示。

封套解析统一使用 `backend/shared/tool_envelope.py`；Skill 与 Workflow 的边界分别见 `backend/skills/base.py`、`backend/orchestration/workflow/skill_adapter.py`。契约守卫见 `backend/tests/skills/test_output_type_declarations.py` 和 `backend/tests/skills/test_tool_contract_boundary.py`。

## Tool Governance 与副作用

生产 Tool 执行必须经过当前 Governance Runtime 与安全执行器。Schema 校验、Capability/Domain 适用范围、请求预算、限流/熔断、去重以及用户确认由现有治理链负责；不得通过直接调用函数、模型输出或 MCP 路径绕过。

涉及写操作时，遵循当前操作预览、确认/审批和幂等契约。用户、租户和操作者身份只取自服务端验证后的请求上下文。任何 Tool 不得把授权、审批或副作用保护交给模型自行判断。

动态 MCP 写工具按审核后的 `operation_by` 解析实际动作；只读基础操作带有
`action.enum` 时，映射必须完整覆盖全部枚举值；运行时遇到未映射动作会按写操作
处理，不能回退成只读。再按 `risk_by` 与
`confirmation_by` 做风险和确认判断。每个实际写动作必须带可信请求上下文中的
`Idempotency-Key`，并经 `run_idempotent_side_effect()` 写入现有 PostgreSQL
幂等账本。账本和上游收到的是由可信请求键、capability、实际操作及参数稳定派生的
调用键；相同调用重放复用该键，同请求的不同参数使用不同键。若上游声明了
`idempotency_key` 参数，适配层会把派生键作为系统参数注入，模型传入的同名值不可信。
MCP/HTTP 上游在请求发出后超时、返回不确定错误或
非 2xx 响应时，写操作以 `SideEffectOutcomeUnknown` 收口并禁止同 key 盲重放。
动态写工具不使用进程内成功去重缓存。未知结果的核对和裁决按
[幂等运行手册](../operations/idempotency-runbook.md)执行。

所有写操作都要求幂等键并禁用自动重试；是否需要用户确认按 `ToolSpec` 风险与确认策略执行。R2/R3、高危、不可逆、外发、配置及计费动作必须进入 HITL；审核登记为低风险的普通写操作可直接执行。动态 MCP 缺失或不匹配的 action 按 R3 写操作处理，不能回退成只读。确认预览绑定用户、租户、参数指纹和 `ToolSpec.version`，保存在 `ai.tool_approval_requests`，10 分钟有效且只能消费一次。客户端先展示预览，再调用用户确认 API，最后以同一用户和原参数重试。确认 API、请求字段和失败行为见[写操作确认协议](../contracts/tool-confirmation-protocol.md)；持久存储不可用时拒绝高风险写操作。

## 数据、模型与错误处理

- 数据访问执行资源级授权和租户隔离；SQL 查询遵循 SQL 域安全规范。
- Prompt 发布版本、模型调用和 Token/成本归因使用现有统一链路。
- 外部系统超时、拒绝、空结果和部分成功按既有 Tool/业务契约表达，不伪造成功、不静默吞错。
- MCP 边界用稳定错误码、可安全显示的原因、重试标记、下一步和 trace_id；未分类内部故障必须返回 `internal_error` 且禁止自动重试，不暴露异常类型或原始消息。没有上游 Trace 的旧 `/api/mcp/call` 仅以关联 ID 定位 MCP 错误日志，不把它表述成完整下游 Trace。
- 日志、Trace 与返回内容遵循敏感数据保护规则。

## 验证入口

先读 backend/tests/ 中最接近的现行测试，再选择单元、契约、接口或必要集成测试。共享注册或治理变化应覆盖其主要调用方。文档中的路径和命令如与代码不符，应以实现为准并同步修订本文件。

## 新增能力的失败与降级定义（必填）

在开始实现或修改 Tool / Skill / MCP Adapter 前，先明确下表并保留在对应实现、配置或任务验收中；不需新增第二份 Manifest：

| 项目 | 开发者必须回答 |
| --- | --- |
| 能力与操作 | 复用哪个 Capability/Registry？这是只读还是有副作用？ |
| 请求鉴权 | 租户/用户/资源级范围从哪里解析？读写均有服务端限制吗？ |
| 成功依据 | HTTP 成功之外，哪一个业务字段、Schema、证据表明真正成功？ |
| 失败类型 | 连接、超时、429/5xx、401/403、业务 failed、empty、partial 分别怎样处理？ |
| 超时/重试 | 复用 ToolPolicy、Deadline、Retry；写操作是否禁止盲重试？ |
| 用户约束 | 哪些情况下 REQUIRED，哪些情况下 IMPORTANT/OPTIONAL？ |
| Fallback | 替代来源/缓存/跳过的前提是什么？如何告知来源与时效？ |
| 终态与回显 | Reporter、SSE、前端怎样区分成功/降级/BLOCKED/FAILED？ |
| 可观测与验收 | Tool status、业务 error_code、trace、指标和测试证据在哪里？ |

执行顺序：**路由候选与合法性 → 授权/确认/幂等 → Tool Runtime 调用 → 传输与业务输出校验 → 域内 Failure Policy → Reporter/API/SSE**。不允许让 LLM 直接解释 HTML 502 页、把 `{"status":"failed"}` 看成检索证据，或让 MCP Server 自建绕过治理的重试与凭据路径。细节以 [统一失败规范](../architecture/failure-degradation.md) 为准；写操作异常的人工处置见 [幂等运行手册](../operations/idempotency-runbook.md)。

合并前至少覆盖成功、业务失败（含 HTTP 200 + failed）、无结果、权限拒绝、Tool 超时、动态硬依赖和（有副作用时）未知效果，按 [测试策略](testing-guide.md) 选择必要 T1/T2；无真实 Provider 不能将真实链路标记为已验收。

## Governance 闸门和版本一致性验收补充

**声明权威**是 `backend/orchestration/router/capabilities.yaml`；派生校验/执行分工在 `backend/core/tool_governance/registry.py`、`guard.py`、`result_validator.py` 与 `backend/core/tool_runtime/`。Tool Registry（静态定义/查重）与 Capability Registry（可路由能力）是不同职责，不可为“统一名称”合并。

- 注册新 Tool/Capability 时核查候选路由、Schema、operation、risk_level、confirmation_policy、rate limit、预算、超时、熔断、幂等与领域约束；禁止独立 MCP Server 重做且绕过这些门禁。
- 调用前的身份/资源/租户授权与用户确认均由服务端执行。写操作的批准请求、实际执行参数 fingerprint、idempotency key、未知结果查询须能闭环；失去治理服务不允许用更宽的备用路径继续写。
- `ToolLifecycle` 的 `BLOCKED/CLARIFICATION_REQUIRED/PENDING_CONFIRMATION/PENDING_APPROVAL/READY/EXECUTING/SUCCEEDED/EMPTY/DEGRADED/FAILED/TIMEOUT` 与 `ToolStatus` 并非同一枚举；业务完成仍取决于 Domain Failure Policy。
- **失败结果**：`result_validator.py` 的合法封套 `success/empty/degraded/failed` 不应被二次封装误判；详见 [失败规范](../architecture/failure-degradation.md)。
- 审批和调度要能用 Trace 查看 `capability、tool_spec/version、operation、risk、confirm/approval、执行状态、业务状态、fallback/retries`（字段以现有实现为准）；未经权限审查不得将原始参数或密钥写入 Trace。

新/改 Tool 需按既有测试补 `候选内/候选外、Schema 非法、401/403、两种用户依赖强度、HTTP 200+failed、degraded、批准后参数篡改、重复写/超时未知、MCP 边界`。仅在项目实际接入的执行通路测试；未测真实 Provider 与外部 MCP 应写 NOT VERIFIED。指标和告警见 [Grafana 规范](../observability/grafana-guide.md)。
