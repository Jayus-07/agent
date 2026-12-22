# 4C8G / 40G 生产配置

目标为 Linux 4 vCPU / 8 GiB RAM，模型推理运行在独立机器或外部服务。模型角色、供应商和凭据继续由管理端数据库管理。此配置不包含在 8 GiB 主机上同时加载 BGE 与 reranker 的容量承诺。

## 资源预算

根 `docker-compose.yml` 定义服务，`docker-compose.local.yml` 是本机与生产共用的资源层（保留文件名以兼容现有入口），`docker-compose.4c8g.yml` 仅覆盖生产运行环境文件。所有常驻容器共享 CPU 0–3，并按 cpu_shares 分配争用时优先级；单服务 CPU 上限之和可以超过 4，但实际执行被限制在这 4 个 CPU 上。

| 服务 | 内存上限 MiB | CPU 上限 | 说明 |
| --- | ---: | ---: | --- |
| PostgreSQL | 1024 | 1.5 | max_connections=120、shared_buffers=256MB、work_mem=4MB |
| Redis 缓存/控制面 | 384 | 0.4 | maxmemory=192mb，volatile-LRU 只淘汰带 TTL 的缓存，保护无 TTL Stream/位点；给 AOF/分配器留余量 |
| Redis broker/result | 192 | 0.2 | maxmemory=128mb，noeviction |
| Auth Redis | 96 | 0.2 | maxmemory=48mb，noeviction |
| APISIX | 288 | 0.5 | 实测常驻约 228MiB |
| PgBouncer | 64 | 0.2 | client=200、pool=15+3；应用是否经池化仍取既有开关 |
| API | 768 | 1.5 | 单 uvicorn 进程 |
| Agent worker | 768 | 1.0 | 并发 1；真实主图与检查点运行时预留空间 |
| 索引 worker | 2048 | 1.0 | 并发 1；按 500 页 PDF 实测峰值 836 MiB 配置，避免 768 MiB 下 OOM |
| RAG 服务 | 1280 | 1.0 | D8 实测 18,643 篇文档基线峰值 953 MiB |
| MCP 服务 | 224 | 0.4 | 工具接入 |
| 维护 worker | 384 | 0.3 | 并发 1，常驻实测约 280MiB |
| 报表 worker | 512 | 0.5 | 并发 1；与 Agent worker 调整分配，整机总预算不变 |
| 评测 worker | 512 | 0.5 | 并发 1；独立 evaluation 队列，避免取走报表消息 |
| Beat | 128 | 0.2 | 单实例调度 |
| 客服 dispatcher | 192 | 0.3 | 单副本；不保留单机多副本冗余 |
| PostgreSQL 备份 | 96 | 0.2 | 每日基础备份；外部异地备份仍需配置 |
| 三个 Next.js 前端 | 768 | 各 0.5 | 每个 256MiB、生产 standalone；不在服务器运行 next dev |
| **核心服务容器限额合计** | **9728** | 共享 4 核 | 包含全部三个前端、评测 worker 和备份服务；这是各容器上限之和，不代表预留内存 |
| **主机物理内存** | **8192** | — | 单索引 worker 上限为 2 GiB；需结合实际 MemAvailable 监控，避免多个服务同时逼近限额 |

迁移容器 512MiB 是启动期一次性任务，迁移完成后才启动应用 worker。开发业务 mock 额外 128MiB，不在生产启动清单中。生产 Prometheus 使用独立 Compose 项目，当前容器上限另有 1024MiB；Kafka、Ollama、metadata-shadow、外部 MCP 12306 和完整 observability profiles 默认不启动。容器限额可以超过物理内存，但同时达到限额会触发主机 OOM；启用可选服务或提高并发前，必须按真实负载重新核算。

本机其他操作已启动的 12306 适配器可保留并受 128MiB/0.2CPU 约束，归入 travel-adapter 可选 profile；它和业务 mock 不属于生产核心服务限额。生产启用适配器时仍需检查实际 MemAvailable，不能把可选服务算作零成本。

API/worker 的每进程数据库池为 min=1/max=2；请求全局闸门为 12。索引任务复用独立队列、Celery prefetch=1、单索引 worker。普通文档索引批间并发为 1；全量向量重建当前固定最多 8 条/批、串行生成，不受 EMBED_BATCH_CONCURRENCY 控制。容器日志轮转为每份 10MiB × 3。

全量重建使用独立的 EMBEDDING_REBUILD_REQUEST_TIMEOUT=60 秒与 EMBEDDING_REBUILD_BATCH_SIZE=1：候选每次读取最多8条，但向模型逐条发送，避免长短文本混批引起GPU显存和计算放大。SDK层不自动重发离线请求，防止客户端超时而模型仍计算时继续叠加推理。在线检索仍使用原有短超时、批大小和重试策略；这些执行策略不改变模型语义空间或指纹。Celery 全量任务软/硬时限为3600/3660秒，队列可见性设为3900秒，避免仍在执行的消息提前重投。失败后在任务中心重试同一任务；源文本和元数据仍一致的候选会复用，不重复推理已完成部分。

这些是容量基线。必须结合真实重建和并发问答检查 OOM、任务失败与延迟，不能以健康检查代替负载验收。8 GiB 是内存预算；云服务器实际可用内存较小时，应按实测可用量重新缩减预算。

在线时间预算为 BUSINESS_DEADLINE_S=60、WORKFLOW_DEADLINE_S=55、REPORTER_RESERVED_S=5；请求仍受现有全局并发12约束。rag.search沿用45秒策略上限及零自动重试，实际取剩余图预算扣除收尾与45秒中的较小值。真实请求曾出现RAG服务约26秒成功、主助手约19秒提前超时并丢弃答案，因此本档位覆盖默认30/25/5秒配置；不增加模型调用次数或绕过检索证据校验。

本档位 TOOL_INLINE_MAX_TOKENS=2048。真实5条搜索结果约833 token，默认768会将结果裁成无法完整展示的预览；2048保留常规结果，但超限仍走既有压缩协议，模型调用仍受8192总上下文预算及输出/安全预留约束。该调整不改变容器并发或内存限额。

## HTTPS 入口

生产前端使用以下 DNS 名称；三个 A 记录都应解析到服务器公网 IP：

- 主站：`anyanyan.me` / `www.anyanyan.me`
- 管理端：`admin.anyanyan.me`
- 客服端：`cs.anyanyan.me`

Compose 只把前端与 APISIX 端口绑定到回环地址，公网 HTTPS 由宿主机 Nginx 终止。客服端的 `/ws/*` 必须转发到 APISIX，不能转发给 Next.js。UFW 与云安全组都需允许 TCP 80、443。

```bash
sudo apt-get update
sudo apt-get install -y nginx certbot python3-certbot-nginx
sudo install -m 0644 部署/prod-4c8g/nginx/agent-platform.conf /etc/nginx/sites-available/agent-platform
sudo ln -sfn /etc/nginx/sites-available/agent-platform /etc/nginx/sites-enabled/agent-platform
sudo nginx -t && sudo systemctl reload nginx
sudo certbot --nginx --non-interactive --agree-tos --register-unsafely-without-email --redirect \
  -d anyanyan.me -d www.anyanyan.me -d admin.anyanyan.me -d cs.anyanyan.me
sudo certbot renew --dry-run
```

无联系邮箱签发证书，因此不会收到到期邮件；Certbot timer 仍会自动续期。客服端与坐席端的 WebSocket 由前端回退页面同源（`wss://<当前访问域名>/ws/`），入口 Nginx 必须按 HTTPS 域名转发 `/ws/*` 到 APISIX。

主站证书必须包含 `www.anyanyan.me`（certbot 按 `-d` 清单签发；`--nginx` 会为已有 server_name 补 443 块）。若已按旧清单签发过、需要补 www，先在 agent-platform 主站 vhost 的 `server_name` 加入 `www.anyanyan.me`，再用相同 `-d` 清单重跑 certbot 扩展证书（生成 `anyanyan.me-000N` 并自动改写证书引用）。

### IP 直访入口（国内）

域名 anyanyan.me 的国内链路存在 SNI 拦截（海外正常），国内统一改用 IP 直访：`https://<服务器公网IP>`（主站，443）、`https://<服务器公网IP>:3443`（客服端/坐席端）、`:3444`（管理端），证书为 Let's Encrypt IP 证书（acme.sh shortlived profile，有效期约 6 天，reloadcmd 自动 reload nginx）。模板见 `部署/prod-4c8g/nginx/ip-entry.conf`，安装到 `/etc/nginx/sites-available/ip-entry`；其中 `$connection_upgrade` map 依赖 `agent-platform.conf`，两文件需同时安装。UFW 与云安全组需放行 TCP 80、443、3443、3444。

**ip-entry 的 SSL listen 必须显式 `default_server`（2026-11-21 事故）**：浏览器按 RFC 6066 对 IP 直访不发 SNI，无 SNI 请求由该端口第一个 server 块兜底。sites-enabled 按字母序加载，`agent-platform` 排在 `ip-entry` 之前——上面的 certbot 流程会给 agent-platform.conf 补 443 块，一旦发生，隐式默认被它抢走，IP 直访拿到域名证书（SAN 不含 IP）：浏览器出现证书告警，点「继续访问」后页面能打开，但 fetch/XHR 全部失败，移动端企业助手表现为「历史加载失败：Network request failed」、个人额度永远停在「正在读取额度…」。修复：ip-entry 三个 SSL listen 写成 `listen 443 ssl default_server;` 等（80 端口不带——系统 default 站点已是 80 default_server，重复声明会 nginx -t 失败；ACME http-01 靠 Host 头匹配，不受影响）。

变更后验证（`openssl s_client` 不带 `-servername` 即模拟 IP 直访的无 SNI 请求，应返回 IP 证书而非 `CN=anyanyan.me`）：

```bash
echo | openssl s_client -connect <服务器公网IP>:443 2>/dev/null | openssl x509 -noout -subject -dates
echo | openssl s_client -connect <服务器公网IP>:443 -servername anyanyan.me 2>/dev/null | openssl x509 -noout -subject -dates
```

## 生产启动

自动发布工作流、GitHub Environment/Variables/Secret 和专用 runner 的配置要求见[发布质量与 GitHub Actions 生产发布](../../docs/operations/release-quality.md#github-actions-生产发布)。首次启用前，必须在生产主机准备好 `.env.production`、评测运行目录、备份目录和只允许部署使用的 runner；流水线不会创建数据目录或修改目录权限。首次生成 MCP 服务密钥时，工作流会原子更新 `.env.production` 并将文件权限设为 `0600`，因此专用 runner 必须能写入该文件所在目录。

镜像在开发机或 CI 顺序构建，避免在 4C8G 生产服务器同时运行多个 Next.js 构建。前端 Dockerfile 使用 Node 22，依赖层使用既有 npm 缓存，运行时只向 BFF 注入 API_KEY，不编译到浏览器。

```bash
cp 部署/prod-4c8g/env.production .env.production
# 填写生产必需配置、确认网关鉴权启用；MCP 服务密钥可留空由受保护发布预检生成。
# 文件仅允许部署账号读取和更新，工作流原子替换时还需目录写权限。
chmod 600 .env.production
export COMPOSE_FILE=docker-compose.yml:部署/prod-4c8g/docker-compose.local.yml:部署/prod-4c8g/docker-compose.4c8g.yml
# 生产 MCP 必须按业务域部署；容量不够时先扩容或拆到专用节点。
export COMPOSE_PROFILES=mcp-domains
# 后端镜像只从干净提交构建，并把版本身份传给所有 Compose build。
if [ -n "$(git status --porcelain --untracked-files=normal)" ]; then
  echo "发布工作树不干净，拒绝构建"; exit 1
fi
export GIT_COMMIT="$(git rev-parse --short HEAD)"
export BUILD_TIME="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
export GIT_DIRTY=false
# CLI 插值与容器 env_file 都读取生产配置；不依赖开发 .env。
docker compose --env-file .env.production --profile mcp-domains build app rag-service mcp-knowledge mcp-data mcp-results agent-worker rag-index-worker maintenance-worker report-worker evaluation-worker beat cs-dispatcher db-migrate
for service in frontend frontend-admin frontend-cs; do
  docker compose --env-file .env.production build "$service"
done
docker compose --env-file .env.production up -d postgres redis redis-broker auth-redis pgbouncer
docker compose --env-file .env.production run --rm db-migrate
# 先启动新 MCP 域；Gate 通过前保留旧 mcp-service。
docker compose --env-file .env.production --profile mcp-domains up -d mcp-knowledge mcp-data mcp-results
docker compose --env-file .env.production --profile mcp-domains ps mcp-knowledge mcp-data mcp-results
```

确认三个 MCP 域服务均为 `healthy` 后，再启动应用和 APISIX，并运行 Gate 13。`RELEASE_PASSWORD` 从密钥管理器临时注入当前 Shell，不写入 `.env.production`。切换窗口内 Gate 允许旧 `mcp-service` 与三个健康目标域暂时共存，但仍只检查目标域；Gate 失败时停止发布并保留旧服务。Gate 通过后停止旧服务，再核对最终拓扑必须恰好为 knowledge/data/results；不符合时发布失败并尝试恢复兼容入口。

```bash
export COMPOSE_PROFILES=mcp-domains
docker compose --env-file .env.production --profile mcp-domains up -d app rag-service agent-worker rag-index-worker maintenance-worker report-worker evaluation-worker beat cs-dispatcher pg-backup frontend frontend-admin frontend-cs apisix
if ! (cd backend && PYTHONPATH=".." python scripts/verify_release_gate.py --password "${RELEASE_PASSWORD:?需先设置 RELEASE_PASSWORD}" --allow-legacy-mcp-during-transition); then
  echo "Gate 13 未通过；旧 mcp-service 保持运行，停止发布"
  exit 1
fi
docker compose --env-file .env.production --profile mcp-domains stop mcp-service
active_mcp="$(docker compose --env-file .env.production --profile mcp-domains ps --services --status running | python -c 'import sys; wanted={"mcp-service","mcp-knowledge","mcp-data","mcp-results"}; print(" ".join(sorted(wanted.intersection(sys.stdin.read().splitlines()))))')"
if [ "$active_mcp" != "mcp-data mcp-knowledge mcp-results" ]; then
  echo "MCP 最终拓扑不符合要求；尝试恢复兼容服务"
  docker compose --env-file .env.production --profile mcp-domains up -d mcp-service || true
  exit 1
fi
```

`RUNTIME_ENV_FILE` 默认是 .env.production；只有本机演练才可显式指向 .env。生产层用 !override 替换根服务 env_file，避免误读开发凭据。前端端口默认仅绑定 127.0.0.1:3100/3200/3300，由已有 HTTPS 入口反向代理；本配置不自动扩大公网暴露。

退款写入开关 `CS_REFUND_REQUEST_MODE` 默认 disabled（安全默认，env.production 未显式配置即关闭）；`CS_BUSINESS_GATEWAY_MODE` 是查询/业务网关模式（代码默认 sandbox，disabled 不是受支持值），不是资金开关——见 docs/domains/customer-service.md。如需启用客服资金链路（退款审核闭环、商城订单/物流契约），两个开关必须同启为 `http` 且 business-service 可达：compose 已定义 `business-mock`（docker-compose.4c8g.yml，演示/联调事实源，重启清空内存态），但不在上方启动清单内——启用时须将其加入 build 与 up -d 列表；生产收单/真实支付属商城域另立项，不得把 mock 当生产支付。启用时还必须显式配置 `INTERNAL_API_TOKEN`（2026-11-08 安全审计 T7a：production 缺失该变量时 business-mock 启动期直接拒绝，不再 fail-open 无鉴权运行）。

订单取消独立开关 `CS_ORDER_CANCEL_MODE`（[W5 2026-11-04]）：默认 `http`（跟随业务网关既有模式放行，与退款申请闭环一致）；显式 `disabled` 时取消提案写入与确认执行全拒（不取消、不退款）。与 `CS_REFUND_REQUEST_MODE` 相互独立；未知值安全拒绝。

坐席端 WS 自动派单依赖构建参数 `NEXT_PUBLIC_WS_ORIGIN`（frontend-cs 构建期内联，[W3 2026-11-03]，[W6 2026-11-21]）：生产镜像（publish-images.yml）默认不注入该参数——前端回退页面同源 `wss://<当前访问域名>/ws/`，经入口 Nginx 的 `/ws/*` 转发到 APISIX（HTTPS 入口需支持 WebSocket upgrade），不把域名锁死进构建产物。需要固定网关 origin 时，设置 GitHub variable `PRODUCTION_CS_WS_ORIGIN`（CI 构建）或在 .env.production 注入（compose 本地 rebuild）。本机演练仍由 compose 默认 `ws://127.0.0.1:9080` 直连本机网关。若部署环境的入口 Nginx 未转发 `/ws/*`，坐席端将恒「连接中断·轮询降级」（自动派单失效，仅手动认领可用）。

模型供应商需由管理端登记为可从生产服务器访问的外部地址。host.docker.internal:8088 是本机联调地址，不能直接视为生产模型地址。登记/切换模型继续经过预检、身份围栏和重建确认。

MCP 能力中心出站白名单 `MCP_EGRESS_ALLOWLIST` 在 staging/production 必须配置为逗号分隔的精确批准 Host（大小写不敏感）；部署环境拒绝 `*.com` 这类通配符，避免一个条目放开整类公网域名。缺失配置时拒绝动态 MCP 出站；新建/改址时和每次调用时都核对 Host，调用时还会重新解析 DNS 并逐 IP 执行 SSRF 检查，可信域名列表不会绕过检查。HTTP/MCP 客户端禁用自动重定向，避免跳转绕过目标校验。开发/测试环境可使用 `*.suffix` 或留空。仅改环境变量需重建 app 生效。

外部 MCP `tools/call` 响应流默认限制为解压后 8 MiB，配置项 `MCP_UPSTREAM_MAX_RESPONSE_BYTES` 可设为 1 KiB–64 MiB；超限响应不会交给 SDK 解码。目录发现每页 HTTP 响应最多 3 MiB，累计目录元数据最多 2 MiB。写请求已发送后若响应超限，视为结果未知，必须走既有核对流程，不能盲目重试。

标准 MCP Streamable HTTP 只经 APISIX 路由；Compose 不发布 8091 宿主机端口。兼容入口 `/mcp` 由 `mcp-service` 提供，仅用于本地联调或受控回退；生产 topology 使用 knowledge/data/results 三个域入口，APISIX 把请求转发给对应服务，Compose 自动追加各域内部 Host。浏览器客户端另以 `MCP_ALLOWED_ORIGINS` 列出准确来源，未配置来源时拒绝带 Origin 的请求。

预发/生产的 `MCP_PROTOCOL_AUTH_MODE` 必须设为 `oauth`。用户用 Agent Platform 现有账号登录后，在平台授权页明确同意；项目本地 OAuth 授权服务签发短期令牌，MCP 域通过 RFC 7662 introspection 检查令牌和当前登录会话。需配置站点根地址 `MCP_OAUTH_ISSUER_URL`、`<issuer>/api/auth/oauth/introspect`、资源服务器的 `MCP_OAUTH_CLIENT_ID` / `MCP_OAUTH_CLIENT_SECRET`、令牌时长和公开资源地址，并确认令牌受众、用户/租户/角色/权限 claim 与配置匹配。Issuer 必须是浏览器和 MCP 客户端都能访问的同一个 HTTPS 地址；IP 入口仍使用这个 canonical issuer，不会形成第二套 OAuth 身份地址。生产验收要从真实客户端网络检查发现、登录、同意和回跳，不能只凭服务器容器内可访问判通过。`MCP_OAUTH_CLIENT_SECRET` 是平台应用与 MCP 域之间的服务密钥，随机生成并单独于 `JWT_SECRET` 保存；它不需要在外部 IdP 注册。兼容 `all` 入口使用通用 `MCP_OAUTH_REQUIRED_SCOPES`（默认 `mcp:tools`，授予完整工具面）；分域服务分别使用 `MCP_OAUTH_REQUIRED_SCOPES_KNOWLEDGE/DATA/RESULTS`（默认 `mcp:knowledge`、`mcp:data`、`mcp:results`），不能给一个域发放其他域 scope。令牌默认 15 分钟有效，最长 60 分钟；缺少配置、登录会话失效、授权服务故障、受众不符、租户为空或 scope 不足都会拒绝访问；密钥和令牌不会进入模型上下文。

`MCP_OAUTH_CLIENT_SECRET` 仅用于 MCP 域向 Agent Platform 本地授权服务查询令牌是否有效。首次经受保护的生产发布时，工作流会在 `.env.production` 该项为空时生成随机值并原子写入；无论首次生成还是后续部署，都会确保文件权限仅所有者可读写（`0600`），已有密钥值保持不变。符号链接形式的环境文件会被拒绝。Compose 会把同一个值提供给 app 和三个 MCP 域服务。文档只记录变量名、存储位置、负责人和轮换日期，不记录秘密本身；不能复用项目 `JWT_SECRET`、扫码登录凭据或告警 webhook。外部 MCP 上游若另需 OBO/Token Exchange，只有上游授权服务明确支持并信任平台签发方时才启用；否则按受限服务身份连接。

### MCP 按业务域部署

当前真实工具按能力拆为知识检索（RAG）、业务数据查询（SQL）和结果分页（results），未为满足数量建议复制或虚构工具。生产和生产验收固定使用 Compose profile `mcp-domains`；单体兼容入口仅保留给本地联调及迁移回退，不算生产拓扑验收通过。公开端点及资源身份如下：

| 域 | Host 地址 | OAuth 资源路径 | 当前工具数 |
|---|---|---|---:|
| knowledge | `https://<网关域名>/mcp/domains/knowledge` | `/mcp/domains/knowledge` | 5 |
| data | `https://<网关域名>/mcp/domains/data` | `/mcp/domains/data` | 5 |
| results | `https://<网关域名>/mcp/domains/results` | `/mcp/domains/results` | 1 |

分域启动前，在 `.env.production` 配置 `MCP_OAUTH_RESOURCE_URL_KNOWLEDGE/DATA/RESULTS`；Agent Platform 本地授权服务按对应资源路径签发受众和 scope，也可分别设置 `MCP_OAUTH_AUDIENCES_KNOWLEDGE/DATA/RESULTS` 和 `MCP_OAUTH_REQUIRED_SCOPES_KNOWLEDGE/DATA/RESULTS`。Compose 会把 `mcp-knowledge:8091`、`mcp-data:8091`、`mcp-results:8091` 加入各自服务的 `MCP_ALLOWED_HOSTS`。生产预检要求三个域 URL、项目本地 OAuth 端点和出站白名单配置，并拒绝未启用分域 profile 的发布。APISIX 已配置每个域的 MCP 路由与 OAuth 资源元数据路由。

三个分域服务各自有独立进程与 1 GiB 内存上限，但上限不代表预留内存。4C8G 机器必须先用真实负载测峰值内存、CPU 和宿主余量；容量不够时先扩容或把 MCP 域服务部署到专用节点，不能为通过验收退回单体拓扑。生产发布工作流会强制启用 `mcp-domains`、拉取三个域服务镜像，发布脚本只启动 knowledge/data/results 并停止旧的 `mcp-service`。

生产 release overlay 会给分域服务固定同一个后端镜像和生产运行环境文件；客户端必须分别使用其业务域入口。缺少任一分域服务、域 OAuth URL 或经评估的容量余量时，生产发布/验收不得标记通过。

```powershell
docker compose --env-file .env.production --profile mcp-domains build mcp-knowledge mcp-data mcp-results
docker compose --env-file .env.production --profile mcp-domains up -d mcp-knowledge mcp-data mcp-results
```

分域 profile 仍共享同一 Tool/Skill、审批、幂等、结果引用、审计和授权事实源；各服务以 `MCP_SERVER_DOMAIN` 固定工具目录，错误域名或超过 15 个真实工具时拒绝启动。升级前先在预发验证 OAuth discovery、域工具清单、租户授权、APISIX Host 重写和独立健康检查，再逐客户端切换。

APISIX 继续承担统一入口、IP 级限流和访问观测；用户/租户身份由 OAuth 资源服务器验证后传入现有 Tool Governance / RAG / SQL 授权上下文。API Key 模式只用于本地开发，不能作为生产 MCP 客户端凭据。部署完成后验证 `GET /.well-known/oauth-protected-resource/mcp` 元数据、无令牌 401 挑战、无效/过期/错误受众令牌拒绝、授权用户的工具权限和 Host/Origin 防护。

租户级调用上限在 MCP 服务内通过认证控制面 `auth-redis`（noeviction）执行，默认 300 次/60 秒；生产 Redis 不可用时拒绝 `tools/call`。APISIX 的 IP 级限制是外层保护。审计字段、故障定位和发布检查见[标准 MCP Server 运维说明](../../docs/operations/mcp-server-governance.md)。

## 本机演练与恢复

Windows 的 devctl 在未指定 COMPOSE_FILE 时默认加载根 Compose 与共享资源层。已有前端容器时，start/stop 操作容器；没有容器时仍启动本机 Next dev，需要另行配置该前端的服务端 API_KEY/API_URL。4C8G验收与生产均使用上述前端容器，不依赖开发进程的凭据或内存占用。

```powershell
.\devctl.bat rebuild /y
# 前端顺序构建，停止占用相同端口的旧本机前端后再启动。
docker compose -f docker-compose.yml -f 部署/prod-4c8g/docker-compose.local.yml build frontend-admin
```

运行后确认 docker inspect 中 cpuset=0-3、实际内存/并发配置、容器健康与 OOM/重启计数；检查 8000/health、8090/readyz、8091/health（容器内/网关探测）、9080/health，以及三个前端。检查 PostgreSQL 当前参数与连接数，确认备份日志成功，并用 pg_restore -l 验证备份可读。恢复演练需要隔离数据库，禁止覆盖共享数据库。

随后从管理端“模型与供应商”点击“检查并重建全部向量”，预检显示实际模型、集合数量及向量数量后确认提交。跟踪任务到终态，核对集合模型/供应商/指纹与状态，再发起一次企业助手退款问答。失败时先读取任务/Trace 根因，旧向量保留；不能跳过发布校验强行标 ready。

## 磁盘与回滚

生产应将 Docker 数据目录、PostgreSQL 备份和 Redis 持久化备份放到数据盘；Redis RDB/AOF 还要复制到独立故障域并定期隔离恢复演练。当前 PostgreSQL 示例用 `/data/docker` 与 `/data/backups/agent/postgres`；确认数据盘已挂载后，再创建备份目录并按 pgvector 镜像内 postgres 用户的 UID/GID 设置属主。备份默认保留 7 天，仍需外部异地副本。各目录占用以实际 df/du 为准，超过 85% 停止新增构建/导入并扩容或按既有保留策略处理。不要删除 volume 或自动清理其他任务镜像。

Redis 缓存实例的 4C8G 档位使用 `maxmemory=192mb`、容器限额 `384m` 和 `volatile-lru`：只有带 TTL 的缓存键会被淘汰，无 TTL 的 Stream/消费位点会保留；因此队列也必须有界并持续检查长度、pending/lag，达到上限时写入可能失败。主流生产方案应把缓存和关键队列/控制面分开，或使用满足目标 RPO/RTO 的托管 Redis；不能把 AOF 本地卷当成唯一备份。至少监控 `used_memory/maxmemory`、RSS、`evicted_keys` 增量、`aof_last_write_status`、`rdb_last_bgsave_status`、Stream backlog 和最近备份时间。

回滚应用使用已知可用镜像并重新创建对应服务，保留数据卷。配置回滚恢复对应 Compose 与环境文件后重建；数据库结构回滚走迁移治理，不能 DROP 已应用迁移。资源限制回滚不能代替已发布向量数据的恢复。
