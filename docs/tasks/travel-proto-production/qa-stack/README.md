# P6 隔离 QA 栈（草稿，从未运行）

> **状态：未验证草稿。** 这套文件在 2026-12-08 被放进工作树的 `tmp/travel-p6-qa/`，此后没有被任何验收运行过（2026-12-20 核对：Docker 中没有项目 `tv2-p6-qa` 的容器或网络残留），也没有进度记录。
> 2026-12-20 接手收尾时从 `tmp/` 移入本目录，只做了三处修正：compose 里的绝对挂载路径改为相对仓库根目录；`run-qa-stack.ps1` 的前端构建目录由写死路径改为 `-FrontendDir` 参数并声明需要 PowerShell 7；`seed_synthetic_trip.py` 的入口地址限定为回环 HTTP 且不跟随重定向。
> **整套栈从未启动、构建或验证过。** 使用前按 [HANDOFF-P6-CLOSEOUT-20261208.md](../HANDOFF-P6-CLOSEOUT-20261208.md) §5.A/B 逐项核对。

## 用途

为 P6“普通 AI 草案 / 确认”的真实浏览器验收准备一条最小隔离链路：一次性 PostgreSQL（tmpfs）+ 三个 Redis + 候选 app + APISIX（仅发布 `127.0.0.1:29080`）+ 确定性零计费模型桩。它只覆盖后端与网关；前端需要另行构建并在仓库外目录启动。

## 文件

| 文件 | 作用 |
| --- | --- |
| `docker-compose.yml` | 项目名 `tv2-p6-qa`。业务服务只在 internal 网络 `tv2qa-net`；APISIX 另接 `tv2qa-edge` 并发布唯一的回环端口。`TV2QA_*` 密钥全部用 `${VAR:?}` 强制从环境注入，文件内没有任何密钥值。 |
| `run-qa-stack.ps1` | `up` / `down` / `status` / `start-frontend`。`up` 在进程内生成四个随机密钥，命令结束后清空；`eval-acc-b1` 仍在运行时拒绝启动。需要 PowerShell 7。 |
| `llm_stub.py` | OpenAI 兼容的确定性桩：固定返回“第二天蓝窗馆改为 18:00”的编辑意图，不调用任何真实模型。 |
| `seed_synthetic_trip.py` | 经正常注册 / 登录与 APISIX 创建合成 owner 与两日合成行程（第二天蓝窗馆 14:00）。合成账号与口令从 `TV2QA_OWNER_USERNAME` / `TV2QA_OWNER_PASSWORD` 读取，不落盘。 |

## 使用前必须核对

1. **镜像同版**：compose 固定用本机镜像 `agent-eval-browser-qa:targets-dec07-v2`。它是否与当前候选源码同版，必须按 digest 与源码哈希对账；不一致就先从当前候选构建新镜像并替换 tag，不要把旧镜像当候选。
2. **资源与共享栈**：内存上限为 postgres 768m、Redis 3×192m、llm-stub 128m、app 1536m、apisix 384m，合计约 3.3 GiB（`db-init` 未设上限）。按仓库 AGENTS.md 先看 `docker compose ls`、`docker stats --no-stream` 与可用内存，不得影响共享栈。
3. **前端**：`start-frontend` 需要用 `-FrontendDir` 指向仓库外的候选 Next 生产构建目录（含 `.next\BUILD_ID`），监听 `127.0.0.1:23100`，`API_URL` 指向 `http://127.0.0.1:29080`。
4. **模型**：本栈不配置付费模型，`LLM_BASE_URL` 指向桩服务。应用的模型选型以数据库 `model_roles` 为准，桩是否真的被选为主模型需要在启动后核对。
5. **收尾**：`run-qa-stack.ps1 -Action down` 只移除本项目的容器与网络（PostgreSQL 在 tmpfs，随之销毁）。不要用 prune，不要动其他项目。

## 未验证项

启动、迁移、登录、造数、草案生成、确认与浏览器整页链路都没有运行过；现有证据只到静态解析与语法检查（见 `PROGRESS.md` 的 2026-12-20 接手收尾一节）。
