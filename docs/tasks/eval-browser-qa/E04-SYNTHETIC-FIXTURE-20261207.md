# E04：一个合成文档、一题、真实检索 Trace

仅 Windows 候选隔离环境，接续 `TRACE-E04-RUNBOOK-20261207.md`。下列操作尚未执行：不要读取共享项目凭据/媒体，不推送、不部署，不更改本机模型、系统信任或公网入口。

## 先验门槛

- 只使用该次临时空库的 `default` 租户、测试 super_admin、合成普通用户。V2 report worker 当前只支持 default。受众使用 `internal`，不创建公网分享。管理员用户仍需在正常授权路径里看见此知识库、且上传部门是该空库中的有效部门。
- API 与 `report`、`rag_index` worker 用同版 app 镜像。评测 worker 内部直接创建 `RAGPipeline(mode="evaluation")`；索引通过普通认证上传投递到 `rag_index`，只用同版 app worker，无需额外 RAG 镜像。不需要同时保活两组 worker：索引全部终态后可按验收位安排，仅在确认前者停止且结果持久化后切换。API/worker 共享本轮暂存、索引、报告、V2 评测资产存储路径；尤其 `EVAL_RUNS_DATA_DIR` 必须可被写入者与读取者看见。
- 候选 API/worker 设 `RAG_MODE=local`、`ADAPTIVE_RETRIEVAL_MODE=hybrid`、`ENABLE_LLM_METADATA_EXTRACT=false`；仅在隔离 DB 显式配置 embedding、rerank 两个专项角色指向受限本机 8088 路径，embedding 维度 1024，无云生成或 rerank fallback。8088 不支持聊天，不能只用 `ENV_MODE=local` 替代绑定；隔离网络须仅允许既有本地模型路径且拒绝一般外网。如果不能证明不出网、同版、队列/存储/向量模型正确，停止并记录未验证。
- 下面 `post /api/...` 指已登录的候选管理端 BFF 自身同源路由；非交互 HTTP 验收按同一项目认证制式用合成凭据与本地 `Origin`、`X-Client-App: admin`，不回显 token；以正常浏览器发起优先。不要用底层容器的未授权 HTTP，亦不要向专用于原站的地址写入。

## 1. 上传一个合成文件，记录真实版本

保存下方 **原字节 UTF-8 无 BOM，末尾一个 LF** 为 `e04-travel-policy.txt`；不含真实个人或业务数据。

```text
合成制度：差旅报销
差旅报销须填写出差事由与项目编号。
```

1. `POST /api/rag/knowledge-bases`（super_admin），JSON 如下；`__DEPT__` 先绑定为当前合成租户知识部门列表中实际存在、当前管理员可使用的键。
```json
{"kb_id":"e04-synthetic","name":"E04 synthetic only","domain":"travel","owner_depts":["__DEPT__"],"audience":"internal"}
```
   验证创建回包的状态；如仅为草稿或未启动，合成管理员按正常目录路径 `POST /api/rag/knowledge-bases/e04-synthetic/activate`，确认其为启用的非别名库再上传。
2. `POST /api/rag/upload`（认证，不手填可信身份），multipart 字段 `file=@e04-travel-policy.txt;type=text/plain`、`kb_id=e04-synthetic`、`department=__DEPT__`，头 `Idempotency-Key: e04-fixture-upload-01`。要求 JSON `ok:true` 和 `upload_id`，HTTP 200 不代表已索引。然后同账号订阅 `GET /api/rag/upload/{upload_id}/stream`；若仅收到已提交或传输结束，不算通过。若状态为待审核，只走系统正常审批（`POST /api/rag/pending/{doc_id}/approve`），不要绕过；以文档终态核实。
3. `GET /api/rag/documents/{doc_id}` 必须返回本次文件、对应 `kb_id`、`doc.status=active`、真实 `doc.version_id` 与 `doc.hash`，`chunk_count>0`。保存实际 `doc.id`、`doc.version_id`、`doc.hash`，与本地 SHA-256 对照。再 `GET /api/rag/documents/{doc_id}/chunks`，确认批准引用语句在唯一可见片段中。该公开 chunks 路由的 `id` 为派生的 `doc_id:chunk_index`，**不是内部锚点**；可省略 `anchor_id` 让审核端按唯一引文解析，不能把这条派生 ID 填成 anchor，也不能照抄原仓库 fixture 的 ID。若 `version_id` 为空或引用命中多块就停止，不能把整数 `doc_version` 冒充版本标识。
4. 下载/使用文件只限本轮合成临时目录。若索引失败，不伪造文件/文档状态/向量。正文已激活但候选语料快照读不到一套数据时，先检查共用存储和队列、不执行评测提交。

## 2. 评测版本发布（同一隔离管理员）

在以下 JSON 中把 `__...__` 替换成上一步实际返回值。所有成功响应用原生对象或 `data` 解包，看响应类型和预期字段；不使用 URL、PG/报告中猜的 ID。

**POST /api/evaluation/v2/datasets**
```json
{"dataset_key":"e04-synthetic-rag","name":"E04 synthetic retrieval","domain":"rag","description":"Disposable single-document retrieval fixture"}
```

**POST /api/evaluation/v2/candidates**，创建后记 `candidate_id`、`revision`。
```json
{"source_kind":"manual","payload":{"input":{"query":"差旅报销须填写哪些信息？出差事由与项目编号是否都要填写？"},"metadata":{"query_type":"single_doc","tier":"regression","tags":["e04-fixture"]},"source_ref":{"dataset_key":"e04-synthetic-rag","module":"rag"}},"idempotency_key":"e04-positive-case-v1"}
```

**POST /api/evaluation/v2/candidates/{candidate_id}/review**（`expected_revision` 用实际数字；新建通常是 1），正文可省略 `anchor_id`，因为服务端从唯一引文计算锚点和哈希。响应必须有实际 `promoted_case_id`；`GET /api/evaluation/v2/cases/{case_id}/latest-revision` 查权威修订并确认审核证据的 doc/version/hash 与当前文档一致。
```json
{"expected_revision":1,"verdict":"approved","rationale":"仅合成隔离验证：核对已发布原文及本次版本。","expected":{"behavior":"answer","reference_answer":"出差事由与项目编号","required_facts":["出差事由","项目编号"]},"evidence":[{"kb_id":"e04-synthetic","doc_id":"__DOC_ID__","doc_version":"__DOC_VERSION_ID__","quote":"差旅报销须填写出差事由与项目编号。"}]}
```

**POST /api/evaluation/v2/datasets/{dataset_id}/versions** 发布此一题的 Golden 版本，`revision` 必须换成上一步实际 case revision，不可误用候选审核 revision。返回 `dataset_version_id`。
```json
{"version":"1.0.0","items":[{"case_id":"__CASE_UUID__","revision":1}]}
```

**POST /api/evaluation/v2/evaluators**；从响应取 `evaluator_version_id`，再 **POST /api/evaluation/v2/evaluator-versions/{evaluator_version_id}/publish**（无请求体）。
```json
{"evaluator_key":"e04-synthetic-evidence","version":"1.0.0","evaluator_kind":"evidence","config":{}}
```

**POST /api/evaluation/v2/suites**；取 `suite_version_id`，再 **POST /api/evaluation/v2/suite-versions/{suite_version_id}/publish**（无请求体）。当前 runner 的绑定名为 `evidence_quality`，不是 `retrieval_quality`；不加 `answer_quality`，否则切到生成路径。
```json
{"suite_key":"e04-synthetic-search","name":"E04 one-case retrieval","module":"rag","dataset_version_id":"__DATASET_VERSION_UUID__","version":"1.0.0","case_selection":{},"evaluator_versions":[{"evaluator_version_id":"__EVALUATOR_VERSION_UUID__","binding":"evidence_quality"}],"metric_policy":{"min_pass_rate":1.0},"security_policy":{},"minimum_valid_samples":1}
```

**POST /api/evaluation/v2/runs**；如当前候选浏览器不能选择运行模式/隔离 KB，用此 API 提交再浏览器查历史，不把 API 提交算成浏览器发起已验。设置去重 `request_id`，这个请求可以用 `offline`，决不能依赖默认 `self+ragas`。
```json
{"suite_version_id":"__SUITE_VERSION_UUID__","evaluation_target_id":"rag","dataset_version_id":"__DATASET_VERSION_UUID__","kb_id":"e04-synthetic","evaluation_mode":"offline","request_id":"e04-positive-run-0001"}
```

## 3. 检查与阴性对照

- 只认可执行进入真实检索路径。轮询 `GET /api/evaluation/v2/runs/{run_id}`（等待终态但设上限）和 `GET /api/evaluation/v2/runs/{run_id}/results`、`GET /api/evaluation/v2/runs/{run_id}/results/{case_id}`。预期本题命中真实版本的该引文，逐题有 `trace_id`，没有生成答案；同 ID 对照 `GET /api/observability/traces/{trace_id}` 与隔离 DB 权威 `public.trace_store` 和 `evaluation_v2.eval_case_results`。普通员角色必须不能查看权限外的逐题/运维详情。若检索命中或质量不如预期据实记录；不替换为 mock。
- **严格阴性对照，不改上述 Golden**：确保先取到真检索结果和同 ID Trace。对同一证据结果另跑本地报告断言，先以真实 `doc.id`、真实引文断言命中，再把预期命中 ID 换成确定不存在的 `e04-intentional-missing-document`，断言必失败。附真实 Trace ID；不写回评测结果、也不称系统本身执行失败。这条对照确定性证明检查没有把任意检索项当成功证据，不依赖模型评分。
- **若需要系统自己生成“不达标”的同 ID 逐题记录**：仍复用这一题一文件和同一查询，在该隔离库用 `POST /api/evaluation/v2/cases/{case_id}/revision-candidates` 建修订候选（原查询原样，`{"query":"差旅报销须填写哪些信息？出差事由与项目编号是否都要填写？","idempotency_key":"e04-counterfactual-case-v1"}`），审核 `expected={"behavior":"refuse","reason":"no_evidence"}` 且 `evidence=[]`，用理由明确标记为反事实的测试对照而非可用知识真值。将此修订发布为题集 `1.0.1`，以新方案版本引用，并用新的请求 ID、相同 KB/`offline` 执行。该故意错标不依赖额外文档；若相关证据可信度未达门槛，runner 可能仍判拒答通过，故不能预先声称 FAIL。无论通过或不达标，只有进入真实检索并有同编号记录才算真实 Trace；不能把它当执行异常或用该反事实污染真实题集。若要证明真正故障而非低质量，另按 E04 手册只在 QA 独立持有的模型访问路径安全注入，不能停共用 8088。
- 整页两清单：应有运行状态、逐题裁决、可读的题面/预期/命中证据、同 ID Trace 链接和可理解的缺 Trace 提示；不应有原始 JSON、内部路径/凭据、模型回答占位假成功、其他租户数据或把低质量写成“执行未完成”。刷新同运行，桌面与 390px 打开/退出抽屉，不以一个组件替代完整流程。

**静态锚点：** `rag_upload_subroutes/routes.py`、`rag_documents.py`、`evaluation_subroutes/{schemas,datasets,evaluators,runs,base}.py`、`backend/evaluation_v2/{capabilities,runner}.py`、`backend/evaluation/runners/rag.py`。已用实际 Pydantic DTO 和 runner capability 在内存验证全部 8 个 JSON 块（7 个 Evaluation DTO；知识库路由另做手写字段校验）及绑定。上述合成正文的预期 SHA-256：`e0e3eee9d267f4083c0fd1e2b88086de66c9b3ff169f2bb85fc51a81faad25ac`。本轮没有运行结果。
