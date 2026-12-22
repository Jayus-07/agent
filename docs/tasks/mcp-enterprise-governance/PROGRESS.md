# 企业级 MCP 全量治理改造进度

## 当前状态

- 状态：`PAUSED`（代码已提交并推送至 PR #615；实机验收与生产发布未完成，见文末 2026-12-20 接手收尾）
- 范围收敛：项目现行 ADR-0011 规定平台 MCP 只提供 Streamable HTTP、不开放 stdio；因此未把图片中“若使用 stdio 则日志必须走 stderr”的条件规则扩展成额外客户端桥。该规则已在 ADR-0016 和安全数据处理规范中保留为未来新增 stdio 时的强制要求。
- 日期：2026-12-20（接手收尾；上一次实质复核为 2026-12-06）
- 工作树：`C:\Users\wh\.codex\worktrees\mcp-enterprise-hardening\agent`
- 分支：`codex/mcp-prod-idp-source-check`
- 起始基线：`d947438adb6d10062e1645131b64261443457154`；分支已于 2026-12-20 合入远端 `origin/main=8b8903dcc5952ab503a72231f31bb87ccc707802`（合并提交 `3d39aca`，不含收尾记录提交时领先 15、落后 0；合入前 HEAD 为 `34312c79bb8ecf87395917ec26df80969a69a2c3`）。
- 主工作树状态：`D:\Program Files\workplace\agent` 在 2026-12-20 收尾检查时已无未提交或未跟踪内容（2026-12-06 记为 27 项未跟踪）；本任务未移动、清理或修改这些内容。
- Docker：共享 `agent` 项目在 2026-12-20 只读核对时为 16 个运行容器（2026-12-06 为 13 个），承载 enterprise-p0 与评测候选的服务；宿主可用内存约 2.08 GiB。本批次未启动隔离或共享容器，也未连接数据库；共享服务仍由其他工作树共同使用，未重建或重启。
- Worktree 生命周期（以下为 2026-12-06 的审计，工作区现状已被文末 2026-12-20 记录取代）：不刷新远端的 `scripts/worktree_lifecycle.ps1 -Action Audit` 退出 0；目标工作树为 `[DIRTY_OR_IGNORED]`，含 40 个已修改文件、5 个未跟踪文件和 169 个忽略文件。结束时带 `-RefreshRemote` 的审计因 GitHub 连接重置而 `BLOCKED`（HTTP/1.1 重试仍失败），使用的是上次成功刷新到的远端引用。其他工作树和主工作树均未清理或修改。
- 本任务工作树 branch/HEAD：`codex/mcp-prod-idp-source-check` / `d1d05fd`（2026-12-20 推送）。2026-12-20 起：全部改动已提交并推送到 PR #615，标题与说明已更新为实际内容；未合并 main，未部署。
- 身份范围：用户明确只以本项目为准。仓库有飞书、企业微信、钉钉可选 SSO 接入代码，但本地和项目生产数据库的既有只读记录中配置/启用数均为 0；这表示项目当前没有可用的公司统一登录入口。MCP OAuth 已改为复用项目本地账号和会话；历史记录里的“真实 IdP”是早期待办，现由本地 OAuth 隔离验收与生产专用账号验收取代。没有检索或要求任何项目外系统/凭据。

## 代码事实盘点

- 已有统一能力、Skill、Tool 和动态 MCP 治理；动态 MCP 通过 `mcp_dynamic_skill` 执行，审核、Schema 漂移、产品/租户授权、SSRF 和凭据管理已有实现。
- 已有 `backend/shared/idempotency.py`、PostgreSQL `ai.idempotency_records`、UNKNOWN/IN_DOUBT 和运维裁决流程；动态 MCP 写操作已接入该事实源，另经 Migration 157 复用 `ai.tool_approval_requests` 实现持久确认。
- 静态 MCP Server 使用 FastMCP Streamable HTTP；Compose 默认单体兼容服务只在 Docker 内网开放。传输安全始终开启；开发/测试环境默认仅允许本机，staging/production 缺少 Host 白名单时拒绝启动，浏览器 Origin 单独配置。
- MCP Schema Adapter 已保留完整 Pydantic JSON Schema；标准 `tools/list` 返回该 Schema，服务端同一 Schema 在调用时执行校验。旧 `parameters` 字段保留兼容，新增完整 `input_schema` 字段。
- 当前标准 MCP 业务目录为 knowledge 5 个、data 5 个；results 为共享分页基础服务，保留 1 个工具。知识来源检索、授权知识库目录、SQL 表结构、受限范例和只读预检已加入，目录下限/上限及 JSON Schema 均有契约测试。
- Planner 在授权能力超过 20 个时，已改为展示全部名称/短描述，只为授权 Router Top-K 候选加载完整参数 Schema；阈值以内保留全量 Schema。最新离线基准中当前 16 项目录不触发延迟加载；扩容到 24/32/100 项的估算节省为 85.67%/86.98%/88.42%，计数器标记 `estimated=true`，不是 Provider 实际用量。
- `BaseSkill` 和标准 MCP 返回均有限制大结果：MCP 默认裁剪/分页，大结果绑定用户与租户后存为限时引用，再由 results 域分片读取。1000 条合成结果的首屏估算节省 97.89%，50 页能拼回完整记录；offload 使用测试替身，真实持久化、Provider Token 和业务成功率仍未验收。
- `docs/development/tool-skill-guide.md` 与 ADR-0011 已定义现有动态 MCP 契约，应扩展和链接，不复制新的注册/运行时事实源。

## 本轮完成

- 建立持续任务目标。
- 盘点 Codex 附件、Git Worktree、Git 状态和共享 Docker/内存；新建独立 worktree，未触碰主工作树未跟踪文件。
- 读取项目 `AGENTS.md`、Python Skill、Tool/Skill/MCP 开发规范、测试策略、ADR-0011、MCP 协议测试、Schema 派生测试和幂等运维手册。
- 建立本任务范围、三图验收映射和实施阶段（本文件及 TASK.md）；新增 ADR-0016，并把 MCP 统一治理决策链接到开发规范。
- MCP Streamable HTTP 始终启用 Host/Origin 安全校验；开发/测试默认只放行本机，staging/production 必须显式设置 `MCP_ALLOWED_HOSTS`；Compose 和 `.env.example` 已增加配置通道，生产部署说明已更新。
- MCP Schema Adapter 保留完整 JSON Schema；协议端点在 `tools/list` 暴露完整 Schema，并在 `tools/call` 校验同一 Schema；错误提示不回显输入值。
- 更新 MCP 开发规范，增加 Schema 完整性、发现/执行同契约和描述编写要求。
- Planner 能力目录超过 20 个时启用 Top-K Schema 延迟加载，候选与当前产品/域授权可见集求交集；摘要仍覆盖所有授权能力。新增阈值、授权收窄和渲染行为测试。
- 动态 MCP 出站白名单由登记和每次运行共用同一策略；staging/production 缺失配置时拒绝动态出站。每次运行重新解析 DNS/IP、禁用可信后缀跳过检查，HTTP API 与 MCP 客户端都禁用自动重定向。
- `.env.example`、4C8G 部署说明已记录出站规则与 staging/production 入站 Host 要求。
- 动态 MCP ToolSpec 已派生 `operation_by` / `risk_by` / `confirmation_by`；action 映射写操作会强制零重试与幂等，R2/R3 action 缺少确认策略时拒绝进入运行快照。能力路由风险按 action 中的最高风险归并。
- 动态写操作使用可信请求上下文的 user、tenant 和 `Idempotency-Key`，复用 `run_idempotent_side_effect()` 与既有 PostgreSQL 账本；不使用 GovernanceRuntime 的进程内写去重。MCP/HTTP 客户端把键传给上游；上游调用后结果未知时转成 `SideEffectOutcomeUnknown`，账本阻止同键盲重试。
- 如上游 Schema 声明 `idempotency_key`，它被标记为运行时参数并从可信上下文注入，模型同名入参被丢弃。
- 用户确认与管理员审批共用 `ai.tool_approval_requests`：用户确认记录按 `kind=user_confirmation` 隔离，绑定用户、租户、参数指纹和 ToolSpec 版本，10 分钟过期、原子一次性消费；高风险用户确认和管理员审批都要求持久存储，PG 降级到内存时 fail-closed。Migration 157 已新增 `kind` / `expires_at`。
- 动态 MCP 写操作始终要求幂等键并禁用自动重试；确认按 `ToolSpec` 风险和策略执行，高危动作必须用户确认。新增 `POST /api/mcp/confirmations/{id}/confirm`，REST MCP 可用 body `confirmation_id` 或 `X-Tool-Confirmation-ID` 传回确认编号，`Idempotency-Key` 独立传递。
- Prepare 的确认预览沿 ToolResult/Skill/直接调用结果传到请求方，展示操作预览、编号和确认步骤；确认 ID 不写入模型工具参数。
- 新增[Tool 写操作确认协议](../../contracts/tool-confirmation-protocol.md)，并更新 Tool/Skill 开发规范、幂等运维手册和 ADR-0016。审批/确认与 MCP 动态治理测试纳入 `rag_smoke.yml`。
- 把 MCP Schema/action/幂等定向用例加进 `.github/workflows/rag_smoke.yml` 的免费离线回归清单。
- 标准 MCP OAuth 资源服务器已校验 issuer/audience/scope/期限/用户/租户 claim，并把身份绑定进现有授权上下文；生产代码要求 OAuth，API Key 仅用于开发。动态连接的 OBO/token exchange 已实现请求作用域令牌绑定、HTTPS/白名单/SSRF 与短过期限制；Agent 长任务另有独立加密凭证表，跨 Worker 时按原 JWT 到期和会话撤销状态限制。目标上游的令牌交换仍需按目标系统契约单独验收，不依赖或假设公司统一登录系统。
- 标准 MCP 输出裁剪/结果引用和结构化可修复错误已覆盖协议边界；结果引用只允许原用户/租户读取。分页、过期、跨用户拒绝等有定向测试。
- 标准 Server 已按真实能力拆为 `knowledge`（RAG）、`data`（SQL）、`results`（分页）；`MCP_SERVER_DOMAIN` 负责启动期选择，最多 15 工具守卫拒绝超限目录。Compose 提供 `mcp-domains` profile，APISIX 为每域配置工具入口和 OAuth 元数据路径；OAuth resource URL 与域不匹配时服务拒绝启动。
- APISIX 对 MCP 入口实施 IP 级请求数和并发保护；每个 OAuth `tools/call` 再经认证控制面 Redis 执行跨域共享的租户滑动窗口限流（默认 300 次/60 秒），租户键为哈希值；生产/预发 Redis 不可用时 fail-closed。
- MCP 工具调用审计包含 actor、tenant、client、domain、tool、Schema 指纹、operation/risk/approval、确认与幂等键指纹、状态/错误码、输出条数与字节、耗时及 Trace ID，不记录参数、令牌和结果正文；响应含 `X-Trace-ID`。
- 默认单体与分域 MCP 服务在 Compose 中仅声明内部 `expose: 8091`，不发布宿主机端口；外部统一由 APISIX `9080` 路由。新增 `test_mcp_protocol_services_are_not_published_around_the_gateway`，把该部署边界纳入既有 APISIX 路由回归。
- 输出边界复核发现 `maybe_offload()` 在未生成引用时可能原样返回超限 payload；现改为只返回有界首屏和明确错误，不再把整包送回 MCP 上下文。
- Planner 对未命中工具改为只保留描述第一句、最多 28 字；完整描述、参数和示例仍只给 Top-K 命中项。新增固定 Token 基准 `backend/evaluation/run_mcp_context_eval.py`，并纳入 `rag_smoke` 离线回归。
- 固定候选集的 Schema 基准已跑通：当前授权 Planner 目录 16 项，仍未超过阈值 20，因此真实路径 Schema 节省为 0%；扩容压力目录 24/32/100 项节省率分别为 85.67%/86.98%/88.42%。扩容项是复制真实 Schema 的合成负载，不代表线上工具数。
- 固定候选集 v1.3 实际为 63 条（54 条有目标、9 条 no-match）；给定候选快照 Recall@1/2/3 均为 100%，但没有运行在线 Router，不能作为搜索质量结论。默认 `custom-doubao-seed-2-0-mini` tokenizer 策略是 calibrated 估算（estimated=true），线上真实 Token usage 和真实模型选择质量仍待评测。
- 合成 1000 行 MCP 输出从约 226,599 Token 压到首屏 4,775 Token（97.89%）；首屏 20 条、50 页完整重组 1000 条无截断。该基准模拟结果引用存储，没有写数据库。
- 补齐 `scripts/init_db.py` 中遗漏的 MCP 迁移目标登记：157 → `business`、158 → `memory`；新增登记守卫测试并纳入 `rag_smoke`。修正评测 runner 和数据集注释中“67 条”与实际 63 条不一致的问题，只改说明，没有改评测用例。
- 使用独立 Compose project `mcp-enterprise-hardening-pg`（`pgvector/pg16`、端口 5547、独立数据卷、512 MB 上限）初始化隔离数据库；按 CI 方式先创建只读角色兼容库 `agent_business` 后，`scripts/init_db.py` 完整应用 164 个已登记迁移并返回 `rc=0`。确认 157 与 158 均为 `applied`，相关列和 auth_type CHECK 约束存在；未触碰共享 PostgreSQL。
- 新增 PostgreSQL 持久状态测试，分别用两个 Store 实例模拟跨 Worker：用户确认在新实例可见且只能消费一次；幂等账本先返回 RUNNING，完成后新实例返回 SUCCEEDED，参数变化返回 CONFLICT。隔离库实测 2 passed in 4.07s。
- 最新定向测试覆盖 Redis 限额、租户隔离、生产故障拒绝和审计脱敏；APISIX 声明配置和 Compose 默认/分域配置已做静态校验。静态校验不等于已部署或已通过实时路由验收。
- 同步更新 ADR-0016、MCP 开发规范、安全数据流、部署清单及 4C8G 部署指南；说明默认 4C8G 保留兼容单体，较大容量环境可替换为分域集群。
- 初次对照图片核实工具目录规模时，knowledge/data/results 为 3/2/1 个真实工具；后续已补齐 knowledge 与 data 两个域，各有 5 个真实只读工具。results 仍为 1 个共享分页基础工具，不算业务 Server。当前符合 5–15 个建议的 knowledge/data 域已由目录守卫固定；旅游域因供应商合规、域 scope、产品/租户授权和写操作治理未满足，仍未开放。没有复制 REST 或添加占位工具。
- 进一步从 `capabilities.yaml` 复核静态 routed 能力数：business/communication/data/knowledge/report/travel 为 1/3/4/2/1/5。travel 虽有 5 项，但 `booking_quote` 是待确认写操作，其余旅游能力没有独立 MCP scope、产品/租户授权及 Provider 配置；因此目前没有可直接公开且达到 5 项的安全业务目录。该证据已同步进 ADR-0016、MCP 运维手册和验收矩阵，不通过工具包装或权限降级凑数。

## 当前阶段与下一步

用户确认身份范围只有项目 `D:\Program Files\workplace\agent`，不查找项目外的登录系统。仓库提供飞书、企业微信、钉钉三种可选 SSO 接入；本地数据库和项目生产数据库的既有只读记录均为 0 配置、0 启用，因此项目当前没有已接通的公司统一登录入口。MCP OAuth 复用平台账号和 HttpOnly 登录会话；若项目以后启用现有 SSO，也会绑定到同一平台用户、租户和会话。`JWT_SECRET` 仍只签平台自己的登录令牌，MCP 内部 introspection 服务密钥单独生成和保管。

本任务分支 `codex/mcp-prod-idp-source-check` 的 HEAD 为 `94e4b76`，与当前 main (`a1cf6cd`) 共同祖先为 `55afeda`，领先 4、落后 3 个提交；使用 HTTP/1.1 已成功刷新远端，Git 合并树预检无冲突，但尚未合并或变基。现有 PR #615 仍打开，标题和说明只覆盖旧的 IdP 配置盘点；不另开重复 PR。改动尚未提交，也未部署。本地 Git 状态和 PR 状态已分别核实，任务改动和主目录原有内容均保留。

GitHub 生产工作流 #47491173153 已于 2026-12-05 结束为 `cancelled`，目标为 main `a004fe2`；本任务改动不在该镜像中。本任务没有批准、取消或修改该工作流，也没有修改生产环境。

本机最新复验：OAuth/APISIX/日志/发布门禁/CI 合同等 10 个相关测试文件 `152 passed`；前端登录专项 `frontend/src/lib/authCredentials.test.ts` 为 `18 passed`，TypeScript `--noEmit` 和 Next.js 生产构建通过。新增 `.github/workflows/frontend-main.yml`，主站前端改动会自动运行上述检查。另有两个隔离 PostgreSQL 集成测试通过，覆盖真实授权码流程和并发刷新/撤销。Python 语法、聚焦 Ruff 和 `git diff --check` 通过。隔离数据库确认迁移 160 已应用、4 张 OAuth 表和 10 个索引存在。非数据库后端测试把 PostgreSQL/Redis 指向不可用的本机端口；pytest 通用启动/收尾守卫因此记录数据库连接提示，但退出码为 0。前端依赖按锁文件安装到当前工作树，lockfile 未改。临时数据库与 Redis 已清理；共享开发栈仍为 13 个容器，没有用其数据库或生产环境做本次测试。

本轮补强生产 OAuth 内部密钥准备：已配置的密钥保持不变，但每次受保护发布都会把 `.env.production` 权限收紧为 `0600`；首次生成仍在同目录原子替换，符号链接文件拒绝处理。现有离线 CI 已包含密钥 helper 测试。本机 `backend/tests/test_mcp_env_documentation.py` 最新结果为 `15 passed, 2 skipped`，Ruff 通过；两个跳过项分别是 Windows 无法创建测试符号链接和 POSIX 文件权限断言。Linux CI 仍需执行这两个平台边界。测试收尾守卫按显式 `PGHOST=127.0.0.1, PGPORT=1` 连接失败，无共享数据库访问；未改动生产文件。

- Router 实际路由评测为 29/29 条工具路由 Top-3 命中；另有 18/47 正向样本走澄清或固定流程，不能据此推断线上端到端成功率。真实 Provider Selector 准确率和工具执行成功率仍未实测。
- 2026-12-04 本地 MCP 上下文离线基准曾因引用已改名的 Planner 函数失败；修正调用并新增回归测试后，`py_compile`、`ruff check` 和定向测试 4 项通过，基准完整运行。当前授权目录 16 个工具，未超过 20 项搜索阈值，Schema 估算节省 0%；合成 24/32/100 项目录估算节省 85.67%/86.98%/88.42%。合成 1000 行结果首屏 20 项，初始响应估算节省 97.89%，50 页可完整还原 1000 项。报告计数器为 calibrated estimated；基准未调用 Router 或 Provider，不能替代线上真实用量验收。报告保存在 `D:\tmp\mcp_context_eval_20261204_after-fix.json`。
- 生产部署工作流 `47169802965` 已结束为 `cancelled`；镜像摘要预检成功，`Deploy selected images` 被取消且没有执行步骤，未部署。2026-12-03 生产配置只读记录显示 OAuth/审批/分域/精确出站白名单参数缺失。2026-12-04 `agent-hk-admin` SSH 已可连接，APISIX 健康检查返回 200，但通用及 knowledge/data/results 四个 OAuth 元数据地址都返回 404；串行发送只读 MCP `initialize` 请求时，knowledge、data、results 三个入口也都返回 404。服务器可用内存约 3.9 GiB、`/data` 剩余约 5.2 GiB；管理员账号无 Docker Socket 权限，不能读取 `/opt/agent/.env.production`，`sudo -n` 需要密码，故未能改配置或复核服务拓扑，也未修改生产。生产仍只有单体 MCP 的上次检查记录，Gate 13、真实用户/租户授权与 OBO、限流、容量和回滚均未验收。
- PR #613 合并后的镜像发布工作流 `47322944255` 已成功生成并发布四个镜像及 digest manifest。生产部署工作流 `47323261642` 针对 `main` `d0bb0d6`，镜像摘要校验已通过；`Deploy selected images` 仍在等待 `production` 环境审批，尚无步骤、未开始部署。此前工作流 `47291026274` 已取消。镜像校验通过不代表生产配置预检或部署通过；未修改生产。
- 本机真实 Provider 评测未运行，因为它会发起真实模型请求，并把用量写入共享 PostgreSQL `localhost:5433/agent_memory`；CI 按仓库规则跳过付费 API 评测。实测需安排有隔离用量账本和费用边界的环境。
- 2026-12-04 再次尝试正式 Codex Security diff scan：目标主工作树 setup 明确识别为非裸 Git worktree，且 `reviewChangesSupported=true`，精确范围 `4f77031..a91b3d6` 有效；但启动仍返回 `Review changes requires a non-bare Git worktree with a resolvable HEAD.`，没有 scan ID 或报告，正式差异扫描仍未完成。CI `scan` 不能替代正式扫描。当前账号 Daybreak 权限未获授权，受保护结果可能不可见。

剩余任务按顺序是：先完成代码差异复核与 PR #615 的 CI/Review；按仓库交付规则确认后提交并更新现有 PR；CI 和审查通过后，通过受保护的 production 发布流程运行预检并部署。部署后再验收三个 MCP 域、Gate 13、项目本地账号的专用用户/租户授权、限流、审计/Trace、4C8G 峰值和回滚。真实 Provider Selector 付费评测需在隔离用量账本和明确费用边界下执行；正式 Codex Security diff scan 当前工具无法启动，保持 `UNVERIFIED`。上游 OBO 只在具体上游信任本地签发方并支持 token exchange 时验收；不作为公司统一登录的替代品或本地 MCP OAuth 的前置条件。

## 历史续工记录（截至 2026-12-03）

阶段 0–6 中与设计图相关的主要代码与配置切片已落地：能力契约、Top-K、Gateway/OAuth、持久确认与幂等、结果输出及分域 Compose/APISIX。任务仍进行中，不能把离线代码测试等同于真实发布验收。

当时续工状态：真实 Router 候选检索已在隔离向量库完成复测，Top-3 在 29 条实际工具路由中命中 29 条。2026-12-03 再发现 `mcp-service` 镜像早于最新协议/OAuth源码，现用缓存重建并只替换当前工作树管理的该服务；镜像 SHA 为 `sha256:08f5ef2f09893d41048b29d7d2fbac4312302b2d52b20b8dc59c2ec264e7d877`，容器 `running/healthy`，同一镜像内实际 MCP HTTP `initialize`、`tools/list` 成功，11 项目录完整返回；匿名调用为 401。宿主可用内存约 3.2–3.4 GB，运行容器数保持 13。`agent-app-1` 仍属于其他工作树，未替换。该结果只证明当时的兼容域 MCP 服务，不证明生产分域拓扑运行本任务源码。生产 Gate 13、真实 IdP/OBO、云端 Selector/端到端授权执行、正式差异安全扫描、完整变更复核和生产验收仍未完成；不能据此声称整体验收通过。

当时的发布前实证关口：

1. `backend/evaluation/run_router_candidate_eval.py` 已调用真实 `HierarchicalRouter.route()`，忽略数据集里的固定候选快照。隔离真实 Embedding 服务复测 47 条正向样本：29 条实际进入工具路由，Top-3 命中 29/29；另外 18 条走澄清或固定流程。仍需用已登记云 Provider 单独测 Tool Selector，验证可信用户/租户授权和完整任务成功率；不得将 Router 召回率当作端到端成功率。
2. 当前 `mcp-service` 镜像已由本任务工作树构建并通过容器健康检查。聊天 API 的 Header、FastAPI 路由和请求上下文传播已用本任务源码 `TestClient` 定向复验；随后又用同一源码镜像在内网隔离栈启动 app，并连通临时 PostgreSQL/Redis（见文末）。共享 `agent-app-1` 属于其他工作树，禁止重建或重启。独立 RAG 全量预热、Provider 与完整生产拓扑仍未验收；此前 APISIX 隔离路由、Agent API 健康及协议鉴权只证明各自当时的验证范围，不能合并成完整生产部署证据。
3. 用真实 OAuth/OBO IdP 凭据完成 issuer/audience/introspection/token-exchange 端到端验收；本地契约测试不代替真实 IdP。
4. Codex Security setup 最近一次确认当前路径是有效 Git Worktree（`isWorktree=true`、`hasHead=true`、`reviewChangesSupported=true`），并对当时工作树返回精确 diff 摘要；随后用该摘要启动一次仍返回 `Review changes requires a non-bare Git worktree with a resolvable HEAD.`。本地 `git rev-parse HEAD` 正常，但工具未生成 scanId。完整差异审查尚未完成，不能报告为通过；不以手工抽查冒充扫描完成。
5. knowledge/data 目录规模已补至各 5 个真实只读工具，并加入下限/上限守卫。results 的 1 个工具属于共享结果引用基础服务，不作为业务 Server 计数；不拆分页动作或跨域复制。旅游域尚未达到开放条件：要先落实供应商合规、独立域 scope、产品/租户授权、Provider 准入和 `booking_quote` 写操作的用户确认/幂等，再决定并实现真实业务工具目录；不能拿静态 routed 数量代替已治理的 MCP Server。
6. 长任务委托凭证的隔离 PostgreSQL 用例已实跑：跨进程读取、错误用户/租户读写拒绝、非 Agent 与终态写入拒绝、暂停刷新、过期清理、SUCCESS/FAILED/CANCELLED 清除均由 4 个隔离数据库用例覆盖并通过。真实 Celery Worker 的会话撤销测试已补齐并在本机隔离 PostgreSQL/Redis 通过，记录见本文末尾；真实 IdP 的 Token Exchange 仍未验收。
7. Schema/输出 Token 基准目前使用合成压力集或估算 Tokenizer；需要以已登记 Provider 的真实 usage 核对节省率，并同时记录工具选择准确率、输出完整性和任务成功率。
8. 生产 Gate 13 的配置合同与 smoke 测试已通过，尚未对生产运行入口执行；只有完成 PR、获批发布后，才在生产做只读元数据、匿名拒绝和无效 Bearer introspection 检查。随后还要用专用身份验证租户授权、Redis 限流、审计/Trace 和只读 canary；生产写 canary 只在另有明确批准的测试目标时执行。当前本地/隔离 PostgreSQL 测试不是生产验收。
9. 完成最新代码的定向集成回归、PR 工作流与完整差异审查，处理新发现的问题；当前分支仍未提交。依据仓库规则，提交/开 PR/合并及生产发布须走对应审核流程，不把本地测试结果记作 CI 或发布结果。

标准对外 MCP 暂只读；公开写能力只有在 prepare/confirm、可信身份和持久幂等链完整穿过协议边界后才可开放。Planner Schema 延迟加载和结果输出已有可重复离线 Token 基准，但当前真实目录为 16 项且 token counter 为估算值，不能据此声称线上 Router 质量或 Provider usage 已验收。隔离 PostgreSQL 已验证迁移、确认/幂等/结果引用持久化及长任务凭证和三种终态触发器；真实 Celery Worker 会话撤销也已在隔离环境验收。没有触碰共享数据库。

### 生产确认模式门禁对齐（2026-12-03）

- 复核发现应用启动校验已拒绝 production 的 `TOOL_APPROVAL_MODE=auto`，但部署前的 `.github/scripts/validate_production_env.py` 没有相同检查，错误配置会晚到服务启动阶段才失败。
- 生产预检现在要求显式 `TOOL_APPROVAL_MODE=required`；生产环境模板已写入该值，`.env.example` 不再暗示生产可选单体拓扑，MCP 运维手册同步说明此门禁。回归覆盖 `auto` 和缺失值均拒绝，并保留合法生产配置通过。
- 两项生产预检回归：2 passed；改动 Python 文件 `py_compile` 与 Ruff 通过；测试文件仍列在 `rag_smoke` 的既有合同测试命令中。尚未执行生产预检真实凭据、部署或 canary。

## 验证记录

- 文档与源码盘点：已完成（只读）。
- 工作树创建时状态：干净，HEAD 为基线提交；所有修改仅在本任务分支。
- `py_compile`：通过（MCP 配置、协议服务、Schema Adapter、Manager 和相关测试）。
- MCP Schema/传输、注册表一致性、Planner Top-K、动态出站策略和管理 API 白名单定向用例：48 passed。
- 动态 MCP action 治理、可信幂等上下文、HTTP/MCP 写请求透传、重放与 UNKNOWN 阻断定向用例：93 passed；`py_compile` 和 `git diff --check` 通过。
- 完整定向集首次发现治理测试的能力/ToolSpec 数量仍锁在旧值（当前清单实际为 17 个能力、56 个静态 ToolSpec），以及动态 MCP 风险测试引用了未注册的工具名。已把断言同步到当前清单，并让动态风险测试注入明确的 MCP ToolSpec；这修复的是测试基线，不改变运行时代码行为。
- 验证限制：主机 Python 中 MCP SDK 为 1.27.1，仓库锁定为 1.30.0；该轮测试未用锁定依赖容器。测试输出还显示本地 PostgreSQL 缺少密码，启动期 `TaskService.ensure_schema` 记录 PoolTimeout；不影响本组断言，但尚未完成数据库/容器验收。
- MCP 全量定向集（域选择、租户限流、OAuth、协议、输出、stdio、动态注册、治理、审批确认、幂等、Planner 搜索和注册表一致性）：192 passed in 25.07s。
- Planner 延迟摘要、MCP 上下文基准和输出分页 T1 定向测试：15 passed in 20.24s；结束时 `TaskService.ensure_schema` 因本机 PostgreSQL 未配置密码记录 PoolTimeout，测试断言通过，数据库路径不在本轮验收范围。
- MCP 登记守卫测试：1 passed；MCP 持久状态隔离库测试：2 passed in 4.07s；后者运行时 `TaskService.ensure_schema` 成功连接到隔离库。
- 使用临时 Python 3.10.2 overlay 安装锁定的 MCP 核心/测试包版本（MCP 1.30.0、FastMCP 3.4.10、Pydantic 2.14.1、pydantic-settings 2.15.0、pytest 9.1.1；其余依赖复用宿主环境，不是完整 lock 同步），重跑 MCP 定向集：199 passed、1 warning in 18.55s。警告为 Starlette/httpx 弃用提示及测试 seed 未登记 embedding model role 的残留守卫提示。
- 官方 Dockerfile 从本任务 worktree 构建失败于容器内拉取 `fsspec==2026.7.0` 元数据时的 PyPI/PyTorch 源 SSL EOF；已重试下载后退出。未生成官方镜像、未部署，也没有触碰共享数据库。
- 为验证本任务代码的真实 MCP 运行边界，使用临时 Dockerfile 以共享 `agent-app` 镜像为依赖基底（MCP=1.30.0、FastMCP=3.4.10、Pydantic=2.14.1、FastAPI=0.161.1、Uvicorn=0.54.0），覆盖本 worktree 的 `backend/`、`mcp_servers/`、`scripts/`，生成 `mcp-enterprise-hardening:worktree-smoke`；以 512 MB 内存上限在本机回环端口 18091 启动后，健康检查返回 200，锁定 MCP SDK 完成 `initialize`（协议版本 2025-11-25）和 `tools/list`（6 个工具、描述与对象 Schema 均可发现），未带 API Key 返回 401，错误 Origin 返回 403。运行时没有执行业务工具；因隔离数据库未挂载，启动日志有非致命的记忆预热数据库配置缺失警告。临时容器已停止并移除，共享 `agent` 项目仍运行 12 个容器。
- 上述 MCP 容器属于以现有运行镜像为依赖基底的代码覆盖 smoke，不等于官方 Dockerfile 全量 lock 构建；正式构建仍受下载源 SSL EOF 阻塞。真实 OAuth/OBO IdP、经本任务 APISIX 配置的在线网关路由及业务后端仍未完成实时验收。
- smoke 中发现必填参数缺失会被 FastMCP/Pydantic 在平台 Schema 校验前拦截，客户端只收到内部校验文本且没有工具审计。现已放宽仅限内部包装函数的 Python 签名，让缺参进入统一 JSON Schema 校验；MCP `tools/list` 仍按原 Schema 标出 `required`，失败响应包含 `invalid_arguments`、字段原因、补齐建议和 trace ID，并记录拒绝审计。`backend/tests/test_mcp_protocol.py` 通过 `16 passed, 1 warning in 21.69s`，包含缺参修复提示断言；`py_compile` 通过。测试启动的非业务 `TaskService.ensure_schema` 因本机无数据库密码出现 PoolTimeout，测试本身通过且未验证数据库路径。
- 协议修复后的一次检查因可用内存 1.96 GB 而暂缓重建；本轮资源恢复到 2.84 GB 后，已从当前 worktree 重建相同的隔离 smoke 镜像并复核：健康 200、MCP initialize/tools/list 200（协议 2025-11-25、6 个工具）、缺少 API Key 401、未放行 Origin 403；容器限制 512 MB、未 OOM。该 smoke 不执行业务工具，也不是官方 Dockerfile 全锁构建。临时容器和镜像随后已移除。
- 隔离数据库全量初始化：`scripts/init_db.py --host 127.0.0.1 --port 5547 --user mcp_test`，环境库名为 `agent_business_test` / `agent_memory_test`，返回 `rc=0`；164/164 迁移登记，无未登记文件，业务只读角色连通性通过。
- 固定上下文基准命令 `D:/Python/python.exe backend/evaluation/run_mcp_context_eval.py --output D:/tmp/mcp_context_mcp-governance.json`：当前 16 项目录 Schema 节省 0%；24/32/100 项合成压力目录分别 85.67%/86.98%/88.42%；合成 1000 行输出首屏节省 97.89%，50 页无损重组。计数器 calibrated、estimated=true；未调用真实 Router/Provider，也未连接结果数据库。
- Compose 默认配置与 `mcp-domains` 服务清单校验通过；APISIX YAML 解析及路由/上游引用校验通过（20 routes、6 upstreams）；`git diff --check` 通过。
- 新增静态 MCP 目录基线、描述用途/边界和写工具启动拒绝测试，并纳入 `rag_smoke.yml`；与迁移登记守卫一起执行：`8 passed in 4.51s`。`scripts/init_db.py` 与测试 `py_compile`、CI YAML 解析、`git diff --check` 均通过；运行时连接专属隔离 PostgreSQL，`TaskService.ensure_schema` 成功。
- 使用无数据库配置运行的单测进程会由 `TaskService.ensure_schema` 产生本机 PostgreSQL 无密码 PoolTimeout；持久化测试已改在隔离 PostgreSQL 环境运行并通过。此前无库运行日志不再作为数据库验收证据。
- Compose/Docker 部署、真实 OAuth/OBO IdP 和跨域实时路由/健康状态：未验证，属于剩余验收项。宿主 Python MCP SDK 为 1.27.1，仓库锁定 1.30.0；定向用例尚未在锁定依赖运行环境执行。
- 曾在 `D:\tmp\mcp-enterprise-hardening-venv-20261130-1755` 尝试用 uv 离线同步锁定依赖，缓存缺少 `aiohttp==3.14.5`；按仓库安装说明加入 PyPI 与 PyTorch CPU 源后仍未完成解析，约 3 分钟后停止。工作树的 requirements lock 未改；宿主 MCP SDK 版本差异仍未闭环。该临时环境保留用于后续续验。
- 最终工作树审计显示本任务分支有 53 个已修改文件、29 个未跟踪文件，均保留在任务 worktree；主工作树原有 27 个未跟踪文件未碰。结束本轮验证后仅停止本任务隔离 PostgreSQL 容器，专属数据卷和 Compose 文件保留；共享 `agent` 项目仍运行 12 个容器。
- Codex Security 工作树差异审查仍未启动：工具预检确认该目录是有效 worktree、有可解析 HEAD、支持 Review changes，并计算出工作树摘要；正式启动仍拒绝并提示需“非 bare 且 HEAD 可解析”。没有创建 scanId，也没有生成替代报告；按流程不改用另一种扫描冒充，完整差异安全审查仍是高风险验收阻塞项。

## 本轮继续实施

- 复核三图的单 Server 5–15 个工具建议时，盘点了现有旅游 Tool，避免把“当前没有候选能力”写成未经核实的事实。旅游域有景点、餐饮、酒店查询及 12306 查询/票价、预订报价等候选，但暂不加入标准 MCP：12306 上游在源码与 Compose 注释中明确限于非商业学习用途；报价 Tool 会创建待确认订单，静态 MCP 目录当前 fail-closed 拒绝写操作；其余查询能力仍是旅游产品能力，当前 MCP 域没有专属 scope、产品/租户授权和 Provider 配置接线。
- 更新 ADR-0016、MCP 运维手册、Tool/Skill/MCP 开发规范和本任务验收映射，明确候选准入条件及低于建议工具数的原因。此处是有证据的边界说明，不把 3/2/1 写成已达到 5–15，也不通过复制 Endpoint 凑数。
- 以本 worktree 代码和本机已有 `agent-app:latest` 依赖镜像重建隔离 MCP smoke；容器内实际加载锁定的 MCP 1.30.0 / FastMCP 3.4.10 / Pydantic 2.14.1。健康、协议版本、工具发现与 401/403 边界均通过，未执行业务工具。测试完成后仅删除本任务创建的 smoke 容器和镜像；共享 Docker 项目仍运行 12 个容器。
- 使用宿主 Python 3.10.2 / MCP SDK 1.27.1 执行 `backend/tests/test_mcp_protocol.py` 与 `backend/tests/test_mcp_server_domains.py`：23 passed in 22.36s。协议测试覆盖最新缺参修复，域测试覆盖 3/2/1 目录基线、工具描述及写工具拒绝。测试通过；退出时 `TaskService.ensure_schema` 因本机 PostgreSQL 未提供密码记录 PoolTimeout，因此该输出不作为数据库验收证据。仓库锁定 MCP SDK 1.30.0；此前 199 项 overlay 测试已记录，但该 overlay 不等于完整 lock 同步。
- 本轮尝试复用 `D:\tmp\mcp-enterprise-hardening-venv-20261130-1755\Scripts\python.exe` 执行同组测试时，该环境当前没有安装 `pytest`（`No module named pytest`），未再尝试下载或重复安装；已改用可用的宿主 Python 完成 23 项测试。完整 lock 环境验收仍以仓库依赖镜像/官方构建通过为准。
- `git diff --check` 通过；只出现既有评测 JSON/Python 文件的 CRLF 规范化提示，没有新增空白错误。
- 用本 worktree 的 APISIX 3.13.0 配置做独立在线路由 smoke 时发现 8 条 MCP 路由误用 `proxy-rewrite.headers.set.Host`：无 Key 请求因鉴权先行返回 401，带 Key 后服务因收到客户端 Host 返回 421。已按 APISIX 插件契约改为顶层 `proxy-rewrite.host`，并在 `backend/tests/api/test_apisix_b4_direct_routes.py` 增加 8 条路由配置守卫（该文件已在 `rag_smoke` 清单）。定向测试 4 passed。
- 使用隔离 Compose 项目 `mcp-enterprise-hardening-smoke`（独立网络、宿主端口 19080、MCP 每实例 512 MB、无共享数据库）复测后，默认 `/mcp`、knowledge/data/results 三个域路径均通过真实 APISIX 转发，分别只发现 6/3/2/1 个工具；所有路由 tools/list 返回 200。该 smoke 只使用开发 API Key，不验证生产 OAuth、租户授权、共享 Redis 限流或业务工具执行；临时容器/网络已按项目规则停止并移除，镜像保留供本任务后续复测。
- 使用第二套隔离 Compose 配置验证 knowledge 域 OAuth discovery：经 APISIX 访问 `/.well-known/oauth-protected-resource/mcp/domains/knowledge` 返回配置中的 resource 与 issuer；未带 Bearer 调用域 MCP 返回 401，并包含 `WWW-Authenticate`。测试使用占位 issuer，不请求真实 IdP，因此真实令牌 introspection、scope 拒绝和 OBO/token exchange 仍未验证；该临时 Compose 容器与网络已停止并移除。
- 补充 OAuth 协议边界回归：错误 audience/scope、非法 tenant claim、错误 issuer 的 introspection 结果均必须在 `tools/call` 返回 401，且工具执行计数与租户限流计数均为 0。`D:/Python/python.exe -m pytest backend/tests/test_mcp_oauth.py -q`：20 passed in 20.23s；退出时测试辅助的 `TaskService.ensure_schema` 因本机 PostgreSQL 未配置密码记录 PoolTimeout，因此该结果只作为 OAuth 协议测试证据，不代表数据库验收。该 OAuth 测试文件已纳入 `rag_smoke`；TASK 与运维发布清单已补充“协议拒绝必须发生在工具/租户限流之前”的验收条件。此后续已改为项目本地 OAuth 授权服务器；生产用户/租户授权仍待专用账号验收，上游 OBO 仅在具体上游支持受信任令牌交换时单独验收，项目外 IdP 不作为前置条件。
- 为消除 OAuth 协议验证的 SDK 版本差异，把同一测试文件挂载到现有隔离 smoke 镜像运行；镜像核心依赖为 MCP 1.30.0 / FastMCP 3.4.10 / Pydantic 2.14.1，结果 `20 passed in 27.97s`。该 smoke 镜像未安装 Git，按测试配置显式使用 `RAG_EVAL_NO_ISOLATION=1`；OAuth 用例不读取评测数据，仓库以只读挂载，临时容器已自动移除。结束时仅有预期的 `TaskService.ensure_schema` 无数据库 PoolTimeout。此结果验证锁定版 MCP 协议依赖，不代表官方 Dockerfile 全锁构建、数据库验收或真实 IdP 验收。
- 按 [RFC 8693](https://www.rfc-editor.org/rfc/rfc8693.html) 收紧动态 MCP OBO：登记时必须提供显式 scope；交换请求固定申请 access-token 类型；响应必须有 `issued_token_type=access_token`、Bearer 与不超过 1 小时的 TTL；Bearer 值按 [RFC 6750](https://www.rfc-editor.org/rfc/rfc6750.html) token 字符集过滤；IdP 若返回 scope，必须是申请 scope 的子集，否则 fail-closed。补充缺 scope、缺/错误签发类型、过宽 scope、非法 Bearer 和合法缩窄 scope 测试；更新 Tool/Skill 开发规范与 ADR-0016。
- OBO 定向测试与 MCP 管理 API：`D:/Python/python.exe -m pytest backend/tests/test_mcp_delegation.py backend/tests/api/test_admin_mcp_api.py -q`，41 passed in 21.54s；`TaskService.ensure_schema` 因本机 PostgreSQL 未配置密码记录 PoolTimeout，不作为数据库证据。
- 同一 OBO 测试文件在锁定核心依赖的隔离 smoke 镜像运行：MCP 1.30.0 / FastMCP 3.4.10 / Pydantic 2.14.1，17 passed in 27.34s。容器缺少 Git，按配置使用 `RAG_EVAL_NO_ISOLATION=1`，工作区只读挂载；没有评测数据依赖。非业务 `TaskService.ensure_schema` 无库 PoolTimeout 不影响断言，但不构成 DB 证据。
- 为大结果引用补充真正跨进程的隔离 PostgreSQL 验收：进程 A 经 `maybe_offload()` 写入 `ai.task_result_refs`，独立 Python 子进程经 `resolve_ref()` 还原完整 payload，并验证同租户其他用户和异租户均被拒绝；测试结束清除唯一生成的 probe 行。先修正 Windows 子进程输出被系统 GBK 解码、且服务日志与 JSON 混 stdout 的测试 harness 后，使用专属 `mcp-enterprise-hardening-pg` 数据库（端口 5547、独立卷）运行整组 `test_persistent_state.py`：3 passed in 7.07s。TaskService schema ensure 成功；数据库只写入/删除本测试数据，未访问共享 PostgreSQL。测试结束后停止本任务隔离 PostgreSQL 服务并保留容器与专属数据卷。

## 本轮继续实施

- 收紧统一错误契约：未分类异常统一使用稳定 `internal_error`，不再把 Python 异常类型拼进错误码或用户响应；标记不可自动重试，明确让调用方停止重复执行并提交 trace_id 给管理员。标准 MCP 使用请求级 trace；旧 `/api/mcp/call` 若没有上游 Trace，会生成只用于错误响应与同一条 MCP 错误日志检索的关联 ID。异常原文仍只在安全边界外被丢弃，内部日志保留异常类型与位置。
- 更新 ADR-0016、MCP 运维手册和任务验收行，固定“稳定错误码 + 不盲重试 + 可定位 trace/关联 ID”的长期契约。
- `D:/Python/python.exe -X utf8 -m pytest backend/tests/test_mcp_protocol.py -q`：17 passed in 21.00s，覆盖标准 MCP 内部错误稳定码、不可重试、trace_id 和敏感文本不外泄；退出时 `TaskService.ensure_schema` 因本机 PostgreSQL 无密码出现 PoolTimeout，不作为数据库验收证据。
- 旧 REST MCP 错误边界定向用例：4 passed, 27 deselected in 18.83s；`py_compile` 与 `git diff --check` 通过（仅有既有评测文件的 CRLF 规范化提示）。
- 为验证锁定依赖下的 FastMCP 错误序列化，把当前工作树只读挂载到已有 `mcp-enterprise-hardening:worktree-smoke` 镜像（MCP 1.30.0 / FastMCP 3.4.10 / Pydantic 2.14.1），运行 `test_mcp_protocol.py` 得到 17 passed in 27.91s；容器自动移除，没有启动完整栈或连接数据库。官方 Dockerfile 全锁构建和受影响服务部署健康检查仍未完成。
- 曾组合运行 `test_mcp_protocol.py` 与整份 `test_mcp_returnfix_acceptance.py`，后者 15 项失败、33 项通过；失败来自既有本机环境/测试夹具：RAG 测试需要本机 PostgreSQL 授权数据但未配置密码，协议用例没有设置新的 Host 白名单而被 SDK 返回 421。本轮按目标范围单独重跑协议文件与 4 个 REST 错误用例通过；未更改共享数据库或扩大为全量回归。

### 域级 OAuth scope 收口（2026-11-30）

- 分域 MCP OAuth 不再继承宽泛的 `mcp:tools`：`all` 兼容入口继续读取 `MCP_OAUTH_REQUIRED_SCOPES`，knowledge/data/results 分别读取本域变量，默认要求 `mcp:knowledge`、`mcp:data`、`mcp:results`。分域变量显式留空会拒绝启动，不回退到全域 scope；scope 会去重。
- Compose 分域服务传入各自的 scope；`.env.example`、ADR-0016、MCP 开发规范、运维手册、部署说明和任务验收表已同步写明资源路径、audience 与 scope 的分域配置边界。
- 新增测试覆盖 all/knowledge/data/results 默认值、分域显式覆盖、禁止回退到通用 scope，以及错误域 scope 在工具执行和租户限流之前被拒绝。
- `D:/Python/python.exe -X utf8 -m pytest backend/tests/test_mcp_oauth.py -q`：22 passed in 20.64s。使用锁定核心依赖的 `mcp-enterprise-hardening:worktree-smoke` 镜像再次运行同文件：22 passed in 31.46s，容器退出码 0。两次测试退出阶段的 `TaskService.ensure_schema` 因本机 PostgreSQL 未配置密码产生 PoolTimeout；该组测试不覆盖数据库验收。
- 使用 `.env.example` 临时生成工作树 `.env` 后执行 `docker compose --profile mcp-domains config --quiet`，配置解析通过；Compose 提示示例未设置可选 `REDIS_PASSWORD`。临时 `.env` 已按路径核实并删除，工作树中不存在 `.env`。没有启动或重建共享开发栈。
- `git diff --check` 通过；OAuth 测试通过同时覆盖了代码语法。当时生产令牌及官方 Dockerfile 全锁构建/受影响服务健康检查仍未验证；“真实 IdP introspection”待办已由后续项目本地 OAuth 授权实现取代。

### 外部 MCP 目录分页与 Schema 预算（2026-11-30）

- `backend/infra/mcp_client.py` 现在跟随 MCP `tools/list` cursor 收齐目录；重复 cursor、重复工具名、超过 500 个工具、单个工具名/描述超限或累计元数据超过 2 MiB 时整次拒绝。失败发生在管理路由开启注册表写事务之前，不会用部分目录退役或覆盖已有工具。
- `backend/infra/mcp_registry/specs.py` 对 input/output JSON Schema 统一限制为每份 8 KiB、16 层嵌套、2048 个节点，并拒绝非 JSON 值；输入 Schema 在规范化前后都检查。动态上游描述最多 16,384 字符，数据库审核快照和模型可见描述最多 500 字符，内容指纹仍覆盖完整上游描述。
- 新增分页、cursor 循环、重名、工具数/元数据预算、描述与 input/output Schema 超限用例；同步更新 MCP 开发规范、ADR-0016、运维说明、验收表，并加入 `rag_smoke`。
- 宿主 Python 定向集（`test_specs.py`、`test_mcp_client_discovery.py`、`test_runtime_merge.py`、`test_admin_mcp_api.py`、`test_train_mcp_tool.py`）：124 passed in 22.86s；`py_compile` 通过。锁定核心依赖 smoke 镜像中的 Schema/发现与动态 MCP 调用子集：60 passed in 29.55s，容器退出码 0。两次退出阶段 `TaskService.ensure_schema` 因本机 PostgreSQL 未配置密码/不可达产生 PoolTimeout，不构成数据库验收。
- 锁定镜像 MCP 1.30.0 的 `ClientSession.list_tools(cursor=...)` 接受 cursor 参数；分页循环通过 fake session 覆盖了完整多页和重复游标拒绝。未执行真实上游 MCP 连接或数据库写入。
- 对本轮核心修改文件运行 Ruff：`mcp_client.py`、`specs.py`、发现路由和相关测试通过；修复了相应 unused/import-order 项，并将未知结果异常类改为 `McpClientOutcomeUnknownError`。`rag_smoke.yml` YAML 解析通过。
- Codex Security 差异扫描再次未能启动：本地 setup 已校验当前工作树、HEAD 和精确内容摘要；启动器仍返回“Review changes requires a non-bare Git worktree with a resolvable HEAD”。没有 `scanId` 或报告，因此不能宣称完成了该安全扫描；代码差异保持未提交、未改写扫描产物。

### 输出分页稳定性与字段完整性（2026-11-30）

- 发现按当前页临时缩小 `page_size` 会改变后续页的行偏移，长短记录混排时可能重复或漏行；逐页截短长字段也没有完整字段的回取入口。现按整份结果确定所有页面共用的有效 `page_size`，结果页完整保留字段值；若单条记录仍超过 16 KiB，返回 `result_item_too_large`，并在写入结果引用前拒绝，提示缩小查询字段或拆分超长内容。
- 新增回归覆盖前 20 行较短、后续行含长字段的 43 行结果；完整遍历必须无重复/遗漏、字段值与原结果相等，所有页面均受 16 KiB 上限约束。另覆盖单条不可分页时显式失败且不写入结果引用。该测试文件已在 `rag_smoke.yml` 中。
- 更新 Tool/Skill 开发规范、MCP 运维手册、ADR-0016、本任务验收表和本进度记录，明确首屏有效页大小、后续页连续性及超限处理契约。
- 宿主 Python 定向测试 `backend/tests/test_mcp_output.py`：10 passed in 19.37s；使用锁定核心依赖的隔离镜像复跑：10 passed in 27.43s。两者测试退出时的非业务 `TaskService.ensure_schema` 因本机 PostgreSQL 未提供密码记录 PoolTimeout；不代表数据库验收。
- 用当前工作树重建隔离 MCP runtime overlay 镜像成功；容器内健康检查返回 `ok`，MCP `initialize` 使用协议版本 2025-11-25、`tools/list` 返回 6 个工具。没有执行业务工具；临时容器已停止并自动移除，共享 `agent` Compose 项目仍保持 12 个容器。
- Ruff、`py_compile` 和 `git diff --check` 通过；末项只有既有评测文件的 CRLF 规范化提示。官方 Dockerfile 全量 lock 构建、真实业务数据库/Provider 与 OAuth IdP 仍未验证。

### 外部 MCP 响应体硬限额（2026-11-30）

- 为避免大响应或压缩响应在 SDK 解析、Skill 转结果引用之前占满 Worker 内存，`backend/infra/mcp_client.py` 在 HTTP 流读取层累计解压后字节；默认单次 `tools/call` 为 8 MiB，`MCP_UPSTREAM_MAX_RESPONSE_BYTES` 允许配置 1 KiB–64 MiB。`Content-Length` 超限会在读 body 前拒绝；无长度、chunked 和 gzip 响应也受流式计数约束。目录发现每个响应页限 3 MiB，完整规范化目录仍限 2 MiB。
- 上游写请求发出后若响应超限，统一映射为结果未知并进入既有核对流程，不自动重试；新增真实 MCP SDK/HTTPX MockTransport 用例覆盖这一异常在 SDK 会话退出时才出现的边界。
- 新增 `backend/tests/test_mcp_client_response_limit.py` 并纳入 `rag_smoke`；同步 `.env.example`、Tool/Skill 开发规范、ADR-0016、MCP 运维手册、部署指南、部署清单及本任务验收映射。
- 宿主定向回归（响应限额、目录发现、动态 MCP 调用、输出分页）：49 passed in 21.30s。复用已有 `agent-app` 锁定依赖基底并以本工作树代码重建隔离 MCP overlay，在容器内重跑同一测试集：49 passed in 19.36s，退出码 0；依赖版本为 MCP 1.30.0、FastMCP 3.4.10、Pydantic 2.14.1。两次 pytest 退出阶段的 `TaskService.ensure_schema` 都因本机 PostgreSQL 无密码产生 PoolTimeout；测试通过结果不代表数据库可用，也未触碰共享数据库。
- 对本轮 Python 文件执行 Ruff、`py_compile`，解析 `rag_smoke.yml` 并运行 `git diff --check`，均通过；只有既有评测 JSON/Python 文件 CRLF 规范化提示。当前工作树 overlay 容器 `/health` 返回 `ok`，MCP `initialize` 返回协议版本 `2025-11-25`，`tools/list` 返回 6 个工具。临时容器已删除，共享 `agent` Compose 项目仍为 12 个运行容器。
- 尚未通过官方 Dockerfile 做完整锁定依赖构建，也未连真实上游 MCP、生产数据库或 OAuth IdP。Codex Security 差异扫描启动器此前拒绝当前工作树，仍无 scanId/报告。任务继续进行，不把本阶段的定向验证当作全量完成或生产验收。

### 恢复后的验收盘点（2026-12-01）

- `scripts/worktree_lifecycle.ps1 -Action Audit -RefreshRemote` 首次遇到 GitHub GraphQL `unexpected EOF`；第二次执行成功并确认主工作树 `D:\Program Files\workplace\agent` tracked 修改为 0、既有 untracked 为 27，本任务工作树有 55 个修改文件、31 个未跟踪文件和忽略文件，均保留，未清理、提交或合并。补写本节后再次执行时，GitHub 远端刷新遇到 Schannel TLS 握手失败；该次本地 `git diff --check` 与 Git 状态读取通过，但最后一次远端刷新没有通过。
- Codex Security 的只读 setup 成功解析当前 working-tree 差异与内容摘要，但按该摘要启动 diff scan 仍返回“Review changes requires a non-bare Git worktree with a resolvable HEAD”，未获得 scanId 或报告；不能把它记录为安全审查通过。
- 复核发现当前 Tool Selector 评测集把 Router 候选作为固定快照输入；已测 Recall@K 只描述快照，不证明线上 `CapabilityRouter` / `HierarchicalRouter` 的实际召回。下一步应在隔离且有明确授权上下文的评测环境验证真实候选检索，或将其继续标为未验证，不用固定候选指标替代线上质量证据。
- 本轮重跑 `scripts/worktree_lifecycle.ps1 -Action Audit -RefreshRemote` 成功（退出码 0）；再次核实主工作树 tracked 修改为 0、原有 27 个 untracked 保留，本任务工作树为 55 个修改文件和 31 个 untracked，其他在用 Worktree 均保留，没有清理或修改。

### 官方 Dockerfile 全锁构建（2026-12-01）

- 使用本任务 worktree 作为构建上下文，通过官方 Dockerfile 完整安装 `requirements-lock-runtime.txt` 与 CPU Torch 锁定依赖；BuildKit 每个构建步骤设 1 GiB 内存上限、CPU 集合 `0-1`，BuildKit 缓存保持启用，没有并行启动构建。
- 构建命令：`docker buildx build --builder desktop-linux --progress=plain --load --resource memory=1g --resource cpuset-cpus=0-1 --tag mcp-enterprise-governance:locked-build-20261201 .`，退出码 0；版本解析、安装、tiktoken 资源、运行时层、代码层和镜像导出均成功。镜像 ID `sha256:fabb15b1e0f63beb136b314f73ed1cab310b7fa8df681259a377cbacaab2430f`，大小 4,212,506,125 字节，默认运行用户为 `appuser`。
- 构建输出有现存元数据告警：builder 阶段没有复制 `README.md`，editable package metadata 提示该文件缺失；`project.license` 表格形式也有弃用提示。二者没有导致构建失败，本轮未扩展 Dockerfile/打包元数据改动。
- 完整构建期间 Docker 解包曾使宿主可用内存下降；镜像成功后最新读数为 1.88 GB，低于 2 GB 门槛。因此此刻不启动容器；待资源恢复后再做该镜像启动、非 root 与 MCP 健康验证。构建只生成本地隔离标签，未替换共享 `agent-app` 镜像、未重建或停止共享容器、未连接共享数据库。

### 官方镜像 MCP 协议启动验收（2026-12-01）

- 在共享 Docker 网络之外，以 512 MiB 内存、1 CPU 启动单个临时协议服务容器；镜像默认用户为 `appuser`，启动后未 OOM。未加载 `.env`、未挂载数据卷、未执行任何业务工具，也未加入共享 `agent-net`。
- `/health` 返回 `{"status":"ok","service":"mcp-protocol"}`；MCP `initialize` 返回协议版本 `2025-11-25`；`tools/list` 返回 6 个工具：`search_knowledge`、`list_documents`、`get_stats`、`sql_query`、`list_tables`、`get_result_page`。验证只发现目录，不调用工具，不代表业务数据库可用。
- 缺少 API Key 的请求返回 401；使用无效 Origin 的请求返回 403。容器运行检查 `oom=false`、`user=appuser`；验证后明确停止并删除临时容器，保留镜像用于后续复测。共享 `agent` Compose 项目仍为 13 个运行容器。
- 本机内存仍低于 2 GB，因此不启动第二套栈。主 Agent API 容器启动/健康、隔离数据库中的业务路由、真实 OAuth/OBO IdP 和 APISIX 在线路由仍是未验收项；不得把 MCP 协议服务的健康结果外推到这些范围。

### 真实 Router 召回评测入口（2026-12-01）

- 新增 `backend/evaluation/run_router_candidate_eval.py`，直接调用 `HierarchicalRouter.route()`，从真实 manifest 读取目标域；原数据集里的 `candidates` 字段不参与路由。正向目标样本用于计算域准确率、Recall@K 与 fallback，no-match/optional 用例单独计为跳过。
- 该入口不调用 Tool Selector 模型，不评估授权，也不把候选召回等同于任务成功率。VectorRouter 可能初始化或重建 pgvector 索引，因此脚本要求数据库名以 `_test` / `_eval` 结尾并显式传 `--allow-index-mutation`；报告不包含连接凭据。
- 新增评测脚本的隔离门、正向样本筛选、固定候选快照隔离和召回汇总测试，并加入 `rag_smoke.yml`；同步更新评测数据集目录、评测治理文档和本任务验收映射。
- 定向验证：`py_compile` 通过；`backend/tests/evaluation/test_router_candidate_eval.py` 为 4 passed；Ruff、`rag_smoke.yml` YAML 解析和 `git diff --check` 通过。Git 仅提示两个先前已有文件的 CRLF→LF 规范化警告。
- 本轮主 Agent API 导入复试因会话进程 ID 已失效，未能读取最终退出码和结尾输出，故保持 `UNVERIFIED`，没有把部分启动日志记作通过。随后已停止本任务隔离 PostgreSQL 容器，保留其独立数据卷；当前内存约 1.34 GB，未重新启动验证容器。
- 仍需在该任务隔离 PostgreSQL/向量服务配置下实跑新 Router 评测器，并单独验证 Agent API 启动、OAuth/OBO IdP、APISIX 在线路由和 Tool Selector Provider。以上均不由脚本单测替代。
- 收尾执行 `scripts/worktree_lifecycle.ps1 -Action Audit -RefreshRemote`，退出码 0；主工作树 tracked 修改为 0、原有 27 项 untracked 保留；本任务工作树为 57 项 tracked 修改、33 项 untracked，其他在用工作树均保留，未执行清理、提交或合并。

### MCP 服务只经网关的回归守卫（2026-12-01）

- 当前 Compose 配置中，`mcp-service` 只在 Docker 网络内 `expose: 8091`；`mcp-knowledge`、`mcp-data`、`mcp-results` 通过 `extends` 继承该内部服务，四者均没有宿主机端口映射。客户端对外入口为 APISIX `9080`。
- 在既有 `backend/tests/api/test_apisix_b4_direct_routes.py` 增加 Compose 门禁：四个 MCP 服务不得配置 `ports`，单体内部端口必须为 8091，APISIX 必须发布 9080。该测试已在 `rag_smoke.yml` 的既有测试文件中。
- 定向验证：该文件 5 passed；`py_compile`、Ruff 和 `git diff --check` 通过（仅有两个既有评测文件 CRLF 规范化提示）。这是当前工作树 Compose 配置的静态与单测证据，不代表已部署到共享运行栈；本轮未重建或修改共享容器。

### 长任务 OBO 身份委托闭环（2026-12-01）

- 复核发现，交互请求的用户 JWT 只在请求上下文中；长任务移交后 Worker 会建立新 Trace，无法拿到该 JWT，因此外部动态 MCP 的 OBO 只能 fail-closed，后台任务没有可用的用户委托能力。
- 新增 `task_delegated_credentials` 专表，密文必须带 `enc:` 前缀；写入只接受状态为 PENDING 的 `agent_chat_long` 任务，且按 task/user/tenant 查读。JWT 最长保留 30 分钟，不进入 `tasks.input` 或 LangGraph checkpoint，不保存 refresh token。任务终态通过数据库触发器删除密文；读取时重新验签、匹配用户/租户/过期时间并查 Redis 会话键；每次 OBO 出站前再查一次会话闸。Redis 不可用、退出登录或令牌到期时不委托。
- `TaskGraphExecutor` 只在执行上下文里绑定令牌；Trace 登记清理沿用执行 scope，任务执行结束后清除当前执行上下文。暂停/等待超过 JWT 有效期后不会自动续期；任务所有者可携带新有效令牌恢复暂停/等待任务，服务端重新验签、检查会话并更新密文。若更新时任务状态已改变，API 返回 409 并提示刷新状态。不会用服务账号冒充用户。
- SUCCESS/FAILED/CANCELLED 触发器负责即时清理；新增 `tasks.delegated_credential_cleanup` maintenance 任务，每 5 分钟清除仍未终态但已经过期的密文。持久化读取/写入也会顺手清理到期记录，降低 beat 暂停时残留时间；对应测试锁定 beat 间隔、维护队列路由和清理失败可见性。
- 更新 ADR-0016、Tool/Skill 开发规范、MCP 运维手册和本任务验收映射；新增 OBO 撤销拒绝、任务加密凭证存取、Worker 上下文清理、长任务移交和 schema 清理契约测试，并加入 `rag_smoke`。
- 扩展隔离 PostgreSQL 用例：除跨进程读取、错误用户/租户不可见、所有者恢复 PAUSED 任务更新密文和过期清理外，还覆盖错用户/租户写入拒绝、非 `agent_chat_long` 任务及终态后写入拒绝，以及 SUCCESS/FAILED/CANCELLED 三种终态触发器逐一清除凭证。测试通过 `MCP_PERSISTENCE_TEST=1` 与本机 `_test` 数据库白名单保护，不写共享库；2026-12-01 在独立 512 MB PostgreSQL 容器中实跑，4 项持久化用例通过。
- 定向验证（PowerShell）：`$env:MCP_PERSISTENCE_TEST = '0'; D:/Python/python.exe -X utf8 -m pytest --confcutdir=backend/tests backend/tests/test_mcp_task_delegation.py backend/tests/test_mcp_delegation.py backend/tests/api/test_agent_chat_tasks.py backend/tests/mcp_registry/test_persistent_state.py -q`：36 passed, 4 skipped in 21.77s，退出码 0。4 项持久化用例在这次调用中因明确关闭 DB 门控而跳过；退出时 residue guard 因系统 PostgreSQL 缺少密码报 PoolTimeout。另已在任务专属 PostgreSQL 数据库单独启用门控运行，4 项持久化用例全部通过，详见本轮续工补充。

### 本次续工补充（2026-12-01）

- 扩展 `test_task_delegated_credential_refreshes_and_clears_at_terminal`：新增错误用户/租户写入拒绝、非 `agent_chat_long` 任务拒绝委托凭证，以及 SUCCESS/FAILED/CANCELLED 三类终态清理断言。修正测试状态流：PAUSED 恢复后先回 RUNNING 才可转 FAILED，遵循正式任务状态机。
- 发现委托凭证写入与任务终态迁移可能交错；`store_task_delegated_credential` 和 `refresh_task_delegated_credential` 现在先 `SELECT ... FOR UPDATE` 锁定任务行，再在同一事务写密文，并只清理该任务的过期旧凭证。新增单元守卫检查两条写路径都保留行锁；隔离数据库用例也拒绝终态后再次写入。
- 对后端改动执行 Ruff、`py_compile` 和 `git diff --check`，均通过。非数据库定向测试为 36 passed、4 skipped；数据库门控关闭的这组结果不作为触发器证据。
- 隔离数据库实跑 `MCP_PERSISTENCE_TEST=1 ... test_persistent_state.py -q`：4 passed in 10.04s，涵盖新增任务凭证断言和其他三类跨进程持久状态。Residue Guard 提醒测试库缺少 embedding 角色行；本组断言未依赖该角色。随后停止本任务唯一的 PostgreSQL 容器，保留 `mcp-enterprise-hardening-pg_mcp_pgdata` 数据卷。
- 设置隔离 PostgreSQL 环境后，`import backend.app.server` 返回 `agent-api-import-ok`；未启动 ASGI lifespan 或执行 `/health`。导入期间日志明确表明 `API_KEY` 未配置，因此仅证明当前代码模块可在隔离数据库下导入，不证明服务可对外提供 API。
- PostgreSQL 停止后宿主可用内存约 1.10 GB，仍低于 2 GB；未启动完整栈或构建。

### 业务域工具目录补齐（2026-12-01）

- 对照图片 5–15 个业务工具的建议，从现有 RAG/SQL 能力补齐真实只读操作：knowledge 增加授权来源检索和知识库目录；data 增加可见表结构、受策略校验的查询范例和只读 SQL 预检。knowledge/data 当前各 5 个工具；results 保留单一跨域分页基础工具，不拆分动作或重复注册。
- RAG 来源检索先核验用户、租户、知识库及文档权限，沿用 RAG 审核可见性过滤；最多返回 10 个去重来源，原文每段最多 1200 字并通过 `untrusted_snippet` 字段明确为不可信输入，文件名只返回 basename。知识库目录只输出当前授权范围的展示字段并按最多 20 条分页。
- SQL 表结构使用当前主体的 SQL 表域过滤和 `get_browse_columns()` 敏感列过滤；范例逐条通过 `SQLPolicyGuard` 后才可见；预检复用同一 SQL 策略门，只返回可见表、行上限及行范围状态，不执行 SQL、不回传改写语句或绑定参数。
- `backend/tests/test_mcp_server_domains.py` 守卫 knowledge/data 至少 5 个、每 Server 不超过 15 个，results 明确作为共用基础工具；`backend/tests/test_mcp_business_tools.py` 覆盖目录/来源的权限过滤、分页、片段裁剪、路径脱敏、SQL 表和列约束、范例校验，并实际构建 MCP 工具清单验证新工具 JSON Schema。
- 把 `backend/tests/test_mcp_business_tools.py` 加入 `rag_smoke.yml`，同步 ADR-0016、Tool/Skill/MCP 开发规范、MCP 运维说明和本任务验收矩阵。
- 定向验证：`D:/Python/python.exe -m pytest backend/tests/test_mcp_business_tools.py backend/tests/test_mcp_server_domains.py -q`：16 passed in 20.99s；Ruff、`py_compile` 和 `rag_smoke.yml` YAML 解析通过。测试进程结束时统一启动逻辑尝试连本机 PostgreSQL 并因未提供密码记录 PoolTimeout；这不影响本组 mock/Schema 断言，不作为数据库验证证据。
- `git diff --check` 通过，仅提示两个既有评测文件的 CRLF 规范化警告。宿主内存低于 2 GB；没有重建/启动容器。此前 runtime smoke 的 6 工具结果早于本次变更，最新 11 工具的容器内协议清单尚未重验；待可用内存恢复到项目线后再用本 Worktree 代码验收。
- 剩余发布前证据仍包括真实 Router 向量库评测与 Provider usage、Agent API ASGI lifespan/健康、真实 OAuth/OBO IdP、Codex Security 差异扫描，以及当前 MCP 服务代码版本的隔离容器重建。Celery Worker 会话撤销此前列为未验收；现已由本文末尾的真实 Worker 隔离测试关闭。其余项目没有用离线测试替代。

### HTTP API 动态工具响应限额与日志脱敏（2026-12-02）

- 复核图片中的“输出瘦身”和“零密钥上下文”时发现，HTTP API 动态工具之前使用 `client.request()` 将完整响应读入内存；`MCP_UPSTREAM_MAX_RESPONSE_BYTES` 只覆盖标准 MCP 客户端，没有覆盖同一 `mcp_dynamic` 的 HTTP API 传输适配器。成功日志与连接错误还会包含渲染 URL，路径参数可能带用户数据。
- HTTP API 适配器现改用流式响应，在读取前检查 `Content-Length`，并按解压后字节数使用同一 `MCP_UPSTREAM_MAX_RESPONSE_BYTES` 限制响应；无长度和压缩响应也按流计数。只读超限返回分页/裁剪修复提示；已发出的写请求超限按结果未知处理，交给既有幂等账本阻止盲目重试。
- 成功日志现在只记录方法、状态码、响应字节数和耗时；连接错误统一提示检查出口、DNS、TLS 和上游健康，不回显 URL 或异常原文。同步把 HTTP API 适配器的大小上限、错误和日志契约写入 ADR-0016、Tool/Skill 开发规范、MCP 运维手册和本任务验收矩阵。
- 定向验证：`D:/Python/python.exe -m pytest --confcutdir=backend/tests backend/tests/test_http_tool_client_idempotency.py -q`：8 passed in 18.18s，覆盖幂等键透传、写操作未知结果、普通/压缩响应超限以及日志和网络错误 URL 脱敏。进程退出时既有测试 residue guard 因本机 PostgreSQL 未配置密码出现 15 秒 `PoolTimeout`；本组测试不访问数据库，该日志不作为数据库验收证据。Ruff 与 `py_compile` 通过；`git diff --check` 通过，仅有两个既有评测文件的 CRLF 规范化提示。
- 当前内存复查为 1.37 GB，低于 2 GB，不启动或重建容器；共享 `agent` Compose 项目仍由其他工作树使用，未触碰。最新 HTTP API 代码已进 `rag_smoke.yml` 中已有的定向测试项。
- Codex Security 的本地 Diff setup 已成功解析本任务 Worktree、基线 HEAD 与工作树快照摘要；随后启动器仍返回 `Review changes requires a non-bare Git worktree with a resolvable HEAD`，未返回 `scanId`，因此没有生成或提交虚假的扫描产物。Daybreak 账号检查为 `not_granted`。高风险安全差异扫描保持 `UNVERIFIED`，待扫描服务能接受已验证的工作树后再完成；本地代码测试不能替代该项。

### 固定目标传输层重复执行 SSRF 策略（2026-12-02）

- 复核 DNS pinning 的实际边界时发现，`pinned_addresses` 原本依赖调用者传入前已经过 URL 守卫；传输工厂本身没有再次检查拨号 IP，内部误用可能把私网固定地址送入网络后端。
- MCP、HTTP API、OAuth OBO 和 HTTP 探活的固定传输现在在建立 HTTPX Transport 前再次检查全部 IP。私网地址默认拒绝；只有已审核 `network_scope=private` 的调用显式传入允许标志时才放行；云元数据地址始终拒绝。URL 使用字面 IP 时，固定地址还必须与该字面 IP 一致。
- 更新 ADR-0016、Tool/Skill 开发规范、MCP 运维说明和本任务验收行，明确地址策略在 URL 校验层与实际传输层各执行一次。`test_mcp_pinned_transport.py` 增加默认私网拒绝、显式私网连接、元数据拒绝和字面 IP 不匹配用例，并仍验证真实 HTTP 请求只连接已校验地址且保留原 Host。
- 定向验证命令覆盖固定传输、URL 守卫、MCP 发现/响应限额、HTTP API 幂等、OAuth/OBO、连接探活、动态注册运行时、12306/知乎客户端、额度运行时和 Provider 契约：204 passed in 25.89s。测试退出阶段的共享 residue guard 因本机 PostgreSQL 未提供密码记录 PoolTimeout；该测试组不构成数据库连通或迁移验收。
- 本轮相关 Python 文件 `py_compile`、Ruff、`rag_smoke.yml` YAML 解析通过；固定传输与 URL 守卫测试已列入 `rag_smoke`。本轮未重建代码服务或容器，不能把此前镜像验收外推至最新代码；共享 `agent` Compose 服务仍由其他工作树使用。Codex Security 扫描仍无 scanId/报告，保持 `UNVERIFIED`。
- `git diff --check` 通过，仅保留两个既有评测文件的 CRLF→LF 规范化提示；收尾 `scripts/worktree_lifecycle.ps1 -Action Audit -RefreshRemote` 退出码 0，主工作树 tracked 修改为 0、原有 27 项 untracked 保留，本任务工作树记录为 75 项修改与 38 项 untracked，未清理或改动其他工作树。

### 补齐租户限流持续回归（2026-12-02）

- 对照新增 MCP 测试与 `rag_smoke` 门禁清单时发现，跨域 Redis 租户限流测试虽已实现，但未被 CI 定向运行。已将 `backend/tests/test_mcp_tenant_rate_limit.py` 加入 `rag_smoke.yml`，并在任务验收矩阵标出它覆盖的租户窗口隔离和生产 Redis 故障拒绝。
- Ruff 检查同时发现该新模块异常名不符合仓库规则且 import 顺序不规范；已改为 `MCPRateLimiterUnavailableError` 并整理 import。
- 定向测试 6 passed in 18.52s；`py_compile`、Ruff 和 YAML 解析通过。pytest 退出时通用 schema residue guard 仍因本机 PostgreSQL 未提供密码记录 PoolTimeout；此用例使用假 Redis，不构成数据库验收。
- 本机可用内存约 1.18 GB，仍低于 2 GB 门槛，共享 `agent` Compose 有 12 个运行容器；本轮不启动隔离栈或重建服务。最新部署验收仍待资源条件满足。
- 自动核对新增 MCP 回归与 CI 清单又发现，纯本地 HTTP 桩的 `test_mcp_probe_redirect.py` 尚未进入 `rag_smoke`；现已一并纳入，并把 Gateway 验收映射链接到该跳转拒绝测试。它不访问外部网络、数据库或 Redis。
- 跳转探活测试本机复跑 2 passed in 20.05s；Ruff、`py_compile` 与工作流 YAML 解析通过。退出阶段仍有项目通用 `TaskService.ensure_schema` PostgreSQL 无密码 PoolTimeout 日志，与该 HTTP 桩测试无关。
- 再次自动比对所有变更/新增 MCP 治理测试路径与 `rag_smoke.yml`，未发现遗漏。收尾工作树审计退出码 0：主树 tracked 修改 0、原有 untracked 27 项，本任务树 75 项修改与 38 项 untracked，其他工作树未改动；当前可用内存约 648 MB，12 个共享 Compose 容器仍运行，未启动或重建容器。

### Redis 租户窗口统一使用服务端时钟（2026-12-02）

- 复核跨 Worker 限流窗口时发现 Lua 脚本使用各服务进程传入的本机时间；时钟偏快的 Worker 可能提前清理仍在有效期的请求，削弱共享限额。现在 Lua 脚本内部通过 Redis `TIME` 读取唯一时间基准，本机时钟只用于开发环境无 Redis 的进程内降级窗口。
- 新增专用 Redis 集成用例：两个限流实例共享同一租户窗口、另一个租户独立计数，并禁止用 Worker 时钟；测试只接受无凭据 loopback Redis 6380/DB 15，使用随机租户键并在结束时删除。`rag_smoke` 静态 job 增加临时 Redis 7 服务，映射到本机 6380，并注入专用 DB 15 URL；真实 Lua 执行验收将在该隔离 CI 服务中完成。
- 本机 `pytest --confcutdir=backend/tests backend/tests/test_mcp_tenant_rate_limit.py -q`：6 passed, 1 skipped。被跳过的是要求 CI 专用 Redis 的真实 Lua 跨实例用例；本机没有启动 Redis/Docker，也没有连接共享 Redis。退出时项目 residue guard 因本机 PostgreSQL 未提供密码记录 PoolTimeout，与限流测试无关。
- `py_compile`、Ruff 和 `rag_smoke.yml` YAML 解析通过。CI 上真实 Redis 集成尚未取得运行结果，因此该项仍标记为待 CI 验证；最新 MCP 服务镜像重建仍受当前低内存与共享栈隔离规则限制。
- 最终本机复跑 6 passed, 1 skipped in 18.17s；跳过项为仅由 CI Redis 服务运行的真实 Lua 集成。`git diff --check` 通过。工作树审计第一次因 GitHub 远端刷新失败，立即重试后退出码 0；没有提交、清理或触碰其他工作树。本轮最后资源读数约 1.1 GB，故不构建/启动容器。

### 持久用户确认代码自查（2026-12-02）

- 对 89 个变更/新增 Python 文件的 lint 结果与基线逐项对照，确认新增 `ApprovalStorageUnavailable` 异常命名不符合 Ruff 规则；已统一更名为 `ApprovalStorageUnavailableError`，并同步更新 MCP 路由和治理测试引用。
- 同次对照发现 PostgreSQL 确认存储类重复定义了 `expire_pending_user_confirmation()`；删除后置的重复实现，保留原有 SQL 更新逻辑，避免后续修改只改到被覆盖的定义。
- 定向检查：3 个受影响 Python 文件 `py_compile` 通过，Ruff 对 `F811`/`N818` 检查通过；`backend/tests/security/test_tool_approval.py`、`backend/tests/api/test_mcp_user_confirmation.py`、`backend/tests/tool_governance/test_runtime.py` 共 37 passed in 21.90s。退出时项目通用 residue guard 因本机 PostgreSQL 无密码连接失败并跳过，不构成本轮数据库运行证据。
- 本次只清理本任务引入的静态检查问题；没有改变持久确认协议，也没有新增迁移。真实 PostgreSQL 并发/跨 Worker 确认验收仍以既有隔离数据库用例及后续运行证据为准。

### 生产发布门禁补充 MCP 检查（2026-12-02）

- 核对发现现有生产 Release Gate 覆盖登录、跨租户任务访问、业务链路、Worker、Provider 和观测，但没有 MCP 协议入口验收。新增 Gate 13：读取当前 Compose 中正在运行的 `mcp-service`/分域服务，经 APISIX 拉取每个活动入口的 OAuth protected-resource 元数据，并与生产配置的 issuer/resource URL 精确比对；随后不带 Bearer 和平台 API Key 请求 `tools/list`，要求返回 401，且 `WWW-Authenticate` 中的元数据 URL 主机和路径必须与该入口配置的 resource URL 一致。
- Gate 13 只做元数据读取和匿名工具目录请求，不调用业务工具、不接触生产租户数据、不需要长期令牌。生产发布工作流仅把 issuer/resource 公开 URL 注入临时权限为 0600 的 Release Gate 环境文件；OAuth client ID/secret 不传给 Gate，临时文件执行前删除。真实令牌的 scope、用户/租户授权、工具输出和业务调用由隔离测试与后续生产专用账号验收覆盖；项目外 IdP 不作为前置条件。
- 将 `scripts/release.sh`、Release Gate 文案、生产运维说明和本任务验收矩阵更新为 13 门；将 Gate 主流程 smoke 与 readiness 用例加入 `rag_smoke.yml`，并扩展生产工作流契约测试，确认发布只透传公开 URL、不透传 OAuth client secret。
- 定向验证：Release Gate readiness/smoke `27 passed`；生产发布工作流契约 `1 passed`；相关 Python `py_compile` 和 Ruff 通过；`rag_smoke.yml`、`deploy-production.yml` YAML 解析通过。pytest 公共清理钩子因本机 PostgreSQL 无密码配置打印 PoolTimeout/认证错误，但测试通过，未连接生产数据库。
- 当前任务分支未提交、未发布，故 Gate 13 尚未在生产运行；生产实际路由、真实 IdP 元数据与生产配置的逐项比对仍待后续经 PR 与已审批发布流程验证。当前宿主可用内存约 1.55 GB，低于项目 2 GB 门槛，本轮未启动容器或重建镜像。
- 进一步检查部署顺序发现，MCP OAuth 缺项原本会等服务切换后才由 Release Gate 发现。现将生产预检扩展为切换前校验 `ENVIRONMENT=production`、OAuth 模式、必填 issuer/resource/introspection/client ID/secret、默认入口 resource 路径、APISIX 上游 Host 白名单，以及 `mcp-domains` profile 启用时的三个分域资源 URL。错误只报告变量名和约束，不回显配置值或密钥；新增配置合同用例覆盖认证降级、缺失配置、错误路径、非 HTTPS 分域 URL 和 Host 白名单缺失。相关 3 个生产部署合同用例通过；`py_compile`、Ruff、两个工作流 YAML 解析和 `git diff --check` 通过。以上是本地配置合同证据，不是生产运行验收；生产门禁仍须在已审批部署后实跑。
- 复核 Gate 13 的 challenge 判定后发现，旧逻辑只找元数据路径子串；错误主机若复用相同路径可能误通过。现改为解析 `resource_metadata` URL，并与生产 resource URL 推导出的完整 HTTPS 主机/路径比较；同时发现匿名拒绝不会触发 IdP，故新增每个运行入口的随机无效 Bearer 探测，要求 IdP 正常 introspection 后返回 401，服务端/IdP 不可用的 503 阻止发布。错误主机、重复歧义引用、未启用 OAuth、无 MCP 服务、metadata 漂移和 IdP 不可用均有回归用例。Gate readiness 与主流程 smoke 共 30 passed；Ruff 和 `py_compile` 通过。pytest 退出时公共 residue guard 因本机 PostgreSQL 无密码记录 PoolTimeout，没有连接生产数据库。Gate 13 仍未在真实生产发布执行。
- 检查本机端口映射确认 `127.0.0.1:6380` 属于共享开发栈 `agent-redis-broker`，不是 CI 专用 Redis。未对其运行跨实例集成测试；真实 Lua 集成仍待 `rag_smoke` 独立 Redis 服务执行。本机可用内存约 1.7 GB，低于 2 GB，未启动或重建容器。
- 当前 Codex Security 插件的差异扫描启动仍以“requires a non-bare Git worktree with a resolvable HEAD”拒绝，虽然 setup 已验证这是有效 worktree 并生成精确快照摘要；未返回 `scanId`，按插件流程没有重试或伪造报告。完整高风险差异审查保持 `UNVERIFIED`。

### 租户限流真实 Redis Lua 跨实例验证（2026-12-02）

- 本机 `6380` 映射到共享 `agent-redis-broker`，不能拿来做集成测试。已给专用测试增加显式本机隔离模式：CI 仍固定使用回环 `6380`；只有设置 `MCP_TENANT_RATE_LIMIT_TEST_LOCAL_REDIS=1` 时，才允许使用回环 `6381`，其余条件仍限制无凭据、Redis DB 15。
- 使用缓存的 `redis:7-alpine` 镜像建立独立 Compose 项目 `mcp-enterprise-governance-redis-test`，容器限额 128 MB / 0.5 CPU，端口只绑定 `127.0.0.1:6381`，不开持久卷；用本任务代码实跑 `backend/tests/test_mcp_tenant_rate_limit.py`：7 passed in 18.50s，包含真实 Redis Lua、两个 limiter 实例共享同一租户计数、其他租户独立及 Redis TIME 服务端时钟。退出时项目公共 PostgreSQL residue guard 因本机 PG 无密码记录 PoolTimeout；该测试没有数据库依赖，也未连接业务数据库。
- 验证后按 Compose project/container 标签确认资源归属，停止并移除该唯一临时 Redis 容器和网络，删除临时 Compose 文件；共享 `6380` broker 与其他 Compose 服务保持运行。宿主可用内存从约 2.12 GB 降到容器运行期间约 2.02 GB，未启动其他服务或重建镜像。

### 隔离 Router 评测前置检查（2026-12-02）

- 重新核对任务专属 PostgreSQL 容器标签、Compose 项目、5547 回环端口和独立数据卷后，只启动该容器并确认 healthy；数据库列表确认 `agent_memory_test` 属于该隔离实例。检查结束后停止容器并保留数据卷，共享 PostgreSQL 未访问。
- 隔离库尚无 `rag_vectors` 路由索引；工作树默认向量配置仍指向 `agent_memory`，真实评测必须显式改为隔离库。运行时 `EMBEDDING_PROVIDER=cloud`，当前无可用 API Key；本机 `127.0.0.1:8088/healthz` 可响应但 `ready=False`，不能生成真实查询向量。未启动会静默降级的评测，也未把它记作召回结果。
- 因缺少隔离测试库可用的已登记 Embedding Provider/凭据，真实 `HierarchicalRouter.route()` 向量召回评测仍为 `UNVERIFIED`。恢复条件：为隔离测试运行时提供符合项目 Provider/专门绑定规则的可用 Embedding 服务，且服务健康后，再用显式 `*_test` 库和 `--allow-index-mutation` 运行评测；不得借用共享库或生产凭据。

### MCP 业务域目录定向复跑（2026-12-02）

- 在当前任务 Worktree 复跑 `backend/tests/test_mcp_server_domains.py` 与 `backend/tests/test_mcp_business_tools.py`：16 passed in 21.78s，覆盖域 Server 工具规模/静态写工具拒绝，以及知识来源和目录授权过滤、分页、SQL 只读策略、Schema 生成等契约。
- pytest 进程退出清理阶段的通用 residue guard 因本机 PostgreSQL 5432 未配置密码而跳过；测试本身通过，未连接生产或共享业务数据库。此次只更新验收记录，未改业务代码。

### MCP Schema 与延迟加载契约复跑（2026-12-02）

- 在当前任务 Worktree 复跑 `backend/tests/test_planner_tool_search.py`、`backend/tests/orchestration/test_tool_schema.py`、`backend/tests/mcp_registry/test_specs.py`、`backend/tests/test_mcp_context_eval.py`：49 passed in 24.31s。覆盖 Planner Top-K 搜索与完整 Schema 延迟加载、Schema 约束、注册契约及目录压力上下文评测。
- pytest 通用 residue guard 因本机 PostgreSQL 5432 无密码连接失败而跳过；这组测试结果不依赖数据库，也未访问生产数据。未运行 Docker 构建或容器测试。

### MCP 输出、协议与传输边界复跑（2026-12-02）

- 首次合跑 `test_mcp_output.py`、`test_mcp_protocol.py`、客户端发现/响应上限、stdio、探活重定向及固定目标传输测试时，发现 `describe_table` 描述为 49 个字符，未达到既有的 50 字符描述守卫。其适用场景和边界原本已具备；将“读取”明确为“仅读取当前用户可访问…”，没有降低测试门槛。
- 修正后同一组 7 个测试文件复跑：56 passed in 25.52s。`mcp_servers/servers/sql.py` 的 `py_compile`、Ruff 和 `git diff --check` 均通过。通用 residue guard 仍因本机 PostgreSQL 认证未配置而跳过，不影响这组测试。

### OAuth、委托、用户确认与 Tool Governance 定向复跑（2026-12-02）

- 将 `MCP_PERSISTENCE_TEST=0` 明确设为关闭数据库集成门控后，复跑 OAuth、动态/长任务委托、MCP 用户确认、Tool Approval 和 Governance Runtime 六组测试：87 passed in 23.12s。该结果仅证明单进程/协议契约行为；隔离 PostgreSQL 的持久化证据仍引用此前独立数据库实测，不把本次跳过数据库的运行当作跨 Worker 证据。
- pytest 公共 residue guard 仍因本机 PostgreSQL 5432 无密码而跳过；本轮没有连接共享或生产数据库。

### 动态 MCP 数据库 E2E 纳入 PR Smoke（2026-12-02）

- 对照任务验收矩阵与 `.github/workflows/rag_smoke.yml` 发现，已有数据库级动态 MCP E2E 虽覆盖发现、Schema 漂移、待重审、未审核/跨租户拒绝和停用即时生效，却未纳入 PR 回归清单。确认该 Job 已启动临时 PostgreSQL、应用全部登记迁移，并且该测试只连接本机随机端口 Mock MCP Server 后，将 `backend/tests/test_mcp_dynamic_e2e.py` 加入定向回归。
- 在 `tests/evaluation/test_rag_ci_workflow_contracts.py` 增加工作流路径守卫，防止该 E2E 被后续移出 CI；在 `TASK.md` 记录测试边界及其不替代真实上游、OAuth/OBO 和生产路由验收的范围。
- 工作流契约测试 7 passed in 1.09s；YAML 解析与工作流路径检查通过，`git diff --check` 通过。当时本机内存低于 2 GB，未启动隔离 PostgreSQL；随后在任务独立 PostgreSQL 上的实跑结果见本文件末尾“动态 MCP E2E 隔离数据库实跑与测试夹具修复”。

### MCP PR Smoke 路径与迁移分类守卫修复（2026-12-02）

- 真实执行迁移完整性用例时发现 157/158 两个 MCP 迁移未分类，原 `rag_smoke` 预检会在 PR 上失败。确认它们只改变工具确认账本与 MCP OAuth/OBO 状态，不涉及模型推理、RAG 检索或计费后，登记为 `non_ai`。
- 路径检查还发现 `mcp_servers/`、MCP registry、动态 MCP Skill、工具治理、MCP API 和相关测试路径没有统一触发 PR Smoke。新增 PR-only 免费触发前缀，并将外部 MCP 客户端和 MCP 配置明确归为非付费 RAG；保留 `mcp_servers/servers/rag.py` 对主分支 RAG 评测的触发。新增守卫验证 MCP 改动只触发 PR 免费门禁、MCP RAG Server 仍触发主分支检索评测。
- `tests/test_rag_smoke_path_filter.py` 与 `tests/evaluation/test_rag_ci_workflow_contracts.py` 共 30 passed in 6.98s；`rag_smoke.yml` YAML、三个 Python 文件 `py_compile`、Ruff、`git diff --check` 均通过。当时数据库级动态 MCP E2E 只完成 CI 登记，尚未本机实跑；随后实跑结果见本文件末尾“动态 MCP E2E 隔离数据库实跑与测试夹具修复”。
- 在非 AI 迁移分类测试中又补上 157/158 的 PR-only 断言，确保两项迁移在 PR 触发免费 Smoke、main push 不触发付费 RAG；相同两组过滤器/工作流契约测试复跑 30 passed in 6.63s。

### Router 召回评测的远程数据库保护（2026-12-02）

- 对真实 Router 评测入口复核发现，原隔离守卫只看数据库名后缀；远程生产主机若错误配置成 `_test` 名称仍可能通过。现在同时要求 PostgreSQL host 为 `localhost`、`127.0.0.1` 或 `::1`，保留 `_test`/`_eval` 后缀和显式 `--allow-index-mutation` 三项门槛；缺少 host 或远程主机均拒绝。
- 更新 `TASK.md` 的隔离边界说明。`backend/tests/evaluation/test_router_candidate_eval.py`：4 passed in 18.23s；评测脚本与测试文件的 `py_compile` 和 Ruff 通过。通用 pytest residue guard 因本机 PostgreSQL 认证未配置而跳过；没有连接数据库。真实向量召回仍待隔离 Embedding Provider 就绪后执行。

### 动态 MCP E2E 隔离数据库实跑与测试夹具修复（2026-12-02）

- 在本任务独立 PostgreSQL 项目（`127.0.0.1:5547`，仅测试数据库 `agent_memory_test` / `agent_business_test`）实跑此前已加入 PR Smoke 的数据库 E2E。首次失败定位为测试没有配置凭据加密密钥；生产连接创建必须拒绝明文落库，因此没有放宽生产校验。夹具现生成临时 Fernet key，并在测试收尾清理加密器缓存，不依赖本机 `.env` 或 CI secret。
- 完整 E2E 随后发现多工具写入测试直接调用底层适配器，缺少服务端可信幂等键；为模拟真实运行上下文，测试绑定唯一键以及租户、用户，并在退出时清理 ContextVar。没有绕过或降低生产幂等门禁。
- 定向单例先后通过；完整 `backend/tests/test_mcp_dynamic_e2e.py` 在 `MCP_PERSISTENCE_TEST=1`、独立 PostgreSQL 上最终复跑：16 passed in 24.93s。补上三个 Mock 服务的优雅停机后，仍有 2 条 Windows Proactor event-loop 收尾 `PytestUnraisableExceptionWarning`，根因尚未定位，测试退出码为 0；residue guard 提示测试库没有 embedding 角色，本组用例不使用嵌入服务。测试未连接共享业务库或生产环境。
- 测试文件 `py_compile` 与 Ruff 通过，`git diff --check` 通过；只有两个既有评测文件提示 CRLF→LF 规范化。
- 将测试密钥和可信幂等上下文要求补入本任务 E2E 契约。生产 Release Gate 13 仍只在经批准的生产部署后运行；本地 PostgreSQL E2E 不构成生产验收。
- 验证后按 Compose project 标签确认仅停止本任务容器 `mcp-enterprise-hardening-pg-postgres-1`，保留隔离数据卷；共享 `agent` 的 12 个容器未改动。此时宿主可用内存 1.79 GB，低于 2 GB，因此没有启动或构建其他服务。

### 锁定 MCP SDK 版本的协议与域目录复验（2026-12-02）

- 复用 `D:\tmp\mcp-enterprise-mcp130-overlay-20261130` 临时 Python 环境，实查 MCP SDK 1.30.0、FastMCP 3.4.10、Pydantic 2.14.1、pytest 9.1.1；执行 `backend/tests/test_mcp_protocol.py` 与 `backend/tests/test_mcp_server_domains.py`：24 passed in 26.07s。
- 这补足了协议和静态域目录对仓库锁定 MCP 版本的测试证据；Starlette/httpx 产生 1 条弃用警告。通用 `TaskService.ensure_schema` residue guard 因本机 PostgreSQL 无可用密码在 15 秒后超时，`MCP_PERSISTENCE_TEST=0` 下这组测试不需要该数据库；没有连接共享或生产数据库。
- 再以同一锁定环境执行输出裁剪、客户端发现/响应限额、stdio、探活重定向和固定目标传输六个测试文件：39 passed in 24.60s。Residue Guard 的本机 PostgreSQL 连接仍在 15 秒后超时；测试本身不依赖该数据库。
- 当时动态 MCP 数据库 E2E 仍只有主机 SDK 1.27.1 证据；该状态随后由下方锁定 SDK 的隔离数据库实跑更新。

### 持久审批故障恢复与生产门禁细化（2026-12-02）

- 代码复核发现审批存储进入内存降级后，即使 PostgreSQL 恢复，持久访问也会因缓存的内存 Store 与未清除的降级标记一直失败。现在持久访问会在降级态重试 PostgreSQL，成功后替换内存 Store 并清除标记；不会把故障期间的内存审批迁移成可信记录。
- 管理员批准/驳回改为必须使用持久 Store；持久存储初始化或连接池/数据库连接失败时，审批 API 明确返回 503。增加初始化失败后重试恢复、内存审批不能成为授权依据、运行期连接异常映射和批准/驳回 API 503 的回归覆盖。
- `backend/tests/security/test_tool_approval.py` 与 `backend/tests/api/test_operator_role_rbac.py`：初次运行 37 passed；加入运行期连接异常映射后复跑 38 passed in 19.90s。`py_compile`、Ruff、`git diff --check` 通过。pytest 退出清理时 residue guard 对本机 PostgreSQL 5432 在 15 秒后 PoolTimeout；定向用例通过，未连接共享或生产业务库。
- 更新 ADR 0016、MCP 运维说明和本任务验收矩阵。生产验收明确为获批部署后的独立门禁：记录 Commit/镜像/迁移、Gate 13、OAuth/租户边界、健康、限流与 Trace；只读 canary 用专用身份和数据，写 canary 需要另有批准的专用测试目标。没有生产部署证据的项目保持 `UNVERIFIED`。本次未部署、未访问生产环境。

### 动态 MCP E2E 锁定 SDK 隔离数据库复跑（2026-12-02）

- 复用任务专属 PostgreSQL 容器与数据卷（内存上限 512 MB、仅回环端口 5547），通过容器配置的 `mcp_test` 角色连接 `agent_memory_test` 和 `agent_business_test`；未启动共享业务库或完整栈。
- 使用锁定环境 `D:\tmp\mcp-enterprise-mcp130-overlay-20261130`（MCP SDK 1.30.0、FastMCP 3.4.10）运行 `backend/tests/test_mcp_dynamic_e2e.py`：16 passed in 28.18s。首次尝试因测试进程误设 `PGUSER=postgres` 导致迁移探测跳过和夹具清理认证失败；更正为隔离容器真实角色 `mcp_test` 后完整通过，没有改测试门槛或数据库内容。
- 测试退出含 2 条 Windows Proactor event-loop 清理警告及 1 条 Starlette/httpx 弃用警告；测试库缺少 embedding 角色的 residue 提示与本组用例无关。验证结束后停止唯一任务容器并保留数据卷；共享 `agent` 项目的 12 个容器未改动。

### 当前工作树服务级验收状态（2026-12-02）

- `docker compose ls` 显示共享项目 `agent` 有 12 个运行容器，Compose 配置同时引用主工作树和多个其他活跃 Worktree；共享栈没有运行 `mcp-service`。当前工作树没有 `.env`。
- 仓库 `devctl.bat rebuild backend` 会构建并重建 11 个后端服务（含 app、worker、RAG 与 MCP），并固定使用共享 Compose 项目名 `agent`。从本任务 Worktree 执行会影响其他会话运行的服务，因此本轮没有执行；不以共享主工作树中的旧镜像代替本任务代码验收。本任务 Worktree 的官方 Dockerfile 全锁构建现已单独通过，证据见本文末尾；共享 Compose 服务重建仍未执行。
- Docker 重建前本机可用内存约 2.13 GB，刚高于 2 GB 下限；当时未启动任务隔离的完整运行依赖。当前源码镜像虽已构建，但构建后可用内存低于 2 GB，最新镜像容器健康仍保持 `UNVERIFIED`。待资源恢复后使用独立、受限容器启动验收；不安排共享栈维护窗口前不从本 Worktree 重建共享服务。
- 生产 Gate 13、真实 OAuth 用户/租户验证、生产只读 canary 和受控写 canary均未运行。本任务未访问或部署生产；这些只能在获批生产发布后按运维清单执行，生产证据不会由本地测试替代。

### 当前 Worktree MCP 协议服务短时 HTTP 验收（2026-12-02）

- 使用锁定环境 `D:\tmp\mcp-enterprise-mcp130-overlay-20261130` 和临时 API Key，在 `127.0.0.1:18091` 启动当前 Worktree 的 `mcp_servers.protocol_app:app`。服务真实 lifespan 启动并进入 Streamable HTTP；`/health` 为 ok，`initialize` 返回 `agent-platform`，`tools/list` 返回 11 个工具。
- 相同进程检查缺少 API Key 返回 401、未允许的 Origin 返回 403；没有调用业务工具。日志显示因工作树未配置本机 PostgreSQL 密码，Memory 预热软失败；这次协议目录和授权拒绝检查没有依赖 PostgreSQL。
- 用会话控制停止服务后，确认 18091 无监听且没有遗留的该服务 Python 进程；本机可用内存约 2.36 GB。该证据证明当前代码的本机进程协议路径，不等价于 Docker 镜像、APISIX 入口或生产验收。

### 审批 API 回归纳入 PR Smoke（2026-12-02）

- 核对现有 CI 后确认 `backend/tests/security/test_tool_approval.py` 已在 `rag_smoke`，但新增加 503 语义的 `backend/tests/api/test_operator_role_rbac.py` 尚未加入。现已纳入定向清单，并把 `backend/app/api/routes/approvals.py` 与对应测试列为 PR 免费预检路径，避免触发付费 RAG 评测。
- 新增 CI 清单守卫，要求审批 API 用例持续留在 `rag_smoke`。`tests/test_rag_smoke_path_filter.py` 与 `tests/evaluation/test_rag_ci_workflow_contracts.py`：31 passed in 7.30s；路径过滤器与测试文件 `py_compile`、Ruff 通过；`git diff --check` 通过（仅有既有评测文件换行警告）。

### Compose 配置解析与当前工作树审计（2026-12-02）

- 对照所有 MCP/Tool Governance 测试文件与 `rag_smoke.yml`，本次新增或修改的持久状态、迁移登记、用户确认、审批 API、OAuth/OBO、租户限流、协议、输出和传输用例均在 CI 清单；未纳入的文件为未修改的既有测试或 `__init__.py`。
- 用仅含临时占位配置的空 `.env` 执行默认配置及 `mcp-domains` profile 的 `docker compose config --quiet`：通过。临时 `.env` 已删除；未启动容器、构建镜像、连接 IdP、数据库或生产服务。该结果只证明 Compose 合并与变量插值可解析。
- `git diff --check` 通过（保留两个既有评测文件的 CRLF 规范化提示）。最新 `scripts/worktree_lifecycle.ps1 -Action Audit -RefreshRemote` 退出码 0；本任务 Worktree 有 88 个已修改、40 个未跟踪文件，均保留，未提交或清理。共享 `agent` 项目仍有 12 个运行容器；宿主可用内存约 2.93 GB。Agent API 当前源码容器启动和 `/health`，以及当前 MCP 源码经 APISIX 的默认/分域路由与 401/403 边界 smoke 已通过；官方镜像构建、完整 Schema/Redis 就绪、真实 IdP/Router/Provider、差异安全审查和生产门禁仍为 `UNVERIFIED`。

### Celery Worker 会话撤销与 OBO 出口验收（2026-12-02）

- 新增 `backend/tests/test_mcp_worker_revocation.py` 与仅供测试注册的 Worker 任务；该用例运行真实 Celery solo Worker，并调用生产 `TaskGraphExecutor.execute()` 读取隔离数据库中的加密委托凭证、建立执行期 token 上下文。测试任务只把 task/user/tenant 和随机同步键放入 Celery 消息，不传令牌。
- Worker 确认 Redis 会话有效后暂停在隔离 Redis 同步点；测试进程删除该用户的会话键，再继续执行真实 `mcp_registry.resolve_headers()`。预期且实测得到 `oauth_delegation_context_inactive`，因此请求在 token 解密/Token Exchange 之前被拒绝。该测试未访问 IdP 或外网，也未执行业务工具。
- 本机使用任务专用 PostgreSQL `agent_memory_test`（127.0.0.1:5547）和临时 Redis（127.0.0.1:6382，DB 0–3）；测试随机生成 JWT/加密密钥。两轮运行中完整 `TaskGraphExecutor` 版本最终结果为 1 passed in 11.88s；`py_compile`、Ruff 及 PR Smoke 工作流契约测试通过。pytest 退出的通用 residue guard 提示隔离库未配置 embedding 角色；该用例不使用嵌入模型。
- 已把真实 Worker 验收加入 `.github/workflows/rag_smoke.yml` 的独立 PR Smoke 步骤，并用 CI 契约测试固定 Redis 服务、数据库分离和任务用例入口。测试只允许 CI 的专用 Redis 6380 或本机隔离 Redis 6382，并固定不同 Redis DB 编号；本机运行明确拒绝共享开发 Redis 6380。
- 清理核验：测试任务行、委托密文、会话与同步 Redis 键均无残留；Worker 进程已退出；临时 Redis 容器、网络和 Compose 文件已移除；任务 PostgreSQL 已停止并保留数据卷。共享 `agent` 项目的 12 个容器未改动。该证据关闭“真实 Celery Worker 会话撤销”隔离验收，但不替代真实 IdP/OBO token exchange 或生产验收。

### 当前源码 Agent API 容器启动验收（2026-12-02）

- 使用既有锁定依赖镜像 `mcp-enterprise-governance:locked-build-20261201`，将当前 Worktree 的 `backend/`、`mcp_servers/`、`scripts/` 只读挂载；这是源代码覆盖 smoke，不是用当前源码重新构建 Dockerfile。容器限额 768 MB / 1 CPU，仅连接任务专属 PostgreSQL `agent_memory_test` / `agent_business_test`；Redis、真实 Provider、Kafka、客服和旅游运行时均关闭或未接入，未调用业务工具或外部服务。
- FastAPI ASGI 启动全部完成，LangGraph PostgresSaver 建表成功，工具注册、Prompt 初始化和后台启动项完成；`GET /health` 返回 200、`status=ok`，迁移 packaged/applied 均为 `158_mcp_oauth_on_behalf_of.sql`（memory 库已应用 139 项迁移）。容器 `OOM=false`。
- 健康报告在隔离测试库中发现 `rag_vectors`、`rag_index_meta` 两张 RAG 运行时表缺失，故 `schema_consistency=drift`；当次只启动 Agent API，没有启动 `rag-service`。源码中 `rag-service` 的 startup 触发本地 pipeline 初始化，继而由 `PgVectorKnowledgeStore` 幂等建立这两张表，所以缺表与当次 API-only smoke 的启动范围一致，不能据此认定迁移漏建。Redis 被显式关闭，健康报告为 `unknown`。测试库没有生产 Provider 注册和只读账号配置，启动产生相应警告；没有发送真实模型请求。这些状态不能代表生产数据库或完整服务就绪。
- 测试容器已停止并删除，隔离 PostgreSQL 已停止且保留数据卷，环境文件中的测试凭据已清空，端口 18123 已释放；共享 `agent` 的 12 个容器未改动。该证据关闭 Agent API ASGI startup 与基本健康接口的“未验收”项，但不替代当前源码 Dockerfile 全锁构建、RAG/Redis 完整就绪、APISIX 路由或生产验收。

### 当前 MCP 入口与分域 APISIX 路由验收（2026-12-02）

- 用当前 Worktree 的 `mcp_servers/`、`backend/`、`scripts/` 只读挂载到既有锁定依赖镜像，并挂载当前 `apisix/apisix.yaml`、`apisix/config.yaml` 和插件目录。APISIX 与 MCP 服务运行在 `--internal` 隔离网络中，没有数据库、Redis、Provider 或外网；MCP Server 未发布宿主机端口，所有请求都从隔离网络客户端经 APISIX 进入。
- 对默认 `/mcp` 入口完成 MCP 2025-11-25 `initialize` 和 `tools/list`，实际发现 11 个工具；缺少 API Key 返回 401，不允许的 Origin 返回 403。
- 分别通过 `/mcp/domains/knowledge`、`/mcp/domains/data`、`/mcp/domains/results` 初始化并读取工具目录，均返回 200，工具数为 5、5、1；三域各自的缺 Key 与不允许 Origin 请求分别返回 401/403。该结果同时验证 APISIX 路径改写、上游 Host 改写、域选择和服务端 Origin 校验。
- 本轮没有调用工具执行，不证明业务数据库、真实 OAuth/OBO、Redis 跨实例限流或生产身份授权。四个临时服务容器和隔离网络已移除；共享 `agent` 的 12 个容器未改动，宿主可用内存约 2.93 GB。该证据关闭当前代码的 APISIX MCP 默认/分域协议转发冒烟项，不替代官方 Dockerfile 构建与生产 Gate 13。

### 当前源码官方 Dockerfile 全锁构建（2026-12-02）

- 从当前 Worktree 使用仓库 `Dockerfile` 与 BuildKit 缓存构建：`docker buildx build --builder desktop-linux --progress=plain --load --resource memory=1g --resource cpuset-cpus=0-1 --build-arg GIT_COMMIT=d947438adb6d10062e1645131b64261443457154 --build-arg BUILD_TIME=2026-12-02 --build-arg GIT_DIRTY=true --tag mcp-enterprise-governance:current-20261202 .`；退出码 0，完整安装 `requirements-lock-runtime.txt` 与 CPU Torch 锁定依赖，源码层来自本 Worktree。
- 镜像为 `sha256:c2a0798525ed4c5bfc32c4aa65a1feefc0f9d7a2a33c15a7c14b502d9aeec1ac`，大小 4,219,046,388 字节；镜像标签与环境变量均记录当前 HEAD `d947438adb6d10062e1645131b64261443457154` 和 `GIT_DIRTY=true`，默认用户为非 root `appuser`。BuildKit 输出只有既有打包告警：builder 未复制 README、`project.license` 表格写法将来需更新；未影响构建。
- 构建期间没有启动第二套 Compose 栈或替换共享镜像。完成后共享 `agent` 仍有 12 个容器；宿主可用内存读数降至 1.58 GB，随后复核为 1.70 GB，均低于 2 GB 下限。因此只验证了镜像构建与元数据，尚未启动这个最新镜像或核验其容器健康；待资源恢复后再做受限单容器验收，不重建共享服务。

### Codex Security 差异扫描启动故障复核（2026-12-02）

- 按安全差异扫描流程读取工作树并运行 setup 校验；setup 返回有效工作树、有效 HEAD 和内容摘要 `codex-security-snapshot/v1:sha256:0f8352a013538956481820f0d9a8be3ea2d1568e46a282c26c892d593f109951`。随后对这个确切快照启动一次扫描，仍被工具以 `Review changes requires a non-bare Git worktree with a resolvable HEAD.` 拒绝；本地 HEAD 可正常解析，且没有返回 `scanId`。
- 未创建扫描报告或替代产物。正式差异安全审查继续标记 `UNVERIFIED`；需等扫描服务能接受该已验证的本地 Worktree 后再继续，不能将定向测试或人工自查说成完整安全审查。

### 离线 MCP 上下文基准复跑（2026-12-02）

- 使用当前 Worktree 的 Planner、63 条固定候选数据集和合成 1000 行结果，运行 `backend/evaluation/run_mcp_context_eval.py --catalog-sizes 16,24,32,100`；JSON 报告保存在临时目录 `D:/tmp/mcp-context-eval-20261202.json`，没有写入仓库或连接 Provider。
- 当前实际可见目录为 16 个工具，低于延迟加载阈值 20；完整 Schema 的估算成本为每请求 6601 Token，当前机制节省 0%。使用合成工具扩容后，24/32/100 工具目录的估算 Schema 节省分别为 85.67%/86.98%/88.42%。固定候选快照 54 个有目标样本的 Recall@1/2/3 都是 100%，但这些候选预先存在评测数据中，不能当成在线 Router 搜索结果。
- 合成输出样本含 1000 条记录：完整结果估算 226599 Token，首屏 20 条加结果引用估算 4789 Token，首屏估算减少 97.89%；50 页能完整还原 1000 条且无字段截断。结果存储仍是模拟实现。
- Python 测试 `backend/tests/test_mcp_context_eval.py`：3 passed in 21.52s。Token 计数器标记为 calibrated estimate；基准未调用真实 Provider、在线 Router、结果数据库或生产环境。Planner 预热及 pytest 公共 residue guard 曾因本机 PostgreSQL 缺少密码报连接错误，不影响离线断言，也不构成数据库验证。真实 Router 命中率、Provider usage 与业务成功率仍待隔离向量库和已登记 Provider 验收。
- Router 评测脚本隔离库守卫用例 `backend/tests/evaluation/test_router_candidate_eval.py`：4 passed in 18.23s；两份评测脚本 `py_compile` 与 Ruff 均通过。pytest 公共 residue guard 仍因本机 PostgreSQL 无密码打印 PoolTimeout；本组不使用数据库。当前主机可用内存复核为 1.42 GB，低于 2 GB 运行线，共享 Docker 项目有 12 个容器；本轮未启动或重建容器。

### 修复委托凭证终态并发竞态（2026-12-02）

- 手工审查发现 `task_service._get_pool()` 把 PostgreSQL 连接设为 `autocommit=True`，但凭证首次写入和刷新原先只执行单条 `SELECT ... FOR UPDATE`，之后才分别删除/插入/更新。自动提交会在 SELECT 结束时释放行锁；任务取消的终态触发器可能先清理，再被竞态中的 INSERT 重新留下密文。
- `store_task_delegated_credential()` 与 `refresh_task_delegated_credential()` 现显式开启 `conn.transaction()`，让行锁覆盖状态检查和凭证写入。离线单测也断言两条路径确实进入事务。新增参数化 PostgreSQL 并发验收：分别覆盖 PENDING 保存、PAUSED 刷新与 CANCELLED 更新竞争，观察终态更新等待行锁，并确认触发器最终删除凭证；`rag_smoke` 已包含该测试文件。
- 用本机 PostgreSQL 18.4 新建只监听 `127.0.0.1:5548` 的临时 `_test` 数据库实跑 `backend/tests/test_mcp_task_delegation.py`：11 passed in 8.89s，含两条真实并发路径。`py_compile` 与 Ruff 通过。通用测试清理钩子因临时库未初始化 Provider 业务表而打印 `UndefinedTable`，测试退出码仍为 0；该库只建了任务测试所需结构，没有执行全库迁移。
- 验收后已停止临时 PostgreSQL，端口 5548 无监听，临时密码文件已删除；测试数据目录保留在 `D:/tmp/mcp-enterprise-hardening-pg-20261202`。没有启动 Docker、连接共享数据库或改动共享栈。当前可用内存约 1.24 GB。

### 长任务凭证并发修复的 CI 路径守卫（2026-12-02）

- 将 `backend/services/task_service.py` 加入 PR 免费静态预检路径，避免今后只改任务凭证状态代码时漏掉并发回归；该路径不触发 main push 的付费 RAG 评测。
- 新增过滤器守卫并运行 `tests/test_rag_smoke_path_filter.py` 与 `tests/evaluation/test_rag_ci_workflow_contracts.py`：32 passed in 6.90s。首次运行新守卫时发现路径只被分到“不触发付费 RAG”而未分到“PR 免费预检”，已修正分类后复跑通过。
- 相关源码差异 `git diff --check` 通过。此次只验证 CI 路径判定和工作流契约，没有启动 Docker 或生产服务。
- 同轮 `scripts/worktree_lifecycle.ps1 -Action Audit -RefreshRemote` 退出码 0；本任务仍有 88 个已修改和 40 个未跟踪文件，均保留未提交。该次路径守卫核验时，共享 Docker 的 `agent` 项目仍为 12 个运行容器，宿主可用内存 1.42 GB；没有为该次核验启动或停止容器。

### Redis 租户限流跨实例验收（2026-12-02）

- 用已缓存的 `redis:7-alpine` 镜像启动单个临时容器，限制 96 MB 内存、0.25 CPU，仅绑定 `127.0.0.1:6381`，不挂载数据卷；使用测试专用 Redis DB 15 运行 `backend/tests/test_mcp_tenant_rate_limit.py`。结果 7 passed in 18.64s，真实 Lua 脚本在两个独立限流器实例间共享窗口，并验证超限与租户隔离。
- 测试退出阶段通用 residue guard 因本机 PostgreSQL 5432 无可用密码记录 `PoolTimeout`；pytest 退出码为 0，7 项测试均通过。该记录不代表 PostgreSQL 验收。
- 临时 Redis 已停止并自动移除；6381 无监听，共享 `agent` 项目仍为 12 个容器。未连接共享 Redis/数据库、未启动完整 Compose 栈；宿主可用内存最新读数为 1.34 GB。

### 用户确认跨 Worker 并发消费实测（2026-12-02）

- 将持久确认集成测试扩展为两个独立 PostgreSQL Store/连接池同时消费同一条已批准确认记录，要求恰好一个请求成功，另一个被拒；后续重复消费仍返回拒绝。该用例沿用 `rag_smoke` 已登记的 `backend/tests/mcp_registry/test_persistent_state.py`。
- 使用既有任务专属 PostgreSQL 容器 `mcp-enterprise-hardening-pg-postgres-1`（512 MiB 上限、仅绑定 `127.0.0.1:5547`）及 `agent_business_test` 实跑：`test_user_confirmation_survives_new_postgres_store` 1 passed in 3.61s。测试退出清理守卫提示隔离库未配置 embedding 角色；该用例不调用嵌入服务。确认记录清理后查询到 0 条残留。
- PostgreSQL 容器已停止并保留专属数据卷，共享 `agent` 的 12 个容器未改变；宿主可用内存约 1.21 GB。该结果覆盖数据库层两个 Worker 并发抢占一次性确认，不替代端到端 MCP 写操作与真实上游副作用验收。

### OAuth/OBO 本地协议回归复跑（2026-12-02）

- 运行 `backend/tests/test_mcp_oauth.py` 与 `backend/tests/test_mcp_delegation.py`：41 passed in 22.51s，覆盖停用/错误 issuer/audience/scope/身份拒绝、授权停机 fail-closed、分域 scope、用户身份绑定、OBO Token 类型/期限/scope 校验及会话撤销后拒绝出站。
- 这些测试使用 HTTP MockTransport 和隔离单测，不请求真实 IdP，也不证明生产 issuer 配置、token exchange 或真实用户/租户授权。pytest 退出阶段的通用 residue guard 仍因本机默认 PostgreSQL 无可用连接记录 `PoolTimeout`；定向测试退出码为 0。

### MCP 最终结果页字节上限修复（2026-12-02）

- 复现输出越界：20 条各约 790 字符的行经 `page_result()` 后为 16,325 字节；再附加 `result_ref`、摘要、过期时间和下一步说明后，最终对象达到 16,597 字节，超过 16 KiB 上限。
- `compact_mcp_output()` 现在以包含引用元数据或修复错误的最终对象核算字节，超限时减小首屏行数；如果连首屏也放不下，则只返回引用或错误指引，不把超限预览送回。文本页长度下调到 1,800 字符，为 JSON 控制字符转义及页元数据留出空间。
- 新增回归覆盖引用摘要导致的首屏超限、存储错误包装超限，以及 NUL 控制字符分页后按原序重组。`backend/tests/test_mcp_output.py` 13 passed in 20.15s，`backend/tests/test_mcp_protocol.py` 17 passed in 20.53s；`py_compile`、Ruff 与更新文件空白检查通过。测试均未访问 Provider、生产或共享数据库。
- 两个 pytest 命令的公共清理守卫都因本机默认 PostgreSQL 不可连而记录 `PoolTimeout`；各测试进程退出码为 0。16 KiB 断言针对工具结果对象本身，不包含 Streamable HTTP/JSON-RPC 外层协议封装。

### 分域工具数量文档对齐（2026-12-02）

- 对照当前代码、APISIX 隔离路由实测和 4C8G 部署指南，发现指南仍写 knowledge=3、data=2，而当前真实注册目录均为 5 个；results 为 1 个。现已将部署指南改为 5/5/1，并在 `backend/tests/test_mcp_server_domains.py` 加入目录表与代码注册数量一致的回归守卫，避免后续增减工具后文档再次过期。
- `D:/Python/python.exe -m pytest backend/tests/test_mcp_server_domains.py -q`：8 passed in 20.57s；Ruff、`py_compile`、`git diff --check` 通过。pytest 退出清理阶段的通用 residue guard 因本机默认 PostgreSQL 未提供有效密码打印 PoolTimeout；该测试组未使用数据库，不构成数据库验收证据。
- 最新主机可用内存约 1.05 GB，共享 `agent` Compose 有 12 个运行容器；未启动或重建任何容器。改造分支仍未提交；当前完整源码的官方镜像运行健康、真实 Router/Provider、真实 OAuth/OBO IdP、Codex Security 差异扫描及生产发布门禁仍按前文标记为未验收。

### 真实 Router 候选检索基线（2026-12-02）

- 修复隔离环境首次登记 Embedding Provider 时暴露的模型治理服务缺失依赖：专项模型配置路径缺少 `json` 与密钥指纹代理；Provider 更新路径缺少 `json`、URL 解析、模型元数据代理及组件映射。并把专项模型服务单测改成显式模拟空向量存储，避免离线服务测试误连默认本机 PostgreSQL。
- 使用本机真实 Embedding HTTP 服务和任务专属 PostgreSQL `agent_memory_test`，按正式 Provider/专项模型配置流程登记临时测试 Provider；运行真实 `HierarchicalRouter.route()`，索引仅写入该 `_test` 库。报告为 `D:/tmp/mcp-router-candidates-20261202-215912.json`，没有使用评测集预存候选快照。
- 数据集 63 条：47 条有目标的正向样本、7 条可选能力样本、9 条 no-match。47 条中 Router 对 29 条给出工具路由，Top-3 命中 27 条（93.10%）；两条错分为 TS-007（日报被分到 data，目标是 report）和 TS-031（网上搜索被分到 business，目标是 knowledge）。另外 13 条进入澄清、5 条走固定工作流；脚本按“目标工具命中”统计整体为 27/47（57.45%），因此需同时看路由分支和候选召回，不能把单一总比例解释为线上任务成功率。评测零运行异常。
- 此基线只证明真实向量 Router 的候选检索路径：`tool_selector_model_called=false`、`authorization_evaluated=false`，未调用 Tool Selector 云模型，也未执行任何业务工具；因此 Selector 选择质量、用户/租户授权和端到端成功率仍未验收。下一步需先复核两个错分样本，再接入隔离测试可用的已登记云 Provider 完成 Selector 与任务级评测。
- 配套定向回归共 43 passed；Ruff、`py_compile`、`rag_smoke.yml` YAML 解析和 `git diff --check` 通过。临时 Provider、凭据、专项绑定和角色绑定在隔离库查询均为 0 残留。测试后只停止本任务专属 PostgreSQL 容器并保留数据卷；共享 `agent` 项目 12 个容器未动，宿主可用内存约 1.07 GB。

### Router 两条错分修正与真实复测（2026-12-02）

- 补充“网上/上网搜搜”知识检索意图，以及明确的渠道销售日报意图；规则增加否定表达保护，避免“不需要网上搜索”“不要生成日报”被误判成强工具意图。4 条正反例加入域分类器单测。
- 真实 `HierarchicalRouter.route()` 复测报告：`D:/tmp/mcp-router-candidates-1796221232201.json`。此前 TS-007（Amazon US 销售日报）被分到 data，现在以强规则路由到 report，目标工具 `report.generate` 排名第 1；TS-031（网上搜物流价格）被分到 business，现在路由到 knowledge，目标 `web.search` 排名第 1。正向样本中 29 条实际进入工具路由，Top-3 命中 29/29；其余 18 条被澄清或走固定流程，整体统计为 29/47。评测 0 个运行错误。
- 该轮只验证 Router 候选检索：未调用 Selector 云模型、未执行用户/租户授权、未运行任何业务工具；不能据此声称端到端成功率已验收。临时 Provider/凭据/专项绑定/配置历史和隔离向量索引均已检查清理为 0；评测后本任务隔离 PostgreSQL 已停止并保留数据卷，共享 `agent` 栈未操作。
- `tests/test_rag_smoke_path_filter.py`、`tests/evaluation/test_rag_ci_workflow_contracts.py`、`backend/tests/orchestration/router/test_domain_classifier.py` 合计 54 passed in 26.76s；退出清理守卫因本机默认 PostgreSQL 无可用连接打印 PoolTimeout，但 pytest 退出码为 0。`rag_smoke.yml` YAML 解析、`py_compile`、本轮改动 Python 文件 Ruff 和 `git diff --check` 通过。将未改动的 `domain_classifier.py` 一并交给 Ruff 时发现两个存量 lint 项（未使用导入、未使用局部变量）；不是本轮规则/测试的改动。
- 复核临时 Provider、凭据、专项绑定、配置历史、`router_index` 向量和索引元数据均为 0；已停止本任务专属 PostgreSQL 容器并保留其数据卷。工作树生命周期审计退出码 0：本任务分支仍有 93 个已修改、40 个未跟踪和 157 个忽略项，全部保留未提交；主工作树仍是 0 个已修改、原有 27 个未跟踪项。宿主可用内存低于 2 GB，按项目规则暂不重建代码容器；共享栈未停止。
- 按 `codex-security:security-diff-scan` 技能重新读取扫描流程并校验当前差异；setup 确认本地 Worktree/HEAD 有效，快照摘要为 `codex-security-snapshot/v1:sha256:115957d7a5e70281c8be11f41fe71df5f36634474a63736cc5bd3ce363a99b67`。启动器仍以 `Review changes requires a non-bare Git worktree with a resolvable HEAD.` 拒绝，未返回 `scanId`；按技能要求未伪造扫描记录、未重复启动，也未将人工检查或单测称为正式差异安全扫描。正式安全差异审查仍为 `UNVERIFIED`。

### 明确 Travel 内部 Skill/Tool 边界（2026-12-02）

- 对照三张设计图的 MCP/Skill 分工与仓库入口确认：当前 Travel 是平台内部产品流程，没有跨团队或远程 MCP Host 的消费场景；旅游 routed 能力数量不能当成公开 MCP 目录，也不应为满足 5–15 数量建议而包装接口。对外 MCP 目录仍是 knowledge/data/results。
- 在 `MCP_DOMAIN_NAMES` 的拒绝行为上补回归，确保 `MCP_SERVER_DOMAIN=travel` 不会意外开放；同步更新验收矩阵、ADR-0016 和 MCP 运维说明。未来若出现真实外部消费场景，需单独完成供应商许可、独立 scope、产品/租户授权、报价写操作确认/幂等，再评审真实工具集合。
- `backend/tests/test_mcp_server_domains.py`：9 passed in 19.19s；Ruff、`py_compile` 与 `git diff --check` 通过。pytest 退出清理守卫因本机默认 PostgreSQL 未提供密码打印 PoolTimeout；这组用例本身未访问数据库，退出码为 0。

### Tool Selector 用量口径与固定候选评测报告（2026-12-02）

- Tool Selector 的结果快照与 Trace 现在记录选择器入口调用尝试数、响应报告的 Token 数，以及响应用量是否完整。字段明确不代表上游实际请求数量或账单金额；真实费用仍以统一 LLM 用量账本为准。没有调用 Selector 的路径不虚报用量完整。
- `backend/evaluation/run_tool_selector_eval.py` 的逐例及汇总报告新增同一组字段，并标明候选来自评测数据快照、没有调用 Router；文档明确区分选择器用量观测与计费账本。`rag_smoke` 增加 Selector 主流程、Discovery 费用路径和评测汇总回归。
- 定向运行 `test_tool_selector.py`、`test_tool_selector_discovery.py`、`test_tool_selector_eval_reporting.py`：最新复跑 52 passed in 21.78s；CI 工作流合同与路径过滤器：33 passed in 7.31s。`py_compile`、YAML 解析、`git diff --check` 通过。新增/相关文件 Ruff 检查通过；原有 Selector 文件全量 Ruff 仍会报未改动的 import 排序/未使用 import/局部变量问题，本轮改动行用排除这些既有规则的检查通过。
- 两次 pytest 的公共 residue guard 都因本机默认 PostgreSQL 无可用密码记录 `PoolTimeout`，但相关单测未依赖该数据库且 pytest 退出码为 0。没有调用云端模型，没有访问生产环境，也没有执行 Docker 重建。
- 尚未完成真实 Selector Provider 调用、真实 Router→Selector→授权→业务任务成功率评测；执行付费评测前需用户提供已登记 Provider/模型和费用上限。完整最新源码镜像重建/健康检查、真实 OAuth/OBO IdP、真实上游写操作、Codex Security 差异审查和生产 Gate 13/Canary 仍未验收，按发布条件保持 `UNVERIFIED`。
- 结束时运行 `scripts/worktree_lifecycle.ps1 -Action Audit -RefreshRemote`：退出码 0；任务 Worktree 为 96 个已修改文件、41 个未跟踪文件和 158 个忽略目录/文件，均原样保留；主 Worktree 的 27 个未跟踪文件也保持原样。本轮未提交、未清理工作树。

### MCP 分域目录数量文档交叉核对（2026-12-02）

- 对照当前 Server 注册表、目录回归守卫、运维手册和生产部署指南，发现本文件顶部运行状态误写为 `11/5/1`。实际默认目录 11 个、knowledge 5 个、data 5 个、results 1 个；已改为明确的 `11/5/5/1`，旧条目中的历史数量保留为历史记录。
- `backend/tests/test_mcp_server_domains.py`：9 passed in 19.03s，覆盖域目录、工具数和部署指南与实际注册数一致。退出清理时仍有本机默认 PostgreSQL 无密码的 `PoolTimeout`，该组用例不依赖此数据库，退出码为 0。
- 最新环境核验仍是共享 Docker 项目 12 个容器运行、宿主机可用内存约 0.77 GB；不满足安全重建条件，未启动容器。

### 最新运行资源复核（2026-12-02）

- 再次检查 `docker compose ls` 与 `docker stats --no-stream`：共享项目 `agent` 仍运行 12 个容器，主机可用内存约 1.11 GB。资源仍低于 2 GB 门槛；本轮没有构建镜像或启动容器，旧镜像不作为最新代码验收证据。
- 任务分支和 HEAD 未变化；最新生命周期审计记录见本任务工作树收尾审计。当前未提交改动仍保留在独立任务 Worktree。

### MCP 环境变量文档交叉核对（2026-12-02）

- 对照 MCP runtime 中读取的 `MCP_*` 环境变量与根 `.env.example`、MCP 运维手册、部署指南和任务验收表，发现动态连接健康巡检的三个开关/周期变量未列入模板或当前运维手册。
- 已在 `.env.example` 补充 `MCP_HEALTH_MONITOR=1`、扫描间隔 60 秒、基础探活间隔 300 秒；运维手册说明启动行为、失败退避上限、不会更改 enabled 开关、跳过 OBO 连接和 7 天事件保留。
- 再跑源码变量与配置文档对照后，所有字面 `MCP_*` 运行变量都能在模板或运维/部署文档中找到；按域拼接的 scope 前缀也有独立域配置示例。`git diff --check` 通过。此次只补配置说明，没有改变运行逻辑；未单独重跑依赖 PostgreSQL 的健康巡检集成测试。
- 新增 `backend/tests/test_mcp_env_documentation.py`，并纳入 `.github/workflows/rag_smoke.yml`，守护健康巡检的默认值、模板和运维说明一致；现同时核对 MCP 传输和 stdio 可选依赖与锁文件相容。该测试与 CI 工作流契约测试合计 9 项通过；Ruff 检查通过，`git diff --check` 退出码为 0（仅有既有 CRLF 规范化提示）。此前的 `py_compile` 与工作流 YAML 解析也通过。

### 安全差异审查入口复验（2026-12-02）

- 重新检查当前工作树后，Codex Security setup 成功确认目标是有效 Git Worktree，HEAD 可解析，工作树差异受支持，并生成当前差异快照摘要。
- 使用该次 setup 返回的准确 base/head/digest 启动差异扫描，启动器仍返回 `Review changes requires a non-bare Git worktree with a resolvable HEAD.`，没有生成 `scanId` 或审查报告。本轮不再重复调用同一启动器；完整差异安全审查保持 `UNVERIFIED`，不能记作通过。
- 本机可用内存约 1.01 GB，共享 Compose 项目仍运行 12 个容器；本轮未构建或重启容器。当前可用的其他本地命令中未安装 Semgrep、Bandit、Gitleaks 或 Trivy，不能用不存在的替代扫描结果填补正式审查证据。

### MCP 依赖锁文件复核（2026-12-02）

- 检查 `pyproject.toml` 新声明的 MCP 固定传输依赖 `httpx==0.28.1`、`httpcore==1.0.9`，以及 stdio extra 的 `keyring>=25.7,<26`。全量锁分别固定了相同 HTTPX/httpcore 版本和 `keyring==25.7.0`；runtime 锁也固定了相同 HTTPX/httpcore，符合服务端构建范围。无需改写已有锁文件。
- 在已加入 `rag_smoke` 的 `backend/tests/test_mcp_env_documentation.py` 增加锁版本约束回归；该文件与 `tests/evaluation/test_rag_ci_workflow_contracts.py` 共 9 项通过。退出清理阶段仍有本机默认 PostgreSQL 未配置密码的 PoolTimeout 日志，测试退出码为 0，断言不依赖该数据库。

### MCP 传输依赖安全核对（2026-12-02）

- 对 `httpx==0.28.1`、`httpcore==1.0.9` 和 `keyring==25.7.0` 运行定向 `pip-audit` 时，OSV 请求因本机代理 TLS EOF 失败，退出码 1；没有得到依赖漏洞扫描结果，不能记作“无漏洞”。
- 上游 GitHub 的 HTTPX、HTTP Core、Keyring 安全公告页当前均未列出已发布公告；这是有限的公告页核对，不替代 OSV/PyPI 全量依赖审计。[HTTPX](https://github.com/encode/httpx/security/advisories) · [HTTP Core](https://github.com/encode/httpcore/security/advisories) · [Keyring](https://github.com/jaraco/keyring/security/advisories)
- HTTP Core 1.0.9 发布记录说明其更新 h11 以处理 GHSA-vqfr-h8mv-ghfj；两个锁文件均固定 `h11==0.16.0`，该版本在公告中列为修复版本。[HTTP Core 更新记录](https://github.com/encode/httpcore/blob/master/CHANGELOG.md) · [h11 安全公告](https://github.com/advisories/GHSA-vqfr-h8mv-ghfj)。

### 最新资源与工作树复核（2026-12-02）

- 宿主可用内存约 0.90 GB；`docker compose ls` 显示共享 `agent` 项目运行 12 项，实际 `docker ps` / `docker stats` 列出 13 个容器且都带该项目标签。没有停止或重启任何容器；当前不满足仓库 2 GB 安全构建门槛。
- 收尾生命周期审计需要在本轮文档更新后重新执行；主工作树和其他 Worktree 不做清理。

### MCP Gateway 请求体边界复核与 APISIX 运行验证（2026-12-03）

- 源码检查发现 MCP 审计中间件会在鉴权处理前读取并解析整份 JSON-RPC 请求体；APISIX 默认全局限制为 64 MiB，四条 MCP 工具调用路由此前没有更小的路由级上限。这是可造成内存压力的源码风险候选，尚未进行安全复现，不记为已确认漏洞。
- 已给兼容 `/mcp` 与 knowledge/data/results 三条分域调用路由加 1 MiB APISIX 上限，并在 `backend/tests/api/test_apisix_b4_direct_routes.py` 加静态配置守卫；该测试文件已在 `rag_smoke` 清单中。同步更新 Gateway 验收表和运维/架构说明。
- 在无网络、只读挂载仅含目标测试与配置的容器中，以 384 MiB 内存上限运行 `backend/tests/api/test_apisix_b4_direct_routes.py`：6 passed in 0.86s；另用静态解析确认 4 条调用路由的 YAML 上限均为 1,048,576 字节。随后使用 APISIX 3.13.0 对当前工作树的完整路由、配置与插件做无网络运行验证（仅在临时配置副本把 worker 数限制为 1），对 `/mcp` 及 knowledge/data/results 三个入口各发送 1 MiB+1 的请求，四个入口都在没有启动上游服务的情况下返回 HTTP 413。隔离容器内存上限 288 MiB，测试后自动退出；共享栈未变。`git diff --check` 通过。该证据关闭当前 APISIX 配置的请求体超限拒绝验证，不替代正式安全差异扫描；该扫描仍无 scanId，依旧为 `UNVERIFIED`。
- 测试后复核：共享 Compose 仍显示 12 项，实际 13 个 `agent` 项目容器仍在运行；APISIX 临时容器已自动退出，未重启共享服务。宿主可用内存约 0.90 GB，没有构建或启动第二套完整栈。最新工作树生命周期审计退出码 0：任务 Worktree 为 96 个已修改文件、42 个未跟踪文件，均保留；主 Worktree 为 0 个已修改文件、27 个既有未跟踪文件。

### MCP 健康巡检边界回归（2026-12-03）

- CI 清单交叉检查发现，健康巡检最近改为跳过用户委托 OAuth 连接，并把审核的 `network_scope` 传给 HTTP/MCP 探活，但这两条行为此前没有专属回归。新增无网络单测，覆盖 HTTP API/MCP 两种传输的 public/private 四种组合，以及 OBO 不进入后台巡检的 SQL 条件；测试已加入 `rag_smoke`。
- 同时把既有 PostgreSQL 集成用例 `backend/tests/api/test_mcp_health_monitor.py` 加入 `rag_smoke`，覆盖数据库状态写回的健康巡检路径；本机没有为此启动数据库，等待隔离 CI 数据库执行。
- 以 Python YAML 解析器核对 `.github/workflows/rag_smoke.yml`：文件解析成功；集成用例位于 `rag-smoke-pr-static`，该 job 启动 PostgreSQL 并在定向测试前初始化隔离数据库。
- 新增工作流合同守卫，避免健康巡检单测或数据库集成测试从 PR Smoke 清单移除；完整 `tests/evaluation/test_rag_ci_workflow_contracts.py` 复跑 8 passed in 1.26s，Ruff 通过。
- 在无网络、只读源码挂载、192 MiB 内存限制的依赖镜像中运行 `backend/tests/mcp_registry/test_health_probe.py`：5 passed in 4.82s。Ruff 与 `git diff --check` 通过。它验证作用域参数传递和巡检查询边界，不替代数据库集成测试执行结果或真实 IdP 验收。

### 当前续工复核与差异审查入口故障（2026-12-03）

- Codex Security 的只读 setup 检查能够解析本工作树，确认 `isWorktree=true`、`reviewChangesSupported=true`，并为当前 tracked/untracked 改动计算快照摘要；正式差异扫描启动仍返回 `Review changes requires a non-bare Git worktree with a resolvable HEAD.`，未生成 `scanId` 或正式报告。保持差异安全审查为 `UNVERIFIED`，不以手工报告替代扫描产物。
- 当前宿主可用内存约 0.75 GB；共享 Compose 项目仍运行 12 项，未启动新构建或改动共享服务。

### MCP 分域发布拓扑与生产 Compose 配置（2026-12-03）

- 发布链路复核发现，统一发布脚本原先对所有 Compose 服务执行 `up -d`，启用分域 profile 时会把兼容 `mcp-service` 和三个分域服务一起启动；4C8G 生产层此前也没有给分域服务覆盖生产运行环境文件。
- 现由 `scripts/select_compose_release_services.py` 按实际启用的 Compose 服务清单选出唯一 MCP 拓扑；服务清单不完整时拒绝发布。`scripts/release.sh` 在启动前停止另一套 MCP 拓扑，并只对选中的服务执行 `up`。生产 release overlay 为三个分域服务固定同一后端镜像，4C8G 层为它们应用生产运行环境文件。
- 使用临时占位凭据、未启动容器，对根 Compose、4C8G 生产层和 release overlay 做静态解析：默认拓扑只选择 `mcp-service`；`COMPOSE_PROFILES=mcp-domains` 同时从发布进程和 `COMPOSE_ENV_FILES` 环境文件读取时，都选择 knowledge/data/results 并排除兼容服务。三个域的镜像、`ENVIRONMENT=production`、OAuth issuer 正确，均没有宿主机发布端口。
- `bash -n scripts/release.sh`、辅助脚本 `py_compile`、Ruff、`git diff --check` 通过；工作流合同、MCP 环境文档和域目录回归合计 20 passed，MCP 域目录与 Release Gate 定向测试 39 passed。Windows 本机的中文子进程错误输出不稳定，拓扑拒绝测试改为核对非零退出和空标准输出，不依赖本地化文案。pytest 退出清理阶段仍打印本机 PostgreSQL 不可连接的 residue-guard `PoolTimeout`，退出码为 0；相关测试未使用该数据库。
- 共享 `agent` 项目仍运行 12 个 Compose 服务，宿主机可用内存约 0.78 GB。没有重建镜像、启动/停止容器或访问生产；最新源码镜像健康检查和生产发布验收仍未完成。

### 最新主线变更交叉核对（2026-12-03）

- 当前任务 HEAD `d947438` 比 `origin/main` `1aa3693` 落后 7 个提交。主线改动大多与 MCP 无关；与任务工作树有改动重叠的是 PR Smoke 工作流和 4C8G 部署指南。
- 主线已将索引 worker 和 RAG 服务的容器上限分别调整到 2048 MiB、1280 MiB，并更新 4C8G 整机预算。本任务的部署指南已并入这些最新容量事实，同时保留新增的 MCP 部署章节。
- PR Smoke 上游新增两项 summary embedding 回归；工作流与对应测试模块尚待按当前主线整体同步，避免只合入测试清单引用而遗漏测试文件。当前未移动分支 HEAD、未重置索引或覆盖本任务改动；同步基线是交付前待完成项。

### 生产 MCP 配置模板与发布预检闭环（2026-12-03）

- 对照 `deploy-production.yml`、生产预检、MCP OAuth 服务和运维手册发现，`部署/prod-4c8g/env.production` 生产模板缺少 MCP OAuth/Host/出站白名单字段，直接复制模板会在发布门禁处失败；预检还允许 `MCP_PROTOCOL_AUTH_MODE` 留空，与“显式 OAuth”运维约定不一致。
- 生产模板现列出默认兼容入口及 OAuth 必填项、分域资源地址和 scope、出站白名单，以及默认关闭的 `COMPOSE_PROFILES=mcp-domains` 示例。发布预检现在要求显式 `MCP_PROTOCOL_AUTH_MODE=oauth` 和至少一个 `MCP_EGRESS_ALLOWLIST` 主机；MCP 运维指南与发布质量手册同步说明该门禁。所有生产密钥和地址在模板中留空，必须由生产配置提供，示例本身不能通过门禁。
- 新增生产模板与运维文档一致性守卫，并补上 OAuth 留空、出站白名单缺失的预检回归。`tests/evaluation/test_rag_ci_workflow_contracts.py` 与 `backend/tests/test_mcp_env_documentation.py` 合计 13 passed；`py_compile`、Ruff、`git diff --check` 通过。pytest 退出清理阶段仍打印本机 PostgreSQL residue-guard `PoolTimeout`，退出码为 0，相关断言未使用该数据库。
- 这是生产配置静态门禁证据，不代表真实 IdP、生产 OAuth 令牌、出站上游或生产发布已验收。

### 生产环境预检脚本纳入 PR 路径门禁（2026-12-03）

- 路径过滤器此前没有把 `.github/scripts/validate_production_env.py` 单独归入 PR 免费预检；只修改生产环境校验脚本时可能不触发对应 PR Smoke。
- 已将脚本加入 PR 静态检查路径，并扩展路径过滤器回归：生产环境/发布配置变化在 PR 触发免费检查，在普通 push 不触发付费 RAG Smoke。
- `tests/test_rag_smoke_path_filter.py`、`tests/evaluation/test_rag_ci_workflow_contracts.py`、`backend/tests/test_mcp_env_documentation.py`：39 passed in 26.66s；Ruff、`py_compile` 和 `git diff --check` 通过。pytest 退出清理时本机 PostgreSQL residue guard 打印 PoolTimeout，但退出码为 0，相关测试没有使用该数据库。

### 同步主线摘要向量血缘回归（2026-12-03）

- 刷新 `origin/main` 后确认任务分支仍落后 7 个提交；4C8G 部署指南中的索引/RAG 容器资源调整已在本任务版本中保留。主线另新增文档摘要向量身份与处理运行血缘回归。
- 将主线对应的 `indexer.py`、`persist_stage.py` 与血缘测试同步到任务工作树，在现有 `rag_smoke` 的 PR 静态回归中加入两条测试，并新增工作流合同守卫，防止未来从清单移除。
- 新增的两个回归及工作流守卫：3 passed in 19.71s；针对测试/合同文件的 Ruff、`py_compile` 和 `git diff --check` 通过。pytest 清理时本机默认 PostgreSQL residue guard 仍打印无密码连接失败，但退出码为 0。
- 对同步后的主线 `indexer.py` / `persist_stage.py` 运行全文件 Ruff 时报告 34 项既有 lint 问题；这些文件内容与 `origin/main` 相同，本次没有对无关历史 lint 做批量清理。随后已完成分支基线同步，最终结果见下节。

### 任务分支同步最新主线并复验（2026-12-03）

- 为避免 PR 检查基于旧项目代码，先将当前 tracked Diff 写入 `D:/tmp/mcp-enterprise-hardening-before-main-sync.patch` 作为恢复副本，再执行 `git rebase --autostash origin/main`。自动暂存恢复成功，Git stash 列表为空；当前任务分支 HEAD 与 `origin/main` 均为 `1aa3693`。任务改动和未跟踪文件仍留在原工作树，未提交，主工作树未修改。
- 在同步后的基线上运行路径过滤、CI 工作流合同、MCP 环境模板、MCP 域目录、摘要向量血缘、发布脚本身份和 Release Gate readiness/smoke 定向回归：83 passed in 32.73s。Ruff 定向检查、`py_compile`、Git Bash `bash -n scripts/release.sh` 和 `git diff --check` 通过。
- pytest 结束清理阶段的通用 residue guard 因本机默认 PostgreSQL 未配置密码打印 PoolTimeout；测试进程退出码为 0，以上用例没有使用该数据库。没有启动 Docker、调用真实 Provider、访问生产或执行生产发布。

### 最新镜像验收资源复核（2026-12-03）

- 按仓库要求复查运行环境：最新检查显示共享 `agent` Compose 运行 12 个服务，`docker stats --no-stream` 列出 13 个运行容器；Windows 可用内存约 0.78 GB，低于构建/启动新代码服务要求的 2 GB。
- 本轮没有构建镜像、启动第二套栈、重建或重启共享容器。当前代码镜像启动健康验收继续未完成；待可用内存达到门槛后，只从本任务 Worktree 重建受影响代码服务并做受限健康检查。

### MCP 回归路径与 PR Smoke 清单闭环（2026-12-03）

- 自动盘点当前 47 个修改或新增的 `backend/tests` Python 文件与路径过滤器、PR Smoke 命令清单，发现 16 个测试路径不会单独触发 PR 静态门禁；其中配额、知乎 MCP 与 12306 Provider 契约 3 个实际测试文件未列入 Smoke。
- 将所有受影响测试及 Worker 测试辅助模块加入 PR 静态路径；把上述 3 个实际测试文件加入免费 PR Smoke，并新增路径过滤与工作流合同守卫。再次逐文件核对后，47 个文件均有有效 PR 路径，所有可直接执行的 `test_*.py` 均已列入工作流；只有被 Worker 测试导入的辅助模块不作为独立 pytest 入口。
- 路径、CI 合同及 3 个调用方测试合计 75 项通过；导入整理后再次运行 3 个调用方测试为 36 passed。Ruff、`py_compile` 与 `git diff --check` 通过。pytest 的公共退出清理仍打印本机默认 PostgreSQL 无密码的 PoolTimeout，相关单测未使用该数据库且退出码为 0。

### 生产 MCP 预检按实际拓扑校验（2026-12-03）

- 对照发布选择器和 Compose 服务环境发现：生产预检虽能识别 `mcp-domains` profile，却仍强制检查未运行的兼容 `mcp-service` 所需 `/mcp` resource URL 与 `mcp-service:8091` Host。这会让纯分域发布也必须维护一套无用的单体资源配置。
- 预检现按环境文件中的 `COMPOSE_PROFILES` 检查真实拓扑：默认单体要求兼容资源 URL 和 Host；分域 profile 要求 knowledge/data/results 三个正确路径的 HTTPS resource URL，不要求单体 resource/Host。Compose 对分域服务自动追加内部 Host 的行为同步加入模板、生产部署指南和文档守卫。
- `tests/evaluation/test_rag_ci_workflow_contracts.py` 与 `backend/tests/test_mcp_env_documentation.py`：18 passed in 21.65s；Ruff、`py_compile` 与 `git diff --check` 通过。pytest 清理阶段的公共 residue guard 因本机默认 PostgreSQL 无密码打印 PoolTimeout；测试退出码为 0，相关测试不依赖该数据库。

### 分域生产 Compose 静态配置复核（2026-12-03）

- 使用占位镜像标签和临时占位环境文件，按生产工作流的四层 Compose 文件（根配置、本机资源层、4C8G 生产层、release overlay）执行只读 `docker compose config --format json`；解析出的 23 个服务中，发布选择器只保留 knowledge/data/results 三个 MCP 协议服务，排除兼容 `mcp-service`。
- 三个分域服务均有健康检查、没有宿主机发布端口，且生产环境文件覆盖和运行环境变量已进入静态配置结果。未启动、停止或重建容器；这是 Compose 静态解析，不代表镜像健康、真实 IdP 或生产环境已验收。

### Codex Security 差异审查再次受启动器阻断（2026-12-03）

- 对当前工作树调用正式差异审查前，Codex Security setup 成功校验本地目标、工作树和快照摘要（base/head 均为 `1aa3693a170464599150d9a9267cf89fbb0a8705`）。启动扫描仍返回 `Review changes requires a non-bare Git worktree with a resolvable HEAD.`，没有生成 `scanId`、清单或报告；不把人工检查或 setup 成功记作扫描通过，也不重复启动同一扫描。
- Daybreak 账号访问检查为 `not_granted`（仅为报告展示能力提示，不阻止扫描）；当前无正式扫描结果，差异安全审查仍为 `UNVERIFIED`。下一步需要扫描启动器修复后，用当时最新工作树快照重新完成正式审查。

### 发布 profile 服务清单与实际命令复核（2026-12-03）

- 按 `scripts/release.sh` 实际使用的 `docker compose config --services` 命令复核四层生产 Compose；仅从临时环境文件读取 `COMPOSE_PROFILES=mcp-domains` 时，发布目标包含 22 个启用服务，其中 MCP 协议服务只有 knowledge/data/results；默认 profile 的 20 个目标只包含兼容 `mcp-service`。两种模式都排除未启用的 `mcp-12306` 和 `business-mock`，未启动容器。
- 先前 `config --format json` 会枚举未启用 profile 的定义，不能代替发布脚本实际用的启用服务列表；已据实际命令补充 CI 守卫，锁定 `config --services` 的服务输入及其传给拓扑选择器的路径。发布脚本拓扑合同与选择器回归：2 passed in 0.79s；Ruff 与 `git diff --check` 通过。

### MCP 工具描述对象覆盖守卫（2026-12-03）

- 对照图片中的“动作 + 对象 + 适用时机 + 边界”要求，发现描述测试覆盖了动作、时机和边界，但没有单独验证描述提到了操作对象。新增按 knowledge/data/results 域分别核对对象词的断言，覆盖当前 11 个静态 MCP 工具描述。
- `backend/tests/test_mcp_server_domains.py` 已列入 `rag_smoke`；该文件 9 passed in 19.16s，Ruff 与 `git diff --check` 通过。pytest 退出时公共 residue guard 因本机 PostgreSQL 未提供密码打印 PoolTimeout，但进程退出码为 0，测试断言不依赖该数据库。

### 认证 MCP 出站 HTTPS 边界（2026-12-03）

- 复核发现 OBO Token Endpoint 已在部署环境强制 HTTPS，但携带静态 Bearer/OBO 令牌的业务上游 URL 尚无同等强制条件；旧 HTTP 连接可能把 Authorization 凭据明文发出。
- 新增统一传输校验：生产/预生产的连接创建、更新、管理端测试/发现、动态执行、MCP tools/list/tools/call 与 HTTP API 探活，在发凭据前都要求 HTTPS；存量配置由运行时再次拒绝。未认证连接继续按现有 URL/SSRF 规则处理，开发/测试仍允许本地 HTTP 联调。
- 更新 MCP 开发规范、ADR-0016、运维指南和本任务生产验收条件；新增连接创建/更新、HTTP 凭据出站阻断、HTTPS 允许以及本地联调回归，并把管理端用例加入 `rag_smoke`。
- 定向测试 `backend/tests/test_mcp_client_discovery.py`、`backend/tests/api/test_admin_mcp_api.py` 与 Smoke 清单守卫：40 passed in 22.18s；`py_compile`、相关源码和测试的 Ruff、`git diff --check` 均通过。pytest 退出清理时公共 residue guard 因本机 PostgreSQL 未配置密码记录 PoolTimeout，退出码为 0，以上断言未使用该数据库。
- 尚未重建容器镜像或访问真实 IdP/生产上游；该改动的容器启动、生产 OAuth 与生产 canary 验收仍属于未完成门禁。
- 随后新增存量配置运行时回归：模拟数据库中仍存在的 `http://` + Bearer 连接，确认动态 MCP Skill 在取密钥/换 OBO 令牌之前就 fail-closed；该用例 1 passed，Ruff 与 `py_compile` 通过。pytest 公共清理仍因本机 PostgreSQL 未配置密码打印 PoolTimeout，退出码为 0。

### 本轮续工状态复核（2026-12-03）

- 最新代码仍在 `feat/mcp-enterprise-governance-full`，HEAD `1aa3693` 与 `origin/main` 对齐；改造尚未提交。生命周期盘点退出码 0，任务工作树保留 99 项修改与 44 项未跟踪内容；主工作树保持未修改，其他工作树未清理。
- 共享 `agent` Compose 当前 12 个服务、13 个容器运行；宿主可用内存约 0.91 GB，低于项目要求的 2 GB，仍不能重建本任务代码服务。没有操作共享容器或生产环境。
- 阶段 0–6 的主要实现和文档已在工作树；仍待完整变更复核、PR CI/隔离集成结果、最新镜像健康验收、正式安全差异审查、真实 IdP/OBO 与 Provider 用量评测、获批生产发布和生产 canary。没有生产凭据、获批发布或安全写测试目标时，相应项目保持 `UNVERIFIED`。

### Planner 按需 Schema 与 Selector 发现回归复验（2026-12-03）

- 为复核大目录延迟 Schema 加载和工具候选发现，运行 `backend/tests/test_planner_tool_search.py`、`backend/tests/orchestration/graph/test_tool_selector_discovery.py` 与 `backend/tests/orchestration/graph/test_tool_selector.py`：55 passed in 21.35s。用例覆盖 20 项阈值、授权过滤、Top-K 去重、候选扩展权限和选择器用量统计。
- 新增 Planner 延迟加载测试及 Discovery 测试的 Ruff 检查通过，Planner/测试文件 `py_compile` 通过。对完整既有 Planner/Selector 文件运行 Ruff 会报告未改动区域的旧问题（Planner 的 F401/E402、Selector 测试既有 F841），本次未扩大修改去整理无关代码。pytest 清理阶段同样因本机 PostgreSQL 未配置密码打印 PoolTimeout，退出码为 0，测试未使用该数据库。

### Windows stdio 桥接凭据释放修正（2026-12-03）

- 复核 stdio 桥时发现 Windows 凭据读取路径从 `Kernel32.dll` 查找 `CredFree`；微软文档将该函数归属为 `Advapi32.dll`。凭据读取虽可能成功，`finally` 清理阶段却会因函数不存在而失败。
- 改为使用读取凭据时已打开的 `Advapi32` 句柄，并为 `CredFree` 显式声明 `PVOID` 参数与 `VOID` 返回类型；新增假 Windows API 回归，不访问真实系统凭据。
- `backend/tests/test_mcp_stdio_bridge.py`：6 passed in 18.82s；相关源码和测试 `py_compile`、Ruff 均通过。测试退出清理阶段的公共 residue guard 因本机 PostgreSQL 未配置密码打印 PoolTimeout；退出码为 0，该测试不访问数据库。微软 API 归属依据：[CredFree function](https://learn.microsoft.com/windows/win32/api/wincred/nf-wincred-credfree)。
- 收尾盘点：工作树生命周期审计退出码 0，任务工作树仍为 99 个已修改文件、44 个未跟踪文件，全部保留；主工作树 tracked 文件未修改，既有 27 个未跟踪文件保留。共享 Docker 项目仍运行 12 个 Compose 服务/13 个容器；当前宿主可用内存约 0.66 GB，未构建或重启容器。

### 生产发布强制按业务域部署（2026-12-03）

- 生产链路复核发现，虽然分域 Compose、APISIX 路由和发布选择器都已具备，生产预检仍允许单体兼容拓扑，`deploy-production.yml` 还固定拉取 `mcp-service`。因此生产环境文件即使写了三个域的 OAuth 地址，也可能没有真正部署三个域服务。
- 生产预检现强制 `COMPOSE_PROFILES=mcp-domains` 和 knowledge/data/results 三个 HTTPS resource URL；部署 workflow 在 job 级固定该 profile 并拉取三个域镜像，发布脚本按 profile 启动三个服务、停止兼容服务。生产模板、4C8G 手动命令、部署指南、ADR、运维手册及任务验收表已统一改成“生产必须分域”；4C8G 容量不足时须扩容或迁至专用节点，不能以单体拓扑代替验收。
- 用生产 Compose 四层配置、环境模板、占位镜像 digest 做只读 `docker compose config --services` 并交给发布选择器：选出的 22 个服务包含 knowledge/data/results，不含 `mcp-service`；未启动、停止或重建容器。
- `tests/evaluation/test_rag_ci_workflow_contracts.py` 的生产 workflow/预检用例：7 passed；生产 MCP 环境文档一致性用例：1 passed。相关 Python 文件 `py_compile`、Ruff 和 `git diff --check` 通过。后端文档测试的退出清理阶段仍打印本机 PostgreSQL residue-guard PoolTimeout，但测试本身 1 passed、退出码 0，未使用该数据库。
- 这关闭的是生产拓扑配置和发布选择的静态门禁，不代表真实生产已迁移。生产 `.env.production` 的 IdP、三个域地址/audience、出站白名单及容量实测仍需由目标环境提供；正式部署、Gate 13、专用测试身份只读 canary 和获批写 canary仍未验收。
- 收尾审计退出码 0：任务 Worktree 99 个已修改文件、44 个未跟踪文件均保留；主 Worktree tracked 文件未修改，既有 27 个未跟踪文件保留。共享 `agent` 项目仍运行 12 个 Compose 服务/13 个容器；宿主可用内存约 0.76 GB，未构建、启动或重启容器。

### Gate 13 锁定生产 MCP 域拓扑（2026-12-03）

- 顺着生产预检改为强制 `mcp-domains` 后复核 Gate 13，发现它此前只要求“至少一个 MCP 服务在运行”，如果少启动一个域或同时残留兼容单体，仍可能继续验收。
- Gate 13 现按 `COMPOSE_PROFILES` 要求精确服务集合：生产必须是 knowledge/data/results 三项，默认本地兼容 profile 必须只有 `mcp-service`；漏域或混入另一拓扑时，不发 APISIX 请求即失败。运维说明和验收表已同步。
- `backend/tests/scripts/test_verify_release_gate_readiness.py -k mcp_gate`：9 passed；`test_verify_release_gate_smoke.py::test_main_runs_all_gates_and_passes`：1 passed。相关 Python `py_compile`、Ruff 通过。测试退出清理的公共 residue guard 因本机 PostgreSQL 未配置密码打印 PoolTimeout，测试进程退出码为 0。
- Codex Security setup 验证当前工作树快照成功（base/head `1aa3693a170464599150d9a9267cf89fbb0a8705`，snapshot digest `939ef430…470b847`）；随后直接启动 diff scan 仍返回 `Review changes requires a non-bare Git worktree with a resolvable HEAD.`，未生成 scanId 或报告。正式差异审查继续为 `UNVERIFIED`，未用人工复核替代。
- 任务收尾审计退出码 0：分支 `feat/mcp-enterprise-governance-full`、HEAD `1aa3693a170464599150d9a9267cf89fbb0a8705`，仍有 99 个已修改和 44 个未跟踪文件；主工作树 tracked 文件无改动，既有 27 个未跟踪文件保留。共享 `agent` Compose 运行 12 个服务、13 个容器；宿主可用内存约 0.96 GB，仍不满足构建门槛，未构建或操作容器。

### 离线 Schema 与大结果上下文基准（2026-12-03）

- 使用当前 Planner 的真实 Schema 渲染器和 63 条固定评测数据运行 `backend/evaluation/run_mcp_context_eval.py`；没有调用在线 Router、模型 Provider 或结果数据库。报告暂存于 `D:/tmp/mcp-context-eval-20261203.json`，不加入仓库。
- 当前目录有 16 项能力，未超过 20 项延迟加载门槛，因此当前目录 Schema Token 节省为 0%；将真实 Schema 形态合成扩容到 24/32/100 项后，估算节省分别为 85.67%/86.98%/88.42%，达到离线压力基准 85%。当前 Token 计数器是 `calibrated` 且 `estimated=true`，这些数不是 Provider 实际 usage。
- 固定候选快照的 Recall@1/2/3 均为 54/54；这是数据集预置候选的命中率，不是在线 Router/Search 召回，也不是任务成功率。
- 1000 行合成结果按每页 20 条处理：首屏 20 条，完整数据需 50 页；模拟结果引用后的首屏估算 Token 节省 97.89%，分页可无重复/遗漏拼回 1000 条。`maybe_offload` 使用测试替身，未验证真实持久化、Provider Token 或业务成功率。
- 启动期 Memory 预热因本地缺少 PostgreSQL 密码而跳过，评测仍正常完成；不构成数据库或生产验收证据。
- 本机 `VECTOR_PG_CONFIG` 当前指向 `localhost:5432/agent_memory`，不符合真实 Router 评测要求的 loopback `*_test`/`*_eval` 隔离库；因此没有运行会初始化/改写向量索引的 Router 评测，也没有连接或改动该数据库。

### MCP 生产拓扑切换保留旧服务直到新服务健康（2026-12-03）

- 复核 `scripts/release.sh` 发现旧顺序会在新拓扑启动前停止旧 MCP：若新服务拉起失败，发布会中止，但原 MCP 入口也已经停止。
- 调整为先启动发布目标拓扑，再逐个检查目标 MCP 容器的健康状态；目标容器不存在、不健康或 5 分钟内未健康时立即失败，并保留原 MCP 拓扑。目标服务都健康后才停止非目标 MCP 服务，然后进入现有应用健康检查和 Gate。
- 更新 `docs/operations/release-quality.md` 与本任务业务域集群验收项，明确切换顺序和失败行为。
- `backend/tests/scripts/test_release_script_identity.py`：7 passed in 38.30s。隔离 Docker 命令模拟覆盖新拓扑启动失败、目标容器缺失/不健康/超时都不停止旧 MCP，以及全部目标服务健康后才切换。超时用例在独立 Bash 环境内把等待替换为立即返回，没有真实等待 5 分钟。生产发布 workflow/拓扑合同：4 passed, 11 deselected；Ruff、Git Bash `bash -n scripts/release.sh`、`git diff --check` 通过。pytest 公共 residue guard 因本机 PostgreSQL 缺少密码打印 PoolTimeout；发布测试使用模拟 Docker，不依赖该数据库。
- 该项验证的是发布脚本切换顺序，不是生产节点发布或真实镜像健康验收。

### 共享 Docker 栈与镜像验收资源复核（2026-12-03）

- 重新执行 `docker compose ls`、`docker stats --no-stream` 和 Windows 可用内存检查。共享 `agent` 项目仍为 `running(12)`，列出 13 个容器；Compose 配置同时引用主工作树、多个在用 Worktree 和临时覆盖文件，不是本任务独占环境。
- 宿主可用内存为 1,158,680 KB（约 1.10 GiB），低于项目要求的 2 GB；共享栈中 app 使用约 611 MiB/768 MiB，cs-dispatcher CPU 约 30.7%。本轮没有构建、停止或重启任何容器。最新任务代码镜像与容器健康仍未验收，待资源和隔离发布窗口满足条件后再继续。

### Windows 关机后恢复本地 MCP 服务（2026-12-03）

- Docker Desktop 重启后，共享 `agent` 栈自动恢复；app、RAG、PostgreSQL、APISIX 与认证 Redis 均在运行，其中有健康检查的服务为 healthy。栈来自多个在用工作树，本轮没有重启或重建它们。
- 发现标准 MCP 容器未运行。宿主可用内存约 2.7 GB，按当前任务工作树仅构建并启动 `mcp-service`，BuildKit 复用依赖缓存；没有启动第二套栈或拉起 Compose 依赖。为启动所需的 `.env` 从主工作区复制到任务工作树，Git 忽略检查通过，没有输出凭据。
- 首次启动被 Docker 拒绝：本机 Engine 只开放 CPU 0–1，而本地 4C8G Compose 资源层绑定 CPU 0–3；失败发生在容器创建前。未修改仓库 Compose 文件，改用 `D:/tmp/mcp-service-cpuset-2cpu.yml` 临时将该服务绑定到 CPU 0–1 后启动。
- `agent-mcp-service-1` 当前 `healthy`，容器内 `/health` 返回 `{"status":"ok","service":"mcp-protocol"}`；现有 app 容器通过 Docker 网络访问同一探活地址成功。复查时宿主可用内存约 2.6 GB。该结果只证明本地开发容器可用，不代表生产部署、OAuth/OBO 或生产 canary 验收。
- 服务恢复阶段没有运行测试，也没有重启其他任务使用的应用、数据库或网关；随后针对本地 Host 默认值差异补充的合同测试与 APISIX 冒烟见下节。完整生产验收、正式安全差异审查及 PR 门禁仍未完成。

### 本地 Host 默认值修正与 MCP 网关协议验收（2026-12-03）

- 先经共享 APISIX 请求 `/mcp` 得到 404，确认该网关仍挂载主工作区路由，未改动共享网关。再用任务工作树的 APISIX 路由启动单个临时网关容器，发现 APISIX 已把上游 Host 改成 `mcp-service:8091`，而本地 Compose 留空时 MCP 默认仅允许 localhost，协议请求因此返回 421 `Invalid Host header`。
- 将本地兼容单体服务的 Compose 默认 Host 修正为 `mcp-service:8091`，并同步 `.env.example` 说明和 Compose 文档合同守卫。Compose 实际解析值为 `mcp-service:8091`；`D:/Python/python.exe -m pytest backend/tests/test_mcp_env_documentation.py -q`：3 passed in 28.55s。
- 只重新创建 `mcp-service` 并复用已构建的任务工作树镜像，没有启动依赖或碰共享 app/数据库/RAG/APISIX。通过任务工作树 APISIX 实测：MCP `initialize` HTTP 200（协议版本 2025-11-25）、`tools/list` HTTP 200（11 个工具）、匿名请求 401、未允许 Origin 403；未调用任何业务工具。容器健康仍为 healthy，app 到 MCP 的 Docker 网络探活成功。
- 复核发现第一次单服务构建的镜像身份标签是 `unknown`。之后按仓库 `dev-svc.bat` 的同一事实源生成身份参数，仍只构建/重建本任务的 `mcp-service`：实际容器与镜像 ID 一致，标签为 revision `1aa3693`、UTC build time 和 `Dirty=true`；健康检查通过，当前约 142 MiB / 224 MiB。没有重建共享 app、Worker 或数据库。由于 `devctl.bat rebuild backend` 会重建整组后端并影响其他工作树，此处采用了仅限 `mcp-service` 的 Compose 构建/重建。
- 临时 APISIX 容器已停止。清理删除请求被自动策略拦截，因此保留为 stopped 状态及 `D:/tmp/mcp-apisix-smoke.yml`；无数据卷，不影响正在运行的共享栈。临时端口 19080 不再监听。
- 这些结果只关闭当前本地兼容拓扑的协议/网关冒烟项；生产分域集群、真实 IdP/OBO、生产 Gate 13 和 canary 仍未验收。

### 当前 MCP 完整差异安全扫描再次受启动器阻断（2026-12-03）

- 对当前工作树重新执行 Codex Security setup，确认 `isWorktree=true`、`hasHead=true`、`reviewChangesSupported=true`，并生成新快照 `codex-security-snapshot/v1:sha256:8c010d650911ef5f5e9425003767641f69ed6dec60378c1a5f19f9dcf621630f`。
- 使用该精确快照启动正式 diff scan，仍被启动器返回 `Review changes requires a non-bare Git worktree with a resolvable HEAD.`；没有 `scanId`、扫描清单或报告。正式差异安全审查继续为 `UNVERIFIED`，不以本地定向测试代替；同一快照不再重复启动。

### 最新总体验收状态（2026-12-03）

- **已完成的本地证据：**主要 MCP 治理实现及架构/开发/运维文档在任务工作树；关键契约、持久状态、跨 Worker、输出/协议、Compose/发布选择已有前文记录的定向测试或静态验收。当前任务分支 `mcp-service` 镜像与容器 ID 对齐，revision `1aa3693`、`Dirty=true`、容器 `healthy`；任务工作树 APISIX 的本地协议 smoke 为 initialize/tools/list 200、匿名 401、错误 Origin 403。最近的 Host 默认值合同测试 3 项通过。
- **仍未关闭：**完整工作树差异复核和实际 PR CI；Codex Security 正式差异扫描（启动器拒绝且无报告）；真实云 Provider usage 与 Router→Selector→业务任务成功率评测（需登记 Provider/模型及费用上限）；真实 IdP/OBO 用户授权和生产上游验收；生产必须使用的 knowledge/data/results 三域部署、Gate 13、4C8G 容量证据及专用身份只读 canary。生产写 canary 需单独批准的测试目标。
- **运行边界：**共享 `agent` 栈的 app/APISIX 仍来自其他工作树，不能作为本任务最新应用代码或最新 APISIX 的运行证据；共享 `9080/mcp` 目前仍是主工作树旧路由并返回 404。任务分支 APISIX 只做过隔离本地验证，临时实例已停止。没有切换共享网关、连接生产或运行写 canary。
- 分支 `feat/mcp-enterprise-governance-full`、HEAD `1aa3693a170464599150d9a9267cf89fbb0a8705`；100 个已修改文件和 44 个未跟踪文件仍保留，尚未提交或开 PR。达到完整本地审查/CI并取得外部验收所需条件前，任务状态保持进行中。

### 关机后服务重启与协议控制字段传递（2026-12-03）

- 本机重启后共享 `agent` Compose 栈自动恢复，13 个容器均在运行；app、RAG、PostgreSQL、Redis、APISIX 与 MCP 健康。按用户要求只重启任务的 `mcp-service`，其容器内 `/health` 返回 `{"status":"ok","service":"mcp-protocol"}`；没有重启其他工作树使用的服务。
- 标准 Streamable HTTP MCP 原先只记录 `Idempotency-Key` 与 `X-Tool-Confirmation-ID` 的摘要，没有把原值送进工具治理上下文。现新增请求级作用域绑定，并在请求结束时恢复；确认编号和幂等键仍不构成身份或授权，继续由既有治理链校验。
- 增加 OAuth MCP 协议回归：带 Header 的调用能读取对应值，随后不带 Header 的调用得到空值，证明请求间不串。定向 pytest：1 passed；相关 Python `py_compile`、Ruff（忽略该既有文件中的 I001/N818 基线告警）和 `git diff --check` 通过。
- 服务重启后宿主可用内存约 1.95 GB，低于仓库 2 GB 构建安全线；本轮没有构建镜像。当前容器健康只证明原镜像可用，新增协议代码尚未部署进容器；待内存高于门槛后从本任务工作树单独重建 MCP 服务并复验健康。生产 OAuth 身份映射与写工具端到端验收仍未关闭。

### 聊天确认重试链与 MCP 镜像更新（2026-12-03）

- 复核发现 direct executor 会展示确认编号和确认接口，但普通聊天、流式聊天没有接收确认编号的 HTTP 入口；而图节点可能运行在线程池，单靠路由 ContextVar 不能保证并行分支读到编号。
- 普通与 SSE 聊天现在都从 `X-Tool-Confirmation-ID` Header 读取，并在请求作用域绑定。实际编号只存在 `PreflightResult` 和当前图执行器内存；`RequestContext`/checkpoint 只带随机引用，执行器以用户和租户校验后在节点入口恢复，线程结束即删除。后台任务移交会同时删除编号和临时引用；重启或旧 checkpoint 恢复时无法还原，治理层继续 fail-closed。
- 新增普通聊天、SSE、checkpoint 恢复及后台移交边界覆盖。`test_chat_tool_confirmation.py`、`test_request_context.py`、`test_chat_plan_handoff.py`：24 passed；相关 Python `py_compile`、`git diff --check` 通过。Ruff 对改动文件通过，忽略既有文件中的 I001/N818/E402/W293/F401/F811 基线告警；新增聊天测试独立 Ruff 全过。
- `tests/evaluation/test_rag_ci_workflow_contracts.py`：15 passed，确认新增聊天、上下文和移交回归仍列在 `rag_smoke`。
- Windows 可用内存回升至 2,197 MB 后，复用依赖缓存，仅从本任务工作树重建并重建容器 `mcp-service`；镜像 SHA `f44b6638db76ec9629a93dff8654c4679e399b25461934075eb0f01a444d32f5`，revision `1aa3693`、`Dirty=true`。容器状态 `running/healthy`，内部 `/health` 返回 `{"status":"ok","service":"mcp-protocol"}`；没有启动依赖或重启其他工作树服务。
- 聊天 API 代码属于 app 服务，但当前共享 `agent-app-1` 的 Compose 工作目录是 `D:\Program Files\workplace\agent-cs-dispatch-timeout-ticket`，不是本任务；为保护仍在用的工作树，没有重建/重启它。因此聊天 Header 到实际图节点的运行态仍以 24 项定向测试为证据，未在服务容器中验收。生产域部署、真实 IdP/OBO、生产 canary、PR CI 与正式安全差异审查仍未关闭。

### 关机后 MCP 服务恢复与人工安全复核（2026-12-03）

- 关机恢复后共享 `agent` Compose 项目已有 13 个运行中容器，PostgreSQL、Redis、APISIX 和应用依赖均未停；宿主可用内存约 2,061 MB。核对容器标签确认 `agent-mcp-service-1` 来自本任务工作树，故只重启该容器，没有碰其他工作树服务。
- MCP 容器重启后为 `running/healthy`，镜像 SHA `f44b6638db76ec9629a93dff8654c4679e399b25461934075eb0f01a444d32f5`；启动日志显示注册 11 个工具并记录内部 `GET /health` 200。8091 未映射到宿主机，故 Windows 本机直连被拒；这是当前容器端口暴露配置，不代表容器健康检查失败。
- 人工复核覆盖一次性用户确认的 PostgreSQL 原子消费、用户/租户/参数指纹/过期校验，动态 MCP 写操作的持久幂等入口与上游幂等键传递、未知结果阻断，以及 OAuth 委托上下文和出站 DNS 固定传输。此范围内未确认新的安全缺陷；不等于完整差异审查。
- Codex Security 正式差异扫描启动器仍拒绝该可解析工作树，未生成 `scanId` 或报告；正式扫描继续 `UNVERIFIED`。本轮没有改代码或运行测试；生产 IdP/OBO、真实 Provider 评测、生产三域部署/Gate 13/canary 与 PR CI 仍未验收。

### 生产 OAuth 与确认模式启动门禁对齐（2026-12-03）

- 发现 production 启动校验已拒绝 `TOOL_APPROVAL_MODE=auto`，但部署前环境预检没有同一门禁；预检现要求显式 `TOOL_APPROVAL_MODE=required`，并覆盖缺失值和 `auto` 两种拒绝情况。
- 同时发现协议服务自己的 OAuth URL 启动校验弱于生产预检，错误端口或带 query/params 的生产 URL 可能等到请求阶段才报错。服务启动现在也验证 Host/端口，生产 URL 拒绝 query/params；非生产环境仍允许 HTTP 本地联调。
- 生产环境模板已明确设置 `TOOL_APPROVAL_MODE=required`；`.env.example` 的部署说明不再暗示生产可选单体拓扑，标准 MCP 运维手册同步说明生产确认要求。应用既有启动校验仍作为第二道防线。
- OAuth 定向套件 25 passed；环境文档测试和两项生产预检回归 5 passed；新增的 3 种错误生产 URL 情况单独复跑 3 passed。改动 Python 文件 `py_compile`、Ruff、`git diff --check` 通过；上述合同测试文件仍列在 `rag_smoke`。
- 长任务取消边界复核：Worker 在当前图节点结束后处理取消；节点内已开始的上游调用可能先完成。终态凭证清理和会话撤销后的 OBO 拒绝已有对应隔离测试，本次未发现新的凭证绕过问题。
- 关机恢复后复核共享 Compose 项目 `agent`：13 个容器均在运行；除 APISIX 外均报告 `healthy`，APISIX 进程运行中且 `http://127.0.0.1:9080/health` 返回 `status=ok`。健康响应里的 app build 为 `c7d6729`，属于另一工作树；本轮只重建本任务的 MCP 服务，没有重启其它共享服务。
- 本轮改动覆盖配置、预检、OAuth 启动校验、测试与文档；本地模板检查不代表生产环境文件已配置或生产发布已验收。

### REST MCP 超时结果未知与错误 Trace 收口（2026-12-03）

- 复核 `MCPManager.route()` 发现线程池 Future 超时时，`future.cancel()` 不能停止已开始的工具线程；旧响应却标记 `retryable=true`，可能诱导客户端重发未知结果的操作。超时、受控异常和工具不存在的 REST 错误也有分支未带 `trace_id`。
- 现在超时统一标记 `retryable=false`，说明结果未知、先查业务状态，并让响应与错误日志共用 Trace；`MCPToolError(timeout)` 默认不重试。所有缺失 Trace 使用随机关联号；非法 Trace 字符会替换为安全编号，受控错误日志不再写异常文本。
- 增加线程超时后继续完成、未知结果不自动重试、缺失工具 Trace、Trace CRLF 注入以及 `MCPToolError(timeout)` 默认策略回归。5 项定向用例通过；Python 编译、Ruff（测试旧文件仅忽略既有 I001）、`git diff --check` 通过。路径过滤测试 27 passed in 6.70s；测试文件已在 `rag_smoke.yml`，`mcp_servers/` 已由路径过滤归入 PR 免费检查。
- 测试结束时发现全局 `pytest_sessionfinish` 残留守卫连接 `.env` 的 `localhost:5433/agent_memory`（非 `_test`），并调用 `task_service.ensure_schema()` 与残留清理 SQL；没有输出任何清理行数日志，但不能据此证明完全没有数据库副作用。后续本机测试须先隔离该守卫/数据库。该次测试结果仅说明 5 个用例通过，不能记作未触碰共享数据库。
- 为避免重复触碰共享库，随后用 `--noconftest`、`PGHOST=127.0.0.1`、`PGPORT=1`、`MEMORY_PGDATABASE=agent_memory_test` 安全复跑同 5 项：`5 passed in 3.78s`；这一轮未加载会访问共享库的收尾守卫。
- 代码变更尚未进入运行镜像；本机可用内存低于 2 GB，尚未重建 `mcp-service`。等待资源恢复后需从本任务工作树单独构建并验证超时行为；不得重建其他工作树的 app 服务。

### MCP 降级结果关联 Trace 与关机恢复复核（2026-12-03）

- 用户关机后请求恢复服务。检查共享 `agent` Compose 项目时 13 个容器都已运行；MCP、应用、PostgreSQL、Redis 等健康检查通过，容器内 `http://127.0.0.1:8091/health` 与 APISIX `http://127.0.0.1:9080/health` 均返回正常。8091 只在容器网络内开放，宿主机连接被拒符合当前配置；容器已随 Docker 启动恢复，因此没有重复重启健康的共享服务。
- 继续复核输出错误契约时发现：结果引用缺失、身份缺失和引用存储故障会返回有界预览及修复建议，但内层错误缺少 `trace_id`，对应日志也没有相同关联号。随后协议级测试进一步证明该编号还会与请求头/工具审计的 `X-Trace-ID` 不同。现在协议中间件把请求 Trace 放入可跨线程传播的上下文；降级响应、降级日志、工具审计和 HTTP 响应头共用同一编号；无请求 Trace 的内部调用仍使用安全关联号。
- 新增回归覆盖身份缺失、引用不可用、存储失败、Trace 注入净化、响应/日志关联和标准 MCP 协议响应头关联；连续两次请求也验证 Trace 各自唯一且不串用。并修正直连测试缺少允许 Host 而得到 421 的请求。隔离执行 `backend/tests/test_mcp_output.py`：15 passed in 4.42s；`TestFailureSemantics`：7 passed in 6.49s。Ruff、Python 编译、`git diff --check` 均通过。最终测试使用 `--noconftest`、不可达 PostgreSQL 端口并关闭 Redis，没有加载会访问共享库的 pytest 收尾钩子，也没有访问共享 Redis。最初两次协议复现的启动日志出现共享 Redis 连接；该初始化路径执行健康 `PING`。测试文件已列入 `rag_smoke.yml`，`mcp_servers/` 已在路径过滤范围内。
- 宿主可用内存约 1.76 GB，低于项目的 2 GB 构建门槛；本轮未重建镜像。当前服务健康只能证明已运行镜像可用，不能证明新工作树代码已部署；待内存回升后需从本任务工作树重建 MCP 服务并检查镜像版本与健康状态。

### 正式安全差异扫描启动器复核（2026-12-03）

- 本任务当前工作树 setup 校验成功：`isWorktree=true`、`hasHead=true`、`reviewChangesSupported=true`，HEAD `1aa3693a170464599150d9a9267cf89fbb0a8705`。当前工作树快照为 `codex-security-snapshot/v1:sha256:993a8d109907c9a9313ca164b65734df35e47702e84db1f68e67a4811561e3f5`。
- 使用该精确快照启动一次新的 diff scan，启动器仍返回 `Review changes requires a non-bare Git worktree with a resolvable HEAD.`，没有生成 `scanId` 或报告；未改用 shell 伪造安全报告，也不重复启动该快照。正式差异安全审查继续 `UNVERIFIED`。
- Daybreak 权限检查结果为 `not_granted`。这不阻止扫描，但受保护的报告可能无法显示；本次扫描实际未启动。

### 关机后服务状态与协议回归复核（2026-12-03）

- 再次检查共享 `agent` Compose 栈：13 个容器均运行且 Docker 健康状态通过；APISIX 没有单独的 Docker healthcheck，但 `http://127.0.0.1:9080/health` 返回 200。MCP 容器健康；8091 只在容器网络内开放，宿主机连接被拒符合配置。服务已随 Docker 恢复，本轮没有重复重启健康的共享容器。
- 本机模型脚本报告 `not running`，但 8088 已有 Python 进程监听，`/healthz` 返回 200、`status=ok`，reranker 为 `cuda:0` / `float16`。这是当前健康服务进程，未再次启动以免与占用端口的进程冲突；后续可核实其 PID 管理归属。
- 宿主空闲内存约 1.99 GB，仍低于仓库 2 GB 构建线；没有重建服务。APISIX 健康响应中的 app build 为 `c7d6729`，不是本任务工作树构建证据。
- 使用 `D:\Python\python.exe`、`--noconftest`、不可达 PostgreSQL 端口及关闭 Redis，补跑异常脱敏、权限错误脱敏和 CI 路径过滤用例：`30 passed in 11.46s`。该结果未加载可能访问共享数据库的 pytest 收尾钩子。
- 收尾 `worktree_lifecycle.ps1 -Action Audit -RefreshRemote` 确认本任务分支仍有 106 个已修改文件、46 个未跟踪文件及 160 个忽略项，均保留；没有提交、删除或清理工作树。`git diff --check` 与本轮新增文档/Trace 文件空白检查通过。

### 本地 MCP 回归扩展与生产拓扑解析（2026-12-03）

- 隔离运行 MCP 协议、发现、响应限额、输出、域目录、stdio、OAuth、候选路由和 Planner 搜索等 13 个测试文件：`114 passed in 12.71s`；发布脚本身份、Release Gate readiness/smoke 与 CI 工作流契约：`54 passed in 24.56s`；Registry schema、健康探测、重定向拒绝与 HTTP 幂等客户端：`42 passed in 5.11s`。测试均以 `--noconftest`、不可达 PostgreSQL 端口及关闭 Redis 执行，未触碰共享数据库/缓存。
- 对全部 121 个变更 Python 文件执行 `py_compile` 通过；对 38 个新增 Python 文件执行 Ruff 通过。
- 本地 Compose（根文件 + local 资源层）解析通过。生产 release overlay 使用跟部署工作流一致的 `RUNTIME_ENV_FILE` 指向已跟踪模板，并用占位镜像名仅做结构解析，`config --quiet` 通过；未配置真实生产环境文件和镜像，因此这不是生产环境验收。直接解析失败的原因是工作树没有 `.env.production`，真实部署工作流要求从外部 `PRODUCTION_ENV_FILE` 注入。
- 当前可用内存约 1.96 GB，低于 2 GB 构建线；本轮没有构建或重启服务，最新工作树代码仍未进入运行镜像。生产 IdP/OBO、域服务、Gate 13、容量与 canary 需在真实受控生产环境完成。

### MCP 单服务构建入口与运行镜像确认（2026-12-03）

- `devctl.bat rebuild backend` 会重建并重启 app、Worker、RAG 等多个共享后端，而本任务只需替换 MCP。现已新增 `devctl.bat rebuild mcp /y`，只构建 `mcp-service` 并以 `--no-deps` 替换该容器；`devctl status` 增加 MCP 健康状态。同步更新 `docs/operations/commands.md`，MCP 重建等待健康最多 90 秒。
- 在空闲内存 2,166,440 KB（高于 2 GB 门槛）时，从本任务工作树执行了真实 `devctl.bat rebuild mcp -y`。BuildKit 的依赖层均命中缓存；镜像 digest `sha256:9e6a84fea82de497903bb9d5c33d717d6b0f126060c63af36c5bbb839dbe5b64`，revision `1aa3693`、`dirty=true`，构建时间 `2026-12-02T21:51:42.8845950Z`。仅 `mcp-service` 被重建，原有 CPU 限制 `0-1` 保留。
- 新容器启动后 Docker 健康状态为 `healthy`，容器内 `GET /health` 返回 `{"status":"ok","service":"mcp-protocol"}`；启动日志确认注册 RAG、SQL、results 三个本地兼容 Server 和 11 个工具。`devctl status` 报告 MCP healthy；其他 12 个容器仍保持原运行时长，没有被重建。
- 为处理“starting”瞬时状态新增 90 秒健康等待逻辑，并复用现有 `ping` 等待，避免非交互 shell 下 `timeout` 读 stdin 报错。使用本机 C# 编译器生成的原生 Docker EXE 命令桩验证整个 `devctl.bat rebuild mcp -y` 分支：模拟状态从 `starting` 变为 `healthy` 后正常退出，日志只包含 `compose build mcp-service` 与 `compose up -d --no-deps mcp-service`；没有调用真实 Docker。
- 原生桩测试后，空闲内存为 2,004,392 KB，低于 2 GB 构建线，因此没有为验证新等待逻辑再次重建真实服务。真实 MCP 镜像和容器健康已由上面的单服务构建单独验证；待内存达标后仍可再用更新后的等待逻辑跑一次实构建收口。

### MCP Prompt 防投毒边界覆盖与定向回归（2026-12-03）

- 新增 `backend/security/mcp_prompt_policy.py`：把 MCP 工具名、描述、Schema、示例及工具结果定为低信任数据；由代码在活跃数据库 Prompt 后追加规则，Prompt 发布不能覆盖。覆盖 Planner、Critique、工具选择、Router、计划修订和 Reporter；Router 将安全规则作为独立 system 消息发送。Trace 记录 `security.mcp_untrusted_data_boundary@1` 代码版本。
- 新增 `backend/tests/test_mcp_prompt_policy.py` 并列入 `rag_smoke.yml`；更新 Reporter 契约测试，验证新 system/user 消息形状。定向测试（5 个测试文件）首次 `52 passed in 8.97s`，收尾复跑 `52 passed in 9.85s`，涵盖旧数据库模板仍保留规则、各消费入口、Router 角色边界和 Trace 版本记录。
- Python `py_compile`、11 个相关文件的 Ruff 导入排序检查、新策略/新测试完整 Ruff 检查及 `git diff --check` 通过。更广泛地对既有大文件运行 Ruff 会同时报告本任务之前已有的 lint 项；未借机重排或清理无关代码。
- 同步更新 Prompt 架构、MCP 开发、安全处理及本任务验收文档。当前共享 MCP 容器仍为 `healthy`（约 137 MiB）；本地可用内存约 1.78 GB，低于项目 2 GB 构建线。此安全策略属于后端 Agent 应用链路，本轮没有重建被多个工作树共用的 app 容器；代码已由本地测试验收，运行部署待资源达标且可安全替换相应应用服务后验证。

### 生产验收前置条件与正式差异扫描阻塞复核（2026-12-03）

- 只检查环境变量是否存在，不读取或输出凭据：`PRODUCTION_ENV_FILE`、`RUNTIME_ENV_FILE`、MCP OAuth issuer/resource/introspection/client 配置、`API_KEY` 和 `RELEASE_OPERATOR` 均未注入；工作树没有 `.env.production`。`部署/prod-4c8g/env.production` 是已跟踪模板，不是生产密钥文件。Release Gate 需要实际部署、专用测试身份和生产认证配置，因此本轮没有连接生产或运行只读/写 canary。
- 正式差异扫描 setup 接受当前工作树快照 `codex-security-snapshot/v1:sha256:ff91265d0924db4a0f3a6d580e49f08d788d9039fb592102685a9de1791d2100`，但启动器再次返回 `Review changes requires a non-bare Git worktree with a resolvable HEAD.`；没有返回 scan ID 或报告，安全差异审查继续为 `UNVERIFIED`，不把单测或人工核对记作等价审查。当前账号 Daybreak advisory 为 `not_granted`，它不阻止启动，但受保护结果可能不可见。
- 续工后按 `security-diff-scan` 流程再尝试一次 prompt-only 工作树差异扫描（`baseRevision=headRevision=1aa3693`，覆盖当前工作树差异）；仍收到同一 worktree/HEAD 错误，返回没有 `scanId`、扫描目录或报告。未暂存、提交或复制代码绕过扫描器；正式安全差异审查继续保持 `UNVERIFIED`。

### 恢复分域 MCP 容器并完成本地网关协议验收（2026-12-03）

- 按用户要求仅临时启动本地验收所需服务：`mcp-knowledge`、`mcp-data`、`mcp-results` 复用本任务已构建镜像 `sha256:9e6a84fea82de497903bb9d5c33d717d6b0f126060c63af36c5bbb839dbe5b64`；另启动任务专用 APISIX smoke 网关 `agent-mcp-apisix-smoke`（宿主机 `127.0.0.1:19080`）。没有构建或拉取镜像，也没有重启其他工作树服务。
- 三个分域容器运行期间均为 `running/healthy`。通过任务专用 APISIX 分别调用三个域的 MCP `initialize` 和 `tools/list`，全部 HTTP 200；发现工具数为 knowledge 5、data 5、results 1。每个域的匿名请求均为 401、带有效开发 API Key 的错误 Origin 请求均为 403。以上仅证明本地分域路由与协议 smoke 通过。
- 用户指出额外容器会挤占验收所需内存后，已停止本次启动的三个分域容器和任务专用 APISIX；保留容器与数据卷，没有删除。当前运行中回到原有 13 个共享容器，标准 `mcp-service` 为 `running/healthy`；可用内存约 1.69 GB，仍低于 2 GB 构建线。额外容器的启动只用于路由 smoke，不能代表完整生产验收或 4C8G 容量验收。
- 本节仅关闭本地分域部署、APISIX 路由、协议发现、匿名拒绝和 Origin 校验的容器运行验收。它不替代真实生产 OAuth/IdP、Gate 13、专用身份只读 canary、4C8G 容量证据、生产写 canary、PR CI 或正式 Codex Security 差异扫描；这些仍按上文状态保留为未验收/发布门禁。

### 生产 ECS MCP 环境只读预检（2026-12-03）

- 严格 SSH 主机校验下的只读连接成功；没有修改服务器配置、部署镜像、启动容器或调用业务写工具。服务器为 4 核、总内存约 7.9 GB，本次观测可用约 4.0 GB；APISIX `/health` 返回 200。该资源快照不等同于 4C8G 峰值容量验收。
- 生产 Compose 当前运行的 MCP 仅有 `mcp-service`（healthy），未运行 `mcp-knowledge`、`mcp-data`、`mcp-results`；三个分域 OAuth protected-resource metadata 地址均返回 404。生产 APISIX 容器挂载的正是当前 release 的 `apisix/apisix.yaml`，文件只有 `/api/mcp/*` 管理路由、没有标准 `/mcp` 与分域路由；匿名 `/mcp/tools/list` 和 `/mcp` protected-resource metadata 也都返回 404。生产 MCP 镜像 digest 为 `sha256:8a593309a4778450ab82b51d52d259a160ec01a8ddbbdd021b6c8b7eb25146d7`，revision 为 `1aa3693a170464599150d9a9267cf89fbb0a8705`；它对应任务当前 HEAD，但不包含工作树中尚未提交的改动。
- `/opt/agent/.env.production` 可读；只检查变量名是否存在，未读取或输出值。文件缺少 `MCP_PROTOCOL_AUTH_MODE`、OAuth issuer/introspection/client ID/client secret、knowledge/data/results resource URL、`MCP_EGRESS_ALLOWLIST`、`TOOL_APPROVAL_MODE`，也未启用 `COMPOSE_PROFILES=mcp-domains`；这些缺项会使正式生产预检拒绝发布，且当前运行中的 MCP 容器也没有 OAuth 配置。
- 曾尝试用服务器系统 Python 直接运行 `validate_production_env.py`，因宿主机未安装 `python-dotenv` 在加载阶段退出；未在生产机安装依赖。复核正式流程后确认，这不是发布 Runner 的依赖阻塞：`deploy-production.yml` 会在专用 self-hosted Runner 建立隔离 Python 环境，并安装锁定版 `python-dotenv` 与 `psycopg2-binary` 后再运行预检。Gate 13 和专用用户只读 canary 未运行；现有生产拓扑与 OAuth 配置缺失仍是实际前置阻塞。生产写 canary 未获单独测试目标批准，未执行。

### Planner、Prompt 与 Selector 本地定向复验（2026-12-03）

- 在当前工作树以 `--noconftest` 定向运行 `test_planner_tool_search.py`、`test_mcp_prompt_policy.py`、Tool Selector/Discovery、Selector 用量报告及 Reporter Prompt 合约六组测试：`79 passed in 16.00s`。覆盖授权 Top-K Schema 延迟加载、未命中能力短摘要、活跃 Prompt 后追加代码固定边界、Router system/user 角色隔离、Selector 发现/计量和 Reporter 调用形状。
- 本轮仅复跑测试并检查差异，没有改业务代码、启动容器或访问生产；该结果不替代全工作树复核、PR CI 或正式 Codex Security 差异扫描。

### 恢复后收口动态写操作、SSRF 与发布切换细节（2026-12-03）

- `network_scope=private` 现在只放行 RFC1918 IPv4（10/8、172.16/12、192.168/16）及 IPv6 ULA（fc00::/7）；loopback、link-local、multicast、unspecified、保留地址与云元数据仍拒绝。URL 守卫新增正反例；本地 HTTP 集成测试只在测试 fixture 中为 private scope 临时放行 loopback，不改变运行时规则。
- 动态 MCP `action.enum` 的审核映射要求完整；映射缺项或运行时出现未知 action 时不再回退为只读，而按写操作处理。动态写操作的账本和上游幂等键由可信请求键、capability、有效操作和参数稳定派生：相同调用重放复用键，同一请求中的不同参数得到不同键；上游支持 Schema 参数或 `Idempotency-Key` 头时传递派生键。
- 恢复历史迁移 007 的原始内容，由新增迁移 157 做幂等字段扩展，避免已登记历史迁移的 checksum 变化。发布脚本改为只有 Release Gate 13 通过后才停旧 MCP；Gate 失败时旧入口继续运行。生产手工步骤同步为先起新域服务、跑 Gate、再停旧入口。
- 同步更新幂等运行手册、Tool/Skill 开发指南、MCP Server 运维说明和 ADR-0011，明确派生幂等键、私网范围与 action 映射失败关闭规则。
- 当前工作树 11 组可隔离定向测试 `134 passed in 34.16s`；覆盖 URL 守卫/固定传输/探活、Schema 治理、迁移注册、动态幂等、发布顺序、Skill 契约和 Tool Governance。改动 Python 文件 `py_compile`、Ruff 导入排序、`git diff --check` 与 `bash -n scripts/release.sh`（Git Bash）通过。
- `test_mcp_dynamic_e2e.py` 不能在当前共享本地 PostgreSQL 上验收：连接表缺少迁移 158 添加的 `auth_config` 列。通过一次异常透传定位为数据库 `UndefinedColumn`；未对共享数据库执行迁移。需要在隔离测试库或获批部署并完成迁移后重跑该 E2E。其余定向测试不能替代这项数据库验收。
- 本轮未启动/重建容器、未改生产配置或部署。生产分域拓扑、OAuth/IdP、Gate 13、专用用户/租户只读 canary、4C8G 真实峰值容量和生产写 canary仍待受控生产条件；生产写 canary没有单独测试目标批准，未执行。Codex Security 正式差异扫描仍为 `UNVERIFIED`（扫描器没有返回 scan ID/report，报告的 worktree/HEAD 解析错误）；不以人工检查或本地测试替代。未提交或创建 PR，需本地差异复核和相应门禁后再交付。
- 收尾 Worktree Audit 判定 `DIRTY_OR_IGNORED`：本分支 HEAD `1aa3693a170464599150d9a9267cf89fbb0a8705`，116 个已修改文件、49 个未跟踪文件、164 个忽略项。它们包含本任务此前未提交的实现和文档；未清理、stash 或覆盖任何文件。

### 隔离数据库 MCP 动态 E2E 复验（2026-12-03）

- 为避免共享 PostgreSQL 上的迁移和测试租户清理影响其他会话，使用唯一 Compose 项目启动临时 PostgreSQL（1 GB 上限）和 Redis（128 MB 上限），数据使用容器临时存储；按 CI 步骤只在该隔离集群预建 `agent_business` 兼容库，再初始化 `mcp_e2e_<随机值>_memory_test` 与 `mcp_e2e_<随机值>_business_test`。`scripts/init_db.py` 发现的 164 个迁移全部登记并执行，退出码 0，只读账号连通性检查通过。
- `backend/tests/test_mcp_dynamic_e2e.py` 的数据库保护要求配置值与显式 `MCP_E2E_TEST_*` 数据库名一致、符合测试库命名，并位于同一台本机 PostgreSQL；CI `rag_smoke` 和 `full_regression` 已设置对应环境变量。工作树版测试以无插件命令运行：`python -m pytest -q --noconftest backend/tests/test_mcp_dynamic_e2e.py --no-cov`，结果 `16 passed, 2 warnings in 27.54s`。两次此前完整运行曾出现 1 个连接失败；单独重跑该用例和之后两次完整复验均通过，原因未复现，后续 CI 仍需确认稳定性。两条警告不影响退出码，尚未单独归因。
- 测试结束后按唯一 Compose 项目名停止并移除本轮临时容器与网络，没有删除卷或清理其他项目。复核后共享 `agent` 栈仍为原有 13 个容器；本机可用内存约 4.4 GB。共享 PostgreSQL/Redis、生产环境未被修改。
- 对本次 E2E 文件执行 `py_compile`、Ruff import 顺序检查和 `git diff --check` 均通过。此前“只能在隔离库或获批环境运行”的记录已由本节更新：隔离 E2E 已有本地通过证据，但这不替代 PR CI、生产 Gate 13、真实 OAuth/IdP、4C8G 峰值容量或 Codex Security 正式差异扫描；这些仍是未验收门禁。
- 后续安全复核发现仅限制 `*_test` 名称仍会放过本机固定 `agent_memory_test` / `agent_business_test`。现已改为本机只接受每次新建的 12 位随机 `mcp_e2e_*_test` 名称；固定库名只在 GitHub Actions Job 的临时 PostgreSQL 中接受。新增 `backend/tests/test_mcp_dynamic_e2e_guard.py`（`5 passed`），并纳入 `rag_smoke`；`full_regression` 的 backend-root matrix 会自动包含该根目录测试。CI 工作流契约测试 `15 passed`；两份测试文件 `py_compile`、Ruff import 检查及 `git diff --check` 通过。
- 最新 `worktree_lifecycle.ps1 -Action Audit -RefreshRemote` 结果为 `DIRTY_OR_IGNORED`：HEAD 仍为 `1aa3693a170464599150d9a9267cf89fbb0a8705`，118 个已修改跟踪文件、50 个未跟踪文件、164 个忽略项。全部保留；未 stash、清理、提交或创建 PR。

### MCP E2E 客户端资源清理复核（2026-12-03）

- `backend/tests/test_mcp_dynamic_e2e.py` 的共享 `client` fixture 和多工具补货用例都显式关闭 `TestClient`；加 `finally` 保证凭据缓存仍会清理。仅测试代码变更，不改 MCP 运行行为。
- 用唯一 Compose 项目启动临时 PostgreSQL（1 GB 内存上限、临时文件系统、随机测试库名），未启动 Redis；在该临时库完成 164 个迁移并通过只读账号连通性检查。完整 E2E 为 `16 passed, 1 warning in 24.61s`；`py_compile`、Ruff import 检查及 `git diff --check` 通过。
- 剩余警告为 Windows `ProactorBasePipeTransport.__del__` 的 `RuntimeError: Event loop is closed`，出现在多工具调用测试。单测追踪模式仍为 `1 passed, 1 warning`，分配栈未定位实际连接所有者；尝试在模块收尾强关常驻 loop 后警告回到 2 条，因此已撤回该额外处理。未屏蔽警告；其确切来源仍待定位。
- 临时 PostgreSQL 容器和网络已按唯一项目名移除；共享 `agent` 栈仍为 13 个容器，可用内存约 4.3 GB。共享数据库和生产环境未触碰。临时 Compose YAML 留在 `D:\tmp\mcp-e2e-20261203-b7c1d4.compose.yml`：删除调用被自动命令策略拦截，尚未清除。

### OAuth issuer 校验与正式扫描预检（2026-12-03）

- 本地复核发现 OAuth introspection 响应的 `iss` 缺失时原实现会继续授权。现已改为发行方缺失或不匹配都拒绝；直接验证测试和协议边界测试都加入缺失 issuer 场景。同步明确更新 ADR-0016 与 MCP Server 运维文档。
- `backend/tests/test_mcp_oauth.py`：`27 passed in 8.39s`；相关 Python `py_compile`、Ruff import 检查及 `git diff --check` 通过。
- Codex Security 差异扫描的 setup 工具已接受当前非裸 worktree、HEAD 和 working-tree snapshot digest；但启动扫描仍返回 `Review changes requires a non-bare Git worktree with a resolvable HEAD.`，未产生 scan ID 或报告。账号 Daybreak 检查为 `not_granted`，该项本身不阻止启动；扫描结果和正式安全审查仍标记 `UNVERIFIED`，未伪造扫描产物。
- 本轮只改本地代码与文档，未部署、未操作生产、未提交或创建 PR。

### MCP 结果引用的默认分页稳定性（2026-12-03）

- 回归复现首屏因结果引用摘要缩到 17 行，而后续页省略 `page_size` 时又按默认值算成 19 行；这会改变页码偏移并漏掉记录。
- 分页计算现在每页统一预留 4 KiB 给引用摘要和关联字段，首屏与后续默认页共用同一计算结果；工具描述也说明显式传页宽时要沿用首屏实际值。同步更新 ADR-0016、MCP Server 运维说明和本任务验收项。
- 新回归使用 45 条较长记录和最坏转义摘要，逐页调用 `get_result_page` 时故意省略 `page_size`，核对响应不超过 16 KiB 且 45 条记录无重复、无遗漏。`backend/tests/test_mcp_output.py` 全文件：`16 passed in 6.49s`；Ruff、`py_compile` 和 `git diff --check` 通过。该测试已在 `rag_smoke.yml` 清单内。
- 本轮是本地代码和文档变更，没有重建/启动容器、连接业务数据库或操作生产；没有提交或创建 PR。生产验收与正式 Codex Security 差异扫描仍按前文保持 `UNVERIFIED`。

### 生产配置预检守卫复核（2026-12-03）

- 对版本库中的 `部署/prod-4c8g/env.production` 模板运行生产预检，结果按预期拒绝：Fernet 密钥、OAuth/IdP、出站白名单和 knowledge/data/results 资源地址均是未填写的部署输入。该结果只说明模板不是可直接发布的生产密钥文件，与生产机只读盘点出的实际缺项分别记录；未打印或读取密钥值。
- 针对生产 OAuth 强制、无效认证/资源地址、仅兼容 profile、缺少分域资源和生产迁移使用 `.env.production` 等 7 条部署守卫测试通过：`7 passed in 2.57s`。测试没有访问生产或修改容器。

### 生产出站白名单拒绝宽泛通配符（2026-12-03）

- 复现 `MCP_EGRESS_ALLOWLIST=*.com` 可通过生产环境预检，且运行时匹配 `api.example.com`；这会把整个 `.com` 域交给一个白名单条目，范围过宽。
- 生产/预发运行时与发布预检现只接受精确 Host；开发/测试仍保留 `*.suffix`，不影响本地联调。新增运行时和部署预检回归，并同步 `.env.example`、生产部署说明、MCP 运维/开发规范、ADR-0016 和验收矩阵。
- TDD 先证明两项守卫都会接受 `*.com`，修复后相关运行时/发布预检用例 `4 passed in 4.32s`；`py_compile`、Ruff 和 `git diff --check` 通过。没有连接生产、改变服务器环境或影响共享容器。
- 补充复跑开发 wildcard、部署环境精确 Host、运行时 allowlist 重检、OAuth/分域预检和文档契约共 9 项：`9 passed in 9.51s`；相关 Ruff、`py_compile` 和 `git diff --check` 通过。顺手将文档守卫对齐到现行“先启动域服务，再启动应用/网关”的发布顺序，没有改变发布行为。
- `rag_smoke.yml` 原先只选跑管理端 MCP 的两个子类，未执行出站白名单测试。现把开发通配符与生产精确 Host 两个无数据库依赖用例加入免费 PR smoke，并在工作流契约测试中守卫它们不会被移出清单。最终组合复跑 `10 passed in 9.72s`，Ruff、`py_compile`、`git diff --check` 全部通过。

### 动态 MCP 写操作测试契约对齐（2026-12-03）

- 完整运行 `backend/tests/mcp_registry/test_runtime_merge.py` 首次得到 `36 passed, 4 failed`。检查后确认失败集中在旧用例的准备条件：两处直接调用写工具没有设置可信幂等键；重试用例未先确认动态 MCP 写操作；幂等用例仍期待把原始请求键直接传给上游。
- 更新测试准备与断言：强一致撤权用例携带可信幂等键；重试用例通过内存测试审批库实际走 Prepare → Confirm → Execute；幂等用例断言上游收到由请求键、能力、操作和参数派生的子键。未修改生产逻辑或放宽确认门禁。
- 四个相关用例 `4 passed`；整个文件复跑 `40 passed in 7.84s`。Ruff、`py_compile` 和 `git diff --check` 通过。
- 本轮仅修正回归测试与本任务进度记录；未启动容器、未连接生产或修改生产环境，也未提交或创建 PR。

### PR Smoke 工作流守卫复验（2026-12-03）

- 复核 `.github/workflows/rag_smoke.yml` 与工作流契约守卫均显式包含开发 wildcard 和生产精确 Host 两条出站白名单测试，避免后续路径过滤调整时把它们漏出免费 PR smoke。
- `tests/evaluation/test_rag_ci_workflow_contracts.py` 与 `tests/test_rag_smoke_path_filter.py`：`42 passed in 9.70s`。本轮未启动容器或连接生产。

### 分域 OAuth scope 拒绝全域兼容权限（2026-12-03）

- 源码复核发现：分域 Server 默认要求本域 scope，但显式设置 `MCP_OAUTH_REQUIRED_SCOPES_<DOMAIN>=mcp:tools` 时运行时仍接受；生产预检也未检查这组变量。这会让全域兼容 scope 被分域资源服务器采用。
- 运行时现拒绝分域 scope 列表中的 `mcp:tools`（包括与细粒度 scope 混用及大小写变体）；`all` 兼容入口仍可用 `mcp:tools`。生产预检对 knowledge/data/results 三个变量做相同检查；未设置时仍使用各域安全默认值。
- 新增运行时恶意配置测试和生产预检三个分域拒绝测试、细粒度 scope 正常配置测试。测试位于现有 PR Smoke 已执行的 `backend/tests/test_mcp_oauth.py` 与 `backend/tests/test_mcp_env_documentation.py`，无需增加工作流清单。
- 本轮仅做源码与 Diff 复核，没有运行目标代码、测试或构建；当前环境没有安全技能要求的操作系统级隔离，因此验收状态为 `UNVERIFIED`。下一步需在具备该隔离的环境中运行上述两个测试文件及 Ruff/语法检查，再使用本任务 Worktree 代码重建受影响 MCP 服务并确认健康。未部署、未操作生产、未提交或创建 PR。

### 分域 OAuth 拒绝跨域授权 scope（2026-12-03）

- 对照任务验收表确认，之前协议测试只覆盖“令牌没有本域 scope”；若令牌同时含本域与其他域 scope，原验证器仅检查本域 scope 存在，仍会通过。
- 验证器现在读取服务域，拒绝令牌携带全域 `mcp:tools` 或其他域的基础 scope/子 scope；启动配置和生产预检也拒绝将全域或其他域 scope 配给本域。`all` 兼容入口与不带其他域前缀的细粒度 scope 保持可用。
- 扩展协议边界测试，检查错误域 scope（含“本域 + 其他域”组合）在调用工具和租户限流前被拒；补充运行配置及生产预检拒绝测试。
- 在无网络、只读挂载源码的隔离 Docker 测试容器中运行 `backend/tests/test_mcp_oauth.py` 与 `backend/tests/test_mcp_env_documentation.py`：`43 passed in 20.15s`；受影响 Python 文件的 Ruff 检查和 `git diff --check` 通过。临时测试镜像和构建目录已按精确名称清理。
- 使用本任务 Worktree 最新源码执行 `devctl.bat rebuild mcp -y`，只重建 `mcp-service`，容器恢复为 `healthy`；重建前可用内存约 3325 MB，其他共享容器未重建。第一次重建因本机 Docker 只暴露 2 个 CPU、Compose 请求 `0-3` 而未能替换容器；随后沿用该服务原先已挂载的临时 cpuset 覆盖（`0-1`）成功，无代码或共享 Compose 配置改动。
- 收尾 `worktree_lifecycle.ps1 -Action Audit -RefreshRemote` 结果为 `DIRTY_OR_IGNORED`：本任务分支 HEAD 仍为 `1aa3693a170464599150d9a9267cf89fbb0a8705`，工作树汇总 118 个已修改文件、50 个未跟踪文件和 164 个忽略项。未清理、stash 或覆盖这些在途内容；本任务仍未提交。
- 本地跨域 scope 改造切片状态为 `PASS`（定向测试、Ruff、差异空白检查和 MCP 容器健康均有证据）；真实 IdP/OAuth 委托、生产只读验收、完整差异安全扫描及 PR 门禁仍未完成，不能据此宣称整体生产验收通过。未部署或修改生产环境。

### 聊天确认 API 低占用定向复验（2026-12-03）

- 宿主当时可用内存约 3.3 GB，共享 Compose 项目有 13 个运行中容器；容器标签确认 `agent-app-1` 由 `agent-cs-dispatch-timeout-ticket` 工作树管理。为避免重建其他任务的 app 或增加容器，本轮直接用任务工作树中的 Python 3.10 与 FastAPI `TestClient` 做离线路由验证；相关用例使用 mock 和内存审批存储，没有启动或重建任何容器。
- `backend/tests/api/test_chat_tool_confirmation.py`、`backend/tests/api/test_mcp_user_confirmation.py`、`backend/tests/orchestration/test_request_context.py`、`backend/tests/test_chat_plan_handoff.py`：`27 passed in 7.26s`。覆盖普通/SSE 聊天确认 Header、MCP 确认接口、请求上下文传播、checkpoint 恢复及后台移交边界；四个测试文件均在 `rag_smoke` 清单中。
- 对应路由/上下文改动及新增 API 测试的聚焦 Ruff 检查通过，`git diff --check` 通过。较宽检查另报告 `chat.py` 的既有 E402 延迟导入和 `test_request_context.py` 的既有 F401 未使用导入；两处均不在本任务新增 Diff 行内，本轮未作无关清理。
- 这证明路由与请求作用域的代码行为，不证明任务源码的 app 容器可启动或与真实数据库/Redis 完整联通；后者仍保持 `UNVERIFIED`。没有改动生产或共享服务。

### app 镜像与隔离数据库运行验收（2026-12-03）

- 为补上 app 容器证据，使用独立 Compose 项目，网络设为 internal、无宿主机端口、PostgreSQL 数据目录使用 tmpfs、数据库/缓存/app 内存上限分别为 512/128/768 MiB。只运行本任务 `agent-mcp-service:latest` 镜像作为 app、临时 pgvector PostgreSQL、Redis 和一次性 `scripts/init_db.py`；未启动共享 app、RAG 重资源服务或其他 worker，未连接共享数据库/Redis，网络无外部出口。
- `scripts/init_db.py` 退出码 0；app 实际镜像 SHA 与本任务当前 `mcp-service` 相同（`sha256:3a72e9653e716e47ce966102035ec260ebe26fb01d664ab9123a9da40d99ce62`）。`/health` 返回 HTTP 200、应用 `status=ok`、迁移 `status=ok`（memory 已登记 139 项）、Redis `healthy`；OpenAPI 中 `/chat`、`/chat/stream`、`/mcp/call` 均已注册。
- 刚完成迁移时，`schema_consistency` 报 4 个运行时延迟创建对象缺失：RAG 的 `rag_vectors`/`rag_index_meta` 与任务表 `tasks`/`execution_id`。这次最小栈没有启动负责 RAG 预热和任务调用的组件；随后在隔离 app 容器内调用项目实际的 `task_service.ensure_schema()` 和 `PgVectorKnowledgeStore` 初始化路径，再查 `/health` 为 `schema=ok`、检查 70 个关键对象、缺失 0。由此确认 app、隔离数据库、Redis 和相关 Schema bootstrap 路径可运行；没有把未启动的完整 RAG pipeline 记作已验收。
- 验收后按精确 Compose project 停止并移除了 3 个临时容器和网络；临时内存数据库随容器销毁，D:/tmp 中生成的临时凭据、Compose 文件和迁移日志已删除。共享栈及其 13 个运行容器没有被重建或重启。

### app 冷启动任务表初始化（2026-12-03）

- 上一节的最小栈发现：任务表要等到首次异步任务流量才由 `TaskService.ensure_schema()` 创建。现把该既有幂等初始化挂到 app 启动流程，排在 LangGraph checkpoint 初始化之后；复用 `backend/tasks/schema.sql`，没有新增表定义或迁移路径。RAG 向量表仍由 RAG 服务负责。
- 复核发现，原进程内线程锁无法串行化多个 app 实例首次启动时的 DDL；`agent_checkpoints` 使用 `BIGSERIAL`，仓库反馈表模块已有并发建表撞系统目录唯一键的实证说明。现在 `ensure_schema()` 在复用的 PostgreSQL 会话连接上获取双整数 advisory lock，DDL 结束或失败时都释放；没有新增迁移或第二套初始化逻辑。
- 新增启动顺序和 PostgreSQL 锁调用回归测试：`backend/tests/test_mcp_task_delegation.py` 中两项定向测试 `2 passed, 11 deselected`；测试文件 Ruff、`git diff --check` 通过。该测试文件已在 `rag_smoke.yml` 中。
- 本轮没有重建/重启共享 app。仓库 `devctl.bat rebuild backend` 会同时构建并替换 app、多个 Worker、RAG、MCP 和迁移服务；当前共享容器分别由其他工作树使用，按最小影响原则未执行。
- 为验证真实多实例启动，在仅限 internal network 的临时 Compose project 中同时启动两个 app，共用隔离 PostgreSQL/Redis；PG 数据在 tmpfs，资源上限为 PG 512 MiB、Redis 128 MiB、每个 app 768 MiB；当前 worktree 的 `backend/`、`mcp_servers/`、`scripts/` 只读挂载到已有依赖镜像。`scripts/init_db.py` 退出码 0，164 个迁移文件全部登记；两个 app 均先完成 LangGraph checkpoint 初始化，再成功调用 `TaskService.ensure_schema()`。隔离 PG 查询确认 `tasks`、`execution_id`、`task_delegated_credentials`、`agent_checkpoints` 均存在；两个 `/health` 均 HTTP 200、应用 `status=ok`、迁移 `status=ok`、Redis healthy，schema drift 仅为未启动 RAG 服务而缺少的 `rag_vectors`/`rag_index_meta`。双实例过程中另观察到一个已有旁支问题：两个实例同时播种 Prompt 默认值时，其中一边遇到 `prompts_key_key` 唯一键冲突；两个 app 仍完成启动且健康接口成功。本轮没有修改 Prompt 子系统，该并发种子行为需单独评估。
- 验证结束后按精确 Compose project 移除两个临时 app、Redis、PostgreSQL 容器及 internal network；tmpfs 数据随容器销毁，临时 Compose 文件、空 env 文件和 image tag 均移除。共享栈恢复为 13 个容器。当前 worktree 源码的单测和双 app 运行验证通过；官方 app 镜像重建及生产部署仍为 `UNVERIFIED`。
- 收尾生命周期审计退出码 0：本任务工作树 120 个已修改文件、50 个未跟踪文件、164 个忽略项；主工作树原有 27 个未跟踪文件保留，其他在用工作树未清理。未提交、未合并。

### 正式差异安全扫描启动阻塞（2026-12-03）

- 安全工具预检识别到本工作树 HEAD `1aa3693a170464599150d9a9267cf89fbb0a8705`，并生成当前工作区快照；正式差异扫描启动却返回“Review changes requires a non-bare Git worktree with a resolvable HEAD”。未返回 `scanId`，因此没有扫描结果或“无发现”结论，也未另建替代扫描。需要先解决安全工具对该 Codex Worktree 的识别问题，再按原工作区差异启动正式审查。

### 发布门禁测试的 Windows 输出编码复验（2026-12-03）

- `test_release_service_selection_keeps_one_mcp_topology` 会让子进程输出中文错误；Windows 上父进程按 UTF-8 严格解码时，pytest 收尾出现线程解码警告。仅为该测试的子进程设置 UTF-8 解码并对非 UTF-8 字节使用替换字符，不改变发布选择器或断言行为。
- 目标单测 `1 passed`；发布脚本身份、Gate readiness、Gate smoke 与 CI 工作流合同组合复跑 `55 passed in 25.65s`，没有 pytest 解码警告。测试文件 Ruff、`py_compile` 和 `git diff --check` 通过。
- 本轮仅更新测试与本进度记录；未启动容器、未连接或修改生产、未提交或创建 PR。整体生产验收、正式差异安全扫描及真实 PR 门禁仍未完成。

### 最新 MCP 镜像重建与协议运行验收（2026-12-03）

- 发现当前 `mcp-service` 镜像的构建时间早于 `protocol_app.py` 的最近修改。`devctl.bat rebuild mcp -y` 使用缓存完成镜像构建，但替换容器时因本机 Docker 只提供 CPU 0–1、Compose 请求 0–3 而失败；旧容器当时仍健康。随后沿用现有 `D:\tmp\mcp-service-cpuset-2cpu.yml`，明确指定共享项目 `agent` 和本任务 Worktree 的 Compose 文件，只执行 `up -d --no-deps mcp-service`，没有启动新服务或触碰其他容器。
- 新镜像 `sha256:08f5ef2f09893d41048b29d7d2fbac4312302b2d52b20b8dc59c2ec264e7d877`（MCP SDK 1.30.0）与容器镜像 ID 一致；容器恢复 `healthy`，内存约 142 MiB / 224 MiB。真实 HTTP smoke 中匿名调用返回 401；用本地服务凭据在容器内调用 `initialize` 与 `tools/list` 均返回 200，列出全部 11 个工具。回环 Host 返回 421 是白名单预期拒绝；使用允许的 Compose 服务名后协议请求通过。共享 `agent` 容器总数保持 13，`agent-app-1` 未重建。
- 协议、OAuth、域目录、输出和 MCP 客户端发现测试由宿主 SDK 1.27.1 首次运行 `91 passed in 11.73s`；随后在锁定 MCP SDK 1.30.0 的现有测试镜像中，以无网络、512 MiB 上限、只读源码挂载复跑，首次因默认日志目标落在只读目录而在收集期失败；设置 `LOG_FILE=/tmp/agent_mcp_locked_test.log` 后完整复跑 `91 passed in 32.79s`，版本差异由此关闭。单次容器已自动移除。相关文件 `py_compile` 与 `git diff --check` 通过。
- 生产 SSH 只读复核仍只见 `agent-mcp-service-1` healthy，未见三个分域服务；生产没有变更。本轮 Codex Security setup 识别工作树有效并得到快照 `codex-security-snapshot/v1:sha256:7e1d1ec8e7dc5e2030debc982fab049eebd87bc6fd353f0d402058f31c40ee97`，扫描启动仍报 `Review changes requires a non-bare Git worktree with a resolvable HEAD`，无 `scanId` 或报告。生产验收、正式安全扫描、真实 IdP/Provider 和 PR 门禁继续未完成。

### 按现行传输决策收敛实现范围（2026-12-03）

- 复核后确认，项目现行 ADR-0011 已明确 MCP Server 只开放 Streamable HTTP、不开放 stdio。图片中的 stderr 规则是 stdio 传输启用时的安全约束；当前没有实际 stdio Host 需求，因此不保留额外桥接实现。已删除本地桥、专用测试/文档和仅供它使用的 `keyring` 可选依赖；ADR-0016、验收矩阵和安全数据处理规范保留了“未来新增 stdio 时 stdout 仅 JSON-RPC、日志写 stderr”的条件要求。
- 聚焦文档/CI依赖合同复验：`backend/tests/test_mcp_env_documentation.py`、CI 工作流合同、路径过滤器最新复跑共 `50 passed in 11.74s`；当前没有 stdio 实现、CI 用例或可选依赖，仅在现行规范/验收中保留未来启用时的条件规则，历史进度记录保留旧实现过程；`git diff --check` 通过。
- 该删减没有改变 Gateway/MCP 服务运行路径；本轮没有重建容器、连接或修改生产、提交或创建 PR。

### 按设计图收敛写操作确认门槛（2026-12-03）

- 图片要求所有写操作具备幂等与零自动重试；HITL 针对高风险、不可逆、外发、配置和计费动作。此前把动态 MCP 的每个写动作都强制确认，额外增加了低风险普通写操作的交互。
- 现在按登记风险和 `confirmation_policy` 决定确认；动态 action 缺失或不匹配时固定升为 R3，不能落到只读或低风险默认值。多 action 工具的 `action` 必须在 Schema 中枚举且必填，否则不进入运行快照。
- 定向测试：Schema 派生、MCP 动态运行时、Tool Governance 三个测试文件 `87 passed in 25.19s`；MCP 环境/文档合同 `8 passed in 24.17s`；相关 Python 文件 `py_compile` 与 `git diff --check` 通过。
- 同步 Tool/Skill 开发规范、确认协议和运维治理说明。此次调整符合图片中的风险分级，未改变所有写操作必须幂等、零自动重试的要求。
- 本轮定向人工复核统一输出分页/结果引用、结果页用户与租户校验、MCP 安全错误与 Trace、Redis 租户限流 fail-closed，以及 HTTPX DNS 固定目标和关闭重定向；没有发现新的差距。完整差异审查与正式安全扫描仍未完成。
- 收尾生命周期审计退出码 0：任务分支 `1aa3693a170464599150d9a9267cf89fbb0a8705` 有 120 个已修改、47 个未跟踪和 164 个忽略项；主工作树仍是 0 个 tracked 修改、27 个原有未跟踪项，其他工作树未清理。本任务未提交或合并。

### 计划复核与修订的 Schema 延迟加载（2026-12-03）

- 最终路径核对发现：Planner 已按授权 Router Top-K 延迟加载完整 Schema，但异常计划复核与运行中计划修订仍会把全部授权工具 Schema 放进提示词。
- 复用 Planner 现有 Schema 格式化和候选规则；工具超过 20 个时，只为当前计划已用工具和最多 3 个授权 Router 候选加载完整 Schema，其余只保留短摘要。20 个以内维持完整 Schema；不新增路由、搜索服务或模型调用。
- 定向测试 `backend/tests/test_planner_tool_search.py` 与 `backend/tests/agents/test_planner_critique.py`：`22 passed in 25.22s`。相关文件 `py_compile`、`ruff check --ignore E402,N818,I001` 与 `git diff --check` 通过；被忽略的是这几个文件原有延迟导入、异常命名和测试导入顺序告警。
- 已同步 ADR-0016、Tool/Skill 开发规范及任务验收表。收尾 `worktree_lifecycle.ps1 -Action Audit -RefreshRemote` 退出码 0；审计只盘点、不清理其他工作树。没有启动容器、连接生产、提交或创建 PR。

### Planner 延迟加载回归接入 PR Smoke（2026-12-03）

- CI 清单核对发现：计划复核测试没有加入免费 PR Smoke；另外工作流还调用已删除的 `test_dynamic_mcp_write_always_requires_user_confirmation` 节点。
- 将 Planner、Critique、Plan Revision 代码及复核测试纳入 PR 静态路径过滤和 Smoke 命令；把失效节点替换为现行的低风险写无需确认与高风险写需确认两项测试。
- 路径过滤/工作流合同、Planner/复核/修订延迟 Schema、Tool Governance 两个测试节点合计 `67 passed in 35.73s`；相关 `py_compile`、聚焦 Ruff 和 `git diff --check` 通过。未运行 Provider 评测或付费 RAG。
- 本轮只更新 CI 清单和合同测试；收尾工作树审计待执行。没有启动容器、连接生产、提交或创建 PR。

### 续工后的总体验收状态（2026-12-03）

- 本轮补齐 Planner、计划复核、计划修订三条提示路径的授权 Schema 延迟加载，并接入免费 PR Smoke；定向代码、治理和 CI 合同测试均通过。代码、ADR、开发规范、验收表和进度已同步。
- Docker 只做只读检查：共享 `agent` 栈仍是 13 个容器，宿主可用内存约 3.80 GB；没有为本轮启动或重建容器。共享 app 容器由另一工作树使用，而 `devctl.bat rebuild backend` 会重建 app 加另外 10 个后端服务，所以没有触碰共享 app。当前新增 Planner 代码有测试证据，没有最新 app 镜像/容器健康证据。
- 当前分支 `feat/mcp-enterprise-governance-full`，HEAD `1aa3693a170464599150d9a9267cf89fbb0a8705`；生命周期审计退出码 0，任务工作树 121 个修改、47 个未跟踪、165 个忽略项；主工作树 tracked 修改 0，原有 27 个未跟踪项保留。未提交、未合并。
- 整体仍未验收完成：正式差异安全扫描启动器未生成报告；PR/完整差异审查未完成；真实 IdP/OBO、Provider 用量/Selector 评测及生产分域部署、Gate 13、容量和专用身份 canary 尚未验证。生产写 canary 没有单独目标批准，未执行。

### 续工环境与进度复核（2026-12-03）

- 按用户要求收敛执行步骤：本次只读检查共享 `agent` 栈仍为 13 个运行容器、Windows 可用内存约 2.79 GiB；没有启动、停止、构建或清理任何容器。
- 任务工作树当前为 121 个已修改文件、47 个未跟踪文件；`git diff --check` 通过。分支 `feat/mcp-enterprise-governance-full`，HEAD `1aa3693a170464599150d9a9267cf89fbb0a8705`；代码仍未提交、未合并。生命周期审计退出码 0，主工作树原有 27 项未跟踪文件未动。
- 上一轮 Planner/计划复核/修订的延迟 Schema 改动已有 67 项聚焦测试通过；当前 app 镜像未包含该最新 Planner 改动，不能用共享 app 容器代替本任务源码验收。
- 检查 `dev-svc.bat` 后确认没有只重建 app 的受支持目标：`backend` 会构建并替换 11 个后端服务，`mcp` 只影响标准 MCP 服务且不包含 Planner 运行路径。为避免替换客服派单工作树持有的 app 或扩大容器占用，当前 app 容器验收保持 `UNVERIFIED`，留待任务分支获批后走对应发布环境验证。
- 本次局部自查核对了 OAuth 用户/租户绑定、受限 API Key 机器身份、确认记录在副作用执行前的一次性消费，以及动态出站 DNS/IP 固定。抽查路径未发现可确认的新缺陷；这不等同完整差异审查或正式安全扫描。
- 正式 Codex Security 差异扫描最近一次仍未生成 scan ID 或报告，保持 `UNVERIFIED`；本轮未重复启动扫描。真实 IdP/OBO、云 Provider 用量、生产分域部署和只读 canary 仍是发布后的实际验收项。

### 发布网关切换顺序复核（2026-12-03）

- 对照部署目标发现 `scripts/release.sh` 原先会在 MCP 容器健康检查前一并更新 APISIX。现改为先启动非网关服务并等待目标 MCP 全部健康，再单独更新 APISIX；健康检查失败时不触碰当前网关入口，Release Gate 通过后才停止旧 MCP 服务。
- Windows Bash 从 Python 服务清单读到 CRLF 时会残留行尾 `CR`，导致服务名匹配失准；解析处已统一清理该字符。生产 Linux 同样走这一解析逻辑。
- 更新 `docs/operations/release-quality.md` 和本任务验收步骤。为避免重复登记，ToolSpec 不再单独要求 `owner` 字段；静态能力负责人沿用 Capability manifest，动态连接沿用现有连接创建者记录。
- 验证：`bash -n scripts/release.sh` 通过；`D:/Python/python.exe -m pytest --noconftest backend/tests/scripts/test_release_script_identity.py -q`：`8 passed in 24.17s`。没有启动或修改 Docker/生产服务。

### 同步最新主线并复验发布/CI 合同（2026-12-03）

- 续工核对发现 `origin/main` 已从 `1aa3693` 前进到 `f1d2508`（RAG pipeline 模块化、Release Gate 自适应样本）。本任务分支原先落后 2 个提交。Git 三方合并预演无冲突；仅 `.github/workflows/rag_smoke.yml` 与主线同文件变更。用 `git rebase --autostash origin/main` 将当前任务分支更新到 `f1d2508`，所有跟踪改动已自动还原，47 项未跟踪文件仍保留。
- 主线同步后发现 CI 合同测试仍要求旧的“一次性启动全部服务”命令。已改为校验新顺序：启动非网关服务 → 等所有目标 MCP 健康 → 更新 APISIX → Release Gate 通过后停旧 MCP。
- 定向复验 `backend/tests/scripts/test_release_script_identity.py`、路径过滤器、RAG CI 合同和 Release Gate 自适应测试：`56 passed, 1 warning in 38.90s`。唯一 warning 是 `TestCase` Pydantic 数据类被 pytest 收集器跳过，不影响测试结果。首次复验发现 1 条过期断言，修正后整组通过。
- 共享栈仍为 13 个容器、Windows 可用内存约 2.92 GiB；本轮没有操作容器或生产环境。
- 收尾生命周期盘点退出码 0：任务工作树仍有 121 个已修改文件和 47 个未跟踪文件，均未清理；主工作树 tracked 修改为 0，原有 27 个未跟踪文件保留。当前任务未提交、未合并。

### 同步 SQL 离线评测主线并复验（2026-12-03）

- 收尾前发现 `origin/main` 新增提交 `6ed417b`（SQL 对抗拒绝离线评测合同），任务分支与主线仅在 `rag_smoke.yml` 有交集；三方合并预演无冲突，已用 `git rebase --autostash origin/main` 同步，跟踪及未跟踪改动均保留。
- 复跑新主线相关评测与 CI 合同：`tests/evaluation/test_sql_sanity_runner.py`、`backend/tests/evaluation/test_sql_eval.py`、RAG CI 合同和 Smoke 路径过滤器，`72 passed, 1 warning in 14.50s`。警告为 Pydantic `TestCase` 类含构造函数而未被 pytest 收集，不影响结果。
- 只读环境复核：共享 `agent` 栈 13 个容器、可用内存约 3.31 GiB；未启动、停止、重建容器或连接生产。完整应用镜像验收、真实 IdP/OBO、生产三域与 Gate 13、专用身份 canary 仍未验证。

### 标准 MCP 服务只读运行与源码对账（2026-12-03）

- 只读检查 `agent-mcp-service-1`：容器 healthy，镜像 `sha256:08f5ef2f09893d41048b29d7d2fbac4312302b2d52b20b8dc59c2ec264e7d877`，OCI revision 为 `1aa3693` 且 `git-dirty=true`。容器 Compose 工作目录指向本任务 Worktree。
- 使用容器内既有 API Key（没有读取或输出密钥），通过允许的 `mcp-service:8091` Host 完成 initialize 与 `tools/list`，均返回 200，共 11 个工具（knowledge 5、data 5、results 1）；改用未允许的 `127.0.0.1` Host 得到预期 421。
- 以空参数调用只读 `sql_query` 做负向边界验证：MCP 返回 `isError=true`、`invalid_arguments`、缺失参数原因、`retryable=false`、修复建议和 `trace_id`；请求不含 SQL，不进入数据查询。
- 将运行镜像与当前工作树的 `protocol_app.py`、`schema_adapter.py`、`manager.py`、`output.py`、RAG/SQL/results Server 和 MCP 配置共 8 个文件逐个 SHA-256 对账，全部一致。该证据确认这 8 个 MCP 运行文件的实际镜像内容；不证明 Planner/app 最新镜像、真实 OAuth 用户委托、数据库工具调用或生产拓扑。
- 全程只执行容器内协议只读请求，没有重建容器、调用业务工具或读取业务数据。

### 同步 Travel 离线评测主线并复验（2026-12-03）

- 生命周期盘点刷新发现 `origin/main` 新增提交 `090baf8`（Travel 离线评测和澄清/避让过滤优化）。本任务与主线只在 `rag_smoke.yml` 有交集，三方合并预演无冲突，已用 `git rebase --autostash origin/main` 同步。
- 复跑 `backend/tests/travel/test_travel_eval_optimization.py`、RAG CI 合同和 Smoke 路径过滤器：`46 passed in 18.03s`；确认新 Travel 测试进入 PR Smoke。
- 新同步基线为 `090baf8`；任务代码未提交。生产部署、最新 Planner/app 镜像和正式安全差异审查仍分别缺少受控发布、可安全重建 app 的方式及有效扫描报告。
- 使用仓库内生产环境模板只运行 `docker compose ... --profile mcp-domains config --quiet`，生产 Compose 三域拓扑解析通过；该检查没有拉取镜像或启动服务，不代表生产真实配置和容量已验收。

### 身份委托与写操作审批定向复验（2026-12-03）

- 覆盖 OAuth/OBO、MCP 用户确认、工具审批、幂等与请求上下文、运营 RBAC、长任务用户/租户隔离和 HTTP 明文凭据防护等 12 个测试节点。
- 首次使用本机环境运行时 8 项因 `.env` 中的 `GATEWAY_TRUST_SECRET` 拒绝测试构造的网关注入头；该测试客户端未带本机网关签名，拒绝行为符合信任边界。未更改 `.env`，仅在测试子进程清空该变量模拟 CI 的隔离环境后重跑整组：`157 passed, 2 skipped in 18.00s`。
- 未连接数据库、Redis、生产或 Provider；不含真实 OAuth IdP 和跨 Worker 服务级验收。

### 收紧兼容 MCP 入口 OAuth scope（2026-12-03）

- 差异复核发现 `MCP_SERVER_DOMAIN=all` 虽默认要求 `mcp:tools`，但允许管理员配置成 `mcp:knowledge` 或 `sql.read`，导致表面较窄的令牌实际可见完整工具面，与任务验收中“all 入口显式使用 mcp:tools”不符。
- 现在 OAuth 配置加载会拒绝缺少全域 `mcp:tools` 的 `all` 配置；分域仍拒绝 `mcp:tools` 和其他域 scope。同步更新 Tool/Skill 开发规范与 MCP 运维说明。
- 新增两个负向配置用例；OAuth、MCP 协议及端点对账定向组 `55 passed`，`py_compile` 和聚焦 Ruff 检查通过。此修复未部署到 app/生产。

### 同步主线与 MCP 镜像验收受内存限制（2026-12-03）

- 发现 `origin/main` 新增 RAG 重排模块化提交 `4f77031`（PR #609）；改动与本任务只在 `rag_smoke.yml` 相交，合并预演无冲突。用 `git rebase --autostash origin/main` 同步后，未提交改动和未跟踪文件均保留，当前任务基线为 `4f77031`。
- 对齐新主线后，OAuth、MCP 协议、协议端点一致性、RAG CI 合同和 Smoke 路径过滤器共 `98 passed in 22.61s`；`git diff --check` 通过。
- 为验证 OAuth 配置修复，按仓库规定只重建 `mcp-service`。重建开始时宿主可用内存为 2536 MiB；依赖安装完成后，导出最终镜像期间内存降至 358 MiB，低于 2 GiB 安全线，因此中断同一构建进程，未重复启动。现有 `agent-mcp-service-1` 仍为 `healthy`，镜像仍是旧 SHA `sha256:08f5ef2f09893d41048b29d7d2fbac4312302b2d52b20b8dc59c2ec264e7d877`，不含本轮 OAuth scope 修复，故该修复的容器运行验收为 `UNVERIFIED`；停止构建后可用内存约 811 MiB。
- 本轮未启动新容器、未重建其他服务、未访问或修改生产。后续应在获批且资源充足的服务器/发布环境中，用任务分支最新镜像完成 MCP 健康与 OAuth 负向运行验收；当前生产分域、真实 IdP/租户 canary、完整容量、PR CI 与正式 Codex Security 差异扫描仍未闭环。任务未提交、未创建 PR。

### 最新基线差异安全扫描仍未启动（2026-12-03）

- 在同步 `4f77031` 后，按当前工作树快照重新尝试一次 Codex Security 差异扫描；工具再次返回 `Review changes requires a non-bare Git worktree with a resolvable HEAD.`，没有返回 scan ID、库存或报告。当前目录为非裸任务工作树，HEAD 可解析为 `4f77031`；因此扫描工具与工作树识别结果不一致。
- 未伪造扫描报告，也未创建替代的规范扫描产物。正式安全扫描继续标记 `UNVERIFIED`；需要扫描服务能够识别该工作树，或项目门禁提供受支持的 PR 扫描入口后再验收。

### MCP 域目录、Schema 与输出契约复验（2026-12-03）

- 在最新主线基线下运行域目录/写工具拒绝、部署环境文档契约、结果分页与字节上限、注册表 Schema 约束四组测试：`64 passed in 9.42s`。
- 这是本机 Python 定向验证，没有访问 PostgreSQL/Redis、启动或重建容器，也未连接生产。没有新增代码改动；最新 MCP 容器仍是前述旧镜像。

### 生产服务器只读拓扑与容量盘点（2026-12-03）

- 按此前的服务器验收方向使用 SSH 只读检查，没有部署、重启服务、读取密钥或调用业务工具。生产 Compose 项目 `agent` 当前运行 20 个容器，其中仅有单体 `agent-mcp-service-1`，没有 knowledge/data/results 分域容器；Gate 13 要求三域入口，因此当前生产拓扑不能通过该门禁。
- 运行中的 MCP 镜像为 `sha256:8a593309a4778450ab82b51d52d259a160ec01a8ddbbdd021b6c8b7eb25146d7`，OCI revision `1aa3693a170464599150d9a9267cf89fbb0a8705`，`git-dirty=false`；不是本任务当前基线 `4f77031`，也不包含本任务未提交改动。
- 主机物理内存约 7.9 GiB，可用约 3.9 GiB；`/data` 盘 59 GiB 中已用 51 GiB（91%），剩余约 5.2 GiB。MCP 当前约占 142 MiB，应用约 492 MiB，RAG 服务约 335 MiB，PostgreSQL 约 481 MiB；这是单时点占用，不是峰值容量验收。发布分域镜像前需先检查镜像磁盘余量和完整 4C8G 峰值预算。
- 证据仅用于生产现状盘点；未验证真实 OAuth/IdP、用户/租户授权、限流、网关 Gate 13、峰值负载或回滚。生产环境保持原样。

### PR #610 首轮 CI 反馈与修复（2026-12-04）

- PR #610 已关联到当前任务，首轮检查发现密钥扫描和管理端依赖审计失败。密钥扫描的 8 个命中都来自新增契约测试中的哨兵文本，不是真实凭据；将哨兵改为明显示例值后，相关测试 `15 passed`，本机全仓工作树扫描 `0` 命中，未放宽扫描器规则。
- 管理端依赖门禁确认 `next@15.5.28` 与 `ws@8.22.0` 落在受影响范围内。将 Next.js 固定版本更新到 `15.5.29`，锁文件中的 `ws` 更新到 `8.23.1`；使用 CI 同一官方 npm registry 执行 high 级别审计，结果 `0 vulnerabilities`。修复版本依据：[Next.js GHSA-7qx7-33qx-rqx2](https://github.com/advisories/GHSA-7qx7-33qx-rqx2)、[ws GHSA-37g9-w4hg-h9qr](https://github.com/advisories/GHSA-37g9-w4hg-h9qr)。
- 提交 `7def85b` 已推送到 PR #610。复验中 `scan`、`frontend-admin-security`、`SQL & Planner Smoke Gate`、`contract-check`、`static-structure` 和 Evaluation V2 free contract checks 通过；两个前端安装 job 因锁文件缺少 CI 环境需要的可选包记录而失败。
- 首次锁文件由本机 npm 11 生成，遗漏 Tailwind WASI bundle 中的 `@emnapi/core@1.11.3` 与 `@emnapi/wasi-threads@1.2.3`。改用 CI 同版本 npm `10.9.9` 对齐锁文件并补齐这两个 bundle 版本；`npm ci --dry-run --include=optional --os=linux --cpu=x64` 通过，官方 registry 的 high 级别审计为 `0 vulnerabilities`。修复已随 `f4fe707` 推送；前端依赖安装、安全扫描等 PR 门禁通过，RAG Smoke 的回归失败见下节。
- 容器重建、正式安全扫描及生产真实 IdP、Gate 13、峰值容量和回滚验收仍未完成，生产环境未修改。

### RAG Smoke 首轮失败的测试隔离修复（2026-12-04）

- PR #610 当前 HEAD `f4fe707` 的离线 RAG Smoke 预检失败在定向回归步骤：`3359 passed, 5 skipped, 8 failed`。失败集中在三类：MCP E2E 清理后残留能力包授权进程快照、已有本地 mock 的 loopback 地址被 SSRF 守卫正确拦截、标准 MCP 测试客户端仍使用默认 `testserver` Host 并被 Host 校验返回 421。
- 修复只改测试隔离：MCP E2E fixture 在测试前后重置能力包快照；本地 mock 测试通过显式 test helper 只放行 `network_scope=private` 的 loopback，不改生产 URL 守卫；协议测试客户端使用本地允许的 `127.0.0.1:8091` Host。
- 本机 Python 语法检查通过；Planner/协议定向用例 `9 passed in 29.85s`；聚焦 Ruff 与 `git diff --check` 通过。依赖隔离 PostgreSQL 的健康巡检、Travel 动态 MCP 和 MCP E2E 用例未在本机共享数据库运行，留给 PR 的临时 PostgreSQL/Redis 服务验证。
- 本机只读环境状态：共享 `agent` Compose 项目 13 个容器运行，Windows 可用内存约 2.37 GiB；没有启动、停止、重建或清理容器，也没有访问生产。此次改动只涉及测试，不改变运行服务镜像。
- 正式 Codex Security 差异扫描再次未能启动：扫描工具返回 `Review changes requires a non-bare Git worktree with a resolvable HEAD.`；本机已核实目标是非裸 Git 工作树且 HEAD `f4fe707` 可解析。工具未返回 scan ID 或报告，因此安全扫描仍为 `UNVERIFIED`，没有伪造替代报告。
- `85389df` 已推送到 PR #610。隔离 CI 复验通过：RAG Smoke 预检 `5m25s`（含定向回归及真实 Celery Worker MCP 会话撤销 E2E）、SQL/Planner、前端安全/功能、管理端构建、Evaluation V2 契约、静态结构、密钥扫描与合同检查均通过；PR 同仓不运行的 8 条付费真实 API 评测按规则跳过。
- PR 保持打开且未合并。生产分域、真实 IdP/OBO 用户租户 canary、Gate 13、峰值容量和回滚仍需各自在获批目标环境验收；生产未修改。

### 修复自动评审发现的本机专项模型地址误拦（2026-12-04）

- PR #610 的自动评审指出：显式选择 `network_scope=private` 后，通用 URL 守卫仍会拒绝仓库文档约定的 `http://127.0.0.1:8088`，使本机 Embedding/Rerank Provider 无法通过探测和保存。
- 增加仅供专项模型探测使用的显式例外；必须同时是私网范围，且目标精确为明文 HTTP `127.0.0.1:8088`。其他 loopback、其他端口、MCP 出站和固定目标传输仍按原规则拒绝。补充 URL 守卫与专项探测回归用例。
- 本机定向验证：`backend/tests/test_url_guard.py` 与 `backend/tests/services/test_specialized_model_probe.py` 共 `40 passed`；四个变更 Python 文件 `py_compile` 和聚焦 Ruff 检查通过，`git diff --check` 通过。
- 修复提交 `7737c04` 的 PR CI 通过：RAG Smoke 离线预检 `5m59s`、8 案例 Smoke、SQL/Planner、Evaluation V2、管理端构建/功能/安全、合同、静态结构、actionlint 和 CI `scan` 均通过。8 条真实 API 评测按同仓 PR 规则跳过；这不等同正式 Codex Security 差异扫描，后者仍为 `UNVERIFIED`。
- 验证边界：本机 pytest 的全局会话收尾钩子会执行 `cleanup_residue()`，该钩子调用 `task_service.ensure_schema()`；日志确认它对本机配置的共享 PostgreSQL `localhost:5433/agent_memory` 执行任务表幂等 schema ensure。2026-12-04 为提交前复核再次运行 `backend/tests/test_mcp_context_eval.py -q`，4 项通过（22.07s），退出日志再次出现 schema ensured。没有显示残留清理计数，因此未观察到测试残留行删除或更新；本轮未检查数据库前后差异，不能据此断言共享数据库完全无变化。为避免继续触碰共享库，不再本机运行 pytest，后续验证交给隔离 CI；没有连接生产或启动/重建容器。

### PR #610 合并后的生产预检与验收阻断（2026-12-04）

- PR #610 已 squash merge 到 `main`，合并提交为 `a91b3d6befc043bac47dfc5807e35666438c5c74`。合并后的 SQL/Planner、RAG Smoke、前端管理端、Evaluation V2 合同、密钥扫描等检查通过；四个生产镜像已发布，部署前镜像摘要校验通过。PR 合入只证明代码与 CI 门禁，不代表生产验收完成。
- GitHub 工作流 `47169802965` 于 2026-12-04 结束为 `cancelled`；`Deploy selected images` 没有步骤记录，部署未运行。2026-12-03 对服务器 `/opt/agent/.env.production` 的只读检查记录缺少 `MCP_PROTOCOL_AUTH_MODE=oauth`、`TOOL_APPROVAL_MODE=required`、包含 `mcp-domains` 的 `COMPOSE_PROFILES`、`MCP_OAUTH_ISSUER_URL`、`MCP_OAUTH_INTROSPECTION_URL`、`MCP_OAUTH_CLIENT_ID`、`MCP_OAUTH_CLIENT_SECRET`、`MCP_OAUTH_RESOURCE_URL_KNOWLEDGE`、`MCP_OAUTH_RESOURCE_URL_DATA`、`MCP_OAUTH_RESOURCE_URL_RESULTS` 和精确主机 `MCP_EGRESS_ALLOWLIST`。2026-12-04 管理员账号无法读该文件或 Docker 状态，`sudo -n` 要求密码；用同一现有 SSH 凭据登录文件所有者 `deploy` 也被拒绝。所以上述缺项尚未重验。工作流会在拉镜像和迁移前运行 `validate_production_env.py`，因此按 2026-12-03 只读检查的配置会在预检失败；没有读取或记录任何密钥值，也没有修改生产。
- 生产仍只有单体 `agent-mcp-service-1`，没有 knowledge/data/results 三个域服务，Gate 13 不通过。`/data` 约 5.2 GiB 可用；四个新镜像去重后的压缩层约 1.02 GiB，解压后占用尚未测量。发布前还需核实磁盘余量及 4C8G 峰值容量，不能把单时点资源数据当成容量通过证据。
- 本机真实 Provider Selector 评测未运行：评测会发起真实模型请求，并把调用用量写入本机共享 PostgreSQL `localhost:5433/agent_memory` 的用量账本（当前 `OBS_ANALYTICS_ENABLED=true`）；为避免共享账本污染和未核定的真实调用费用，没有在本机执行。PR CI 按仓库规则跳过付费真实 API 评测，因此真实 Provider 的选择效果、报告 token 与上下文节省比例仍为 `UNVERIFIED`。
- 正式 Codex Security 差异扫描仍为 `UNVERIFIED`：针对提交范围 `4f77031..a91b3d6`，扫描设置检查已确认工作树、HEAD 和基线有效，但正式启动仍返回 `Review changes requires a non-bare Git worktree with a resolvable HEAD.`，没有生成 scan ID 或报告。当前账号 Daybreak 权限未开通，提示受保护扫描结果可能无法显示；它不替代或否定启动错误。CI 的 `scan` 检查不替代该正式差异扫描。
- 本段的 2026-12-04 后续计划已被 2026-12-05 的范围确认取代：本任务只以当前项目为身份来源，不查找或等待项目外的公司 IdP。生产仍需按受保护发布流程补齐项目本地 OAuth 配置、分域服务、出站白名单、Gate 13、容量和回滚验收；未实际完成的项目保持 `UNVERIFIED`，不报告为通过。真实 Provider 用量评测仍需隔离账本和明确费用边界。

### 管理员入口确认及生产 IdP 配置源复核（2026-12-04）

- 更正前次权限判断：低权限 SSH 账号无法读取配置或访问 Docker，但本次通过现有 root 运维入口完成了只读核对；管理员权限可用，未创建新账号或密钥。
- 只检查配置项名称和是否有值，没有读取或记录任何凭据值。生产 `/opt/agent/.env.production` 缺少 `COMPOSE_PROFILES`、`MCP_PROTOCOL_AUTH_MODE`、`TOOL_APPROVAL_MODE`、`MCP_ALLOWED_HOSTS`、OAuth issuer/introspection/client ID/client secret、通用及 knowledge/data/results 资源 URL 和 `MCP_EGRESS_ALLOWLIST`；`MCP_OAUTH_*` 配置项数量为 0。
- 生产配置中的 `JWT_ISSUER` 是项目内部值 `agent-platform`；源码确认 Java auth-service 已退役，平台现由本地模块签发 HS512 JWT。生产数据库 `agent_memory` 的 `auth.sso_provider_configs` 有 0 条记录；该表只支持飞书、企业微信、钉钉扫码登录。当前应用没有已配置、可直接复用的外部 IdP/OAuth 客户端；这不证明公司外部没有获批 IdP，只说明本次核查可访问的生产配置、数据库和 GitHub 仓库/环境里没有找到其连接资料。不得把项目 JWT 密钥当成 IdP 或 OAuth 客户端凭据。
- 本机主工作树及验收工作树的 `.env` 和本机 `.env.bak` 也没有 MCP OAuth/SSO 客户端配置；只发现项目 JWT/Gateway 参数和本地飞书告警 webhook。模板里的 MCP OAuth issuer/introspection/client ID/client secret 均为空占位。未读取任何密钥值。
- GitHub `production` 环境及仓库级配置中未发现 OAuth 配置变量或客户端密钥。这是 2026-12-04 的历史盘点；用户随后明确本任务只以项目为范围，因此不再从外部取得 IdP/client 凭据。项目本地 OAuth 配置和内部服务密钥按本仓库发布说明处理。
- 部署工作流 `47323261642` 的镜像摘要校验通过，`Deploy selected images` 仍等待 `production` 环境审批且没有执行步骤。本次没有批准工作流，也没有修改生产配置或重启服务。
- 生产主机只读资源核对：总内存约 7.8 GiB、可用约 3.8 GiB；`/data` 可用约 5.5 GiB、使用率 91%。运行 20 个容器，仅有单体 `agent-mcp-service-1`，没有 knowledge/data/results 分域服务，Gate 13 未通过。以上是当前点位和拓扑证据，不是峰值容量验收。
- 本次没有触发部署工作流的正式预检；宿主 `/opt/agent` 部署目录没有仓库预检脚本，宿主 Python 也缺少 `python-dotenv`。已完成的脱敏字段核对足以确认 MCP 必需配置缺失；正式预检仍须由部署 Runner 在配置补齐后执行。不得为此在生产主机安装依赖或绕过工作流门禁。
- 当前身份方案不再依赖项目外 IdP。生产配置由项目本地 OAuth 授权服务提供；获批发布仍须先通过 Runner 预检，再按 `production` 环境审批部署。部署后继续验收三个 MCP 域健康、Gate 13、专用用户/租户授权、限流/审计/Trace、4C8G 峰值与回滚。真实 Provider 付费评测仍须在隔离账本和费用边界下另行执行。

### 身份来源范围确认与凭据边界（2026-12-05）

- 用户确认本任务只处理项目 `D:\Program Files\workplace\agent`；如果项目中没有公司统一登录入口，就按“本项目没有可接入的公司统一登录”处理，不继续查找项目外系统，也不要求用户提供外部账号或密钥。
- 身份沿用项目现有账号、登录会话和用户权限。`JWT_SECRET` 继续只用于平台自己的 HS512 登录令牌；它不是 MCP introspection 凭据，也不会被复制、轮换或当成公司统一登录密钥。
- `MCP_OAUTH_CLIENT_SECRET` 是 MCP 域服务调用本平台 introspection 端点的内部服务凭据，与用户登录身份无关。项目已有受保护发布脚本会在服务器配置中生成/保留它；文档不记录明文。无需为不存在的公司 IdP 虚构或生成 OAuth 凭据。
- 对上游系统的用户委托（OBO）仅在上游确实信任本平台签发方并支持令牌交换时单独验收；否则按已审核的受限服务身份处理，不作为本地 MCP OAuth 或本任务完成的前置条件。

### 项目内登录能力与 MCP OAuth 方案调整（2026-12-05）

本节取代前文“需要公司统一登录/IdP 配置才能继续”的后续计划。前文保留的是当时调查和判断记录；当前实施范围只认本项目，不再等待项目外登录系统。

- 用户确认本任务只有项目 `D:\Program Files\workplace\agent` 可作为身份来源；后续不再等待或要求查找项目外的统一登录入口。
- 项目已有本地账号登录和 JWT 签发：`backend/security/local_jwt.py` 用 `JWT_SECRET` 签发 HS512 访问令牌，`iss=agent-platform`、有效期默认 30 分钟，并带用户、租户、角色、会话/JTI 信息。但它没有 MCP 所需的 OAuth 授权码/PKCE、授权服务器发现、资源 audience 和 scope。
- 补充核对后更正“项目内没有统一登录入口”的说法：仓库已有可选的飞书、企业微信、钉钉扫码登录，配置按租户保存在 `auth.sso_provider_configs`，由登录页只展示已启用项。当前 worktree 的 `.env` 没有这些提供方配置；对正在运行的项目 PostgreSQL 仅执行只读计数，结果为已配置 0 条、启用 0 条。因此当前本地环境没有启用企业登录；这不代表生产数据库的配置状态。MCP OAuth 沿用平台登录会话，密码登录或项目以后启用的 SSO 都走同一身份绑定链路。
- 当前 `mcp_servers/oauth.py` 是资源服务器验证器：要求外部 issuer、RFC 7662 introspection URL、客户端 ID 和客户端密钥；项目没有对应的 OAuth 授权服务器端点。故把 `JWT_SECRET` 填进 `MCP_OAUTH_CLIENT_SECRET` 不能接通，轮换它也不会补上缺少的协议端点。
- 项目内最小可行方向是复用现有用户登录和会话，在现有应用中增加 MCP 所需的 OAuth 授权码 + PKCE 与发现端点，并签发带资源 audience、域 scope、用户/租户和会话约束的短期令牌；MCP 域服务按本地可信签发方验证令牌及会话撤销。无需另部署独立身份服务，也不轮换现有 `JWT_SECRET`。
- 这会把原先“接入公司现有 IdP”的验收前提改为“Agent Platform 本地登录作为 MCP 授权签发方”。对上游系统的 OBO 仍只有在上游信任该签发方并支持 token exchange 时才能验收；否则按受限服务身份处理，不冒称用户委托。

### 项目本地 MCP OAuth 授权实现与复核（2026-12-05）

- 已在现有 API 应用内增加本地 OAuth 授权码 + PKCE、动态公共客户端注册、用户同意、短期不透明令牌、刷新轮换、撤销和 introspection；身份沿用 HttpOnly 登录 Cookie 与原账号、租户、会话。新增迁移 160 并登记到记忆库；授权令牌只存哈希，资源服务 introspection 使用单独随机服务密钥，该密钥不代表用户身份，也不替代 `JWT_SECRET`。
- 生产配置预检与发布前 Gate 13 已改为核对项目本地 issuer、同源 introspection 和本地授权发现端点；首次受保护发布只在服务器配置文件中生成并保留内部 introspection 服务密钥，不读取或记录明文到任务文档。
- OAuth 登录跳转只回到本站 `/login`。应用访问日志、APISIX stdout/Redis 审计日志隐藏登录与授权查询参数，应用容器关闭 Uvicorn 原始请求行日志，防止 `state` 和 PKCE 参数被另一条默认日志记录。
- 已用隔离 PostgreSQL 16 和 Redis 实际跑通本地账号登录、授权同意、PKCE 换令牌、用户/租户绑定、introspection 和整组撤销；并发刷新/撤销的数据库 advisory lock 回归也通过。两项数据库测试的测试记录均已清理。
- 初次 OAuth/APISIX/配置和日志定向测试 `31 passed`；最新覆盖范围与结果见本文件“当前阶段与下一步”。`py_compile`、聚焦 Ruff 和 `git diff --check` 均通过。pytest 收尾守卫的 embedding 绑定提示及 Windows asyncio transport 清理警告不影响测试退出码。另一次数据库初始化的只读账号连通性检查曾因临时测试账号口令不匹配退出 1；迁移本身在数据库台账中为 `applied`，OAuth 表及端点流程已单独验证，不把该初始化命令记作整体通过。
- 上游 OBO 只有在相应上游信任本地签发方且支持 token exchange 时才适用；否则记录为受限服务身份，不作为项目本地登录改造的前置条件。
- 定向验证：授权服务、生产配置校验、Gate 13、APISIX 路由、迁移登记、访问日志等 7 组测试 `101 passed`；`py_compile` 通过，聚焦 Ruff 通过，`git diff --check` 通过。该组 pytest 把 PostgreSQL 指向 `127.0.0.1:1`，结束钩子连接超时并记录错误；没有连接共享数据库。
- 另用本任务创建的隔离 PostgreSQL 16 和 Redis 容器复核：`160_mcp_local_oauth_authorization_server.sql` 状态为 `applied`；4 张 OAuth 表、56 个表约束和 10 个索引存在。验证后先确认客户端、授权请求、授权码、令牌和测试用户均为 0 条，再停止并移除本任务的两个容器及网络。共享 `agent` 栈仍为 13 个运行容器，没有连接共享数据库或生产。
- Codex Security 差异扫描因工具无法识别此 Git worktree 而未创建扫描：setup 提示重新选择未提交改动，启动返回“requires a non-bare Git worktree with a resolvable HEAD”；没有 scan ID 或报告，正式安全复核保持 `UNVERIFIED`。本轮已重点人工复核授权和日志链路，但未覆盖全差异，不能替代正式扫描。
- 最终复验的 `deploy-production.yml` YAML 语法解析通过；本机未安装 `actionlint`，因此 GitHub Actions 专用静态 lint 未执行。
- 当前改动仍在任务 worktree、尚未提交；后续按仓库流程核对当前 PR/CI 和完整差异后再交付，不另建重复 PR。生产尚未部署；受保护预检、获批发布、三域 Gate 13、生产专用用户/租户授权、峰值容量及回滚仍为 `UNVERIFIED`。本地验证不能替代生产验收。

### 项目 SSO 接入核对与 MCP OAuth 登录回跳修复（2026-12-05）

- 本仓库提供飞书、企业微信、钉钉的可选扫码登录代码，但这只是接入能力，不等于公司登录已经接通。当前本地 PostgreSQL 的租户配置为 0 条、启用 0 条；项目生产 PostgreSQL 的既有只读记录（2026-12-04）同样为 `auth.sso_provider_configs` 0 条。因此截至这两次项目内检查，没有已配置可用的公司统一登录入口；没有查找项目外的身份系统或凭据。MCP OAuth 绑定项目本地账号和登录会话；若以后在项目中启用现有 SSO，也沿用这条身份链路。
- 补上 SSO 回调登录成功后的 MCP OAuth 回跳：密码登录和 SSO 回调统一调用 `navigateAfterLogin`；授权端点使用整页导航以接收 OAuth 303 响应，普通站内页面仍使用 SPA 导航，危险回跳仍回退到 `/agent`。
- 登录页和 SSO 回调均配置并测试 `Referrer-Policy: no-referrer`、`Cache-Control: no-store`，避免转发或缓存 URL 中的一次性授权参数。前端定向测试 `18 passed`，`npx tsc --noEmit` 通过，Next.js 生产构建成功；按 Dockerfile 的 standalone 启动方式本机运行后，两个页面均返回 HTTP 200 且带上述两个响应头；页面引用的 8 个 JS bundle 也全部返回 200。临时服务已停止，构建改写的 `next-env.d.ts` 已按构建前状态恢复，未改依赖锁文件。
- 未重建共享 Docker 前端：`agent-frontend-1` 当前标签指向另一工作树 `D:\Program Files\workplace\agent-cs-mobile-card-stack`。为避免覆盖该会话的运行服务，本轮使用本任务代码的 standalone 构建做隔离运行验证；共享栈仍为 13 个容器且未被本轮修改。按项目交付门禁，目标 Docker 镜像重建与容器健康仍标记 `UNVERIFIED`。
- 人工复核部署工作流时确认：`deploy-production.yml` 的 deploy job 显式设置 `COMPOSE_PROFILES=mcp-domains`，Gate 13 进程能继承该值并按三域拓扑验收；仅把部分配置导出到临时运行环境文件不会造成拓扑误判，无需额外改发布代码。
- 当前未提交快照的正式 Codex Security diff scan setup 要求重新选择 Git 改动，直接启动仍返回 `Review changes requires a non-bare Git worktree with a resolvable HEAD`；没有 scan ID 或报告。正式差异安全审查保持 `UNVERIFIED`，本轮的源码定向复核不替代它。

### 项目生产配置模板核对与身份范围确认（2026-12-05）

- 用户再次明确只以 `D:\Program Files\workplace\agent` 项目为范围；项目中若没有已配置的公司统一登录，就按没有处理，不再到项目外找入口或凭据。
- 只检查版本库中的 `部署/prod-4c8g/env.production` 配置项是否留空，没有读取或记录密钥值。模板中协议模式、部署 profile 和 OAuth client ID 已填写；issuer、introspection 地址、knowledge/data/results 资源 URL、`MCP_EGRESS_ALLOWLIST` 留空。内部 `MCP_OAUTH_CLIENT_SECRET` 留空是预期行为，受保护的生产发布会生成并保存它。
- 这是项目模板的状态，不代表服务器当前 `.env.production`；线上实际值仍须由受保护发布预检确认。当前没有修改生产配置、访问项目外身份系统或生成公司 IdP 凭据。

### 发布切换门禁修复与验收边界补齐（2026-12-05）

- 代码复核发现从兼容 `mcp-service` 切到三域时，旧服务必须保留到 Gate 后作回退，但原 Gate 又要求切换前运行服务恰好为三个域，发布会因此自我阻断。现将 Gate 默认严格行为保留；发布脚本仅在切换窗口显式允许旧兼容服务与三域共存，Gate 仍逐个验收目标三域。Gate 通过后脚本停止旧服务并核对运行中 MCP 恰好为 knowledge/data/results；最终拓扑不符时发布失败并尝试恢复兼容服务。
- 同步更新 Release Gate、MCP 运维手册、4C8G 部署手册和任务验收说明。手册现在区分默认严格门禁与短暂切换模式，并明确本地 OAuth 的 canonical issuer 必须是浏览器和 MCP 客户端均可访问的同一个 HTTPS 地址；服务器内网 Gate 不能代替公网登录/同意/回跳验收。
- 幂等复核确认动态 MCP 子键目前按请求键、工具、操作和参数生成；相同输入的重放使用现有 PostgreSQL 持久账本并拦截未知结果。不同参数定义为新操作，前次结果未知时必须先查上游业务状态。账本没有自动过期规则，因此本轮不直接替换子键算法，以免已存的长期记录失配；如果今后要改成逻辑步骤 ID，需要先设计能兼容既有账本键的迁移。
- 实际验证：Gate 与发布脚本两份完整定向测试 `40 passed`；生产环境文档契约、动态 MCP 幂等子键及运行时重放/未知结果四组定向测试 `21 passed, 2 skipped`；Python `py_compile`、聚焦 Ruff、`scripts/release.sh` 的 Bash 语法检查和 `git diff --check` 通过。Pytest 收尾钩子访问 `127.0.0.1:1` 超时是刻意隔离配置；两组测试都没有连接共享 PostgreSQL 或生产。
- 当前 PR #615 的远端检查针对较早快照，不能覆盖此工作树的未提交差异；本轮没有提交、推送、合并、重启或部署。正式 Codex Security 差异扫描工具仍未给出 scan ID/报告，状态为 `UNVERIFIED`。生产受保护预检、审批发布、三域 Gate 13、公网 OAuth 用户/租户 canary、4C8G 峰值与回滚仍未验收；生产配置模板中的 issuer、三个 resource URL、出站精确 Host 也仍是待发布环境填写项，不得当成现网已经配置。

### 远端主线与现有 PR 状态复核（2026-12-05）

- 上次成功刷新后的 `origin/main=7d88a9a410da0650e53bac60388ac0ab002a35bb`；任务分支远端 HEAD 与本机 HEAD 都是 `94e4b76490e5f5045941d11270ee2a52a66543cf`，相对 main 落后 4 个、领先 4 个提交。main 新增 PR #620–#623。本轮结束刷新连接被 GitHub 重置，未确认之后是否又有新提交。
- PR #615 仍为 open，远端标题和说明只覆盖旧的 IdP 盘点，远端变更列表仍只有 3 个文档文件；最新 PR 查询为 `mergeable=true`。本轮 `gh pr checks` 因无法连接 GitHub GraphQL 超时，未取得新检查状态。此前 RAG PR Smoke (`47420624428`) 与 secret-scan (`47420624369`) 只针对远端 HEAD `94e4b76`；本地 40 个已修改文件和 5 个新文件没有进入这些检查，不能引用为当前差异的 CI 通过证据。
- 生产自托管 Runner `agent-production-hk` 当前在线且空闲；发布工作流使用受保护 `production` 环境、要求 `RELEASE_PASSWORD`，并部署已验证的镜像摘要。当前本地差异尚未进入发布镜像，因此没有触发生产工作流，避免验收旧远端版本。
- main 新增的 4 个提交尚未同步；对 `origin/main=7d88a9a` 与任务 HEAD 的最新 `git merge-tree --write-tree` 预演未发现已提交历史冲突。该预演不包含未提交差异；本地差异仍触及 `PROGRESS.md`、`TASK.md` 和部署 README，同步时需保留并合并这些本任务改动。本轮没有提交、推送、合并或更新远端 PR。

### 当前工作树定向复验（2026-12-05）

- OAuth 授权服务器、MCP 资源服务器、访问日志、APISIX 直连边界、生产环境配置契约、发布身份、Gate 13、迁移登记和 CI 工作流契约覆盖 9 个测试文件。常规 pytest 两批合计 `132 passed, 2 skipped`，但日志显示 `TaskService.ensure_schema` 成功；工作树 `.env` 中数据库位置指向本机共享 PostgreSQL `localhost:5433/agent_memory`。该函数执行幂等建表 DDL，无法从本次日志判断表是新建还是已存在，因此这两批结果不作为数据库隔离验收证据。没有删除表或尝试回滚，未连接生产数据库。
- 随后在 `--noconftest` 下重新执行相同 9 个测试文件，并显式把 PostgreSQL 指向拒绝连接的 `127.0.0.1:1`、关闭 Redis 共享开关：`132 passed, 2 skipped`（46.73 秒）。本轮隔离测试没有成功的任务表初始化日志；该结果作为当前定向单元测试证据，不代替容器重建或生产验收。
- 改动 Python 文件语法编译通过；新增 OAuth/配置脚本及其余没有既有 lint 问题的本次变更 Python 文件 Ruff 检查通过；`scripts/release.sh` 使用 Git for Windows Bash 做语法检查通过；`git diff --check` 通过。覆盖所有“已修改 Python 文件”的 Ruff 检查另外发现 21 项导入排序/未使用变量问题，集中在本轮未改动的旧代码行；本轮差异没有改写这些无关代码。
- 按仓库工作树审计脚本复核当前路径，结果为 `[DIRTY_OR_IGNORED]`：40 个已修改跟踪文件、5 个未跟踪文件、169 个忽略文件。当前不能收尾或清理工作树；本轮未提交、推送、合并或部署。
- Docker 状态复核显示共享 `agent` 栈有 13 个容器、Windows 可用内存约 4 GB，Compose 配置混用了本任务和其他活动工作树的配置文件。没有对共享后端/MCP/前端服务执行 rebuild 或替换容器，避免影响其他会话；因此本地目标镜像和容器健康仍为 `UNVERIFIED`。生产工作流使用受保护的专用 Runner，待差异进入 PR 并通过仓库发布门禁后再做该项验收。

### 持久化测试隔离守卫与真实 PostgreSQL 验证（2026-12-05）

- 复核发现 `test_persistent_state.py` 原守卫只检查数据库名是否以 `_test` 结尾，放行了本机固定共享测试库。现改为复用动态 MCP E2E 的数据库守卫：本机必须使用随机 `mcp_e2e_<12位>_memory_test` / `..._business_test`，固定 `agent_*_test` 只接受 GitHub Actions 自有临时数据库。新增两条联动回归测试，守卫测试文件共 `7 passed`；Ruff 与 `py_compile` 通过。
- 使用单个独立 PostgreSQL Compose 项目和随机命名测试库验证跨 Store 幂等重放、确认一次性消费、并发 OAuth 撤销、本地 OAuth 会话、结果引用归属和任务委托生命周期：`backend/tests/mcp_registry/test_persistent_state.py` 为 `6 passed`（11.40 秒）。先在隔离容器中完成 166 项迁移（含 Migration 160）；因历史迁移 004 需要 `agent_business` 名称的只读授权目标，在同一隔离容器内建立该兼容库后，`scripts/init_db.py` 退出 0。未触碰本机共享 PostgreSQL 或生产数据库。
- 测试容器已停止；为保留可复测状态，隔离数据库卷和位于 `D:\tmp` 的 Compose 文件暂留。此前尝试移除该独立匿名卷的命令被执行策略拒绝，因此没有删除卷；共享项目没有使用宽泛清理命令。
- 生产受保护发布、公网 OAuth 登录/同意/回跳、三域 Gate 13、真实用户/租户 canary、峰值与回滚仍未验收；原因是当前实现仍处于未提交工作树，现有 PR/CI 检查没有覆盖它。下一阶段先完成变更差异复核并按仓库规则同步最新主线、交付 PR 检查，再进行获准的生产验收。

### 2026-12-06 续工：安全复核与远端状态

- 用户明确本任务身份来源只看项目 `D:\Program Files\workplace\agent`；项目没有已配置公司统一登录时，就按没有处理。继续沿用项目本地账号与登录会话，不查询项目外身份系统，不创建公司 IdP 密钥。
- 本轮重跑前端 OAuth 登录回跳专项测试：`18 passed`；`npm exec -- tsc --noEmit` 退出码 0；`git diff --check` 通过。
- 复核了本地 OAuth 授权码/PKCE、用户会话与租户绑定、刷新令牌轮换/撤销、MCP 域 scope/audience 校验、APISIX `/api/auth/*` 的 30 次/分钟限制、OAuth 查询参数日志脱敏及受保护发布密钥生成。该定向读码尚未确认 P0/P1 问题，但只覆盖这些敏感路径，不能替代完整差异安全审查。
- 正式 Codex Security diff scan 本轮再次未启动：setup 返回“HEAD changed after these working-tree changes were selected”，prompt-only launcher 返回“Review changes requires a non-bare Git worktree with a resolvable HEAD”。当前 Git 工作树本身可解析 HEAD（`94e4b76490e5f5045941d11270ee2a52a66543cf`），但没有 scan ID、canonical artifacts 或报告；正式差异安全审查保持 `UNVERIFIED`。不把手工定向复核说成正式扫描通过。
- `git fetch origin` 本轮仍因 GitHub 连接重置失败。可用的缓存 `origin/main=7d88a9a410da0650e53bac60388ac0ab002a35bb`，相对当前 HEAD 仍显示落后 4、领先 4；不能据此断言远端主线在最近一次成功同步后没有继续前进。
- 当前工作树仍是 `[DIRTY_OR_IGNORED]`：40 个跟踪文件已修改、5 个新文件、169 个忽略文件；没有提交、推送、合并、重建共享容器或部署生产。PR #615 的旧远端检查仍不覆盖这些本地改动。下一步是在用户确认提交后同步最新主线、保留并复核文档重叠，提交并更新现有 PR；随后等待 CI/安全审查，再按受保护生产发布流程补齐项目本地 OAuth 配置并执行生产验收。
- 用户再次明确：身份来源只看本项目；项目内没有已配置的公司统一登录入口，就按没有处理。MCP 用户登录使用 Agent Platform 本地账号和登录会话，不创建或记录公司 IdP 凭据。`MCP_OAUTH_CLIENT_SECRET` 是 MCP 资源服务访问本项目 introspection 服务的内部密钥，由受保护发布 helper 生成并写入服务器密钥配置，不把明文写进文档。
- 定向复核发布切换与 Gate 13 后重跑 `backend/tests/scripts/test_release_script_identity.py`、`backend/tests/scripts/test_verify_release_gate_readiness.py`：`40 passed`（33.99 秒）。复核涵盖目标域服务健康后再切换网关、Gate 失败保留旧服务，以及最终拓扑不符时恢复兼容服务。
- 本机共享 `agent` Compose 栈仍有 13 个运行容器，配置来自多个活动工作树；本轮未重建或重启共享服务。当前代码镜像健康、正式差异安全扫描、生产 OAuth canary 与容量/回滚验收仍为 `UNVERIFIED`；没有提交、推送、合并或部署。
- 本轮 OAuth 授权服务器、迁移登记、访问日志和 APISIX 路由契约定向测试 `25 passed`；发布脚本与 Gate 13 定向测试 `40 passed`。针对本次新增/修改的 OAuth、生产预检、Gate 和发布测试代码 Ruff 检查通过，相关 Python 文件 `py_compile` 通过。`scripts/init_db.py` 的 Ruff 全文件检查仍报两个未改旧行的未使用变量（783、1157 行）；本次差异只新增迁移 160 的登记。
- GitHub 只读查询确认 `main=7d88a9a410da0650e53bac60388ac0ab002a35bb`，现有 PR #615 仍为 open，head=`94e4b76490e5f5045941d11270ee2a52a66543cf`，相对主线落后，PR 文件清单只有旧的 3 个文档文件，当前本地差异不在其中。GitHub Actions 上的旧检查只覆盖该旧 head。`git fetch origin` 仍因连接重置失败；对本地缓存主线的无写入 `merge-tree` 检查无冲突，主线与当前未提交差异的 40 个文件没有路径重叠；这不是同步或合并完成的证据。
- 本轮再次运行前端登录/OAuth 回跳测试：`18 passed`；`npm exec -- tsc --noEmit` 退出码 0。当前环境没有安装 `actionlint`，所以三份未提交工作流的本地 actionlint 校验未执行；需由更新后 PR 的 GitHub 检查验证，旧 PR 的 actionlint 通过不能替代。
- `docker compose -f docker-compose.yml -f 部署/prod-4c8g/docker-compose.local.yml --profile mcp-domains config --quiet` 退出码 0，确认 Compose 配置可解析，不代表镜像或服务健康。当前没有 `luac`，APISIX Lua 与宿主 Nginx 配置未做运行时语法验收；共享 APISIX 容器挂载的是主工作树文件，本轮没有拿它冒充本任务代码验收。
- 对部署工作流、RAG Smoke、前端工作流和两份 APISIX YAML 用本机 PyYAML 做语法解析，5 个文件均通过；这不替代 GitHub Action 语义检查。结束时要求的 `worktree_lifecycle.ps1 -Action Audit -RefreshRemote` 因远端引用刷新失败而返回 `BLOCKED`；不带刷新参数的本地盘点通过，当前仍为 40 个已修改、5 个未跟踪、169 个忽略文件。工作树未清理，改动均保留。
- 生产环境变量契约与受保护服务密钥 helper 定向测试再跑：`backend/tests/test_mcp_env_documentation.py` 为 `15 passed, 2 skipped`；跳过项是项目既有环境条件测试，不涉及 OAuth helper 正常用例。
- 本轮按 Codex Security `diff-scan` 指引，对当前工作树快照重新执行 setup 和 prompt-only launcher；setup 仍提示重新选择未提交改动，launcher 仍提示无法解析本地 Git worktree。没有 scan ID 或报告；不再重复相同失败调用，正式差异扫描继续为 `UNVERIFIED`。
- 后续结束审计 `worktree_lifecycle.ps1 -Action Audit -RefreshRemote` 本轮已成功刷新。当前 `origin/main=7d88a9a410da0650e53bac60388ac0ab002a35bb`，任务分支相对主线落后 4、领先 4；`git merge-tree` 预演无冲突，主线近 4 个提交涉及 9 个文件，与本工作树的 40 个已修改文件无路径重叠。现有 PR #615 仍只含旧的 3 个文档文件且为 `behind`，其旧 Actions 检查不覆盖本地改动。

### 2026-12-06：同步主线与提交前复核

- 通过 GitHub 只读接口重新确认 `main=7d88a9a410da0650e53bac60388ac0ab002a35bb`；随后将该主线合并进任务分支，合并提交为 `34312c79bb8ecf87395917ec26df80969a69a2c3`，无冲突，40 个本任务修改文件均保留。
- 合并后 MCP/OAuth、APISIX 路由、迁移、发布 Gate、环境契约和 CI 契约定向测试为 `102 passed, 2 skipped`；前端登录回跳测试为 `18 passed`，`npm exec -- tsc --noEmit` 退出码 0。完整部署与生产验收尚未执行。
- 合并后 `git diff --check` 通过。工作树中本任务范围为 40 个已修改跟踪文件和 5 个新文件；没有额外暂存内容。生命周期审计的远端刷新再次遇到 GitHub 连接重置；主线 SHA 由 GitHub 只读接口独立确认，因此合并目标已核实，但刷新审计状态仍记录为受网络阻断。
- 提交前检查发现 PR #615 仍指向旧 head `94e4b76490e5f5045941d11270ee2a52a66543cf`，说明本地实现尚未进入 PR。下一步按用户授权提交并推送任务分支，更新该 PR 的范围、验证证据和未验收项；不合并主线、不部署生产。
- 生产 OAuth canary、三域 Gate 13、专用用户/租户授权、容量与回滚、共享服务重建，以及正式差异安全扫描均未验收；仍按 `UNVERIFIED` 处理。当前记录的单元测试不代替这些生产门禁。

### 2026-12-06：第 1 批知识域 MCP 入口验收

- 范围限定为项目本地 OAuth → APISIX → knowledge MCP → `search_knowledge` 的只读链路；不增加身份源、工具或执行器，不做 Top-K、上游 OBO、生产/共享环境操作、付费模型调用，也不提交或推送。
- 当前 HEAD 为 `34312c79bb8ecf87395917ec26df80969a69a2c3`。GitHub 只读检查显示 PR #615 仍为 open/behind，远端 head 为 `94e4b76490e5f5045941d11270ee2a52a66543cf`，只有 `PROGRESS.md`、`TASK.md`、`部署/prod-4c8g/README.md` 3 个文件（19 additions/5 deletions）；当前工作树实现不在该 PR 中，未改动 PR。
- 代码核对确认 APISIX 有 knowledge MCP 路由；资源服务器验证 issuer、audience、scope、期限及用户/租户身份；协议层将已验证身份绑定到既有治理上下文并返回 `X-Trace-ID`；RAG MCP 工具经既有 GovernanceRuntime 调用 `search_knowledge_tool`，输出走统一 MCP 裁剪器。此次只读检查未发现该入口的直接代码错误，因此没有改动运行时代码。
- 定向测试证据：`backend/tests/test_mcp_oauth.py`、`backend/tests/test_mcp_protocol.py`、`backend/tests/api/test_mcp_oauth_authorization_server.py` 使用 `--noconftest` 共 `60 passed`（15.43 秒）；`backend/tests/test_mcp_output.py` 为 `16 passed`（8.29 秒）；`backend/tests/api/test_apisix_b4_direct_routes.py` 为 `9 passed`（1.15 秒）。这些是单元/TestClient 和静态路由/输出边界测试，不是 APISIX、隔离数据库或运行服务的端到端证据。负向用例证明匿名、缺少 scope、错误 audience/issuer 和无效租户 claim 会在工具执行前拒绝；还没有通过入口用真实隔离账号与异租户合成记录验证跨租户检索为零。
- 完整入口验收保持 `UNVERIFIED`：有非空检索结果时，`search_knowledge` 会进入 RAG 生成链并调用项目登记的云端 LLM；仓库内没有核实到不计费的真实生成路径。按本批要求不能为得到答案而触发潜在付费请求，也不能把 mock 结果当实机验收。当前共享 Docker 有 13 个容器且配置混用多个工作树，本批没有启动第二套服务、建测试库或写入合成数据。
- 本批没有代码变更、服务启动/停止、数据库写入、提交、推送、合并或部署；只更新本任务记录。后续要完成成功授权、有界非空检索和同一 Trace 的入口验收，需先在隔离环境提供已登记且确认不产生费用的测试 LLM 路径；在此之前，APISIX 实机请求、专用测试账号、合成知识数据、跨租户实测和 Trace 全链路均不得标为通过。

### 2026-12-06：第 2 批知识 MCP 错误反馈修复

- 检查了仓库内确定性模型 fixture：`backend/tests/e2e_p1.py` 和 `backend/tests/e2e_doc_driven.py` 使用 Stub 模型，但没有组成隔离 APISIX、专用 OAuth 用户、测试 PostgreSQL 与合成知识库的入口验收环境；部分 RAG pipeline 仍依赖项目运行配置。因此没有运行这些脚本，也没有调用模型或启动服务，避免误连共享资源。
- 在 `mcp_servers/servers/rag.py` 修复 `search_knowledge` 的错误反馈：按超时、服务不可用、限流、参数错误、无权限和执行失败返回可操作的原因与建议；预算耗尽提示不要重试；保留降级状态下已有的部分答案并附安全提示。错误信息不泄露底层 provider 原始内容。
- 新增 `backend/tests/test_mcp_rag_error_contract.py` 回归覆盖，并把测试加入 `.github/workflows/rag_smoke.yml`；同步更新 `docs/operations/mcp-server-governance.md` 的接口说明。
- 定向验证：`backend/tests/test_mcp_rag_error_contract.py`、`backend/tests/test_mcp_protocol.py`、`backend/tests/test_mcp_output.py` 共 `42 passed`；`py_compile`、Ruff、工作流 YAML 解析及 `git diff --check` 均通过。这些验证覆盖本地代码契约，不代表 APISIX、PostgreSQL 或 OAuth 入口实机验收。
- 本批没有触碰共享 Docker、数据库、生产配置，没有触发模型请求，也没有提交、推送、合并或部署。OAuth → APISIX → 非空知识结果 → 同一 Trace 的完整链路仍为 `UNVERIFIED`；后续需先提供可安全复用的隔离网关、测试数据库、OAuth 测试身份和合成知识数据路径，再补做实机验收。

### 2026-12-08：同版 OAuth → APISIX → MCP 入口验收前置核对

- 只读核对原 MCP 工作树：HEAD 为 `34312c79`，工作树仍有大量既有未提交改动，且本地 OAuth 路由与迁移文件未跟踪，当前源码不是可对应到单一不可变版本的发布候选。
- 本机 `agent-app:latest` 与 `agent-mcp-service:latest` 镜像标签记录的源码版本为 `0297e05`，早于当前 HEAD；knowledge/data/results 分域 MCP 镜像不存在。管理端和客服前端镜像没有可核验的源码版本标签且创建时间较早，无法证明与当前登录改动同版。
- 共享 `agent` 栈仍为 13 个运行容器。另有来自 `mcp-admin-ux-acceptance` 工作树的 `agent-mcp-acceptance` 项目，4 个容器已退出；本轮没有启动、停止或清理它们。缓存的 Keycloak 镜像及已停止的容器只能证明曾准备过 IdP，不能证明浏览器授权码/PKCE 正常登录。此前 Firefox 临时信任步骤被工具拒绝，本轮按要求不重试、不绕过证书校验。
- 因缺少同版 API/登录前端与 MCP 候选镜像，也没有可用的可信正常 OAuth 浏览器入口，本轮未启动服务或占用验收位；未执行浏览器登录、tools/list、合成文档读取或持久化 Trace 验收，完整入口状态仍为 `UNVERIFIED`。
- 恢复实机验收至少需要：可核验同一源码版本的 API、登录前端、knowledge MCP 与对应 APISIX 配置制品；正常可信的 OAuth 登录入口和专用合成租户/文档。满足后先走无模型的 `tools/list` 或文档列表，再用同一个 Trace ID 对照 MCP 响应、审计和持久化记录。
- 本轮未构建镜像、启动或停止容器、访问数据库/外部身份服务、读取凭据、触发模型或发布流程；只追加本任务进度记录。

### 2026-12-19：接手复核——离线回归重跑与同步主线预演（ZCode）

- 按 AGENTS.md 长任务续工规则恢复。分支 `codex/mcp-prod-idp-source-check`，HEAD `34312c7`（含 12-06 合并的主线 `7d88a9a`）；相对当前 `origin/main=8b8903d` 落后 1、领先 5。工作区保持未提交，没有推送、合并、构建镜像、重启容器或部署，没有访问数据库、外部身份服务或模型。
- 测试进程隔离：设 `PYTHON_DOTENV_DISABLED=1`（工作区根目录存在被忽略的 `.env`，本进程不加载其中任何值）以及 `PGHOST=127.0.0.1 PGPORT=1 REDIS_URL=redis://127.0.0.1:1/0`，任何连库尝试立即失败；沿用既有记录的 `--noconftest` / `--confcutdir`。
- 后端重跑（逐组与既有记录一致）：`test_mcp_oauth.py`、`test_mcp_protocol.py`、`api/test_mcp_oauth_authorization_server.py` 共 `60 passed`；`test_mcp_output.py` `16 passed`；`api/test_apisix_b4_direct_routes.py` `9 passed`；`test_mcp_rag_error_contract.py` 加协议与输出 `42 passed`；`api/test_access_log.py` `8 passed`；`test_mcp_dynamic_e2e_guard.py` `7 passed`；发布脚本与 Gate 13 就绪两个文件 `40 passed`；`test_mcp_env_documentation.py` `15 passed, 2 skipped`；`mcp_registry/test_migration_registration.py` `2 passed`；`tests/evaluation/test_rag_ci_workflow_contracts.py` `16 passed`；`mcp_registry/test_persistent_state.py` 在无隔离库时 `6 skipped`（12-05 的隔离库 `6 passed` 证据不在本轮重跑范围）。
- 前端重跑：`frontend/src/lib/authCredentials.test.ts` `18 passed`；`npm exec -- tsc --noEmit` 退出码 0。改动的 Python 文件 `py_compile`、`git diff --check` 通过；三份工作流与两份 APISIX YAML 用 PyYAML 解析通过（不替代 actionlint，本机仍未安装）。Ruff 对全部 22 个改动的 Python 文件报 21 条，逐文件对照 HEAD 版本数量相同（`auth.py` 1→1、`router.py` 1→1、`server.py` 17→17、`scripts/init_db.py` 2 条旧行），均为既有问题，本任务新增或修改的文件零新增；未顺手清理。
- 同步主线预演（无写入）：自分叉点 `7d88a9a` 起 main 改动 8 个文件，与本工作区 216 个改动/新增文件零重叠；`git merge-tree --write-tree origin/main HEAD` 退出码 0、0 冲突。实际合并须在维护者确认提交后进行。
- 证据归位：本工作树 `docs/tasks/mcp-admin-ux-acceptance/evidence/` 下 10 张 `before-*.png` 属于另一任务 `mcp-admin-ux-acceptance`（2026-12-06 在本树做浏览器验收时产生）。已把该任务工作树缺失的 6 张原样复制、2 张同名不同内容的加 `@from-mcp-enterprise-hardening-20261206` 后缀另存到该任务工作树，并逐字节校验；本树内的副本暂保留，提交本任务时不得带入。
- 提交范围提示：本树 175 个未跟踪文件中，159 个是 `.playwright-mcp/` 浏览器会话快照、10 个是上述别任务截图，仅 6 个是本任务代码（`.github/scripts/ensure_mcp_oauth_secret.py`、`.github/workflows/frontend-main.yml`、`backend/app/api/routes/mcp_oauth.py`、`backend/sql/migrations/160_mcp_local_oauth_authorization_server.sql` 及两个测试）。
- 迁移编号：`160_mcp_local_oauth_authorization_server.sql` 与 `travel-delivery-acceptance` 工作树的 `160_travel_v2_ai_edit_pending_confirmation.sql` 冲突，进 main 前须由维护者确定编号顺序并同步 `scripts/init_db.py` 登记与迁移登记测试。
- 未完成项不变：正式差异安全扫描（此前工具故障，无 scanId）、actionlint、完整 PR CI、OAuth → APISIX → MCP 实机入口验收、生产受保护预检与发布、三域 Gate 13、容量与回滚均仍为 `UNVERIFIED`；生产 `.env.production` 缺 OAuth issuer、resource URL 与出站白名单，须由发布环境补齐。
- 状态（2026-12-19）：`PAUSED`（离线就绪，等待维护者确认迁移编号、提交、推送并更新 PR #615）。当时文档头部仍写旧 HEAD `94e4b76`，已于下一节更正。

### 2026-12-20：接手收尾——提交、合入主线并更新 PR #615（ZCode）

- 按维护者指示接手旧工作树处理（只保留 `enterprise-p0` 在途树）。本任务改动整理为 9 个提交并合入最新 main，全部推送到分支 `codex/mcp-prod-idp-source-check`，更新到现有 PR https://github.com/Jayus-07/agent/pull/615 （未另开 PR）；PR 标题与说明已由最初的“IdP 配置源盘点”改为实际内容。未合并 main、未构建镜像、未启动容器、未部署，没有访问数据库、外部身份服务或模型。
- 提交拆分：`596e400` OAuth 授权服务核心与迁移 160；`8d8cfa6` 网关/nginx 直通与认证请求日志脱敏；`21abf6b` 生产预检与 MCP 服务密钥自动生成；`3f96323` Gate 13 元数据契约与切换期拓扑复核；`b6f942d` 前端 OAuth 回跳整页跳转与登录页响应头（含 `frontend-main.yml`）；`01e0251` 知识工具结构化错误契约；`4473cbb` rag-smoke 登记；`d15e941` ADR 与手册、任务记录；`d1d05fd` 去掉测试文件末尾多余空行（`git diff --check` 发现）。
- 合入主线：`git merge origin/main`（`8b8903d`）生成合并提交 `3d39aca`，零冲突；带入的 8 个文件均为客服域，与本任务无重叠。
- 迁移编号：`160_mcp_local_oauth_authorization_server.sql` 保持 160。其余两个并行候选已分别定为 161（`codex/enterprise-fullpage-qa-20261206`）与 162（`codex/travel-delivery-acceptance-20261206`，已改号），三者互不冲突。
- 与 #629 的重叠：`backend/app/server.py`、`docs/development/tool-skill-guide.md`、`docs/operations/mcp-server-governance.md` 在两个 PR 中都有改动，后合入的一方需要解决这三处冲突。
- 本轮验证（2026-12-20，合入 main 之后重跑，`--noconftest`；进程内 `PYTHON_DOTENV_DISABLED=1 PGHOST=127.0.0.1 PGPORT=1 REDIS_URL=redis://127.0.0.1:1/0`，不加载工作区根目录被忽略的 `.env`）：OAuth + 协议 + 授权服务器 `60 passed`；`test_mcp_output.py` 16；知识错误契约 9；APISIX 路由守卫 9；`test_access_log.py` 8；`test_mcp_dynamic_e2e_guard.py` 7；发布脚本与 Gate 13 就绪 40；`test_mcp_env_documentation.py` 15 passed、2 skipped（Windows 无法建符号链接与 POSIX 权限断言，需 Linux CI 执行）；MCP 迁移登记 2；RAG CI 工作流合同 16；合计 `182 passed`。`mcp_registry/test_persistent_state.py` 6 skipped（需隔离库；2026-12-05 的 `6 passed` 证据不在本轮重跑范围）。前端 `authCredentials.test.ts` 18 passed，`tsc --noEmit --incremental false` 退出码 0。30 个改动的 Python 文件 `py_compile` 通过；ruff 在本任务文件上 21 条，逐文件与基线数量相同（`auth.py` 1、`router.py` 1、`server.py` 17、`scripts/init_db.py` 2，均为既有问题）；5 份工作流与 APISIX YAML 用 PyYAML 解析通过；`git diff --check` 通过。新增内容密钥形态扫描与 GitHub secret scanning 无告警。
- 未带入提交的内容：`.playwright-mcp/` 下 159 个浏览器会话快照（不入公开仓库）；`docs/tasks/mcp-admin-ux-acceptance/` 是另一任务在本树做浏览器验收时留下的 10 张 `before-*.png` 副本，已逐个核对全部存在于 PR #629（8 张同名同内容，2 张以 `@from-mcp-enterprise-hardening-20261206` 后缀保存），随工作树收尾删除。
- 文档更正：本文件“当前状态”中 6 条写于 2026-12-06 的过时信息（HEAD、分支领先/落后数、主工作树 27 项未跟踪、13 个容器、工作树审计、PR 标题）已按 2026-12-20 实际情况更正。
- 未完成项（不变）：正式差异安全扫描（此前工具故障，无 scanId）、actionlint、完整 PR CI、OAuth → APISIX → MCP 实机入口验收、生产受保护预检与发布、三域 Gate 13、容量与回滚均仍为 `UNVERIFIED`。合并前还需确认生产 runner 对 `.env.production` 所在目录有写权限（首次发布会自动生成 `MCP_OAUTH_CLIENT_SECRET` 并收紧文件权限）。
- 状态：`PAUSED`（代码已在 PR #615，等待评审、与 #629 的合并顺序及合并确认）。
