# E04 逐题结果与 Trace：隔离复验手册

**结论（源码核对，尚未实跑）：** 最短可行路径是 V2 RAG 的已发布、仅检索方案：真实检索会创建并保存逐题 Trace，managed retrieval 明确跳过答案生成。上线前仍须看清候选镜像、跨容器模型绑定和语料快照是否就绪；不假定本机 8088 能聊天。旅游供应商模拟虽可通过真实队列、数据库运行并得到达标/不达标，但不产逐题 Trace；SQL、客服、E2E 离线合同也不是替代证据。

## 1. 版本和隔离前置

- 企业助手释放 Docker 再开始。记录候选管理端 BUILD_ID、API/worker 同一候选镜像摘要/基础 revision + 补丁标识，RAG 检索侧实际版本、APISIX 版本与项目；只绑定回环端口。新建隔离 PostgreSQL/Redis/报告/语料资产目录；API 与 report worker 共享本次报告/语料资产，不用原站/其他 QA 的库、索引或卷。只用合成管理员与合成只读账号；现有 V2 worker 仅支持 default 租户，须在物理隔离的空数据库中使用该租户，不用原站 default。前置不满足就报告阻塞。
- 8088 仅 embedding/rerank：GET /healthz 可确认模型就绪；既有 Docker Desktop 本机绑定目标为 host.docker.internal:8088，不要填容器的 127.0.0.1。核对 worker、处理索引的进程和启动端使用同一真实 embedding/rerank、维度、知识库及无云兜底的配置；不放开整个隔离网络的外部访问，不读/打印任何现网凭据。若当前隔离网络无法只接这两个本地模型端点，停在预检，不改系统信任、不新加域名、不替换为真云模型。
- 运行选 evaluation_mode=offline；方案使用检索绑定，不包含 answer_quality，禁止 RAGAS/Judge/MultiQuery，不开 full_trace。注意：方案的绑定和 API 运行模式是两层，两处都要核对。backend/evaluation_v2/runner.py:_legacy_dataset 以 answer_quality 决定 answer 或 retrieval；backend/evaluation/managed_execution.py:execute_binding 和 backend/evaluation/mode.py 决定在线/Judge；backend/evaluation/runners/rag.py:managed_retrieval 跳过 generate_answer。没有验证独立的生成模型，所以这轮**不是答案质量验证**。

## 2. 最小真用例

- 已核过的非 production_log 题：backend/evaluation/datasets/rag_enterprise_v1/cases.jsonl 的 REG-020，来源 backend/evaluation/fixtures/rag_100_docs/files/pdf/policy_差旅费管理办法_v3.pdf。「按现行差旅制度提交报销单，除发票外还必须注明什么信息？」标准预期「出差事由与项目编号」。只把这一份 fixture 导入独立知识库；若 PDF 索引依赖未齐，等价合成 UTF-8 小文档「差旅报销须填写出差事由与项目编号」，仅用其作为本轮独立题集的证据，不回写官方题集。
- 等文档真实激活、索引完成后，以**本次**知识库 ID、doc_id、实际已激活版本、file_hash 和实际 chunk 生成 Golden evidence；绝不直接照搬 REG-020 的历史 doc_id 82324c27b6 / chunk 82324c27b6_0。V2 POST /runs 启动时会对照捕获的固定语料校验知识库、文档、版本与内容哈希，不符会在执行前拒绝，因而没有逐题 Trace。
- 用管理端正常发布流程或同版认证 API 建独立临时题集、审核样本、冻结数据版本、发布检索 evaluator 和方案。相关后端路由相对 V2 前缀 /evaluation/v2：POST /datasets、/candidates、/candidates/{candidate_id}/review、/datasets/{dataset_id}/versions、/evaluators、/evaluator-versions/{id}/publish、/suites、/suite-versions/{id}/publish。用 GET /suites 核对实际版本，确认向导选「知识检索／RAG」后只有兼容的题集。API 兜底：POST /evaluation/v2/runs 显式传 suite_version_id、evaluation_target_id=rag、dataset_version_id、kb_id、evaluation_mode=offline、request_id（8–100 字符），不依赖默认 self+ragas。根据当前 UI/API 支持选择一题或达到方案最少有效样本数；不靠假造费率、权限或放松质量门禁使它绿。
- 正常样本：用上述真实查询，从管理端提交。预期「检索成功且命中正确证据」；界面应有标准预期/实际命中证据及评分，无生成答案应明确标「仅检索，不生成答案」。
- 失败样本要有独立运行/请求 ID。优先用真实依赖故障：仅当本次 QA 独立持有模型桥接/故障点，且能在语料快照锁定后、逐题已进入 runner 时安全隔离该 QA 路由，才验证检索调用故障，随后恢复该桥接；不停止共享 8088、不动旧 Docker。源码在真实相似度查询前创建 rag_eval Trace，进入异常分支且 trace 非空时保存该 ID 和 error_stage；网关、预检、队列或索引前置失败没有这个保证，记为 E04 尚未验证。若检索降级后仍给出结果，照实区分“降级”“业务不达标”“执行错误”。若没有独立故障注入能力，跑一个事先登记的仅检索质量对照（例如问题明确应无证据，并保留独立错误分类）；不能把它当作真正运行故障，不能用模拟旅游失败冒充逐题 Trace。
- 同一题（失败后原样重试时要换 request_id）要区分已进入执行与发布校验失败。即使 gate 是 INVALID（有效题量不足、基础设施故障等），也要独立记录逐题状态，不能把“完成”或“报告可查看”写作质量通过。

## 3. 四方对账与整页双清单

1. 在「运行评测 → 历史 → 同一评测对象 → 同一运行」选择逐题「查看」，记录 run_id、case_id、revision、逐题状态及 Trace。刷新进入同一运行后再打开；点击 Trace 进入观测的 Trace 筛选，打开匹配完整 ID，而不是以列表展示近似 ID 为通过。
2. 同一借由前端 BFF 的授权 V2 API：GET /runs/{run_id}、GET /runs/{run_id}/results、GET /runs/{run_id}/results/{case_id}。详情返回脱敏 result、case_revision、trace_id；接口会复核索引行与报告文件状态一致。DB 只在本次隔离库查询：SELECT run_id,case_id,result_status,trace_id,failure_stage FROM evaluation_v2.eval_case_results WHERE run_id = '<run UUID>'; 同一逐题 Trace 必须也是管理端观测后端真实写入记录（查看同一 ID 的 rag_eval Trace 及检索步骤错误或正常状态）。注意 Trace 写入异步，先给有限等待，不人为补写 ID。
3. **该出现**：导航与返回、真实版本/对象/题集、加载/空/错误反馈、题目、预期、实际检索证据、得分口径、有效的同 ID Trace 链接、窄屏可滚动抽屉、关闭后焦点回来。普通角色只应获得合理无权提示，不能加载逐题/观测 API。
4. **不该出现**：原始 JSON/堆栈/prompt/模型凭据/其他租户样本、不存在的 Trace 链接、把无生成误说有模型回答、把“执行错误”显示成“不达标”。**审代码已发现待复验的 UI 缺口：** EvaluationV2RunCaseDetailButton.tsx 的「模型回答」在无 answer 时调用 textValue(actual)，这个函数会格式化整个脱敏 actual 对象；标准证据、阶段记录也有同类回退，且 error_msg 直接渲染。真实检索详情很可能默认铺结构化 JSON；若浏览器确认，E04 标 FAIL 并先做定向界面修复，不因 API 脱敏便报整页 PASS。
5. 没有 Trace 的正确行为是明确提示未记录且不链接，不能只判定按钮不存在便算可诊断。当前按钮的链接以 detail.trace_id 条件渲染，检查缺失时是否需要补可读提示。记录离线、真检索、浏览器、数据库分别什么结论。

源码锚点：backend/evaluation_v2/runner.py:_legacy_dataset / _case_result_payload；backend/evaluation/runners/rag.py（rag_eval Trace、异常分支）；backend/app/api/routes/evaluation_subroutes/runs.py:get_eval_run_case_detail；frontend-admin/src/components/workbench/evaluation/EvaluationV2RunCaseDetailButton.tsx:CaseDetailContent。此文件所述为执行准备，未启动任何容器、运行浏览器、送模型或访问数据库。
