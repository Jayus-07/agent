# 标准 MCP Server 运维说明

## 部署入口

- 兼容入口 `https://<gateway>/mcp` 由 `mcp-service` 提供，`MCP_SERVER_DOMAIN=all`。
- 按域入口分别为 `/mcp/domains/knowledge`、`/mcp/domains/data`、`/mcp/domains/results`。Compose 的 `mcp-domains` profile 启动域服务；APISIX 把每个 MCP 请求改写为上游 `/mcp`，OAuth 资源元数据仍使用对应公开域路径。
- 每个域的 `MCP_OAUTH_RESOURCE_URL` 必须与 `MCP_SERVER_DOMAIN` 匹配。Host 白名单必须包含 APISIX 设置的域容器 Host。域服务只在 Docker 内网监听，不能发布宿主端口。
- APISIX 的 MCP `proxy-rewrite` 必须用顶层 `host` 字段设置上游 Host；`headers.set.Host` 不支持改写 Host。`backend/tests/api/test_apisix_b4_direct_routes.py` 固定检查默认入口、分域入口和 OAuth 元数据路由的 Host 目标。
- 默认及 knowledge/data/results 四个 MCP 调用入口都在 APISIX 限制请求体为 1 MiB，超限请求在转发到协议服务前拒绝。协议审计会解析 JSON-RPC 请求体，因此此限制用于控制鉴权前的内存占用；更大的业务输入应通过受控引用或拆分请求传递。对应配置由 `backend/tests/api/test_apisix_b4_direct_routes.py` 守卫。
- 生产和生产验收固定使用 `mcp-domains`：knowledge、data、results 三个独立服务。兼容 `/mcp` 仅用于本地联调或受控迁移回退；生产预检会拒绝只启用兼容拓扑的环境。4C8G 上线前必须按真实负载测峰值并确认宿主余量；容量不足时扩容或把域服务放到专用节点，不能把单体入口记为图片设计验收通过。
- 生产环境必须设置 `TOOL_APPROVAL_MODE=required`，禁止用 `auto` 跳过写操作确认/审批；生产预检会在启动服务前拒绝该配置，应用启动校验继续作为第二道门。
- 2026-12-02 使用当前 MCP 源码与 APISIX 3.13.0 做了隔离网络运行验收：默认入口及 knowledge/data/results 三域都完成 MCP initialize 和 tools/list，工具数为 11/5/5/1；匿名请求返回 401，不允许的 Origin 返回 403。该 smoke 没有连接数据库、Redis、Provider 或外网，也没有调用业务工具；它证明路由和协议边界可运行，不代表 OAuth 用户授权、租户限流或生产就绪。
- 当前真实工具目录：knowledge 5 个、data 5 个、results 1 个。knowledge/data 已达到图片建议的 5–15 个业务工具范围；results 是通用结果引用基础服务，保留一个分页读取工具，不按动作拆分或复制进每个业务域。新增工具必须显式标注 action/risk/approval；标准 MCP 静态服务只接受 R0/R1 只读工具。所有写操作须带幂等键并禁用自动重试；高风险写操作进入确认/审批链，审核登记为低风险的普通写操作可直接执行。缺失或不匹配的动态 action 按高风险处理。

## 动态连接健康巡检

- Agent API 启动时默认开启动态 MCP 连接健康巡检。`.env.example` 中的
  `MCP_HEALTH_MONITOR=0` 可关闭巡检；默认每 `MCP_HEALTH_SCAN_INTERVAL_S=60`
  秒扫描一次，单连接基础探活周期为 `MCP_HEALTH_PROBE_INTERVAL_S=300` 秒。
- 探活失败后按连续失败次数指数退避，最长为基础周期的 16 倍；探活成功会恢复
  连接状态并清零失败次数。巡检不修改连接的 `enabled` 管理开关，不自动发现或
  重审工具；OBO 连接不由后台机器身份探活。健康事件保留 7 天。
- 探活仍受当前动态 MCP 出站 Host 白名单、DNS/SSRF 和固定拨号地址校验约束。
  巡检异常不会阻塞 Agent API 启动；持续失败时通过 MCP 管理端的连接健康总览和
  事件时间线排查。环境变量默认值与行为见 `backend/infra/mcp_registry/health.py`
  和 `backend/app/server.py`。

## 工具目录与描述

- 图片建议单个业务 Server 控制在 5–15 个工具。knowledge 的 5 个工具为问答、来源检索、知识库目录、文档目录和统计；data 的 5 个工具为自然语言查询、可见表目录、表结构说明、范例查询和只读 SQL 预检。目录通过 `backend/tests/test_mcp_server_domains.py` 守卫下限与 15 个上限，并由 `backend/tests/test_mcp_business_tools.py` 验证授权过滤、敏感字段边界、只读预检和有界输出。
- results 是通用结果引用基础服务，不属于业务工具目录；保留一个 `get_result_page`，避免拆分页动作或复制到每个业务 Server。静态路由中的 travel 5 项是平台内部 Router/Skill 能力，不是对外 MCP 工具。旅行产品当前没有跨团队或远程 Host 消费场景，所以按 MCP 与 Skill 分工留在内部；域 allowlist 拒绝 `MCP_SERVER_DOMAIN=travel`。只有未来确认外部接入场景，并完成独立 OAuth scope、产品/租户授权、供应商许可、输出边界及报价写操作确认/幂等后，才评审新增旅游 MCP 域。12306 上游标注非官方且不商用，不得进入企业生产目录。
- RAG 来源检索最多返回 10 个去重文档来源，每段最多 1200 字并标记是否截断；目录和文档列表每页最多 20 条，知识库 ID 必须同时属于当前授权范围。来源检索受 `mcp:knowledge` 域 scope 和 RAG 用户/租户/文档授权约束；片段字段标为 `untrusted_snippet`，调用方必须视为不可信资料。
- SQL 表结构来自白名单 Schema，敏感列在 `get_browse_columns()` 中过滤；查询范例按可见表筛选并逐条通过 `SQLPolicyGuard`，预检只返回授权表、行数上限和是否应用行范围，不返回改写 SQL、参数或业务数据。
- 每个静态工具描述要说清动作和对象、适用场景、相邻能力边界；参数范围放在 JSON Schema。`backend/tests/test_mcp_server_domains.py` 对当前目录数量、描述长度/用途/边界和写工具注册拒绝做守卫，避免目录扩展时退化为只有工具名称的描述或绕过只读门。
- 标准 MCP 的 8091 端口仅在 Docker 网络内 `expose`，Compose 不发布 `ports`；外部客户端通过 APISIX 的 9080 入口进入。`backend/tests/api/test_apisix_b4_direct_routes.py` 同时守卫默认单体和分域服务不能绕过网关；改 Compose 发布方式前需同步更新这一安全边界及验收。
- 行式/列表结果默认请求每页 20 项，服务端根据整份结果计算一个所有页面通用的实际 `page_size`，并为结果引用元数据统一预留 4 KiB；省略后续页的 `page_size` 时页宽仍与首屏一致，显式指定时必须沿用首屏实际值。字段原值不会静默裁短；单行仍超过 16 KiB 时返回 `result_item_too_large`，应缩小查询字段或拆分超长内容后重新查询。验收要遍历完整结果并核对无重复、无遗漏和值完整。
- 外部动态 MCP `tools/call` 的响应流在 SDK 解析前限制解压后字节数，默认 8 MiB；通过 `MCP_UPSTREAM_MAX_RESPONSE_BYTES` 调整，允许范围 1 KiB–64 MiB。没有 `Content-Length` 或上游启用压缩时仍在流读取中计数。`tools/list` 每页响应最多 3 MiB，规范化后的完整目录另限 2 MiB。超限读操作返回受控错误；写请求已出网时按未知结果核对，不自动重试。
- HTTP API 动态工具共享同一响应上限，在读响应时流式计数；已声明的 `Content-Length` 超限会在读取正文前拒绝。超限读操作提示分页或裁剪，超限写操作按结果未知处理。该适配器的日志与错误只记录方法、状态、字节数和耗时，不记录完整 URL、路径参数或异常原文。
- 外部工具发现会按标准 cursor 完整读取目录；重复游标、重复工具名、超过 255 字符的工具名、超过 500 个工具或 2 MiB 累计元数据时整次失败，不使用部分目录变更注册表。每个输入/输出 Schema 不超过 8 KiB、16 层和 2048 个节点；超限 Schema 在快照写入前拒绝。上游描述最多 16,384 字符，审核快照和模型可见描述最多 500 字符；漂移指纹仍覆盖完整上游描述。
- 对外静态 MCP 目前只开放 R0/R1 只读工具，启动注册会 fail-closed 拒绝写工具。动态外部 MCP 调入平台时已有持久幂等、用户确认和审批链；在标准 MCP Server 接入同一 prepare/confirm/幂等执行路径前，不要把内部写工具加进公开目录。

## 身份与限流

- 生产/预发由 Agent Platform 本地 OAuth 授权服务签发令牌，复用现有账号登录会话，不依赖项目外的统一登录系统。登录成功后浏览器必须整页返回 OAuth 授权端点，继续完成用户同意和授权码交换。授权端点及登录页跳转 URL 中的查询参数（含 `state` 与 PKCE 校验串）在应用日志和 APISIX 网关日志中脱敏；登录目标固定为本项目 `/login`。introspection 响应必须包含与配置 issuer 完全匹配的 `iss`；缺失或不匹配都拒绝。继续检查 audience、短期有效期、scope、用户和租户 claim；用户租户变化、强制改密或原会话失效后，旧令牌立即失效。身份由服务端绑定，不能取自工具参数或自报请求头。
- MCP OAuth introspection 默认使用系统 TLS 信任。隔离测试可通过 `MCP_OAUTH_CA_BUNDLE` 指定 MCP 容器内可读的绝对 CA 文件；未设置时默认不变。指定后 TLS 只信任该 CA bundle，HTTPX 仍禁用环境代理与重定向，因此文件必须能验证目标 IdP 的完整证书链。不要把测试 CA 安装到主机全局信任或用于正式 IdP。
- 域服务分别通过 `MCP_OAUTH_REQUIRED_SCOPES_KNOWLEDGE`、`_DATA`、`_RESULTS` 配置 scope，默认是 `mcp:knowledge`、`mcp:data`、`mcp:results`；分域令牌若同时含本域与全域 `mcp:tools`，或带另一个 MCP 域的基础 scope/子 scope，运行时都会拒绝；生产预检也会拦截对应配置错误。兼容 `all` 入口使用通用 `MCP_OAUTH_REQUIRED_SCOPES`，必须显式包含 `mcp:tools`；缺失时启动失败，不能配置成更窄 scope 后仍暴露全量工具。该入口仅用于本地或受控回退，生产必须接入分域入口。缺少域 scope 时使用该域默认值或启动失败。
- 动态 MCP 的 OBO 连接仅在上游授权服务信任平台签发方并支持 Token Exchange 时启用；必须显式配置最小 scope，RFC 8693 交换响应要声明 access-token 类型与 Bearer，期限不超过 1 小时。上游若返回实际 scope，平台只接受不宽于申请值的结果；配置或响应不合规时拒绝出站调用。否则使用已审核的受限服务凭据，并标明服务身份。
- Agent 长任务跨 Worker 时，平台 access token 单独密文存入 `task_delegated_credentials`，只允许状态为 PENDING 的 `agent_chat_long` 任务写入，并绑定 task/user/tenant；错误用户、租户或任务类型的写入会被拒绝。写入或刷新前先锁定任务行，与状态迁移串行化，避免终态触发器先执行而遗漏尚未提交的凭证。凭证保留到原 JWT 的 `exp`（最长 30 分钟），不写入任务输入或图检查点。Worker 读取和每次 OBO 出站前检查签名、用户、租户、有效期及 Redis 会话闸；Redis 不可用、令牌过期或会话已撤销时不委托。SUCCESS/FAILED/CANCELLED 三种终态都由数据库触发器即时清理密文；`tasks.delegated_credential_cleanup` 每 5 分钟在 maintenance 队列清除仍未到终态的过期密文。不保存 refresh token。暂停/等待任务过期后，任务所有者可带新登录令牌恢复并更新凭证；若任务状态在更新凭证时发生竞争，接口返回 409，客户端刷新状态后再操作；终态任务需要新建。
- `backend/tests/test_mcp_worker_revocation.py` 启动真实 Celery Worker 和 `TaskGraphExecutor.execute()`：任务读取委托密文后撤销 Auth Redis 会话，再验证 OBO 头解析在 Token Exchange 前拒绝。CI 使用临时 Redis 的独立 DB 12–15；本机只允许本任务临时 Redis 6382/DB 0–3，不得指向共享开发 Redis。该测试不访问真实上游 OAuth 服务或生产环境。
- `task_service` 连接池使用 `autocommit=True`；写入和刷新委托凭证时，必须把任务行 `FOR UPDATE` 与后续 INSERT/UPDATE 放在同一个显式事务内，否则锁会在单条 SELECT 结束时释放。`backend/tests/test_mcp_task_delegation.py::test_terminal_transition_cannot_leave_task_delegated_credential` 在隔离 PostgreSQL 中并发取消任务并确认更新等待行锁、终态触发器最终删除密文；CI 通过 `rag_smoke` 运行该用例。
- 每个 OAuth `tools/call` 按租户共享滑动窗口计数，默认 300 次/60 秒，配置项为 `MCP_TENANT_RATE_LIMIT_REQUESTS` 与 `MCP_TENANT_RATE_LIMIT_WINDOW_SECONDS`。窗口计数使用认证控制面 `auth-redis`（noeviction），按租户标识哈希分键，因此跨域服务和 worker 共用一个限额；窗口时间由 Redis `TIME` 在原子脚本内生成，不依赖各 Worker 的系统时钟。
- staging/production 的 MCP 服务必须能访问 `auth-redis`；Redis 不可用时工具调用 fail-closed 并返回可重试错误。APISIX 的 600 次/分钟 IP 限制是外层反滥用保护，不能替代租户限流。

## 动态 MCP 出站地址固定

- staging/production 的静态 Bearer 与 OBO 上游连接必须使用 HTTPS，避免在传输中暴露密钥或访问令牌。管理入口创建/更新/测试/发现会拒绝明文目标，动态执行、工具发现、MCP 客户端和连接探活也会在发送凭据前再次拒绝；存量 HTTP 凭据连接需先改为 HTTPS 或停用。开发/测试环境的本地 HTTP 联调不改变生产门禁。

- 第一方 MCP 客户端（动态与静态）、HTTP API 适配、OBO Token Exchange、工具发现和健康探活
  每次出站都执行当前企业 Host 白名单与 DNS/SSRF 校验，再将通过校验的 IP
  固定到本次 TCP 连接。HTTP `Host`、TLS SNI 与证书校验仍按原域名执行；
  重定向不跟随，避免跳到未经校验的新目标。
- 该固定传输只覆盖上述 MCP HTTPX 链路。通用 `assert_url_allowed()` 仅验证
  DNS，不会固定实际连接；Crawler/Playwright、模型 Provider 和其他出站模块
  必须继续遵守自己的网络守卫，生产出口还应使用防火墙或企业代理策略。
- 固定传输层会再次校验所有实际拨号 IP。只有经过审核明确登记为
  `network_scope=private` 的连接才能放行 RFC1918 IPv4（10/8、172.16/12、
  192.168/16）和 IPv6 ULA（fc00::/7）；环回、链路本地、组播、未指定、保留
  与云元数据地址仍拒绝。不得直接给传输工厂传未经 URL 守卫校验的地址列表
  来绕过范围判断。
- Transport 适配直接依赖 HTTPX/httpcore 的连接池后端，因此运行依赖固定为
  `httpx==0.28.1`、`httpcore==1.0.9`。升级版本前，先运行
  `backend/tests/test_mcp_pinned_transport.py`，确认实际连接不重新解析 Host、
  域名 Host 头保持不变、未授权 Host fail-closed，并同步锁文件与镜像依赖。
- `network_scope=private` 只允许经过审核明确登记的内网连接通过上述 RFC1918/ULA
  网段检查；特殊用途地址与云元数据地址始终拒绝。不要根据 DNS 返回结果自动
  切换网络范围。

## 审计与排查

- 每次工具调用会记录 actor、tenant、OAuth client、业务域、tool、Schema 指纹、operation、risk、审批策略、确认/幂等标识指纹、状态、错误码、输出条数/字节、调用深度、耗时和 trace ID。不会记录令牌、工具参数或结果正文。
- 标准 Streamable HTTP MCP `tools/call` 会用平台 TraceCollector 创建 Trace，并以同一 `X-Trace-ID` 关联工具审计日志。Trace 只保存注册工具名（未注册名称统一记为 `unregistered`）、状态、稳定错误码和已验证的 OAuth 用户/租户标签；不保存调用参数、返回正文或令牌。记录经现有 TraceWriter 异步写入，并遵循全局成功 Trace 采样策略；执行失败 Trace 按现有策略保留。`tools/list` / `initialize` 只记轻量访问审计，不创建工具执行 Trace。旧 `/api/mcp/call` 若请求没有活动 Trace，只会生成错误响应与错误日志共用的关联 ID，不能据此宣称 ID 已贯穿下游。
- 大结果因缺少可信身份、无法创建结果引用或引用存储故障而降级返回预览时，嵌套 `error.trace_id` 复用该 Streamable HTTP 请求的 `X-Trace-ID`，并与对应降级日志、工具审计日志一致；无 HTTP 请求 Trace 的内部调用使用安全关联号。分页输入或单条内容超限则作为 MCP 工具错误返回，并由协议边界补齐 trace ID。
- `rate_limited` 表示租户窗口到上限；等待建议来自最早计数项过期时间。`service_unavailable` 且限流错误表示共享 Redis 不可用，应检查 MCP 到 Redis 的网络、健康状态和凭据。
- `invalid_arguments` 对应 MCP Schema 约束；先按错误给出的参数位置修复，不要在工单或日志中复制敏感输入。
- `search_knowledge` 按 Tool Runtime 状态返回对应错误码和下一步：超时、暂不可用、限流、参数错误、无权限和处理失败不会被压成同一种 `tool_failed`。工具限流会提示等待窗口；本次调用预算用尽则提示不要重复当前请求并核对预算。部分降级但仍有结果时保留答案，并返回 `degraded: true` 与“不完整”提示；底层异常原文仍不进入响应或日志。
- 未分类的内部异常统一返回稳定 `internal_error`，不向客户端暴露 Python 异常类名或原始消息；这类结果标为不可自动重试，客户端应把 `trace_id` 交给管理员排查，避免未知副作用状态或重复成本。
- 动态 MCP 写操作的子幂等键由请求键、capability、operation 和参数派生；相同输入的重放复用持久账本记录，参数变化代表新操作。若前次结果未知，先用业务查询核实上游状态，再决定是否发起新的写操作；不能改参数后把它当作原操作重试。
- REST MCP 的工具超时只会停止等待，无法强制停止已运行的线程；因此响应使用 `timeout`、`retryable=false` 和 `trace_id`，先查询业务状态确认原调用结果，再决定后续动作。

## 审批存储故障与生产验收

- 用户确认、管理员批准/驳回和副作用放行都要求 PostgreSQL 持久审批存储。存储初始化或连接池/数据库连接失败时写操作 fail-closed；审批 API 返回 503，不得把进程内存中的临时记录显示为已持久批准。
- `get_store(require_durable=True)` 每次在降级状态下重试 PostgreSQL。连接恢复后会切回持久存储并清除降级标记；故障期间只存在于内存中的记录不会迁移，恢复后必须重新发起审批/确认。
- 生产验收必须在获批部署后执行，记录部署版本、迁移结果、Gate 13、各入口健康状态、OAuth/租户边界、限流与 Trace 证据。用专用测试身份和合成数据执行只读 canary；任何生产写 canary 都必须有单独批准的测试目标，验证确认、一次性执行和重放拒绝。没有安全测试目标时，将生产写路径标为未验收，不用真实业务数据代替。
- 预生产、隔离 PostgreSQL、Mock 本地授权服务/上游和本地配置校验只证明对应环境内的行为，不算生产验收；Gate 13 检查 Agent Platform 授权端发现与 MCP 入口拒绝，无效 Bearer 会实际触发 introspection，但不替代专用生产测试账号/租户的授权验证。

## 上下文 Token 基准

- 在仓库根目录运行 `python backend/evaluation/run_mcp_context_eval.py`。它读取固定工具候选集，默认比较 24、32、100 项目录，并在 `data/eval_reports/` 保存 JSON 报告；`--model <已登记模型>` 只选择本地 Token 计数策略，不会调用模型 Provider。
- 当前 Planner 授权目录为 16 项，低于 20 项搜索阈值；因此实际路径仍注入完整 Schema。离线基准记录每请求约 6,601 个估算 Token，Schema 节省率为 0%。不要把未来压力目录的结果当作当前线上节省。
- 压力目录由真实 Planner Schema 复制扩充，新增项明确标记为合成样本。Top‑3、固定候选数据集 v1.3（63 条）下，24/32/100 项完整 Schema 的估算节省率分别为 85.67% / 86.98% / 88.42%。未命中能力只向 Planner 显示第一句、最多 28 个字符；命中后才渲染完整描述、参数和示例。
- 固定候选快照的 Recall@1/2/3 都是 54/54（100%），另有 9 条 no‑match 用例不计入召回分母。候选名单是数据集预置的，不是在线 Router/Search 运行结果；它也没有验证 28 字摘要对真实模型选工具质量的影响。
- Token 计数器报告为 `custom-doubao-seed-2-0-mini` 的 calibrated 估算口径（`estimated=true`），不是 Provider 返回的真实 usage。要验收线上 Token 节省和选择质量，仍需在批准的评测环境用真实模型 usage 和未预置候选的固定问题集复测。
- 输出基准使用合成 1000 行记录，首屏返回 20 行与受控引用，估算从 226,599 降到 4,775 Token（97.89%）；50 页可无损重组回 1000 行。基准模拟了结果引用存储，没有连接 PostgreSQL，也不替代跨 Worker/重启持久化验收。

## 迁移与持久状态验证

- MCP 迁移必须登记在 `scripts/init_db.py` 的 `MIGRATION_TARGETS`：157（用户确认字段）归属 `agent_business`，158（OAuth OBO 配置）和 160（本地 MCP OAuth 授权服务）归属 `agent_memory`。任务运行时表由 `backend/tasks/schema.sql` 和 `task_service.ensure_schema()` 管理，其中包括短期委托凭证密文表及终态清理触发器。`backend/tests/mcp_registry/test_migration_registration.py` 会拒绝未登记的迁移。
- `backend/tests/mcp_registry/test_persistent_state.py` 用独立 PostgreSQL Store 实例和新 Python 进程模拟不同 Worker/重启后的读取，验证用户确认一次性消费、幂等账本重放，以及 MCP 大结果引用可跨进程读取并拒绝其他用户/租户。它默认跳过；只有 `MCP_PERSISTENCE_TEST=1` 且业务/记忆库名均以 `_test` 结尾、数据库位于本机时才运行。`rag_smoke` 使用临时 PostgreSQL 服务并启用此标记。
- 同一隔离测试文件还验证任务委托密文跨进程读取、不同用户/租户不可见、过期密文清理，以及 SUCCESS/FAILED/CANCELLED 终态触发器清理；测试只写入并删除唯一生成的任务记录。离线定向测试还检查过期密文清理任务的 5 分钟 Beat 调度和维护队列路由。
- `backend/tests/test_mcp_task_delegation.py` 的 PostgreSQL 并发回归分别覆盖新凭证保存和暂停任务刷新与 CANCELLED 竞争；确认事务持锁期间取消更新等待，提交后由触发器清除凭证。
- MCP 发布前应在隔离空库执行 `scripts/init_db.py`，确认迁移全量成功，再运行上述持久化测试。不得对共享开发库使用 `--reset` 或直接执行会改数据的验收脚本。

## 发布检查

1. 部署前生产配置预检必须通过：`ENVIRONMENT=production`，`COMPOSE_PROFILES` 必须包含 `mcp-domains`，显式设置 `MCP_PROTOCOL_AUTH_MODE=oauth`，`MCP_EGRESS_ALLOWLIST` 至少包含一个批准的精确上游 Host（生产/预发拒绝通配符）；issuer 必须是 Agent Platform 站点根地址，introspection 必须指向同源 `/api/auth/oauth/introspect`，OAuth 客户端密钥不少于 32 位且与 `JWT_SECRET` 分开，access token 时长为 60–3600 秒；knowledge/data/results 三个 resource URL 必须是各自路径的 HTTPS 地址。Compose 会为每个域自动追加内部 Host。随后 `docker compose config --quiet` 通过，域名与本地授权服务签发的 audience/scope 一致；4C8G 资源峰值和宿主余量也必须有实测记录。
2. 生产 Gate 13 默认按 `COMPOSE_PROFILES` 严格核对拓扑：knowledge/data/results 必须齐全，漏域或多出兼容 `mcp-service` 会在发 HTTP 请求前拒绝。发布脚本在切换窗口显式启用 `--allow-legacy-mcp-during-transition`：只允许这三个目标域与旧 `mcp-service` 暂时共存，Gate 仍只探测三个目标域；通过后脚本停止旧服务并再次核对，最终必须恰好运行 knowledge/data/results。若切换后的拓扑不符，发布失败并尝试恢复兼容服务。Gate 随后经 APISIX 检查 Agent Platform 本地 OAuth 授权服务的发现文档、授权/令牌/注册/introspection/撤销端点、PKCE S256 和 resource 参数支持，再检查每个域的 OAuth protected-resource 元数据并与 issuer/resource 配置比对；发送不带 Bearer/API Key 的 `tools/list` 请求时，每个入口必须返回 401，challenge 必须指向同一入口的元数据主机和路径。Gate 还发送随机无效 Bearer，实际触发本地 introspection；令牌应被拒为 401，授权服务不可用产生的 503 会阻止发布。门禁不调用业务工具，也不使用真实用户凭据。真实用户/租户授权边界由本地 OAuth 流程测试和专用生产测试账号验证。
3. `tools/list` 只显示该域目录，工具调用按用户/租户授权；验证同租户限额跨服务共享、不同租户隔离。
4. 检查 `X-Trace-ID`、审计字段、429/限流结构错误、输出裁剪和结果引用 owner 隔离。
5. 逐客户端迁移期间可保留兼容路由用于受控回退；正式验收须确认生产实例只运行 knowledge/data/results，回退发生时记录为生产变更事件，不能把回退形态标记为设计验收通过。
6. 发布记录必须区分 CI/隔离环境、预生产和生产证据；生产验收清单及安全 canary 约束见“审批存储故障与生产验收”。未获批部署或缺少生产证据时，状态保持 `UNVERIFIED`，不能用本地测试替代。
6. 运行上下文 Token 基准；确认报告中的当前目录、压力规模、Token 计数策略和合成数据标记与目标环境一致。
7. 在隔离 PostgreSQL 空库完整应用迁移，再运行迁移登记和持久状态测试；确认用户确认、幂等记录及大结果引用能由新 Store/进程读取，且引用 owner/tenant 隔离生效。
