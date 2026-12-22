# 评测中心改版验收（2026-12-07）

按吴浩确认的 Agent Platform 六项标准记录：环境与前后端版本、整页应出现/不应出现、真实业务与持久化、成功/失败 Trace、原场景复跑和未覆盖项。每条记录角色、浏览器宽度、数据版本、证据编号。下表是待复验要求，不是通过报告。

| ID | 用户流程与该出现 | 单独核对不该出现 | 后端证据 |
| --- | --- | --- | --- |
| E01 | 超级管理员打开评测中心，读空态，选有已发布题集的对象；普通账号有清楚的拒绝提示 | 假分数、假数量、不可运行的旧方案、普通账号发起入口 | 已发布方案与真实输入对应；普通账号返回预期拒绝 |
| E02 | 选对象→匹配题集→确认方案和方式→发起；达标与不达标运行皆能查到，刷新保留运行编号 | 同域旧结果冒充该对象成绩、错误的题集组合、把执行完成标为质量通过 | 保存固定对象、执行器版本、题集版本；两种运行终态及逐题记录落库；Trace 能绑则用实际编号核对 |
| E03 | 看排队/准备/运行/汇总；有实际记录才更新题数；非终态取消后等服务端确认；可离开再进同一详情 | 无依据百分比、运行中最终裁决、把取消/系统失败计为质量不达标、重复取消请求 | 队列任务与取消终态；快速结束而看不到中间态应标未验证，不造假测试数据当真实 |
| E04 | 打开不达标题，查看期望/实际/诊断，适用时跳转同一条真实 Trace | 默认原始堆栈、密钥、其他租户记录，无 Trace 时不显示虚假链接 | 页面、API、存储同编号；至少一项成功及一项失败；纯模拟 Provider 不产逐题 Trace，不能替这项 |
| E05 | 刷新恢复对象历史筛选与运行详情；390px 下导航可开关，读到主要结果；旧记录仍可在全局查 | 历史错误归到对象、跨对象/题集/方式假对比、侧栏默认挤占正文 | 过滤和分页在服务端；无法验证的旧对象不回填、不删除 |

现有 V2 能绑定已实现的能力/工作流/模拟供应商，不等于可以选择任意已部署 Agent 的运行版本。SQL、客服和产品 E2E 的主要 V2 方式是契约检查；旅游供应商探针是模拟。模型依赖需要现有已授权测试通道，禁止调用商业环境的账户或上传未经脱敏样本。旧题集复用核查见同目录 DATASET-REUSE-20261207.md。

## 13:12 锁定版本实测

- 环境：本机 Windows 浏览器、独立 PostgreSQL/Redis/worker/APISIX；父版 8b8903d，管理端 U4E_CeJREBRfIA-QPFslB，后端与 worker 为 42c96595d47d4bf43275e22b4463ed9df61867bc4d30a30c737b55a8753cbf1e。使用合成超级管理员，没有外部模型、旧栈或服务器操作。
- 应出现：对象和题集两选、匹配预设和模拟方式；未选题集时发起禁用。选择旅游供应商时没有 SQL 题集。运行详情出现排队中、0/1 尚未判定、完成后 1/1。刷新仍在同运行；切 SQL 历史无旅游记录，切回旅游可见。
- 不应出现：写死雷达/入库数字、对不上对象的题集/历史、终态前的质量裁决。实测发现同名版本下拉无法区分，已加题集版本号，75 前端离线项复跑通过，等新构建复验真实浏览器。
- 业务证据：97378bb1 completed/PASS / 数据集 v1.0.0；3df97952 completed/FAIL / v1.0.1。两条均在隔离 PG 有 1 逐题结果、冻结目标 travel-provider、不同题集版本，逐题 Trace 计数均 0，符合模拟用途但不能作为 E04 验收。
- 未覆盖：本版 390px 和普通账号页面重新走查、真实取消/重试、逐题详情中的真实 Trace。隔离 Docker 和临时浏览器入口已拆除。

### UI6 follow-up: queued cancellation and 390 px browser

- Windows admin build eORbQDGOKPFS2wJ6UTlfg, isolated API/worker image sha256:42c96595d47d4bf43275e22b4463ed9df61867bc4d30a30c737b55a8753cbf1e; synthetic administrator and simulated travel provider, no external model. Disposable worker paused only to make the queued path deterministic, then resumed before database verification.
- Should appear: at 390px a navigation button, readable launcher and separate Synthetic QA 1.0.0 and 1.0.1 choices; 1.0.0 selects QA Dispatch. Browser viewport and document width both 390px in launcher.
- Should not appear: persistent desktop navigation, horizontal overflow on launcher, success/failure quality verdict when queued/cancelled, or cancel action after confirmed terminal state.
- Run a07f38fc-83c6-51be-b3cb-b1587441de49: queued 0/1, clicked Cancel, backend confirmed cancelled and browser kept the same run after reload. PostgreSQL returned cancelled|0 after worker resumed. No per-case results, no quality verdict; this only verifies queued cancellation, not mid-run cancellation or case Trace.
- Remaining: redesigned ordinary role login, real per-case Trace (and a failed sample), mid-run cancellation where supported; no full acceptance claim.

### UI7 isolated report detail follow-up

- Windows build N29MMcozX1ap-sXsOOT5P with target backend/worker sha256:42c96595d47d4bf43275e22b4463ed9df61867bc4d30a30c737b55a8753cbf1e. Simulated expected-fail from the same isolated suite produced a persisted FAIL row. The first launcher omitted shared reports; manifest/data were written on the worker but API could not read them. Root Compose already shares EVAL_RUNS_DATA_DIR; only the isolated launcher was corrected.
- Rerun 20cabe17-f10f-5e4b-a970-9e3fe21c0895: app/worker use the same disposable report directory; browser opened case 4fa1a009-8d27-4ac6-9adc-503000c7dc2d from the real queue/integration. No raw preformatted data or dead Trace link; explicit no Trace. The browser also exposed two discrepancies: a transient no-results message against a positive completed count, and drawer saying execution incomplete while the canonical DB/index stored fail (not error). Follow-up source prioritizes indexed case outcome and shows retryable waiting when rows lag the count. Follow-up needs fresh build/browser retest.
- Synthetic provider intentionally creates no Trace. True E04 still requires same-version isolated indexing and exact local embedding/rerank bindings, with runtime egress limited to the local model endpoint. No existing shared service was changed.

### UI8 original scenario retest

- Windows frontend 87qWO5D3N6HG3PVGtZObu, same base and candidate API/worker (42c96595d47d4bf43275e22b4463ed9df61867bc4d30a30c737b55a8753cbf1e). QA-only shared report bind. Real 390px browser ran the same simulated travel quality failure through the worker, reopened the same URL after reload, and closed the detail back to the invoking row. Run 54fb967a-f120-5588-8418-39754acd4840; case 03f9ea2e-8190-435f-a3f5-d542180faac5.
- Should appear: readable quality-failed wording, honest no Trace, report details, reopen on reload. Should not appear: execution-incomplete wording, raw JSON, dead Trace link or horizontal page overflow (document and viewport both 390). DB failure status is fail, trace absent by design. Isolated stack released. The transient list state fix passed offline regression; no claim that the exact race was deliberately timed in browser. This is simulation with real runtime, not E04 real RAG Trace pass. Latest eval offline: 80 tests and TypeScript passed.

### UI8 ordinary viewer role

- Same Windows frontend 87qWO5D3N6HG3PVGtZObu / API digest 42c96595d47d4bf43275e22b4463ed9df61867bc4d30a30c737b55a8753cbf1e. Role viewer verified in the disposable DB, authenticated through normal admin login, page explicitly rejected role and stayed on login. No launcher or dataset/report pages displayed. Direct attempted web login on admin-origin BFF also yielded 403; this did not establish a viewer session or separately verify the underlying evaluation API permissions. Temporary stack removed.
