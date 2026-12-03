# Tool 写操作确认协议

本文定义 MCP 动态写操作及其他显式高风险 Tool 的 Prepare → Confirm → Execute 流程。
确认只证明当前登录用户确认了这一次确切操作，不代替角色授权、租户授权或管理员审批。

## 流程

1. 客户端以已认证用户身份调用 Tool。所有写操作都需要幂等键并禁用自动重试；动态 MCP 与静态 Tool 均按 `ToolSpec` 风险和 `confirmation_policy` 判断是否确认。R2/R3、高危、不可逆、外发、配置及计费动作必须进入 HITL；登记为低风险的普通写操作可直接执行。缺失或不匹配的动态 action 按 R3 写操作处理。
2. 服务端重新校验权限、参数 Schema、租户和操作，生成 10 分钟有效的预览。若持久确认存储不可用，返回拒绝，不执行副作用。
3. Prepare 结果包含 `error_code=confirmation_required`、`lifecycle=pending_confirmation` 和 `confirmation` 预览；它只表示“尚未执行”。
4. 用户审核预览后，使用同一已认证账号调用：

   ```http
   POST /api/mcp/confirmations/{confirmation_id}/confirm
   Authorization: Bearer <用户访问令牌>
   ```

   网关验签后提供用户和租户身份。只允许原始发起用户在原租户下确认；未找到、跨用户、跨租户、过期或已处理的记录统一返回 404。
5. 客户端以相同用户和租户、完全相同参数重试原调用，并携带确认编号。REST MCP 调用可在 body 提供 `confirmation_id`，或使用 `X-Tool-Confirmation-ID`；`Idempotency-Key` 单独通过同名 HTTP Header 提供。
6. 服务端重新计算含 capability、实际 operation、参数、影响范围、用户、租户和 `ToolSpec.version` 的指纹。任一项变化都会拒绝。确认记录由 PostgreSQL 原子标成已执行，不能再次消费。
7. 如果策略还要求管理员审批（`admin_approval`/`dual`），管理员审批仍走 `/api/approvals`；双重审批必须同时满足用户确认和管理员批准。

## 标准 MCP Streamable HTTP

- 标准 MCP 客户端通过 HTTP Header 传 `Idempotency-Key` 和 `X-Tool-Confirmation-ID`。协议服务只在本次工具调用期间把它们绑定到既有治理上下文，不把它们当工具参数，也不把它们视为身份或授权凭据。
- 用户仍须通过平台确认 API 完成确认；确认接口必须解析出与 MCP OAuth 调用相同的用户和租户，且原参数重试时的指纹必须一致。客户端仅提供确认编号不能放行操作。
- 当前对外静态 MCP 注册只接受 R0/R1 只读工具。开放任何写工具前，必须先验证标准 MCP OAuth 身份可安全到达确认接口，并通过确认、幂等重放和结果未知裁决的端到端验收。

## 持久化与安全约束

- 用户确认与管理员审批共用 `ai.tool_approval_requests`，以 `kind=user_confirmation` 与管理员审批记录隔离；Migration 157 增加确认类型和过期时间。它不是第二套审批账本。
- Prepare 记录绑定发起人、租户、参数指纹、ToolSpec 版本和过期时间。确认与消费均以单条条件更新完成，支持多 Worker 竞争下只成功一次。
- 生产中数据库不可用或审批存储降级到内存时，用户确认流程 fail-closed。不能将确认缓存放到进程内存作为备用路径。
- 未确认请求不进入上游；确认只放行一次。请求结果未知时仍由现有 PostgreSQL 幂等账本和 IN_DOUBT 流程负责核对，不能仅凭确认编号重放。
- MCP REST 的请求身份来自 APISIX 验证后的 JWT 身份头；客户端自报 body、模型参数和普通身份 Header 不构成可信用户身份。

## Agent 聊天重试

- `/api/chat`、`/api/chat/agent`、客服入口及对应 `/stream` 路由接受 `X-Tool-Confirmation-ID` Header。确认编号只从 HTTP Header 读取，不从问题正文或模型工具参数读取。
- 服务端把编号绑定到当前 Agent 图执行；同步、SSE 和 LangGraph 并行节点都使用同一治理校验。checkpointer 只保存随机上下文引用，不保存确认编号本身；后台任务移交时会清除该引用。图执行结束或进程重启后引用无法还原，旧 checkpoint 不会重放确认。需要恢复时，客户端须重新提交操作并按返回的预览再次确认。
- Agent 可能重新规划工具参数；只要实际工具参数或操作指纹与确认预览不同，治理层就会拒绝该次确认并重新要求确认。确认编号不绕过用户/租户授权、工具审核、管理员审批或幂等检查。
- 长任务不持久化用户确认编号。若操作交接到后台任务或从 checkpoint 恢复，确认上下文会失效并 fail closed；客户端需在在线聊天请求中重新发起该操作。

## 代码与验证

- 实现：`backend/security/tool_approval.py`、`backend/core/tool_governance/guard.py`、`backend/app/api/routes/mcp.py`。
- Migration：`backend/sql/migrations/157_mcp_user_confirmation_records.sql`。
- 契约测试：`backend/tests/security/test_tool_approval.py`、`backend/tests/api/test_mcp_user_confirmation.py` 和 `backend/tests/tool_governance/test_runtime.py`。
