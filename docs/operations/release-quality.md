# 质量门禁与发布前检查

> 面向本机直接部署和未来正式上线。开发中的文档变更与真实生产可用性是两回事；本规范**不强制灰度或影子双跑**，但安全、授权、数据和副作用 P0 未关闭时不能宣称生产就绪。

## 1. 必选检查随变更范围增长

| 门禁 | 适用 | 最小证明 |
| --- | --- | --- |
| T0 | 纯文档、脚本格式、静态声明 | 文档链接/路径存在、Lint/类型或声明校验，git diff 与敏感信息检查 |
| T1 | 局部 Bug / 非公共模块 | 定向单元测试 + 原缺陷复现 + 关键失败分支 |
| T2 | 鉴权、租户、公共契约、Router、Tool、SSE、状态机、目录移动 | API/Graph/Skill/DB/客户端关联测试、越权/并发/重试/降级契约 |
| T3 | 发布级改动、业务数据升级、外部 Provider 切换 | 隔离真实集成、端到端、迁移、告警与恢复演练，发布清单完整 |

以 [testing-guide](../development/testing-guide.md) 为准，不因测试数量大每次都全量跑。测试资产基线审计已归档（2026-10-20，Git 历史可检索 `docs/tasks/test-asset-governance/AUDIT.md`）；用例级硬超时以根目录 pytest.ini 配置为准。

## 2. 门禁范围

1. **代码**：语法/类型/Lint，禁绕过已存在的 registry/runtime/schema 和权限；修改的路径无明显死引用。
2. **安全**：服务端认证、RBAC、资源级 IDOR、租户隔离、SQL 只读与参数化；写操作审批/确认/幂等/UNKNOWN 处理。
3. **业务**：成功、业务失败、部分结果、Provider 超时、用户硬依赖、空数据、失败重试与回退不能导致假成功。
4. **API/前端**：REST、SSE、WS 错误和终态一致；多客户端变更覆盖相应调用方；桌面/移动按受影响面验收。
5. **数据库/队列**：迁移目标库、写入版本 CAS、备份/恢复、Worker 投递和重复消费语义；禁止在共享库上跑破坏性测试。
6. **模型/数据**：Prompt 版本、成本/token 归因、引用证据、用户数据泄漏检查；工具/Provider 降级要可解释。
7. **观测/运维**：健康和就绪、Trace/指标/日志、仪表盘/告警可用、成本和业务失败可定位；密钥只走受控配置。
8. **交付**：实际执行命令、结果统计、环境、耗时、未覆盖范围、已知 WARN/BLOCKED、回滚办法、提交与 PR。

CI 只算本次真正执行的工作流结果；条件 SKIP 不能叫“全链路通过”。原有仓库 workflow 如缺 Python/TypeScript 定向检查，应单独排期加入而非文档中假称已有。依赖缓存与浏览器隔离遵循 [commands](commands.md)；不为一次文档更改重新下载 Chrome/Docker 镜像。

### 本机 Docker 验收版本闸门（不启动服务）

在共享 Compose 验收时段内，先从仓库根把目标版本与已运行容器对账。下例为 PowerShell；`HEAD` 必须是该轮要验的候选提交，不能用当前容器版本反填通过。

```powershell
$expected = git rev-parse HEAD
python scripts/local_acceptance_preflight.py --project agent --revision $expected
# 兼容拓扑；若 MCP 有独立版本，可追加 --expect mcp-service=<SHA>。
python scripts/local_acceptance_preflight.py --project agent --revision $expected --mcp compat
# 分域拓扑用 --mcp domains；会检查 mcp-knowledge、mcp-data、mcp-results 三项。
```

- 默认检查 `app`、`frontend`、`frontend-admin`。如本次验收涉及其他服务，使用 `--expect 服务=SHA` 将其加入，例如 `rag-service`；同一参数也能覆盖某个服务的默认预期版本。建议传完整 SHA；兼容旧镜像至少 7 位的 revision 标记。
- 仅访问本机 Unix Socket 或 Windows 命名管道的 Docker，按 Compose 标签定位服务；只读取运行状态、健康、选定 OCI 标签和运行镜像 ID，不读取容器环境变量、凭据、日志、卷或数据库。失败退出码为 1（参数错误 2）。即使健康，缺标签、混版、镜像不可回退、镜像标脏或运行实例不唯一均不得进入新版验收。
- JSON 中 `container_image_id` 是运行记录，`rollback_image_id` 仅在本机可以按该不可变 ID 查到镜像时给出。如果版本只来自遗留容器标签，会显式标成 `container-label-only`，不能证明本机还保有旧镜像。如果准备切换，另外保存可重新获取的仓库 digest（或有授权的离线制品）和对应 Compose 配置；镜像可回退不等于数据库可回退。
- 要构建候选时，从已提交的目标工作树复用现有发布工作流中的构建入口和 OCI revision 约定，按受影响服务单独构建及打唯一 SHA 标签，不覆盖现用标签，不为此重建整栈。未提交页面修复不能以干净 `HEAD` 的 SHA 冒充正式制品。保留旧镜像与配置，验证候选/回退镜像身份后，再按授权的单槽切换流程操作并重跑此闸门。
- 报告是取证时点的快照；它不运行浏览器、Provider、RAG、SQL、迁移或 Trace 对账，不能替代产品 E2E 或正式部署门禁。

## 3. 合并与发布

1. 对照 `main` 最新 SHA、工作树状态和本 PR 变更范围；风险项按 T0–T3 补全。
2. 文档与实际代码/Schema 同步；所需的评审、CI 状态完成后正常合并，不强行绕过受保护分支。
3. 正式发布必须从干净且已提交的工作树构建；`scripts/release.sh` 先用 `docker compose build --print` 解析目标服务的镜像标签，构建后直接检查这些镜像的身份，再启动服务，避免通过旧容器反查旧镜像。运行发布脚本的 Docker Compose 需支持 `build --print`，不支持时会在启动服务前拒绝发布。Release Gate 0 校验运行容器的 commit 与发布 commit 匹配、构建时间已知且 `dirty=false`。本地直接发布可不做灰度/影子双跑；但必须确认依赖就绪、数据库兼容、关键用户路径和回滚方式。
4. 上线后检查错误率、关键流程状态、Tool/Provider 降级、数据库连接和 AI 成本；发现重大异常立刻停止发布/回滚。
5. P0 风险未闭环、没有真实 Provider 凭据或 E2E 未执行，要如实标注 `BLOCKED` / `NOT VERIFIED`；不能给总项目打“生产 READY”。

### GitHub Actions 生产发布

本仓库新增两段式发布流水线：

1. PR 检查通过后仍需合入 `main`；只有合入的变更触及应用或部署文件时，`.github/workflows/publish-images.yml` 才构建后端和三个前端、推送到 GHCR，并保存带四个镜像 digest 的 `production-image-digests` Artifact（保留 90 天）。纯文档变更不发镜像。
2. 镜像发布成功后，`.github/workflows/deploy-production.yml` 自动验证源码 SHA、Artifact 和四个 digest，再进入 `production` Environment 等待审批；审批通过后再次确认 `main` 仍指向这次镜像的 SHA，避免较早的发布排在后面覆盖新版本。该工作流也保留手动入口，用于重新部署或回滚到此前成功发布的 run ID。
3. 部署 job 必须由生产主机上的专用 Linux x64 self-hosted runner 执行。它强制设置 `COMPOSE_PROFILES=mcp-domains`，拉取并检查三个域服务的镜像身份，在切换服务前由预检确认 `.env.production` 可读写、同样启用了该 profile、配置了项目本地 OAuth 和三个域 resource URL，以及至少一个精确 Host 且不含通配符的 `MCP_EGRESS_ALLOWLIST`。若 `MCP_OAUTH_CLIENT_SECRET` 为空，预检会在该受保护环境文件中生成一次随机值并设为 0600；密钥不进入日志或 Release Gate。预检还用生产数据库和当前 `SECRETS_ENCRYPTION_KEY` 检查供应商密文能否解开；4C8G 资源峰值和宿主余量须先有实测记录。随后调用 `scripts/release.sh --skip-build`，从已拉取的后端镜像运行 Tool 契约检查并执行数据库迁移，再校验迁移状态。脚本先更新非网关服务并等待目标 MCP 容器逐个健康，再更新 APISIX 路由；目标容器缺失、不健康或等待超时会在网关切换前中止，并保留旧入口。应用健康后，Gate 13 在明确的过渡模式下允许旧 `mcp-service` 与三个目标域暂时共存，但只检查三个目标域；Gate 通过后脚本停止旧拓扑并再次要求运行中的 MCP 服务恰好为 knowledge/data/results。若最终拓扑不对，发布失败并尝试恢复兼容服务。镜像按 digest 固定，不使用可变 `latest`。
4. Release Gate 10 检查 Celery worker 在线且正在消费 `agent` 队列；Gate 11 检查当前主问答角色可用，并且 24 小时内有真实模型调用探测成功；Gate 12 检查应用指标及 Prometheus 至少一个活跃目标；Gate 13 枚举正在运行的 MCP 服务，经 APISIX 检查 Agent Platform 本地 OAuth 授权服务元数据、端点、PKCE S256 和 resource 支持，再检查各 MCP 入口的 OAuth 资源元数据与生产配置中的资源/issuer 完全匹配，并确认未认证的 `tools/list` 请求得到指向该元数据的 401 challenge。Gate 13 还发送随机无效 Bearer 值，要求由项目本地 introspection 端点返回 inactive 并让 MCP 入口返回 401；授权服务不可用产生的 503 会阻止发布。该 Gate 不调用业务工具、不发送平台 API Key、真实用户令牌或长期令牌；真实用户/租户授权仍由本地 OAuth 流程测试和专用生产测试账号验收覆盖。正式验收还要从真实 MCP 客户端网络打开 canonical issuer，跑通登录、用户同意、授权码回跳和撤销；服务器内部 Gate 通过不证明公网 DNS、TLS 和浏览器跳转正常。生产部署脚本仅把公开 URL 配置注入 Release Gate，不读取或输出 OAuth 客户端密钥。4C8G 默认不启动本机 Prometheus，需要在生产环境文件中配置服务器可访问的 `PROMETHEUS_URL`。Prometheus 可选使用独立 `PROMETHEUS_BEARER_TOKEN`，令牌只允许经 HTTPS 发送；Release Gate 不会把平台 `API_KEY` 转发给 Prometheus。健康状态缓存、容器存活或 HTTP 200 单独都不足以证明模型和观测链路可用。

首次启用前，仓库管理员需要配置：

| 位置 | 必填项 | 用途 |
| --- | --- | --- |
| GitHub Actions Environment `production` | Secret `RELEASE_PASSWORD`；启用指定审批人/保护规则，并只允许 `main` 部署 | 填写生产 `e2e_domain` 与 `e2e_tenantb` 验收账号当前共用的密码；发布质量门禁用它们做登录和跨租户检查 |
| GitHub Actions Environment 或 Repository Variables | `PRODUCTION_RELEASES_DIR`、`PRODUCTION_ENV_FILE`、`PRODUCTION_EVAL_RUNS_HOST_DIR`、`PRODUCTION_PG_BACKUP_HOST_DIR` | 覆盖默认生产路径；默认值见工作流 |
| Repository Variables（按需） | `PRODUCTION_ADMIN_URL`、`PRODUCTION_CS_URL`、`PRODUCTION_CS_WS_ORIGIN` | 构建前端时设置正式站点地址；未配置时使用当前 `anyanyan.me` 域名 |
| `main` 分支保护规则 | 要求 PR 合并和所需 CI 状态通过，禁止绕过保护直接推送 | 保证只有通过仓库 PR 门禁的 main 提交触发生产流水线 |
| 生产主机 | Actions Runner `v2.327.1+`；专用 runner 标签 `agent-production-deploy`；Docker CLI/Compose、GHCR 出网；runner 账号可读生产 env 文件、写 env 文件目录和版本目录、访问 Docker daemon 和应用数据目录 | 当前 Action 使用 Node 24；迁移检查和健康检查都访问本机服务，因此 runner 必须与生产 Docker 主机同机 |

runner 拥有 Docker daemon 权限，等同于生产主机高权限账号；应使用专用账号和 runner group，只允许这个仓库和受保护的部署工作流使用，不复用通用 CI runner。不要把管理员 SSH 私钥或生产环境文件复制到 GitHub Secrets。工作流不会创建生产数据目录或修改目录属主；主机路径、目录属主和 `.env.production` 需由管理员按现有备份与数据盘规则预先准备。预检拒绝符号链接配置文件；首次生成 MCP 服务密钥时，脚本会在同目录创建临时文件并原子替换 `.env.production`，因此专用 runner 必须能写入环境文件所在目录。生成后以及后续每次部署都会确保文件权限为 `0600`，已有密钥保持不变。

部署完成后的回滚方式是手动运行部署工作流并选择此前成功的镜像发布 run ID。Artifact 仅保留 90 天，过期后需重新发布对应源码。应用镜像可回退不代表数据库结构一定兼容；迁移采用前向兼容与独立恢复流程，禁止把旧容器启动成功当成数据库回滚完成。该流水线不承诺零停机，首次真实发布前仍需单独做生产验收和恢复演练。
