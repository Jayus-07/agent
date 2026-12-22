# 企业助手｜同版真实入口单槽启动输入包（`enterprise-qa-8b89`）

> 本目录只交付「可机检的启动输入包与运行手册」。**不包含任何密钥值，不启停任何栈，不重建镜像，不触碰共享栈 `agent`、评测槽 `eval-acc-b1` 或旅游验收槽。**

## 1. 产物清单与前后端同版证据

- **工作树**：`D:/Program Files/workplace/agent-enterprise-fullpage-qa-20261206`（分支 `codex/enterprise-fullpage-qa-20261206`，基线 `8b8903dcc595`）
- **单槽 Compose**：`compose/docker-compose.enterprise-qa.yml`（项目名 `enterprise-qa-8b89`、独立网络 `ent-qa-net`、6 个全新命名卷）
- **机检启动清单**：`manifest/launch-input.enterprise-qa.json`
- **静态机检脚本**：`scripts/validate_launch_input.py`（只读验证清单/Compose/源码 SHA-256/BUILD_ID/端口隔离/零秘密）
- **前后端同版配对（已锁定）**：
  - **后端候选镜像**：`sha256:4100ccb42a3766821f31d806111792c855af33f61adb1ac36b566cbe20c816f7`（基于 GHCR `8b8903d` digest `d152b09d...`，`2026-12-07T05:42:53Z` 叠加 8 个候选文件层，`label agent.acceptance.patch=enterprise-failure-history-20261207`，内含 `161_agent_failed_attempt_history.sql` 与 `scripts/init_db.py`）
  - **前端候选产物**：`frontend/.next/standalone/server.js`，`BUILD_ID=qWEJ-0SWXqv1c2LSppF47`（`2026-12-07 13:43:33 +0800`，`.next/static` 与 `public` 已在位）
  - 8 个后端候选源码与 5 个前端运行时源码的 SHA-256 及 mtime（均早于对应产物构建时间）已全部记录于 `manifest/launch-input.enterprise-qa.json`，启动前可用 `validate_launch_input.py --check-docker-image` 一键复核。

## 2. 端口与边界

| 组件 | 监听地址 | 用途与边界 |
|---|---|---|
| Windows 前端 BFF | `127.0.0.1:18495` | `/agent` 浏览器实测入口（服务端注入 `API_KEY` 反代至 `18496`） |
| 隔离 APISIX 网关 | `127.0.0.1:18496` | 强制 `GATEWAY_AUTH_MODE=enforce`、`GATEWAY_SESSION_CHECK=enforce` |
| 隔离 App 探针 | `127.0.0.1:18497` | 仅只读 `/health` 版本与迁移回读（不绕过网关鉴权） |
| 隔离 RAG 探针 | `127.0.0.1:18498` | 仅只读 `/healthz` / `/readyz` 核验 |
| 宿主本地专项模型 | `127.0.0.1:8088`（容器内 `host.docker.internal:8088`） | **仅用于** `bge-m3` embedding 与 `bge-reranker-v2-m3` rerank，**严禁**替代聊天模型 |
| PG / Redis × 3 | 仅栈内 `ent-qa-net` | 无宿主端口映射，彻底避开宿主机 `5432`、共享 `5433/6379/6380` 与 `eval-acc-b1` |

- **内存预算**：本单槽 Compose 容器上限合计约 `3.97 GiB`（`rag-service` 1G + `rag-index-worker` 1G + `app` 768M + `postgres` 512M + `apisix` 256M + 3×Redis 448M）。实际执行启动前需确认 Docker VM 空闲余量充足，**绝不接手或停止其他验收槽**。

## 3. 必需配置项名称（仅列变量名，不写任何值）

1. **隔离 Compose 外部 `--env-file` 变量名**（新生成随机隔离值，禁止复用共享栈 `.env`）：
   - `PGPASSWORD`、`PG_READONLY_PASSWORD`、`REDIS_PASSWORD`、`AUTH_REDIS_PASSWORD`、`REDIS_BROKER_PASSWORD`
   - `JWT_SECRET`、`GATEWAY_TRUST_SECRET`、`API_KEY`、`SECRETS_ENCRYPTION_KEY`
   - `LLM_BUDGET_MODE`（本槽默认 `off`，避免 0 余额合成账号被钱包拦截；保留全套鉴权与 Trace）
2. **Windows 前端 BFF 进程环境变量名**：
   - `PORT`（`18495`）、`HOSTNAME`（`127.0.0.1`）、`API_URL`（`http://127.0.0.1:18496`）、`API_KEY`（与隔离栈同值）、`NODE_OPTIONS`（建议 `--max-old-space-size=256`）
3. **云端 GLM 注入配置项名称**（仅在管理员调模型治理接口时从运维会话环境变量读取，不落盘进仓库）：
   - `GLM_API_BASE_URL`、`GLM_API_KEY`、`GLM_MODEL_NAME`、`GLM_UPSTREAM_MODEL_NAME`、`GLM_BILLING_MODE`
   - 按量计费（`metered`）额外需要：`GLM_INPUT_PRICE_PER_1M`、`GLM_OUTPUT_PRICE_PER_1M`、`GLM_PRICE_CURRENCY`
4. **合成测试账号与实测脚本环境变量名**：
   - 注册/登录：`SYN_ADMIN_USERNAME`、`SYN_ADMIN_PASSWORD`、`SYN_USER_A_USERNAME`、`SYN_USER_A_PASSWORD`、`SYN_USER_B_USERNAME`、`SYN_USER_B_PASSWORD`
   - 复用验收脚本 `verify_enterprise_u2_u3_batch.py --mode live`：`ENTERPRISE_QA_USER_TOKEN`、`ENTERPRISE_QA_ADMIN_TOKEN`、`ENTERPRISE_QA_OTHER_USER_TOKEN`

## 4. 启动、正常初始化、GLM 注入与 `SYN-HR-LV-04173` 索引步骤

> 以下步骤仅在获准启动该单槽时依次执行；本单不执行任何启动或模型调用。

1. **启动前静态校验**（零副作用）：
   ```bash
   D:/Python/python.exe "D:/Program Files/workplace/agent-enterprise-fullpage-qa-20261206/docs/tasks/enterprise-assistant-quality/runtime/scripts/validate_launch_input.py" --check-docker-image
   ```
2. **启动隔离后端单槽**（传入独立临时 `--env-file`，不使用共享 `.env`）：
   ```bash
   docker compose --env-file <隔离临时env路径> -f "D:/Program Files/workplace/agent-enterprise-fullpage-qa-20261206/docs/tasks/enterprise-assistant-quality/runtime/compose/docker-compose.enterprise-qa.yml" up -d
   ```
   `db-migrate` 会自动运行 `python scripts/init_db.py`，将空库初始化至 `161_agent_failed_attempt_history.sql`。
3. **启动 Windows loopback 前端 BFF**（原工作树 standalone 产物）：
   在 `D:\Program Files\workplace\agent-enterprise-fullpage-qa-20261206\frontend\.next\standalone` 设置 `PORT=18495`、`HOSTNAME=127.0.0.1`、`API_URL=http://127.0.0.1:18496`、`API_KEY=<隔离栈同值>` 后运行 `node server.js`。
4. **正常注册 3 个合成账号并受控提权 1 名 `super_admin`**：
   - 经 `http://127.0.0.1:18495/api/sys/users/captcha` 取 `{ticket, svg}`，调用 `POST /api/sys/users/register`（11 位合成数字账号 + 密码）注册 `SYN_ADMIN`、`SYN_USER_A`、`SYN_USER_B`；
   - 在隔离 `app` 容器内执行仓库自带受控提权 CLI：
     ```bash
     docker exec enterprise-qa-8b89-app-1 python backend/scripts/bootstrap_super_admin.py --tenant default --username <SYN_ADMIN_USERNAME>
     ```
   - 管理员经 `POST http://127.0.0.1:18495/api/auth/login` 正常登录获取 `super_admin` JWT。
5. **绑定宿主 8088 本地专项模型（仅 embedding + rerank）**：
   - 确认宿主 `http://127.0.0.1:8088/healthz` 返回 `status="ok"`；
   - 使用 `super_admin` JWT + `Idempotency-Key` 调用 `POST http://127.0.0.1:18495/api/sys/specialized-models/test-and-save`：
     - `provider`: `displayName="local-8088-specialized"`, `baseUrl="http://host.docker.internal:8088"`, `networkScope="private"`, `billing="local"`
     - `bindings.embedding`: `adapter="openai_embedding"`, `modelName="bge-m3"`, `baseUrl="http://host.docker.internal:8088"`
     - `bindings.rerank`: `adapter="dashscope_rerank"`, `modelName="bge-reranker-v2-m3"`, `baseUrl="http://host.docker.internal:8088"`
6. **经现有模型治理路径注入真实云端 GLM 对话模型**（DB 为唯一权威来源，由 `SECRETS_ENCRYPTION_KEY` 加密入 `provider_credentials`）：
   - 订阅/Coding Plan（`billing="subscription"`）：使用管理员 JWT + `Idempotency-Key` 调用 `POST http://127.0.0.1:18495/api/sys/providers`（`driver="openai"`、`baseUrl`、`apiKey`、`modelName`、`upstreamModelName`、`modelKind="chat"`、`networkScope="public"`、`billing="subscription"`）；
   - 若采用按量计费（`billing="metered"`）：因 `ProviderCreateRequest` 不含单价字段而后端对 `metered` 强校验单价，需先有按量 Provider 再调 `POST /api/sys/providers/{provider_id}/models` 同时写入 `inputPricePer1m`、`outputPricePer1m`、`priceCurrency`；
   - 使用管理员 JWT + `Idempotency-Key` 调用 `PUT http://127.0.0.1:18495/api/sys/model-roles/main`（`{"modelName": "<GLM_MODEL_NAME>"}`），将主问答角色 `main` 绑定到 GLM（`tool_selector` / `context_compactor` / `multi_query` 默认空值自动继承 `main`）。
7. **上传并索引合成文档 `SYN-HR-LV-04173`**：
   - 使用 `super_admin` JWT 调用 `POST http://127.0.0.1:18495/api/rag/upload`（`multipart/form-data`：`file=SYN-HR-LV-04173-青禾演示员工假期管理办法.md`、`kb_id="policy_general"`、`department="general"`）；
   - 由隔离 `rag-index-worker` 消费 `rag_index` 队列完成切片与入库；轮询 `GET /api/rag/documents` 与 `GET /api/rag/documents/{doc_id}/processing-runs` 确认索引就绪。
8. **移交既有业务批验收脚本**（不写第二份验收脚本）：
   - 复用 `docs/tasks/enterprise-assistant-quality/qa-fixtures/verify_enterprise_u2_u3_batch.py --mode live`（传入 `--base-url http://127.0.0.1:18495 --frontend-revision 8b8903d --backend-revision 8b8903dcc5952ab503a72231f31bb87ccc707802 --cases U2,U3,U3-A,U3-B`）+ 真实浏览器整页及刷新核验。

## 5. 启动后放行确认标准（进入真实对话实测前必须全满足）

1. **版本一致**：`GET http://127.0.0.1:18497/health` 返回 `build.commit` 以 `8b8903d` 开头、`migrations.applied_max == "161_agent_failed_attempt_history.sql"`、`schema_consistency.status == "ok"`；`frontend/.next/BUILD_ID == "qWEJ-0SWXqv1c2LSppF47"` 且 `GET http://127.0.0.1:18495/login` 返回 HTTP 200。
2. **仅合成数据与隔离性**：`docker ps` 中旧共享栈 13 容器与 `eval-acc-b1` 均无重启或变更；隔离库 `GET /api/rag/documents` 仅返回 1 份已就绪文档 `SYN-HR-LV-04173-青禾演示员工假期管理办法.md`。
3. **正常鉴权有效**：未携带 JWT 访问 `/api/memory/agent/sessions` 返回 401；普通合成用户访问 `/api/observability/traces/<id>` 返回 403/404；管理员返回 200。
4. **模型分工清晰**：`GET /api/sys/model-roles` 显示 `main` 绑定真实云端 GLM 模型，专项 `embedding`/`rerank` 绑定宿主 `8088`（`bge-m3` / `bge-reranker-v2-m3`），无任何 mock/8088 替代聊天模型。
