# 常用命令

以下命令以当前仓库根目录执行；仅在本地或已获授权的环境运行会停止、重建服务或访问真实 Provider 的命令。服务定义以 `docker-compose.yml` 和脚本为准。

## Git 工作树审计与收尾

每个任务使用独立工作树。开始处理和准备结束时先盘点所有登记的工作树：

~~~powershell
powershell -NoProfile -File scripts/worktree_lifecycle.ps1 -Action Audit -RefreshRemote
~~~

`DIRTY_OR_IGNORED` 表示有本地内容必须先检查和保留；`NOT_PROVEN_MERGED` 表示当前证据无法证明提交已进入 `origin/main`。审计不会改写工作树文件、删除工作树或归档证据；`-RefreshRemote` 只刷新 Git 的远端跟踪引用。默认显示各类状态的数量和部分路径；需要完整清单时加 `-ShowAllFiles`。

PR 确认合并后，工作树干净、没有未跟踪或忽略文件，且确认无人使用，才可移除指定工作树。命令先做保护检查，`-Apply` 启用操作，PowerShell 仍会要求确认；不使用强制删除：

~~~powershell
powershell -NoProfile -File scripts/worktree_lifecycle.ps1 `
  -Action Remove `
  -Path 'C:\Users\wh\.codex\worktrees\<任务工作树>' `
  -Apply -ConfirmInactive
~~~

如需同时删除本地分支，加 `-DeleteBranch`；只允许 Git 能正常确认已合并的分支，不强删 squash/rebase 后无法用祖先关系证明的分支。脚本不删除远端分支，不自动归档证据，也不切换或同步 `main`。工作树删除后验证关单结果：

~~~powershell
powershell -NoProfile -File scripts/worktree_lifecycle.ps1 `
  -Action VerifyCloseout `
  -Path 'C:\Users\wh\.codex\worktrees\<已删除的任务工作树>'
~~~

此检查会刷新 `origin`，确认本地 `main` 干净且与 `origin/main` 一致，并确认指定工作树已移除。只有用户明确要求仓库只留 `main`、且确认没有其他活动任务时，才加 `-RequireOnlyMain`。任何检查失败都代表尚未收尾，应保留工作树并报告阻塞原因。

## 本地服务

`devctl.bat` 是本地开发服务入口：`backend` 对应 Compose 的 `app`，`admin`、`cs`、`web` 分别启动对应前端。

~~~powershell
.\devctl.bat status
.\devctl.bat start backend
.\devctl.bat start web
.\devctl.bat stop web /y
.\devctl.bat restart all /y
.\devctl.bat rebuild /y
.\devctl.bat rebuild admin /y
.\devctl.bat rebuild mcp /y
~~~

`rebuild` 默认重建后端与两个容器化前端；可指定 `backend`、`mcp`、`admin` 或 `web` 只重建对应服务。`mcp` 只构建并替换标准 `mcp-service`，不重建 app、Worker 或其他 MCP 域，Compose 依赖使用 `--no-deps` 保持共享栈服务不受影响；重建流程最多等待 90 秒健康检查，容器不健康或超时会返回失败，`status` 也会显示 MCP 健康状态。后端重建会将当前 Git commit、UTC 构建时间和工作树状态写入镜像 OCI 标签、启动日志及 `/health.build`。dirty 开发构建会显示 `dirty: true`；正式发布只接受 `dirty: false`。日常查看状态和日志优先使用下面的 Compose 命令。共享环境中不要擅自停止或重建服务。

脚本内部把 Compose 项目名固定为共享栈的 `agent`：从目录名不是 `agent` 的任务工作树运行时，若未显式导出 `COMPOSE_PROJECT_NAME`，脚本会自动设为 `agent` 并打印一行提示，避免构建出平行项目镜像；调用方已导出该变量时以调用方为准。在 Git Bash 中运行时确认参数用 `-y`（`/y` 会被 MSYS 路径转换吞掉）。

评测逐题产物在本机共享 Git worktree 的主仓库 `data/eval_runs` 下保存。`devctl.bat` 会自动把该目录同时挂载给 API 和 Worker，宿主 CLI 也会写入同一目录；如需使用其他目录，可在启动 `devctl.bat` 前设置 `EVAL_RUNS_HOST_DIR`。

### API 主模型启动预热

Agent API 默认会在启动约 5 秒后安排一次主模型预热，以吸收供应商冷启动延迟。隔离测试可设置 `MAIN_LLM_WARMUP_ENABLED=false`，关闭这次后台预热；未设置时保持开启。该开关只影响启动预热，不会阻止业务请求调用模型，也不能替代服务器出站防火墙。

## 本地专项模型服务（embedding / rerank）

管理端专项绑定指向本机推理服务（127.0.0.1:8088，容器内经
`host.docker.internal:8088`）：bge-m3 提供 OpenAI 兼容 `/embeddings`，
bge-reranker-v2-m3 提供 DashScope 兼容 rerank。该服务是独立进程，
**宿主机重启后不会自启**，需手动拉起：

~~~powershell
.\dev-local-models.bat start    # 后台启动，等待真实预热成功；最长等待180秒
.\dev-local-models.bat status   # 状态
.\dev-local-models.bat stop     # 停止
.\dev-local-models.bat restart  # 重启
~~~

验证：`curl http://127.0.0.1:8088/healthz`。模型路径可用环境变量
`BGE_M3_MODEL_PATH` / `RERANKER_MODEL_PATH` 覆盖，默认读本机
HuggingFace / ModelScope 缓存（bge-m3 取 HF 缓存快照，reranker 取 ModelScope 缓存）。启动脚本只管理自身 PID，端口被其他进程占用时拒绝启动，不杀未知进程。日志在 `logs/local_model_server.log` 和 `.err`；`status` 区分已就绪、进程存在但未就绪、未运行，启动失败返回非零。embedding 自动选设备；参考模型服务的 reranker 默认 auto（CUDA可用则GPU，否则CPU），GPU使用float16、CPU使用float32，`RERANKER_DEVICE=cpu`可显式保留CPU模式，CPU线程由`RERANKER_CPU_THREADS`控制（默认4）。`RERANKER_BATCH_SIZE`默认2且仅允许1或2，全部候选分批评分后统一排序，重排输入按512 token截断、出现非有限分数直接拒绝；embedding固定单条批处理并归一化输出。两模型共享单推理槽（最多一个等待者，占满返回503）以限制激活显存叠加，推理OOM后释放槽位并短暂冷却（`/healthz`的`memory_cooldown`可见）。单请求输入准入：最多64条、单条不超过32768字符（query不超过4096），超限返回413。启动执行真实双模型预热，加载失败不会静默回退并声称就绪。`/healthz`返回实际重排设备、精度与推理并发参数。此参考服务仍需按模型机的显存做实测，不代表4C8G应用机应加载模型。

项目 `devctl.bat start` 不会启动上述宿主机模型进程。Docker Desktop 内通过 `http://host.docker.internal:8088` 调宿主服务，不能在容器内填写 `127.0.0.1:8088`。该主机名指 Docker 宿主机，不指开发者电脑；迁到另一台服务器后不能照搬来访问原电脑。无本地模型需求的服务器无需启动本地模型进程。

管理端登记本地 Provider 时选择私网范围（仅供可信服务），嵌入使用 OpenAI 兼容协议，重排使用本服务支持的 DashScope 协议；登记模型后分别绑定 `embedding` / `rerank`。本地费用方式为 `local`，仍记录调用与估算 token。

迁到服务器改用云端时，先登记云端 Provider、凭据、模型及有效价格，再按[模型切换流程](../governance/model-provider-runtime.md#5-本地与云端嵌入模型切换)预检、确认、重建。相同1024维不足以复用另一模型的旧向量；单独换 reranker 不重建。重建期间暂停向量检索，任务失败保留旧向量并维持待重建状态，处理任务错误后恢复同任务或重新提交。不要手改索引为 ready、手写 SQL 重嵌或将旧向量认领为新模型产物。

切换模型是注册表配置操作，不需要为每次换模型重建镜像。代码变更才从对应任务工作树执行 `devctl.bat rebuild`；依赖文件不变时复用 Docker 层缓存，创建工作树本身不会下载容器依赖。重建共享栈前保留既有数据卷、挂载与运行参数。

## Docker Compose 与排障

~~~powershell
docker compose ps
docker compose up -d apisix app
docker compose stop app
docker compose logs --tail=100 app
docker compose logs -f app agent-worker cs-dispatcher
docker compose --profile observability up -d prometheus grafana
~~~

停止或重建前先确认服务是否被其他会话使用。不要使用 `down -v` 清理共享数据卷。观测栈的启停配置见根目录 Compose 文件中的 `observability` profile。

### 观测栈与 /metrics 凭据

`/metrics` 受统一 API Key 中间件保护（2026-11-08 安全审计修复）：匿名请求返回 401，未配置 `API_KEY` 时 fail-closed 返回 503。宿主机自检：

~~~powershell
curl.exe -s -o NUL -w "%{http_code}`n" http://127.0.0.1:8000/metrics                      # 401
curl.exe -s -H "X-API-Key: $env:API_KEY" http://127.0.0.1:8000/metrics | Select-Object -First 5
~~~

Prometheus 的 scrape_config 不支持自定义 `X-API-Key` 头，因此 `/metrics` 同时接受 `Authorization: Bearer <API_KEY>`（仅该路径）。`docker-compose.yml` 的 prometheus 服务在启动时从 `API_KEY` 环境变量生成 `/tmp/metrics_api_key`，`docker/prometheus.yml` 用 `authorization.credentials_file` 读取，凭据不落 Git、不写进镜像。`API_KEY` 未配置时该 target 抓取 401（预期）；其余 target（worker 9809、rag-service、APISIX 9091、exporters）不受影响。

### 数据库连接耗尽排障（2026-10-21 事故）

症状：登录/查询报 500，后端日志见 `asyncpg.exceptions.TooManyConnectionsError`。

~~~bash
# 连接分布（按 application_name 归因到组件；连不上说明保留槽也满，先重启占用大户）
docker exec agent-postgres-1 psql -U postgres -d agent_memory -c   "SELECT application_name, client_addr, count(*) FROM pg_stat_activity WHERE backend_type='client backend' GROUP BY 1,2 ORDER BY 3 DESC;"
~~~

治理层（本分支起生效）：Celery 任务一律经 `run_on_worker_loop`（常驻 loop，禁 `asyncio.run`）；
memory 异步引擎带 `application_name=agent-memory-async`；PG 侧 `idle_session_timeout=10min`、
`idle_in_transaction_session_timeout=5min` 兜底；PgBouncer 容器已进 compose（默认空转），
`.env` 设 `PG_VIA_PGBOUNCER=true` + rebuild 后池化引擎改经 PgBouncer（transaction 模式），
会话级锁路径（checkpointer 抢主 / travel 恢复锁）始终直连不受影响。

## 后端与前端检查

后端局部测试从仓库根目录执行，并指定受影响测试路径：

~~~powershell
.\.venv\Scripts\python.exe -m pytest backend/tests/<受影响路径> -q --no-cov
~~~

本地单独启动后端时：

~~~powershell
Set-Location backend
..\.venv\Scripts\python.exe -m uvicorn app.server:app --reload --host 127.0.0.1 --port 8000
~~~

前端在受影响的 `frontend/`、`frontend-admin/` 或 `frontend-cs/` 目录执行：

~~~powershell
npm test -- <测试文件>
npx tsc --noEmit
~~~

前端测试和类型检查按改动目录选择（`frontend/`、`frontend-admin/`、`frontend-cs/`）。

## RAG 与 SQL 评测

先用离线冒烟检查验证数据和规则：

~~~powershell
.\.venv\Scripts\python.exe -m backend.evaluation rag --smoke --no-ragas
.\.venv\Scripts\python.exe -m backend.evaluation sql --smoke
~~~

真实 LLM、Provider 或 SQL 执行需显式使用 `--live`，会访问外部服务或测试数据；仅在已配置且隔离的环境运行。评测选项以 `backend/evaluation/cli.py` 为准。

## 日志、Trace 与运行契约

- Compose 服务状态与日志使用上面的 `docker compose ps` 和 `docker compose logs`。
- Trace / Span 字段见 [Trace 模型](../observability/trace-model.md)；主图、SSE 和 Checkpoint 入口见 [AI Runtime](../architecture/ai-runtime.md)。
- 测试范围遵循唯一的[测试策略](../development/testing-guide.md)，不默认运行全量回归。

## 依赖与缓存检查

~~~powershell
# 前端依赖已存在时先检查，不运行 npm ci 重装
Set-Location frontend
npm ls --depth=0
npm config get cache

# Python 依赖与 Playwright 版本、浏览器清单（均不安装）
Set-Location ..
.\.venv\Scripts\python.exe -m pip cache dir
.\.venv\Scripts\python.exe -m pip cache info
.\.venv\Scripts\python.exe -m playwright --version
.\.venv\Scripts\python.exe -m playwright install --list

# 检查本机镜像与 BuildKit 缓存；构建前确认所需基础镜像已经存在
rg -n '^FROM ' Dockerfile frontend/Dockerfile frontend-cs/Dockerfile frontend-admin/Dockerfile
docker compose config --images
docker image ls
docker buildx ls
docker buildx du
# 仅诊断 BuildKit 缓存；未注入 GIT_COMMIT/BUILD_TIME/GIT_DIRTY 时不可作为发布镜像。
docker compose build --progress=plain app
~~~

Playwright 的 Windows 默认浏览器目录是 `%LOCALAPPDATA%\ms-playwright`；Linux 使用各自的 Linux 缓存目录，不能把 Windows 浏览器缓存挂给 Linux。前端锁文件和后端依赖未变化时，继续使用已有 `node_modules`、虚拟环境和 BuildKit 层；只有确认需要下载浏览器或缺失基础镜像时才请求授权。BuildKit 构建日志中的 `CACHED` 可用于确认层缓存命中。简单前端修改先运行 TypeScript 与 Vitest；浏览器交互风险确实存在时再运行 Playwright，缺少所需浏览器则报告 `BLOCKED`。

## Tool / Provider 失败定向诊断

先根据 trace_id、capability/tool_name、provider、status、error_code、retry_count、fallback_used 和业务终态还原故障；不得只看 HTTP 200。配置阈值与精确指标名称到当前 `backend/core/tool_runtime/`、`backend/observability/` 查；不要照抄历史报告中的默认值冒充当前线上配置。

~~~powershell
# 从仓库根目录执行：执行层与旅游域已有定向测试
.\.venv\Scripts\python.exe -m pytest backend/tests/tool_runtime/test_governance.py -q --no-cov
.\.venv\Scripts\python.exe -m pytest backend/tests/travel/test_tool_failure_policy.py -q --no-cov
.\.venv\Scripts\python.exe -m pytest backend/tests/skills/test_tool_contract_boundary.py -q --no-cov
~~~

上面是**可选验证命令，不代表已执行**；只运行与本次变更相关的用例。副作用状态未知、账本不可用或客服确认记录卡住时，**先读** [幂等手册](idempotency-runbook.md) 再处理，不重复触发支付、退款或下单。故障决策参见 [统一失败规范](../architecture/failure-degradation.md)。

## 故障恢复、备份与演练标准

这里只提供安全检查入口和 runbook 导航，不复制未经测试的破坏性恢复命令。更完整的数据完整性见 [生命周期规范](../governance/data-lifecycle.md)，任务/Lease/重试见 [异步任务治理](../architecture/async-task-governance.md)，副作用未知见 [幂等手册](idempotency-runbook.md)。

| 故障 | 首先只读确认 | 后续恢复前的门禁 |
| --- | --- | --- |
| API / APISIX 登录 401/403 | 网关/后端健康、可信身份模式、当前请求 Trace | 不禁用认证守卫以“恢复可用” |
| PostgreSQL 断线或迁移失败 | 目标 DB、连接池、schema_migrations、近期备份状态 | 只在隔离库试恢复；禁 `init_db.py --reset` |
| Redis / Celery 积压 | Worker、QueueRouter 路由、pending/lease/defer、消息年龄 | 不能直接删除队列或重复投递未知副作用 |
| Tool/MCP/Provider 超时 | ToolStatus、业务结果、用户硬约束和熔断状态 | 读故障可合法降级，写 UNKNOWN 先查 Ledger |
| LLM 额度/供应商故障 | DB 模型角色绑定、凭据探测、预算预占、最近单价快照 | 不偷偷改 model 或绕预算；避免敏感数据发到未授权 Provider |
| RAG 不能检索 | 文档审核状态、active_generation、向量/BM25 指针及权限范围 | 不能把 pending_review 当 active；不能删除旧版恢复证据 |
| Grafana 无数据/告警未发 | Prometheus target、/metrics、PromQL、规则状态 | No Data ≠ 0，Webhook 未配置则不宣称通知已通过 |

### Redis AOF 损坏处置

1. 先确认受影响实例和用途（缓存、Celery、认证控制面或 Stream 队列），查看容器日志、`INFO persistence`、`INFO memory`、淘汰计数和 Stream Consumer Group 的 pending/lag；不要因为 Redis 启动失败就删除数据卷。
2. 停止故障实例反复重启及会继续写入的相关进程。将整个 Redis 数据目录复制到独立、受控的备份位置，保留 RDB、AOF manifest、所有 base/increment 文件和权限；副本不要放在同一 Docker volume 或同一块故障盘上。
3. 在隔离副本上先做只读完整性检查，再对副本尝试 AOF 修复。Redis 7 多段 AOF 必须以 manifest 和整组文件为单位；记录被截去的字节范围，修复后再次只读校验，并在隔离实例启动确认数据可读。
4. 只有隔离恢复结果、丢失窗口和业务影响已评估后，才按回滚方案恢复服务。不要对唯一原件直接修复，不要删除 manifest/增量文件，也不要用 `FLUSHDB`、`FLUSHALL` 或 `down -v` 清理故障。
5. 恢复后核对 AOF 写入、RDB 保存、淘汰量、Consumer Group pending/lag，以及数据库中的幂等记录；之后完成一次备份读取和隔离恢复演练。`appendfsync everysec` 不能代替异地备份，也不能保证文件损坏时只丢失一秒数据。

生产要求：Redis 备份放到异地/独立故障域并设置访问控制、版本保留和可恢复告警；明确每类 Redis 数据的 RPO/RTO。缓存与不能被淘汰的队列优先拆实例；临时混部时仅允许带 TTL 的缓存参与淘汰，并对 Stream 长度、pending/lag、内存和淘汰增量设告警。

**演练证据**：触发/故障时间、影响租户与操作范围、业务状态、错误/Trace ID、只读诊断、恢复决策、备份版本、回滚或人工裁决、数据一致性和最终负责人。恢复脚本运行前核对容器名称、数据库目标、共享 Worktree/Volume 及备份落点；不使用 `down -v` 和强制清理 Worktree 来“修好”系统。

### DR-01～06 验收

1. 常见单点故障在模拟环境能被发现，错误码/Trace/指标可定位。
2. Redis/Celery Worker 重启不会造成任务状态幻觉和重复副作用。
3. 数据备份可以在隔离环境真实恢复并检查依赖索引/账本。
4. 提供每类故障的回滚、阻断与恢复决策；不可执行时标 BLOCKED。
5. 恢复后重新执行授权/失败路径和核心业务终态的定向回归。
6. 重大事故有时间线与后续防复发测试，不把日志清空当解决方案。


## CI 守护常用命令

在仓库中执行，网络代理不通时先清除 HTTPS_PROXY。

```powershell
gh workflow run full_regression.yml
gh workflow run full_regression.yml -f suites=misc
gh run list --workflow=full_regression.yml --limit 5
gh run watch <run_id>
gh run download <run_id> -n failures-misc
gh run list --workflow=full_regression.yml --event=schedule --limit 1
```

失败资产中的 PYTEST_XDIAG 三件套判读见 [testing-guide.md](../development/testing-guide.md)「CI 诊断资产与 Redis 测试库约定」。
