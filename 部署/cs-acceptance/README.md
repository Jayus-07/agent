# 客服隔离验收部署手册

本包供一个**专用、非生产 Linux 主机**运行客服验收。它使用仓库 Compose、4C8G 资源层、digest 发布层和本目录隔离覆盖层；不复用生产数据库、Redis、队列、域名、卷或网关。当前只完成离线文件与脚本，未拉镜像、连接服务器或部署。

不需要浏览器入口的 API-only 方案单独见 [`API-ONLY.md`](./API-ONLY.md)；两套 profile 和预检互不替代，浏览器方案的四域名与 8 GiB 门槛保持不变。

## 必须先准备

- 专用主机至少 4 vCPU、8 GiB 内存；启动前实测可用内存不少于 512 MiB。新增管理前端限制为 0.5 CPU、256 MiB，512 MiB 预留包含该上限及同量运行余量。准备四个不与生产重叠的入口：客户、管理、坐席/主管 HTTPS，以及 API 网关 HTTPS/WSS。测试 TLS 反向代理分别转到回环端口 4310、4320、4330、4380；Compose 不向网卡发布应用端口，不复用生产 APISIX、数据库、Redis 或网络。
- 为本次 `runId` 新建 Compose project、网络、PostgreSQL 实例/卷、缓存 Redis、认证 Redis、Celery Redis/队列、运行时和评测目录。不要挂生产卷、导入生产备份或运行 demo seed；测试租户和客户/坐席/主管账号用正常产品流程创建。新库不得配置模型供应商或模型端点；本包还显式关闭超时摘要任务，所以超时工单保留原文降级且不会触发模型。摘要成功生成/回填需另一个明确允许模型的隔离验收环境。
- 从同一个完整 Git SHA 取得不可变 digest。七个业务服务的对应关系必须固定：`app`、`cs-dispatcher`、`maintenance-worker`、`beat` 共用 backend digest；客户页 `frontend`、管理页 `frontend-admin`、坐席/主管页 `frontend-cs` 分别使用清单中的对应镜像；APISIX 配置也须来自同一 SHA。**正式发布的前端包带有生产跳转/WebSocket 域名，不能直接复用**：从同一 SHA 为客服验收重建前端包，将 `NEXT_PUBLIC_ADMIN_URL`、`NEXT_PUBLIC_CS_URL`、`NEXT_PUBLIC_WS_ORIGIN` 指向隔离域名，记录各自 digest 与源 SHA。管理前端的 API 地址固定为隔离网络内的 `http://apisix:9080`，不得配生产地址。当前正式镜像工作流没有客服测试域名参数，必须先由隔离构建流程产出这些包；不能靠运行时环境变量改掉已编译地址。PostgreSQL、Redis、PgBouncer 和 APISIX 基础设施镜像也须锁定到 digest。
- 按 [`compose.env.example`](./compose.env.example) 创建仓库外私有 `compose.env`（Linux 权限建议 `0600`），只供 `docker compose --env-file` 插值；其中的口令不会整份注入容器。另按 [`runtime.env.example`](./runtime.env.example) 创建仓库外 `runtime.env`，4c8g 层会把它注入后端服务，因此只允许 `ENV_MODE=cloud`、`LOG_FORMAT=json` 这类非秘密键。DB/Redis/JWT/API/网关凭据只由 Compose 插值显式传给需要它们的服务。预检拒绝两个文件相同、运行时文件出现未批准键、占位或重复凭据；错误信息不打印值。两文件路径都须与仓库外 profile 相符。`CS_ACCEPTANCE_EVAL_RUNS_DIR` 指向仓库外本批专用目录。
- 按 [`profile.example.json`](./profile.example.json) 在仓库外填写 schema v2 清单；旧 v1 缺管理端口和可用内存字段，会被拒绝。`host.availableMemoryMiB` 填启动前实测值，至少 512；admin loopback 端口默认为 4320，四个端口必须唯一。另按 [`acceptance-images.example.json`](./acceptance-images.example.json) 整理四个同源 SHA 镜像与基础设施 digest。预检要求两份文件互相吻合，并核对主机隔离、唯一 project/端口/数据库/Redis/运行时/队列命名空间，以及 `production=false`、无 seed、模型调用/付费模型/真实退款/外部回调关闭。清单不得放账号、口令、Cookie、token 或其他密钥。普通登录、数据和服务器 revision 仍按 `frontend/e2e/README.md` 中的 Playwright 验收 profile 提供。

## 生成同 SHA 镜像

首次构建使用明确的验收分支推送入口：把待验收提交推到 `cs-acceptance-build/<run_id>`，例如 `cs-acceptance-build/cs-e2e-demo-20261207`。工作流的 push 过滤器只匹配这个专用命名空间；main、普通 `codex/*` 候选分支和其他分支都不会启动它。每次构建先在 GitHub 仓库 Variables 配置非秘密变量 `CS_ACCEPTANCE_BUILD_CONFIG_JSON`，JSON 必须恰好包含 `run_id`、`customer_origin`、`admin_origin`、`agent_origin`、`gateway_ws_origin`、`apisix_image`、`postgres_image`、`redis_image` 和 `pgbouncer_image`，所有值都必须是字符串。`run_id` 必须和分支名最后一段完全一致；配置缺失、格式错误、字段缺失或多余、批次不匹配时，校验作业会在镜像仓库登录和构建之前失败。配置只允许公开域名和镜像 digest，不得放密码、token、Cookie 或其他凭据。

保留的 `workflow_dispatch` 表单要求手动填写同一组值，但校验器仍只接受 `cs-acceptance-build/<run_id>` ref，不能用它在 main 或普通候选分支构建。GitHub 官方说明手动入口需先让工作流文件存在于默认分支；所以首跑路径是专用分支 push，待工作流文件进入默认分支后才可使用表单入口。[GitHub Actions 触发事件说明](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#workflow_dispatch)。

构建前会校验 HTTPS/WSS origin、唯一主机名、基础设施 digest，并拒绝正式域名（含仓库当前生产变量配置和 `anyanyan.me`）。工作流没有 `main` push 或 `workflow_run` 触发；名称也与 `Publish production images` 不同，因此正式部署监听器不会把它当成生产镜像发布。

后续构建作业复用正式发布矩阵和四个 Dockerfile，读取原构建缓存，但只写入 `cs-acceptance-<run_id>-<run>-<attempt>-<component>-<sha7>` 专用 GHCR tag。客户页的 admin/坐席跳转地址和坐席页 WebSocket 地址从必填验收域名构建；backend、frontend、admin、cs 四镜像都从所选同一个 `GITHUB_SHA` 构建。构建使用本作业短期 `GITHUB_TOKEN` 的 `packages: write` 权限，不读取部署环境或仓库 secret。

成功后会在仓库受限的 Actions 制品中上传 `acceptance-images.json`，包含源 SHA、四个不可变 digest 引用、验收 tag、镜像压缩大小、构建域名、基础设施 digest 和生产域名排除清单。把该文件内容对应到仓库外的验收 profile，预检会要求 run ID、源 SHA、域名、digest、tag 和大小全部匹配。GHCR tag 使用独立验收命名，不覆盖正式 tag；验收结束后由维护者按精确 tag 清理。

本候选已准备专用镜像首跑入口、管理前端隔离服务与离线门禁。本轮没有触发 Actions、登录镜像仓库、构建或推送镜像，也没有部署。

## 部署顺序

1. 在目标主机上检出记录的精确 SHA；确认环境是专用空库和空卷，TLS 入口不指向生产。为每批设置唯一 `runId`，并令 Compose project/container 前缀为 `cs-acceptance-<runId>`。在仓库外准备相互独立的私有 `compose.env`、精简 `runtime.env`、不含密钥的 `profile.json` 和镜像清单。

2. 在仓库根目录设置本批值并定义固定 Compose 文件组合：

   ```sh
   set -eu
   RUN_ID=cs-e2e-20261207-a001
   PROJECT_NAME="cs-acceptance-${RUN_ID}"
   COMPOSE_ENV="/srv/cs-acceptance/${RUN_ID}/compose.env"
   PROFILE="/srv/cs-acceptance/${RUN_ID}/profile.json"
   compose() {
     docker compose --env-file "$COMPOSE_ENV" --project-name "$PROJECT_NAME" \
       -f docker-compose.yml \
       -f 部署/prod-4c8g/docker-compose.local.yml \
       -f 部署/prod-4c8g/docker-compose.4c8g.yml \
       -f 部署/prod-4c8g/docker-compose.release.yml \
       -f 部署/cs-acceptance/docker-compose.acceptance.yml "$@"
   }
   ```

   先运行无网络脚本，再让 Compose 只解析配置（不会启动服务）：

   ```sh
   python3 部署/cs-acceptance/preflight.py --repo . --profile "$PROFILE"
   compose config --quiet
   ```

   两项检查有一项失败就停止。`compose.env` 中的四个回环端口、镜像和外部路径须与 profile 相同，且 `RUNTIME_ENV_FILE` 指向独立的 `runtime.env`；后者不得放任何密码、令牌、镜像地址或部署元数据。`internal` 网络阻止容器访问外网；管理前端单独加入内部 `cs-acceptance-admin-edge` 网络，该网络只有管理前端和隔离 APISIX，管理前端无法直接访问 app、数据库、Redis 或其他服务。不要启用 `local-llm`、`observability`、`java-loop`、`development-tools` 等 profile。
3. 完成独立镜像拉取后，分步启动依赖和一次性迁移，再启动客服服务：

   ```sh
   compose pull postgres redis auth-redis redis-broker pgbouncer app apisix \
     frontend frontend-admin frontend-cs cs-dispatcher maintenance-worker beat db-migrate
   compose up -d --wait postgres redis auth-redis redis-broker pgbouncer
   compose up --no-build db-migrate
   compose up -d --no-build --wait app apisix frontend frontend-admin frontend-cs \
     cs-dispatcher maintenance-worker beat
   ```

   明确服务列表是启动范围；不要裸跑 `compose up`。应用、派单器与超时 worker 共用 backend digest；三个前端和后端必须取同一份镜像清单。管理前端只经独立内部网络访问 APISIX。所有 UI 容器和网关端口仅绑定服务器 loopback；Windows 验收端可用 SSH 本地转发到这些回环端口。若需要命名 HTTPS origin，TLS 入口只能绑定 Windows loopback 并沿用现有信任策略；不要绑定 Tailscale/公网网卡、开放公网应用端口或改 DNS/证书信任。本包不启动转发或 TLS 监听器。
4. 使用正常登录和正常业务页面/API 创建同租户三角色、转人工会话及其他合成业务数据。先按 [角色整页验收清单](./ROLE-PAGE-CHECKLIST.md) 执行，再运行 `frontend/e2e/README.md` 的真实浏览器场景。知识命中/RAG、任意模型生成不属于这个禁模型部署包；不得把静态/夹具回答写成线上知识验收。

## Windows 私网入口离线预检

[`windows-ingress.example.json`](./windows-ingress.example.json) 按 profile v2 的四个 origin 固定客户、管理、坐席和网关映射。Windows TLS 入口及 SSH 本地转发都必须只绑定 `127.0.0.1`；四条 SSH 转发的服务器目标也必须是 `127.0.0.1`，分别到 profile 中对应的 Compose 回环端口。示例使用不解析的 `.invalid` 主机名、本机临时端口和空证书字段，不是可直接连接的站点。

部署前可在 Windows 本机运行纯离线配置检查：

```powershell
python 部署/cs-acceptance/private_ingress_preflight.py `
  --repo . `
  --profile 部署/cs-acceptance/profile.example.json `
  --ingress 部署/cs-acceptance/windows-ingress.example.json
```

检查器逐项输出 `profile_v2`、`loopback_ssh_forward_plan`、`tls_certificate_chain`、`wss_live_probe` 和总结果。错误的绑定地址、额外转发、生产主机、主机/服务/端口错配会得到 `FAIL`。缺少证书、信任根或 OpenSSL 时为 `BLOCKED`。证书与信任文件必须放在仓库外；离线校验要求证书 SAN **恰好**覆盖 profile 的四个主机、没有通配符或其他 SAN，并由现有信任根按服务器用途及每个主机名验证通过。这里验证的是证书链文件，不会启动 TLS，也不检查监听端口可用性。

WSS 验收地址固定为网关主机的 `/ws/cs/agent`。真实验收须使用正常坐席登录流程发起浏览器 WebSocket 连接，记录 `101`、主机名及证书链校验结果；不得保存 ticket、Cookie、token 或帧内容。检查器只校验脱敏证据的字段格式，并将其标记为 `RECORDED_UNVERIFIED`，不会把填写的证据当成真实连接通过。现在证书字段和探针证据都为空，因此示例总体结果应为 `BLOCKED`。本工具不启动转发、TLS 监听器或网络探针，不改 DNS、信任设置，也不触碰现有 Tailscale HTTPS 入口。

## 管理端 Trace 核对边界

应出现：仅由本批合成客服流程产生的 Trace；客户页、坐席页、工单与管理 Trace 详情的 Trace ID 能对应；Trace 页可展示受权限保护的状态、时间和阶段/Span 信息。同租户 admin 只能读本租户数据，跨租户范围沿用现有 `super_admin` 规则。管理端与客户、坐席、后端镜像须来自同一 SHA。Trace 详情可能包含输入/输出，因此只使用合成会话和合成标识。

不应出现：生产 Trace、真实客户或订单信息、Cookie、token、API key、密码、生产域名，或管理前端直接访问数据库/Redis/其他服务的通路。发现越租户数据或敏感值时停止验收并保留脱敏证据。

## 关闭与回退

开始前保存本批 digest 清单、隔离 DB 快照和 profile；回退时在同一 project/卷上恢复上一组 backend、frontend、admin、cs digest，并按数据库兼容规则恢复快照。若仅管理页故障，可先对精确 project 执行 `compose stop frontend-admin`，客户/坐席流仍保持 loopback 隔离；恢复时再使用同 SHA 的 admin 镜像并重新做整页核对。关闭只使用 `docker compose ... stop`；确认本批验收与证据都归档且无人使用后，才可对**精确 project**执行不带 `-v` 的 `down`。严禁连生产资源、`down -v`、宽泛 prune、导入生产数据或把隔离域名切成生产域名。

## 交付边界

离线预检只验证提交的声明和 Compose 覆盖文件结构，不能独立证明服务器真的隔离。生产等价/业务验收仍需服务器只读核实实际六项 revision、容器 project/网络/卷、角色租户和 Trace/工单关联。当前未连接目标服务器；部署、三角色闭环、WebSocket、通知、退款审核写入、TLS/手机软键盘和真实 RAG 均为 **UNVERIFIED**。
