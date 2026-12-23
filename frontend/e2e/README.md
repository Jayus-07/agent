# 客服浏览器验收脚手架

本目录只放 E2E 配置、前置校验和浏览器场景，不放客服页面实现。默认没有目标地址、不会启动 `webServer`、不会创建数据。真实验收必须显式提供仓库外的隔离环境清单、独立角色登录态、运行环境证明和服务器版本证明；缺少任一项时拒绝运行。

## 两种运行入口

- `npm run test:e2e:list:mock` / `npm run test:e2e:list:acceptance` 只列用例，不连接服务。
- `npm run test:e2e:mock` 复用 [`cs-pending-confirmation.spec.ts`](./cs-pending-confirmation.spec.ts)。必须显式设置 `CS_E2E_BASE_URL` 与 `CS_E2E_LOCAL_ORIGIN`，二者来源相同且只能是 `localhost`、`127.0.0.1` 或 `[::1]`。没有默认目标，不自动启动服务。页面 API 由 route 夹具响应；未夹具化 API、模型/流式接口、写请求、WebSocket 和跨域请求都会失败关闭。
- `npm run test:e2e:acceptance` 运行 [`cs-closeout-acceptance.spec.ts`](./cs-closeout-acceptance.spec.ts)。只读取指定的合成会话和工单。默认只放行目标前端来源上的 `GET`/`HEAD`，拦住所有写请求、WebSocket、模型/流式路径和跨域请求。只有仓库外清单明确启用坐席 WSS，且隔离证明和版本证明同时核验同一来源时，坐席独立上下文才可申请短时票据并连接固定 `/ws/cs/agent`；其余写请求、其他 WebSocket、来源及 URL 变形继续失败关闭。

两个配置都关闭截图、视频和 Playwright Trace，不配置默认 URL，也不自动启动共享栈。真实验收的全局前置检查在启动 Chromium 前加载并验证外部清单、登录态和证据文件。

## 真实验收必须准备的资料

将 `CS_E2E_ACCEPTANCE_PROFILE` 指向**仓库外**的 JSON 清单。路径、状态文件和证据文件均不得提交；清单中不要存账号密码、Cookie 值以外的其他密钥或服务凭据。脚本不会输出清单、登录态、Cookie 或令牌。

验收清单与隔离环境证明使用 schema v2；旧版 v1 会被拒绝。服务 revision 证明结构没有改变，仍使用 schema v1。

客户端与坐席端是独立前端，必须分别填写确切 HTTPS 地址和来源白名单。黑名单应列出所有生产根域名；黑名单命中的域名及其子域都会被拒绝。

`isolationEvidenceFile` 指向仓库外的环境核对 JSON，格式如下。数据库、Redis、运行资源和队列四个命名空间必须不同、属于本次 `runId`；测试必须确认环境不是生产，模型调用、真实退款和外部回调都已关闭：

```json
{
  "schemaVersion": 2,
  "runId": "cs-e2e-abc123",
  "classification": "isolated-test",
  "production": false,
  "tenantId": "<本次专用测试租户 ID>",
  "customerOrigin": "https://customer.cs-e2e.example.invalid",
  "agentOrigin": "https://agent.cs-e2e.example.invalid",
  "agentWebSocketOrigin": "wss://agent.cs-e2e.example.invalid",
  "noSeedData": true,
  "databaseNamespace": "cs-e2e-abc123-db",
  "redisNamespace": "cs-e2e-abc123-redis",
  "runtimeNamespace": "cs-e2e-abc123-runtime",
  "queueNamespace": "cs-e2e-abc123-queue",
  "paidModelCallsDisabled": true,
  "modelCallsDisabled": true,
  "realRefundsDisabled": true,
  "externalCallbacksDisabled": true
}
```

`agentWebSocketOrigin` 仅在显式启用坐席实时连接验收时填写，且必须与坐席 HTTPS 来源使用同一主机和端口。坐席验收清单此时须增加：

```json
"agentWebSocket": {
  "enabled": true,
  "origin": "wss://agent.cs-e2e.example.invalid"
}
```

未填写 `agentWebSocket` 或写成 `{ "enabled": false }` 都保持默认关闭。启用时，隔离证明和版本证明必须各自包含完全相同的 `agentWebSocketOrigin`；缺失或不一致会在浏览器启动前拒绝。坐席浏览器只允许最多 5 次无请求体的精确 `POST /api/cs/conversations/agent/ws-ticket`，以及固定 `/ws/cs/agent?ticket=...` 的 WSS 连接。票据只用于逐字匹配 URL，不会写日志、断言信息或验收报告；客户端、主管上下文不获得该权限。其他 WebSocket 来源、路径、额外参数、编码变形和跳转到其他目标都会被关闭。

`revisions.evidenceFile` 指向仓库外的服务器只读版本核对 JSON。六项 `expected` 必须是同一个候选 Git SHA，且与证据文件中六个服务的实际 revision 完全一致；仅填写本机 Git HEAD 或手工声明一个“已部署”不能替代服务器证据：

```json
{
  "schemaVersion": 1,
  "runId": "cs-e2e-abc123",
  "capturedAt": "2026-12-06T08:00:00.000Z",
  "source": "只读发布版本核对记录",
  "customerOrigin": "https://customer.cs-e2e.example.invalid",
  "agentOrigin": "https://agent.cs-e2e.example.invalid",
  "agentWebSocketOrigin": "wss://agent.cs-e2e.example.invalid",
  "revisions": {
    "customerFrontend": "<revision>",
    "agentFrontend": "<revision>",
    "backend": "<revision>",
    "dispatcher": "<revision>",
    "reaper": "<revision>",
    "gateway": "<revision>"
  }
}
```

三个角色分别提供独立的仓库外登录态文件，并在清单中填同一专用测试租户。客户登录态必须属于客户前端来源；普通坐席和主管登录态必须属于坐席前端来源。脚本检查来源、租户声明、角色声明、文件是否重复和令牌是否重复，但不打印或提交登录信息。登录态必须由专用身份正常登录取得，不能手工编造；不要把账号密码放进清单。

清单中的会话和数据示意如下。示例主机、租户、会话、批次、工单内容和 revision 均不可用于实际验收：

```json
{
  "schemaVersion": 2,
  "target": {
    "classification": "isolated-test",
    "production": false,
    "customerBaseUrl": "https://customer.cs-e2e.example.invalid",
    "customerAllowedOrigin": "https://customer.cs-e2e.example.invalid",
    "agentBaseUrl": "https://agent.cs-e2e.example.invalid",
    "agentAllowedOrigin": "https://agent.cs-e2e.example.invalid",
    "productionHostnames": ["example.com"],
    "dedicatedDatabase": true,
    "dedicatedRedisNamespace": true,
    "dedicatedRuntimeNamespace": true,
    "dedicatedQueueNamespace": true,
    "isolationEvidenceFile": "D:/tmp/cs-e2e/isolation.json",
    "paidModelCallsDisabled": true,
    "modelCallsDisabled": true,
    "realRefundsDisabled": true,
    "externalCallbacksDisabled": true
  },
  "tenant": {
    "id": "<专用测试租户 ID>",
    "alias": "cs-e2e-tenant",
    "createdThroughNormalFlow": true,
    "noSeedData": true
  },
  "runId": "cs-e2e-abc123",
  "roles": {
    "customer": { "alias": "customer-test", "tenantId": "<同一测试租户 ID>", "stateFile": "D:/tmp/cs-e2e/customer-state.json" },
    "agent": { "alias": "agent-test", "tenantId": "<同一测试租户 ID>", "stateFile": "D:/tmp/cs-e2e/agent-state.json" },
    "supervisor": { "alias": "supervisor-test", "tenantId": "<同一测试租户 ID>", "stateFile": "D:/tmp/cs-e2e/supervisor-state.json" }
  },
  "revisions": {
    "expected": { "customerFrontend": "<revision>", "agentFrontend": "<revision>", "backend": "<revision>", "dispatcher": "<revision>", "reaper": "<revision>", "gateway": "<revision>" },
    "evidenceFile": "D:/tmp/cs-e2e/revisions.json"
  },
  "data": {
    "knowledge": { "conversationId": "<合成会话 ID>", "summary": "cs-e2e-abc123-kb", "expectedSourceLabel": "客服服务说明" },
    "timeout": { "conversationId": "<等待中的合成会话 ID>", "summary": "cs-e2e-abc123-timeout", "expectedTimeoutTicketTitleMarker": "cs-e2e-abc123" },
    "preparedThroughNormalFlow": true
  },
  "reaperWaitMs": 180000
}
```

`data.knowledge` 和 `data.timeout` 必须是不同会话，摘要包含唯一批次标记且不超过 24 个字符。超时会话的合成客户诉求也要以该批次标记开头，供超时工单标题核对。数据应由隔离租户的正常业务页面/API 建立；不运行 seed、不直接写数据库。

## 场景实际核对什么

1. **真实知识命中**：在客户端打开已保存的精确问题“客服接待的等待时间有明确的固定承诺吗？”，分别用桌面 1440px 和 390px 窄屏视口检查有序列表、可读来源、无 Markdown 标记/引用编号/内部路径/检索分数，并检查横向溢出。不会重新发送问题，所以浏览器不会调用 RAG/LLM。
2. **同一转人工工单**：测试开始时，客户会话必须处于“等待人工客服接入”，尚未出现超时通知。测试只读客户工单列表，记录该会话在转人工阶段已有的 0 或 1 张工单，然后等待隔离环境里既有 reaper 自然处理；不会手动触发扫描。超时通知中的工单号必须与已有编号一致；若开始时没有镜像工单，则超时后应补出一张。客户刷新后该会话必须只关联一张相同工单，工单标题包含本次批次标记。普通坐席独立上下文查看相同会话，主管独立上下文的实际列表响应及页面行再核对相同 `ticket_id` 与 `conversation_id`。

第二项会等待目标环境的正常 reaper，并可能由 reaper 创建或更新**唯一指定的合成会话工单**。因此即使浏览器流量只有只读请求，服务器仍会发生这项预期业务写入；只能针对专用测试租户和隔离数据库/运行/队列执行。reaper 还可能排入摘要续写任务，所以环境证明必须确认付费模型调用已关闭。当前脚手架不会启动共享栈、连接服务器或模型、运行 seed、发起客服写请求或操作真实数据。

## 本机真实浏览器与合成夹具证据

2026-12-06 在候选前端上以 Playwright 1.61.0 + Chromium 149 跑了 `playwright test --config=playwright.config.ts`：15 项通过、0 失败、39.8 秒，390px、768px、1280px 各 5 项。真实页面经过正常登录路由；浏览器网络只连本机 `127.0.0.1:3499`，客服 API 均由合成夹具响应。详细记录和截图位置见本机 `D:/tmp/cs-e2e-playwright-runtime/PENDING-CONFIRMATION-FOLLOWUP.md`。

这证明候选前端在合成 API 下的退款申请卡、窄屏展示、重复点击、刷新恢复、取消反馈及 409 更新行为。它没有连接后端、数据库、WebSocket、生产或模型；不证明服务端幂等、真实审核或资金状态。测试用的本机 Next 服务已停止。此前“没有启动浏览器”的记录已由上述实际运行结果替代。

正式浏览器验收仍需要隔离非生产服务、专用数据库/运行/队列、已禁用付费模型的环境证明、三个正常登录态、正常业务流程建立并处于等待状态的合成会话，以及服务器真实六项 revision 证据。只有这些齐备后，才可在获准的隔离目标执行 `npm run test:e2e:acceptance`；缺少时脚本会在浏览器启动前拒绝。

## 服务器发布入口与当前阻断（2026-12-06）

- 只读核对 `.github/workflows` 后，发现唯一部署工作流是 `deploy-production.yml`：它只接受 main 发布镜像或手动选择 main 发布 run，部署到 `production` 环境的专用 runner，并把 Compose 项目固定为 `agent`。它不是客服非生产验收入口。`publish-images.yml` 会构建 backend、frontend、admin、cs 四个镜像；镜像发布成功不等于服务器部署成功。
- 仓库的 `scripts/release.sh` 是通用整个平台发布脚本：会执行迁移、启动/更新 Compose 服务并跑 13 门 Release Gate；没有客服测试租户或隔离 DB/Redis/队列的强制校验，也不设置 `COMPOSE_PROJECT_NAME`。本工作树目录名为 `agent`，没有外部覆盖时会与共享项目名冲突。脚本还要求干净且已提交的工作树；它不能直接替代客服非生产部署入口，当前候选也有未提交改动，本轮没有运行它。
- 最新相关 Actions run `47549228319`（main，`8b8903dcc5952ab503a72231f31bb87ccc707802`）中，“Verify published main images”成功；“Deploy selected images”在“Preflight deployment runner”失败，后续“Pull and deploy the verified digests”被跳过。预检日志只显示生产配置项名称及校验结果，没有读取或记录任何配置值：MCP OAuth 模式/端点/客户端配置、`mcp-domains` profile、精确出站 allowlist、三个 MCP resource URL，以及要求的审批模式未通过校验。
- 已有的 RAG 隔离 Compose 只声明 app、RAG 服务和基础设施，使用固定的 `ragu1` 镜像标记；没有客服客户前端、坐席前端、dispatcher、reaper 这一整组候选制品，不能作为同版本客服验收栈。
- 可复用的离线门禁是本文件定义的 profile 和 `cs-acceptance-profile.ts`：它会拒绝生产域名，要求每批独立数据库、Redis、运行和队列命名空间；要求模型调用、真实退款、外部回调关闭；要求同一正常创建的测试租户、三份不同且角色正确的登录态，以及六项服务使用相同候选 SHA 且与服务器只读 revision 证据完全一致，并阻止 Playwright 越过允许的只读网络范围。它只核对提交给它的外部证据文件，不会创建账号、部署服务或独立证明服务器声明真实。
- 本轮离线回归：`vitest run --no-cache e2e/cs-acceptance-profile.test.ts --reporter=dot`，6 项通过；对 profile 与单测文件执行 TypeScript `--noEmit --incremental false` 检查，退出码 0。没有连接任何服务、数据库、模型或服务器。

**唯一启动条件：**先提供一个已隔离、可运行此次同版客服候选六项服务（客户前端、坐席/主管前端、backend、dispatcher、reaper、gateway）的非生产服务器目标；数据库、Redis、运行资源和队列各自独立，通过正常流程创建同租户三角色及合成业务数据，并以只读证据证明没有模型调用、真实退款或外部回调。当前仓库没有可直接启动该客服验收栈的非生产发布入口；目标准备好后，复用本文件的 profile 和现有测试即可继续，不需要再造另一套验收文档。

## 坐席消息与 Trace 对账状态

**服务器实收仍未验收。**已找到并复用现有链路：客户人工态走 `POST /api/cs/conversations/my/{conversation_id}/messages`，后端落库后发布 tenant-scoped `message.created`；坐席 `useAgentSocket` 解析 `event_id`、`seq` 与消息，工作台按 `message_id` 去重。本轮在现有合成单测中补了这些字段的精确匹配和 UI 重复事件去重，没有新建运行路由或新证据 JSON。纯离线结果不证明服务器投递。

**Trace 的持久化对账仍未验收。**离线单测只断言合成 Trace 的 reporter 标签与内存聚合状态：普通成功任务的 `cs_task_status` 是 `success,skipped`、Trace 状态为 `success`；被正常捕获的业务拒绝任务标签是 `failed`，Trace 仍为 `success`。这与未处理异常 Trace 的 `error` 状态不同。它没有验证退款资格拒绝的真实执行、数据库落库或查询接口。

人工态客户消息本身按现有实现没有 `trace_id`，不应伪造关联；实时消息匹配靠同一 `conversation_id`、`message_id`、`event_id` 和持久化 `seq`。Trace 检查对应 AI 业务回合，单独核对助手消息的 `trace_id`。当前没有隔离服务器上已创建的这两种 Trace 记录，也没有真实 WSS 消息证据，故不报告通过。

后续服务器验收只需准备一个正常创建、已接入坐席的合成会话，让客户经现有页面发送本轮生成的合成标记；核对发送响应、WSS 事件、坐席消息历史和断线补发中的消息 ID/事件 ID/序号。再各提供一条只读的成功 Trace 和“退款资格不符”业务失败 Trace，核对同一 `trace_id` 是否关联助手消息、会话 `last_trace_id` 与 `GET /api/cs/conversations/{id}/traces`，并核对 Trace 状态和业务任务状态。若需留外部证据，仅记录运行批次及 `conversation_id`、`message_id`、`event_id`、`seq`、`trace_id`、Trace 状态和业务任务状态；不记录票据、订单标识或对话原文。本轮没有新增该证据格式。

2026-12-07 离线回归：`use-agent-socket` 与 `workbench-page` 两个 Vitest 文件 21/21 通过，坐席 TypeScript `tsc --noEmit` 通过；Python `test_reporter_facts.py` 编译通过，并直接调用其中 2 个 Trace 测试函数通过（没有启动 pytest 会话或其全局钩子）。Vitest 有一条既有 Vite 配置兼容性提示，不影响结果。测试只使用内嵌合成 ID 和空/合成消息内容；没有启动浏览器或服务，没有连接服务器、数据库、模型，也没有申请真实 WSS 票据。
