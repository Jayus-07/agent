# 客服 API-only 验收路径

这份材料为没有测试域名时的**纯 API、合成数据**验收提供离线门禁和将来可运行的服务器命令。文档本身不会自动启动服务；当前这轮只做本机离线准备，没有部署、访问服务器或执行业务写入。客户端、坐席和管理前端均不运行；浏览器、WSS、手机键盘不在本路径的通过范围内。

## 离线预检

将 `api-only-profile.example.json` 复制到仓库外，为本次运行填写实际来源 SHA、后端镜像 digest、APISIX 基础镜像 digest、资源观测和磁盘预算，再运行：

```powershell
python 部署/cs-acceptance/api_only_preflight.py `
  --profile D:\tmp\cs-api-acceptance\profile.json
```

租户映射配置应先从同一提交生成到仓库外的隔离配置文件；生成器只会将 APISIX 登录/注册的三个固定 `default` 映射替换成本批租户，并在路由数量变化时停止：

```powershell
python 部署/cs-acceptance/render_api_only_gateway.py `
  --repo . `
  --tenant-id cs-api-run-0001 `
  --output D:\tmp\cs-api-acceptance\run-0001\apisix.yaml
```

它不会改仓库源文件，也会拒绝覆盖已有文件或写到仓库内。profile 必须记录生成文件路径、SHA-256 和源提交 SHA；预检会核对三个可信租户映射与内容指纹。

离线 profile 预检不连网、不解析 Docker、不读 `.env` 或账号口令。服务器运行栈预检只读本 project 的 Docker 元数据和 app 内部只读健康/迁移结果。目标地址只能是 `http://127.0.0.1:<port>/api`；之后通过 SSH 本地转发接到服务器 `127.0.0.1:4380`。profile 若填旧公网 IP、正式域名或其它服务器会被拒绝。业务 API 执行器禁止跨源重定向。四域名浏览器预检及其 8 GiB 总内存下限完全保留。

profile 只运行 API 网关、后端、客服派单器、超时维护 worker、beat 调度器和独立数据服务，不启动任何前端。后端 digest 和 APISIX 配置源必须对应同一个完整源码 SHA；APISIX 基础镜像本身是独立固定 digest。运行期使用单独 Compose project、PostgreSQL、缓存 Redis、认证 Redis、队列、数据卷和运行目录。服务端版本、project、网络、卷和迁移状态仍要只读核实；profile 静态通过不是服务器验收通过。

磁盘预算按本批已存在镜像的**解包后**大小计唯一 digest，再加测试数据库/日志预留和至少一份后端回退镜像空间。若候选镜像未在主机上，或镜像大小、卷余量无法由只读证据确认，填 `null`/0 会被门禁拒绝；不得用压缩下载大小冒充实际磁盘占用。

## GitHub 镜像与服务器只读预检

从正式 `publish-images.yml` 的成功 run 下载原始 `production-image-digests.json`，不要手工改写 digest。该清单必须含同一 commit、同一 GHCR 仓库下的 `backend`、`frontend`、`admin`、`cs` 四个不可变 digest；本 API-only 流程只运行 `backend`，其余三个只用于确认清单来自完整正式发布，不启动任何前端。

服务器上使用与清单 `commit` 完全相同、无本地改动的源码 checkout 和 profile，运行只读运行栈预检：

```sh
python 部署/cs-acceptance/api_only_runtime_preflight.py \
  --repo /srv/agent-release-checkout \
  --profile /srv/cs-api-acceptance/profile.json \
  --image-manifest /srv/cs-api-acceptance/production-image-digests.json
```

它先复用静态 profile 与 API-only Compose 覆盖层合同校验，再核对正式清单 `commit`、`images.backend` 和 profile 完全相同；随后要求干净 checkout 的 HEAD 等于该 commit。它只读 `docker ps/inspect` 元数据，不输出容器环境变量；运行容器必须恰好属于 profile 的独立 Compose project，`app`、`cs-dispatcher`、`maintenance-worker`、`beat`、`db-migrate` 使用同一个 backend digest 和源码 revision，且 `db-migrate` 已退出并返回 0。APISIX、PostgreSQL、缓存/认证/队列 Redis、PgBouncer 分别匹配 profile 的固定 digest。浏览器、管理、坐席前端不允许出现在该 project。

同一预检还要求容器只连带 project 标签的内部网络，PostgreSQL/Redis 数据卷带同一 project 标签；APISIX 配置只读挂载且 SHA 对齐；唯一发布端口是 APISIX 的 `127.0.0.1:4380`；app 的评测目录必须位于带本批 `runId` 的专用路径。它从 app 进程只采集脱敏后的 DB/Redis 主机、端口和库名，要求指向本 project 的 `postgres`、`redis`、`auth-redis`、`redis-broker`。通过后才会在 app 容器里运行现有只读 `verify_migration_state.py`，核对两库 migration 台账；再读取 `/health` 中的构建 revision、迁移水位和两库 schema 状态。任一服务多实例、镜像漂移、共享网络/卷/目录、外部端口、迁移失败、状态 unknown 或 schema 不一致均退出 `BLOCKED`，不执行修复、不启动或停止容器。

同版关系是：`app`、`cs-dispatcher`、`maintenance-worker`、`beat`、`db-migrate` 必须等于正式清单的 `backend@sha256:…`；应用镜像里的迁移文件、`scripts/init_db.py` 登记、db-migrate 运行版本与当前 checkout 同源；运行时还要证明 `agent_memory` 和 `agent_business` 的迁移台账已应用且 schema 关键对象完整。APISIX 基础镜像与客服租户映射配置是两项独立固定输入，配置源 SHA 必须等于清单 commit、生成后的配置哈希必须等于 profile。PostgreSQL/Redis/PgBouncer 用独立 pinned digest，不要求与应用 SHA 相同。

## API-only Compose 服务器入口

以下命令是以后在专用客服验收主机上的操作步骤；本轮没有运行 Docker 命令。`compose.env`、`runtime.env`、profile、镜像清单、生成后的 APISIX 配置和评测目录都必须在仓库外，配置文件由授权操作者按本批 profile 填写并限制读取权限。`IMAGE_BACKEND` 必须等于正式 manifest 的 `images.backend`；四个正式前端 digest 仍要原样保留在 Compose 插值文件以证明清单完整，但此 profile 不拉取或启动它们。`CS_API_ACCEPTANCE_GATEWAY_CONFIG_FILE` 必须与 profile 的 `release.gatewayConfigFile` 完全相同。

```sh
set -eu
REPO=/srv/agent-release-checkout
RUN_ID=cs-api-example-0001
PROJECT_NAME="cs-api-acceptance-${RUN_ID}"
COMPOSE_ENV="/srv/cs-api-acceptance/${RUN_ID}/compose.env"
PROFILE="/srv/cs-api-acceptance/${RUN_ID}/profile.json"
MANIFEST="/srv/cs-api-acceptance/${RUN_ID}/production-image-digests.json"
compose() {
  docker compose --env-file "$COMPOSE_ENV" --project-name "$PROJECT_NAME" \
    -f "$REPO/docker-compose.yml" \
    -f "$REPO/部署/prod-4c8g/docker-compose.local.yml" \
    -f "$REPO/部署/prod-4c8g/docker-compose.4c8g.yml" \
    -f "$REPO/部署/prod-4c8g/docker-compose.release.yml" \
    -f "$REPO/部署/cs-acceptance/docker-compose.acceptance.yml" \
    -f "$REPO/部署/cs-acceptance/docker-compose.api-only.yml" "$@"
}

python "$REPO/部署/cs-acceptance/api_only_preflight.py" --profile "$PROFILE"
compose config --quiet
compose pull postgres redis auth-redis redis-broker pgbouncer app apisix \
  cs-dispatcher maintenance-worker beat db-migrate
compose up -d --wait postgres redis auth-redis redis-broker pgbouncer
compose up --no-build db-migrate
compose up -d --no-build --wait apisix app cs-dispatcher maintenance-worker beat
python "$REPO/部署/cs-acceptance/api_only_runtime_preflight.py" \
  --repo "$REPO" --profile "$PROFILE" --image-manifest "$MANIFEST"
```

服务列表是固定边界：禁止裸跑 `compose up`，不要传入任何前端、RAG、普通 agent worker、模型或观测服务。Compose 覆盖层将 `agent-net` 设为无外网的内部网络、APISIX 只绑定 `127.0.0.1:4380`、网关配置只读挂载，并将三种前端放入显式 opt-in profile；普通路径不会启动它们。应用与所有客服 worker 只用 release overlay 中的同一 backend digest。运行栈检查若发现额外服务、共享 project/网络/卷、非本批评测目录、非预期 bind mount、错误 digest、端口外露、迁移/schema 不匹配，必须停止，不要继续写入测试数据。

API-only Compose 沿用客服验收覆盖层的沙箱退款与禁模型设置，`CS_TIMEOUT_TICKET_SUMMARY_ENABLED=false`。因此真实 API 流程可以证明转人工/主管定向派单/坐席接单/数据库消息和工单行为，但不会触发摘要模型；摘要超时续跑和后续回填仍由已有离线回归覆盖，不能在此 profile 声称线上已验。

当前候选 HEAD 是 `8b8903dcc5952ab503a72231f31bb87ccc707802`。Actions `47549055304` 的完整四镜像 manifest 来自该 SHA；部署预检 `47549228319` 失败且没有实际部署，所以它不是线上版本。#624 已合入该 SHA，已包含超时关单工单的核心实现及 `159_cs_timeout_ticket_summary_jobs.sql` 迁移登记；本候选当前未提交的 `CS_TIMEOUT_TICKET_SUMMARY_ENABLED` 开关和 reaper 调度短路不在该镜像中。API smoke 的有效主管定向派单/坐席收到邀请/成功接单能直接暴露仍然存在的 `409`；只有目标有效并成功接单才通过。它还没有覆盖“无可接坐席→beat/maintenance 超时扫描→关联工单唯一性”的真实超时写链，所以不可据此核销超时缺陷。对应容器与迁移水位同版只是先决条件，不是功能通过证据。新加的 Compose 覆盖和预检脚本仍只在此未提交候选工作树，旧 `8b8903d` 清单的干净 checkout 里没有这些入口；必须先按仓库 PR/release 流程进入 main 并生成新 manifest 才能使用上面的服务器命令。

## 正常 API 业务顺序

只有在同版 API-only 隔离服务和专用测试租户已被证明后，才可用三个专用合成账号正常登录。客户端不发送 `X-Tenant-Id`、`X-User-Id` 等可信身份头；由隔离 APISIX 按现有认证规则注入可信租户。口令和登录令牌只能由受限运行环境临时提供，禁止写 profile、日志或验收报告。

当前没有独立的空客服会话 REST 端点；常规 `POST /api/chat/customer-service` 会进入对话链路，不能作为禁用模型环境下的准备方法。候选新增了一个仅供隔离 API-only app 容器临时使用的准备脚本：它先经内部 APISIX 对客户专用账号正常登录，核对用户名、角色和服务端返回的租户，再使用应用已有的 `AsyncSessionLocal` 与 `ConversationManager.create` 在事务内建立一条没有消息的 `open/ai` 会话，并在提交后按用户和租户重新读取验证。它不调用模型、不增加业务 API、不执行手写 SQL，也不写 handoff 状态。脚本位于 `部署/cs-acceptance/`，标准 Dockerfile 不把该目录放进生产镜像；只能在同版、已只读核实的隔离 API-only app 容器中临时挂载/复制所需的三个脚本，不能放入或执行于生产 app。

创建器默认只做 dry-run。显式 `--execute` 前，它会再次逐项检查 API-only profile、独立 project 与租户、同 SHA 后端/网关配置、loopback SSH 转发、私有网络声明、资源/磁盘门槛、无模型/退款/外部回调/前端控制、专用 Redis/队列命名空间，以及实际应用连接目标。应用数据库必须解析到本隔离 Compose 内的 `postgres:5432` 或 `pgbouncer:6432`，数据库名必须是客服使用的 `agent_memory`；独立性由单独 Compose project、PostgreSQL 容器和数据卷提供，不能只靠库名判断。所有 `CS_API_ACCEPTANCE_*` 运行标记必须与本批 profile、只读 attestation 和 `GIT_COMMIT` 相符。目标不匹配时会在登录及数据库会话创建前拒绝。

在专用 app 容器内，profile、attestation 应只读挂载，客户口令只从受限进程环境注入；不要将口令放进命令行、文件或日志。示例命令把无敏感凭据的会话 manifest 写到受限临时目录：

```sh
python /tmp/cs-acceptance/create_api_only_conversation.py \
  --profile /run/cs-api/profile.json \
  --attestation /run/cs-api/runtime-attestation.json \
  --attempt-id attempt-0001 \
  --execute > /run/cs-api/conversation-manifest.json
```

脚本以确定性 ID 防止同一 attempt 重复建单；已有该 ID 即停止，不覆盖或重建。事务提交后还会复读核对会话归属、租户和状态。manifest 只含合成会话 ID、版本/租户、创建时间和客户 user ID 的 SHA-256，不含用户名、原始 user ID、口令或令牌；它是后续 smoke runner 的输入，不应贴入普通日志。

拿到专用合成会话 manifest、运行栈预检通过，并通过 smoke runner 的只读 attestation 后，才能显式执行写 API。脚本默认只做离线预检；真实执行需要 `--execute`、attestation 文件和创建器生成的 manifest：

```powershell
python 部署/cs-acceptance/api_only_smoke.py `
  --profile D:\tmp\cs-api-acceptance\profile.json `
  --attestation D:\tmp\cs-api-acceptance\runtime-attestation.json `
  --conversation-manifest D:\tmp\cs-api-acceptance\conversation-manifest.json `
  --execute
```

账号口令从当前进程环境变量读取：`CS_API_ACCEPTANCE_CUSTOMER_USERNAME`、`CS_API_ACCEPTANCE_CUSTOMER_PASSWORD`、`CS_API_ACCEPTANCE_SUPERVISOR_USERNAME`、`CS_API_ACCEPTANCE_SUPERVISOR_PASSWORD`、`CS_API_ACCEPTANCE_AGENT_USERNAME`、`CS_API_ACCEPTANCE_AGENT_PASSWORD`。用户名必须分别严格等于 `<runId>-customer`、`<runId>-supervisor`、`<runId>-agent`。脚本不读取口令文件、不输出口令或令牌，不跟随重定向、不使用代理，任一请求失败都不自动重试。转人工请求带稳定幂等键；若接口返回复用旧 handoff，脚本立即停止，不会继续派单。

attestation 必须是独立只读盘点后得到的 JSON，字段必须精确包含：`runId`、`projectName`、`sourceSha`、`backendImage`、`gatewayConfigSha256`、`tenantId`、`production`、`loopbackOnly`、`publicFrontends`、`isolatedNetwork`、`services`、`namespaces`、`host`、`modelProvidersConfigured`、`schemaMatchesRelease`。其中 `isolatedNetwork=true` 必须来自对本批容器网络归属的只读核验，不能只复制环境标记。`services` 必须精确列出运行中的 `apisix`、`app`、`cs-dispatcher`、`maintenance-worker`、`beat`、`postgres`、`redis`、`auth-redis`、`redis-broker`、`pgbouncer`；已退出的 `db-migrate` 由服务器运行预检单独核验。此 JSON 没有自动采集或签名功能，必须由操作者按服务器只读事实填写；不能用样例或推测值代替。

通过预检并取得专用空会话后，`api_only_smoke.py --execute` 以三种正常登录身份完成转人工、主管定向重派、坐席收到邀请并接单、合成消息持久化、客户刷新两次、主管详情/Trace 对账，最后关单并由客户回读 `closed`。在有效目标派单前，它还会给不存在的本批坐席 ID 发一次定向重派，必须得到 `409`；随后有效目标必须成功收到邀请并接单。这样能同时发现目标坐席资格误拒和非法目标放行。它仍不运行“无可接坐席→等待超时→自动关单/建单”的写链路；本轮离线准备已把 `maintenance-worker` 和 `beat` 纳入同版运行清单，但超时服务器场景仍待补专用执行步骤及真实隔离库验收。

拿到专用合成会话后，脚本使用各自角色的正常登录令牌依次验证：

1. 客户调用 `POST /api/cs/conversations/{conversation_id}/handoff`，带唯一 `Idempotency-Key`，得到 `handoff_id`。
2. 主管调用 `POST /api/cs/handoffs/{handoff_id}/reassign`，请求体使用 `target_agent_id` 指向同租户中正常启用且可接单的专用坐席。
3. 坐席调用 `GET /api/cs/agents/me/offers` 确认收到同一 `handoff_id`，再调用 `POST /api/cs/agents/me/offers/{handoff_id}/accept`，传回 offer 的 `assignment_version` 作为 `offer_version`。
4. 坐席调用 `POST /api/cs/conversations/{conversation_id}/agent-messages` 发送固定合成文本。客户重新正常登录后调用 `GET /api/cs/conversations/my/{conversation_id}/messages`，核对同一个 `message_id`、`handoff_id` 和 `conversation_id`；再刷新读取一次。随后主管用 `GET /api/cs/conversations/{conversation_id}` 从数据库详情复读该消息，并调用 `GET /api/cs/conversations/{conversation_id}/traces` 核对消息行的非空 `trace_id` 与 TraceStore 的 `id` 集合完全一致。该路径禁用 LLM 且坐席发言没有业务 Trace，因此预期两个集合都为空；如果未来出现 Trace，必须在两个只读接口中成对出现。
5. 证据读取完成后，坐席用正常权限调用 `POST /api/cs/conversations/{conversation_id}/close` 关闭本次合成 handoff，客户再读一次状态必须为 `closed`。这样不留下打开的坐席会话；合成会话和 outbox 历史保留在隔离测试库中。

该 REST 顺序的客户侧入口是登录后的“我的会话/消息”，主管侧是会话列表、定向派单和会话详情/Trace，坐席侧是在线状态、待接邀请、接受、发消息与关单。它可以证明正常登录、角色/租户、API 授权、数据库持久化和 Trace 关联；不能证明浏览器 WebSocket 推送、三端页面、手机键盘或其他 UI。每个 HTTP 请求都有各自的 `X-Trace-Id`，脚本逐调用收集；不能要求所有请求共享一个 Trace。流程通过 `conversation_id → handoff_id → message_id` 连接业务记录，再以消息行 `trace_id → TraceStore.id` 对账；请求级 ID 供服务器日志定位，不冒充客服业务 Trace。

真实运行后的清理顺序：smoke runner 先关闭并回读本次 handoff；然后把不含口令、令牌、消息原文的结果 JSON 存到本次受限验收目录；断开 SSH 转发；停止时必须以 profile project 名和 Compose 工作目录确认归属，只停止本批 project。保留专用数据库卷和结果证据，不执行 `down -v`、宽泛 prune 或删除共享资源；以后确需永久销毁这批隔离数据时，逐个核对 project 标签和用户授权后再处理。

会话创建器和 smoke 的先前 41 项离线契约测试不能算服务器验收。只有上述服务器只读预检通过后，才可按已批准范围在 API-only 隔离服务执行登录和合成写链；不允许把创建器放入生产镜像、传入现存业务会话或在旧服务上执行。

## 当前阻断

- 最新只读核对的服务器仍运行旧 revision `1aa3693`，没有客服隔离 Compose project，也没有本候选镜像。服务器资源约为总内存 7.8 GiB、可用 3.1 GiB、Docker 数据盘剩余 4.9 GiB；未取得本候选后端及隔离基础镜像的解包大小。继续沿用 8 GiB 门槛，当前主机低于要求且磁盘预算无法证明。
- 当前仓库 APISIX 的登录/注册公开路由把可信租户固定注入 `default`。本候选新增了只生成仓库外配置副本的本地渲染器和内容校验，但没有生成服务器配置、Compose 挂载或运行证明；只有隔离网关实际使用该副本后，正常注册/登录才会落到本批独立租户。不能从客户端伪造租户头来绕过。
- 以上服务器状态是此前只读检查记录，本轮没有重连服务器更新 revision、资源或镜像情况。当前候选正式镜像 artifact 已有记录，但本轮未读取/运行服务器运行栈预检；现有四域名浏览器构建也不能替代 API-only 部署。

因此目前只完成离线验收材料、服务器只读预检入口、Trace/数据库回读断言和合成会话创建器；本轮没有启动或改动服务器，没有构建/推送/触发 CI，没有写数据库，也没有执行登录或业务 API。新增服务器预检尚未连接真实 Docker/数据库运行；创建器、预检和 smoke 的纯离线测试均不等于目标容器/数据库/租户已就绪，更不等于三角色派单闭环通过。
