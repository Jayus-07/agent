# MCP 隔离验收前置包

## 当前状态

这是给 mcp-admin-ux-acceptance 候选快照准备的隔离验收配置。除静态准备外，已单独启动并停止本机 Keycloak 隔离阶段；容器内经专用 CA 的 HTTPS OIDC discovery 曾成功一次。没有启动 API、MCP、APISIX、管理端或隔离数据库，没有完成浏览器授权、introspection 或 Trace 验收。生产 IdP 主机仍是 `idp.example.invalid` 占位值；`readiness.json` 中生产与本机完成证据都仍为 false，当前没有任何完整验收通过。共享 `agent` 栈仍有 13 个容器运行；本任务当前没有运行容器，测试 Keycloak 数据卷保留。

本配置只覆盖一条最窄的真实路径：平台管理端 → APISIX → 知识域 MCP → `list_documents` → PostgreSQL 文档目录。这个工具只读目录，不调用模型，也不需要启动 RAG 检索服务。

## 文件与边界

前一次启动前核查发现：当前 Windows 将 `mcp-idp.localhost` 解析为非回环地址，已从候选配置中移除。浏览器和 OAuth 客户端使用唯一 issuer `https://127.0.0.1:18543/realms/mcp-acceptance`；容器内 discovery 与 introspection 使用 Docker 私有网络服务名 `https://local-idp:18543`，但 discovery 必须仍公布前述唯一 issuer 和回环 endpoint。Keycloak 只启用 HTTPS，证书 SAN 必须同时包含 `IP:127.0.0.1` 与 `DNS:local-idp`；Keycloak、MCP 和启动门禁只读挂载仓库外的专用 CA/证书目录。隔离容器内经该 CA 的 HTTPS discovery 已通过一次；宿主浏览器的 CA 信任、浏览器到回环端口的完整 TLS 握手和 OAuth 流程仍未验收。浏览器回调和 MCP Inspector 必须统一用 `127.0.0.1`，不能改回 `localhost`。

| 文件 | 用途 |
| --- | --- |
| `compose.yaml` | 独立的 PostgreSQL、双 Redis、迁移/种子任务、API、知识域 MCP、APISIX、管理端和出口代理。项目名固定为 `agent-mcp-acceptance`。 |
| compose.local-idp.yaml | 仅供本机合成 OAuth 验收叠加的配置；Keycloak、APISIX 本机租户配置和独立启动门禁都留在隔离网络。 |
| keycloak/mcp-acceptance-realm.json | Keycloak 测试 realm：授权码 + PKCE 客户端、MCP introspection 客户端、mcp:knowledge scope 和所需 claims；不含用户或固定口令。 |
| local_idp_config.py | 从仓库主 APISIX 配置生成副本，只把登录、注册、验证码三个匿名入口的可信租户改为合成租户。 |
| local-idp-check.vars | 仅供本机 profile 的 docker compose config --quiet 静态解析；值是占位符，禁止用于启动。 |
| `egress-probe-compose.yaml` | 单独运行的最小受限探针阶段；只有无网络预检、Squid 代理和无凭据探针，不包含数据库、API 或 MCP。 |
| preflight.py | 静态检查、生产 IdP 探针门禁、本机 IdP 静态/发现门禁，以及分别独立的本机和生产完成门禁；不读取环境文件或显示密钥。 |
| `egress_probe.py`、`egress-probe-result.json` | 探针只发送 CONNECT 请求行；默认报告是 `passed=false`，实际结果必须由本地隔离探针产生。 |
| `readiness.json` | 分开记录启动前证据、探针报告和最终验收证据；当前所有证据均为 `false`。 |
| `idp-allowlist.txt`、`squid.conf` | 只允许出口代理通过 HTTPS CONNECT 访问逐项列出的 IdP 主机，其余目标拒绝。占位主机不可用于启动。 |
| `seed-documents.sql` | 仅向隔离数据库加入两租户部门和各一条合成文档目录记录，不导入真实文档或正文。 |
| `compose-check.vars` | 只供 `docker compose config --quiet` 解析配置的假值文件；禁止拿它启动容器。 |

生产 IdP 验收配置中的 API/MCP 只接内部网络；只有出口代理同时接内部网络和独立外联网络。叠加本机 IdP profile 后，外联网络也被标成内部网络，容器没有互联网出口。PostgreSQL、两个 Redis 和 Keycloak 各自使用本 Compose 项目命名卷。宿主机只开放回环端口：19080（管理端）、19090（APISIX）和本机 profile 的 18543（Keycloak）；API、MCP、数据库和 Redis 不映射宿主机端口。应用显式关闭主模型启动预热。

主验收 Compose 仍是 11 个服务，其中 `preflight-app`、`db-migrate`、`seed-synthetic-data` 是完成后退出的一次性任务；正常验收时常驻的是 8 个服务。探针另用独立 Compose 项目，最多启动预检、代理和探针三个容器，不启动数据库或应用。API、MCP 和代理都依赖主验收启动门禁；API/MCP 只接内网，只有 Squid 代理接外联网。没有启动会加载检索模型的 RAG 服务、Worker、Kafka、旅游或客服服务。

## 获批生产 IdP 的启动与验收完成门禁

门禁分三步，前两步控制“能否启动”，第三步控制“验收是否完成”：

1. **探针前置条件**：`prestart.evidence` 必须逐项确认获批 IdP/客户端、平台管理员和 MCP 测试身份、租户/scope 负向身份，以及精确主机白名单已经审核。缺任何一项，探针 Compose 的无网络 `preflight-probe` 都会拒绝，代理和探针不会启动。
2. **API/MCP 启动条件**：先单独跑出口探针。它只检查白名单 IdP 的 HTTPS CONNECT 是否成功、未列入白名单的 HTTPS 是否返回 403、普通 HTTP 是否返回 403；不发送令牌或 TLS/HTTP 业务数据。人工核对报告后，才把报告 SHA-256 和候选源码指纹写入 `readiness.json` 的 `prestart.egress_probe`。主 Compose 的 `preflight-app` 会重新核对报告、源码指纹、批准主机和身份证据。缺任何一项，数据库、API、MCP 和网关都不会启动。
3. **验收完成条件**：只有真实隔离运行后，才可在 `acceptance` 中记录模型供应商出站阻断、同一 Trace ID 在持久化库读回、管理端同 ID 展示三项证据并标记完成。`--completion-check` 只检查证据，不会替人填写。Trace 证据不再阻止第一轮启动，也绝不能提前标成通过。

前置代理探针证明的是代理白名单/默认拒绝行为，**不等于**完整 API/MCP 运行期间的模型供应商出站阻断；后者仍必须在第三步以真实隔离环境证据确认。API/MCP 启动前没有通过探针，禁止启动它们。

API 与 MCP 共用同一后端镜像标签；管理端使用同一指纹的独立镜像标签。标签里的 SHA-256 来自基线 HEAD、镜像/网关输入的已跟踪差异、未跟踪源码文件、主验收与探针两份 Compose、门禁/探针代码、定向测试及代理/白名单/种子配置。后端镜像还记录基线 commit 与 `dirty=true`。`readiness.json` 是运行证据状态，不参与源码指纹；仅更改运行证据不应导致源码版本变化。**当前未构建这些镜像**，标签只是可复现构建的版本标识。

## 本机合成 IdP 阶段（独立于生产验收）

源码核对确认：MCP 资源服务器只要求标准 OAuth issuer、RFC 7662 introspection、正确的 iss / aud / scope / sub / tenant_id，并不要求某个企业 IdP 专有协议。当前代码在 `ENVIRONMENT=acceptance` 下允许 MCP 本地入口使用回环 HTTP；staging/production 强制 HTTPS。本机测试 IdP 本身仍只启用 HTTPS，并只接受从隔离容器网络访问；这不改变生产 HTTPS 规则，也不接触生产 IdP。

本机 profile 使用官方 Keycloak 26.8.2 的标准 OIDC 授权码流程 + PKCE。测试 realm 中的 MCP 工具客户端没有密码，introspection 用单独的保密客户端；配置同时把 introspection 客户端和 MCP 资源 URI 加入 aud。这是新版 Keycloak 要求的正确做法，没有关闭 audience 校验。Keycloak 的 realm 导入只创建协议配置，不预置用户或用户密码。测试身份需要后续在隔离 Keycloak 中正常创建，并给用户设置 tenant_id=mcp-acceptance-tenant、dept=general；MCP 用户名和密码不写入仓库。

管理端登录与 MCP IdP 是两条正常链路：管理端测试管理员通过项目注册接口和验证码在隔离数据库中创建为普通用户，再在隔离 API 容器中用 bootstrap_super_admin.py --tenant mcp-acceptance-tenant --username 后接合成测试账号 提权，随后从管理端登录页正常登录。APISIX 副本只把认证、注册和验证码三个匿名路由的可信租户头改成 mcp-acceptance-tenant，不会接受浏览器伪造身份头。该流程没有在本轮执行。

本机 profile 有两道门：无网络的 `local-idp-config` 先核对候选指纹、realm、TLS 文件和 SAN、精确 APISIX 差异，以及 Compose 实际传给 MCP 的 issuer、introspection 地址、资源地址、audience 和客户端 ID；任一值不完全等于本机隔离配置就拒绝继续。随后 `local-idp-ready` 只用专用 CA 从内部网络读取 Keycloak 的 OIDC discovery，并检查它仍公布唯一回环 issuer 与端点；请求不使用环境代理且不跟随重定向。`--local-completion-check` 只检查合成账号、网关读取、Trace 入库读回、管理端同 ID 展示四项本机证据。它不会把这些证据写成生产 OAuth、生产 IdP 出口或 `search_knowledge` 检索已通过。

隔离 Keycloak 已实际启动并停止，容器内专用 CA 校验、服务名访问和 OIDC discovery 成功一次；首次 90 秒 readiness 等待曾超时，之后在 Keycloak 完全就绪时重跑通过。浏览器授权码登录、实际 RFC 7662 响应声明、平台合成管理员登录、API/MCP/APISIX/数据库和 Trace 仍没有运行验证。后续只在独占隔离环境、资源充足且本机端口空闲时启动；不要用下方静态假值文件启动服务。

## 静态检查

以下步骤只生成本机 APISIX 配置副本、核对配置并解析 Compose，不启动服务。Compose 解析只能使用仓库内的假值文件，并必须保留 config --quiet：

```powershell
D:/Python/python.exe docs/tasks/mcp-admin-ux-acceptance/acceptance/local_idp_config.py
D:/Python/python.exe docs/tasks/mcp-admin-ux-acceptance/acceptance/preflight.py --local-profile-check
$env:COMPOSE_DISABLE_ENV_FILE = '1'
docker compose --project-name agent-mcp-acceptance `
  --profile acceptance `
  --file docs/tasks/mcp-admin-ux-acceptance/acceptance/compose.yaml `
  --env-file docs/tasks/mcp-admin-ux-acceptance/acceptance/compose-check.vars `
  config --quiet
docker compose --project-name agent-mcp-egress-probe `
  --file docs/tasks/mcp-admin-ux-acceptance/acceptance/egress-probe-compose.yaml `
  --env-file docs/tasks/mcp-admin-ux-acceptance/acceptance/compose-check.vars `
  config --quiet
docker compose --project-name agent-mcp-acceptance `
  --profile acceptance --profile local-idp `
  --file docs/tasks/mcp-admin-ux-acceptance/acceptance/compose.yaml `
  --file docs/tasks/mcp-admin-ux-acceptance/acceptance/compose.local-idp.yaml `
  --env-file docs/tasks/mcp-admin-ux-acceptance/acceptance/local-idp-check.vars `
  config --quiet
```

静态脚本不读取 .env、凭据或 Docker 状态；会显示基线 HEAD、候选源码指纹和仍缺的运行证据。最后两条 Compose 命令只验证语法和变量引用。compose-check.vars 与 local-idp-check.vars 都是假的配置值，绝不能对它们使用 up、run 或 build。

以后真正运行前，必须由项目管理员在仓库外的隔离环境变量文件中提供这些变量名对应的配置：`MCP_ACCEPTANCE_BASE_HEAD`、`MCP_ACCEPTANCE_BUILD_TIME`、`MCP_ACCEPTANCE_SOURCE_SHA256`、`MCP_ACCEPTANCE_IDP_ISSUER_URL`、`MCP_ACCEPTANCE_IDP_INTROSPECTION_URL`、`MCP_ACCEPTANCE_MCP_RESOURCE_URL`、`MCP_ACCEPTANCE_IDP_CLIENT_ID`、`MCP_ACCEPTANCE_IDP_AUDIENCE`；凭据变量为 `MCP_ACCEPTANCE_POSTGRES_PASSWORD`、`MCP_ACCEPTANCE_READONLY_PASSWORD`、`MCP_ACCEPTANCE_CACHE_REDIS_PASSWORD`、`MCP_ACCEPTANCE_AUTH_REDIS_PASSWORD`、`MCP_ACCEPTANCE_JWT_SECRET`、`MCP_ACCEPTANCE_API_KEY`、`MCP_ACCEPTANCE_IDP_CLIENT_SECRET`。不得把密钥写进仓库、命令行、截图或聊天；Redis URL 内嵌的密码应使用 URL 安全字符（例如十六进制随机值）。探针阶段单独使用只含候选 SHA、获批 IdP issuer/introspection URL 的仓库外变量文件，不需要应用、数据库或客户端密钥。当前 `readiness.json` 中的前置证据和完成证据全为 `false`；不能将静态配置或手写占位值算作运行结果。

完成探针后应人工检查 `egress-probe-result.json`，再把报告中对应的 `passed`、`source_sha256` 和报告文件 SHA-256 记录到 `readiness.json`。随后在普通 shell 环境中提供非秘密的候选 SHA、issuer 和 introspection URL，运行 `preflight.py --startup-check`；只有通过后，且仓库外的隔离变量文件齐全，才可以运行 `preflight.py --start`。最终运行后人工对账 Trace 和出站证据，再用 `preflight.py --completion-check` 验收。任何一步都不会自动把最终证据置为真。

探针实际运行时，只在专用隔离主机上用仓库外的 **非秘密** 文件（候选 SHA、issuer 和 introspection URL）执行下面的阶段；这会启动 3 个轻量探针容器，不会启动 API/MCP、数据库或模型：

```powershell
$env:COMPOSE_DISABLE_ENV_FILE = '1'
docker compose --project-name agent-mcp-egress-probe `
  --file docs/tasks/mcp-admin-ux-acceptance/acceptance/egress-probe-compose.yaml `
  --env-file <仓库外的探针变量文件> `
  up --abort-on-container-exit --exit-code-from egress-probe egress-probe
docker compose --project-name agent-mcp-egress-probe `
  --file docs/tasks/mcp-admin-ux-acceptance/acceptance/egress-probe-compose.yaml `
  down
Get-FileHash docs/tasks/mcp-admin-ux-acceptance/acceptance/egress-probe-result.json -Algorithm SHA256
```

`down` 不带 `-v`，探针没有数据库卷；报告文件留在候选目录供人工核验。探针前置证据未确认时，第一条命令会在无网预检阶段退出，不会启动代理或出站连接。

本配置不复制或合并另一工作树里的平台 OAuth 授权服务器候选。当前候选新增的是独立的 Keycloak 合成测试配置，供真实标准授权码和 RFC 7662 introspection 本机验收使用；它不能替代企业生产 IdP，也不能作为生产身份源。管理端继续使用项目自己的本地账号体系和既有管理员提权流程。本机 Keycloak、授权码登录和真实网关调用尚未启动验证，MCP OAuth 单测或 Compose 静态解析都不能代替它们。

## 获准启动后的浏览器验收步骤

以下是尚未执行的复验步骤。生产 IdP 路径必须等获批 IdP 与专用身份就绪；本机合成身份路径只验证当前候选的真实本机网关和 Trace，不代表正式 IdP 或检索链路已通过。

### 本机合成身份流程

1. 在独占隔离环境准备仓库外变量文件，使用真实随机的本机测试密钥；绝不能用 local-idp-check.vars。生成 APISIX 本机副本后，使用 compose.yaml 与 compose.local-idp.yaml、acceptance 和 local-idp 两个 profile 启动同一候选 API/Admin/MCP、隔离数据库和 Keycloak。所有服务只在项目 internal network 通信，Keycloak 发布端口绑定 127.0.0.1。
2. 在本机 Keycloak 管理页正常创建一个合成 MCP 用户，设置 tenant_id=mcp-acceptance-tenant、dept=general，并设置只用于隔离环境的密码；realm 文件没有预置该用户或密码。
3. 通过项目注册接口的验证码流程创建一个隔离平台用户，再在 API 容器中执行 bootstrap_super_admin.py，把该普通用户提升为本机 super_admin。之后从管理端登录页输入该测试账号正常登录，不使用伪造用户头或本地模拟登录。
4. 在已单独信任本机专用 CA 的临时浏览器配置中打开 `http://127.0.0.1:6274`，再用支持 OAuth 授权码 + PKCE 的 MCP 客户端连接 `http://127.0.0.1:19090/mcp/domains/knowledge`，使用预注册客户端 `mcp-acceptance-inspector`。登录 issuer 固定为 `https://127.0.0.1:18543/realms/mcp-acceptance`；授权 `mcp:knowledge` 后调用 `list_documents`，不复制或手动注入访问令牌。不要把 CA 加入 Windows 全局信任存储。
5. 按下方 Trace 对账步骤，以响应的 Trace ID 对齐 MCP 审计、TraceWriter 写入后的数据库行和管理端 Trace 详情。记录后只在 readiness.json 的 local_idp.runtime_acceptance 中填写实际证据，并运行 preflight.py --local-completion-check。不要因此修改 production prestart 或 acceptance 的证据。

本机检查对象是低风险的只读 list_documents 路径。search_knowledge 需要真实 RAG 检索数据/索引及其依赖，本机配置不会验证该工具是否命中。

### 正常路径

1. 用正式批准的管理员测试身份登录 `http://127.0.0.1:19080`；确认页面通过 APISIX 访问候选 API。不得用浏览器本地模拟登录或伪造身份头。
2. 使用获批的 MCP 客户端对 `http://127.0.0.1:19090/mcp/domains/knowledge` 完成 OAuth 授权。先调用 `tools/list`，再按返回 Schema 调用 `list_documents`，参数用 `keyword="MCP"`、`page=1`、`page_size=20`。
3. 正向测试身份必须是有效用户，带正确 issuer、audience、`mcp:knowledge` scope、租户 `mcp-acceptance-tenant` 和部门 `general`。结果应只含该租户的一条合成目录记录，最多 20 条；不应返回 `file_path`、文档正文或另一租户的记录。
4. 从该次 HTTP 响应头记下 `X-Trace-ID`。核对知识域 MCP 的 `[MCP-Audit-Tool]` / `[MCP-Audit-HTTP]` 日志使用同一 ID；随后在浏览器打开管理端 `/observability/traces/{trace_id}`，确认页面能查到相同 Trace、工具调用 Span、终态和错误码字段，且默认不显示凭据、参数或原始日志。
5. TraceWriter 是异步写入；稍等后在隔离 PostgreSQL 中按同一 ID 查元数据，不读取整段 JSON：

   ```sql
   SELECT trace_id, status, created_at
   FROM trace_store
   WHERE trace_id = '<响应头中的 X-Trace-ID>';
   ```

   结果应恰好匹配该 ID。管理端页面、响应头、MCP 工具审计和数据库至少要能对上同一个调用；只在访问日志看到请求不等于 Trace 已持久化。

### 预期拒绝与业务失败

- **缺少 `mcp:knowledge` scope：**OAuth 资源服务器拒绝请求，不能返回文档；记录授权拒绝。按当前中间件层级观察是否生成执行 Trace，不把“鉴权前拒绝没有工具 Span”判成 Trace 漏记。不得为通过测试临时放宽 scope。
- **scope 正确但身份缺少租户/有效部门：**`list_documents` 应返回受控的 `permission_denied` 工具错误，不返回文档；如生成执行 Trace，响应头、审计与数据库 ID 必须相同，Trace 状态应为拒绝/错误而不是成功。
- **另一租户的有效身份：**调用应只看到 `mcp-acceptance-doc-002`，不能看到主租户的 `mcp-acceptance-doc-001`；这证明查询按租户过滤，而不是因为没有对照数据才“看起来隔离”。
- **分页参数 `page_size=21`：**工具 Schema/服务端分页校验应拒绝并给出 `invalid_arguments` 或等价参数校验错误，不能返回超出上限的数据。保存响应、Trace 与日志的脱敏证据。

### 降级边界

`list_documents` 只读 PostgreSQL 目录，没有模型、向量检索或可返回“部分内容”的可选阶段，因此此工具的成功路径**不适用部分结果降级**。PostgreSQL 或 OAuth introspection 不可用时应明确失败且不泄露数据；不要把错误伪装成空列表或成功降级。无需为本轮验收故意停止依赖服务。

## 尚缺的真实前置

- **生产 OAuth**：获批 IdP 的 issuer、introspection 地址、MCP 专用客户端、audience 和正式测试身份仍未提供；本机 Keycloak 不能替代生产 IdP。
- **同版本制品**：已使用固定 digest 的 Keycloak 镜像完成隔离 discovery 试跑；API/MCP/Admin 尚未构建或运行。以后要在独占隔离环境构建同一候选快照。
- **生产网络**：获批 IdP HTTPS 出口白名单及运行期间模型供应商出站阻断还没有实际观察。生产探针和最终门禁仍保持 false。
- **本机合成 OAuth**：realm 配置已随隔离 Keycloak 启动，但其账户/客户端状态未通过端到端登录确认；授权码 + PKCE、实际 introspection claims、平台合成管理员正常登录尚未运行。
- **真实 Trace**：没有执行 API/MCP 网关调用、TraceWriter PostgreSQL 落库读回或管理端同 ID 查看；本机和生产的 Trace 完成证据都保持 false。
- **原始检索链路**：本机阶段只打算先验收确定性的 list_documents；原 search_knowledge 的真实检索命中仍需要另行准备 RAG 索引/数据与正式 OAuth/权限身份。

## 本机 IdP 地址与 TLS 要求

- 浏览器 issuer、授权码流程和回调配置使用明确 IPv4 回环地址；MCP 容器通过 `local-idp` Compose 服务名访问 HTTPS introspection。issuer 始终是 `127.0.0.1`，内部服务名只作为网络访问目标，不会成为第二个 issuer。
- 本机 OIDC discovery 从内部服务地址读取，并逐项要求 discovery 返回的 issuer、授权端点、token endpoint 和 introspection endpoint 都与固定公开 issuer 一致；不会跟随 HTTP 重定向。
- 证书目录必须由操作者放在仓库之外并以只读方式挂载，包含 `server.crt`、`server.key` 和 `ca.pem`。启动前门禁检查证书有效期、密钥匹配、SAN 和 CA 可解析；MCP introspection 与 discovery 只信任该专用 CA，不读取代理环境变量。浏览器验证必须使用只信任该 CA 的临时浏览器环境，不改 Windows 全局信任。
- HTTPX 的 `MCP_OAUTH_CA_BUNDLE` 是可选的绝对路径；未设置时仍走系统默认 TLS 验证。隔离 profile 把它固定到 `/acceptance/tls/ca.pem`。issuer、audience、scope、租户及 token 验证规则没有放宽。
- 隔离容器内证书 CA 校验、`local-idp` 服务名和 HTTPS discovery 已实测通过一次；宿主机浏览器的临时 CA 信任和浏览器到 `127.0.0.1:18543` 的完整握手仍未验证。静态展开确认发布绑定是 `127.0.0.1:18543`；这不等于浏览器 TLS 已通过。首次 90 秒 readiness 等待曾超时，后续重跑在服务就绪后通过。Keycloak 镜像 digest 已核实并用于试跑；API/MCP/Admin 镜像尚未构建。
