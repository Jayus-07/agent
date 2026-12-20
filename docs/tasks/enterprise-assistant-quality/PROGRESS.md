# 进度

## 2026-11-15：接续实施

- 工作树：C:\Users\wh\.codex\worktrees\assistant-review-fixes\agent
- 分支：codex/assistant-main-followup-20261114
- 基线 HEAD：19eecf23302103f8431b9f2d59df43f6d9a0d202
- Git 状态中保留未跟踪的 .playwright-mcp/；不操作 evaluation-center-ui 工作树或共享知识库。

### 已完成的代码阶段

- SQL 结果卡片已接入 SSE、会话历史和企业助手页面，覆盖指标/趋势/排名/明细的展示与展开、CSV 导出；对完全对应的 SQL Markdown 表格去重。
- SQL 结果载荷有列数、行数、单元格和整体大小上限；失败结果、SQL 文本和大对象引用不作为结果卡下发。
- 本次确认项目 SQL Golden SC-117 将商品级退款率定义为退款金额除以商品销售额。修正旧“高退款率=退款次数”的示例，新增分别按商品聚合后关联的退款率示例，补齐退款率的候选事实表，并同步 Generator Prompt 与 schema 描述。
- 分类销售额示例仅匹配含明确明细计算和取消订单条件的问法，且必须具备其全部表；移除会把“退款最多”误当退款次数的含糊别名。
- .github/workflows/rag_smoke.yml 已纳入 backend/tests/sql/test_sql_router_examples.py。
- SQL 图表遇到缺失数值时改为显示明细表，避免折线跨过空档造成连续趋势的错觉。
- 前端 SQL 结果卡已显示行数时，答案区折叠完全重复的“查询成功，共 N 行/无符合数据（0 行）”模板句；保留自然语言结论、标题和其他上下文。
- 企业助手引用来源卡改为展示可对应正文 `[n]` 的编号、章节和页码，隐藏面向调试的相关度分数；PDF 有文档 ID 和页码时复用已有鉴权预览抽屉。
- Reporter 文本协议解析保留来源引用编号并按编号排序，避免前端引用卡不能准确对应正文编号。

### 已有验证证据

- 本阶段定向 SQL 示例/路由测试：12 passed（python -m pytest --noconftest -q backend/tests/sql/test_sql_router_examples.py）。
- 本阶段变更 Python 文件 py_compile 通过。
- 合并复跑 SQL 路由/示例、SQL 离线评测和 SQL Golden validator：27 passed（backend/tests/sql/test_sql_router_examples.py、backend/tests/evaluation/test_sql_eval.py、backend/tests/sql/test_golden_validator_gate.py）。
- 最新合并复跑 SQL 路由/示例、SQL 离线评测、SQL Golden validator 与 Conversation-first 关键路由/会话 ID 用例：80 passed。
- 补强退款率/退款次数分离断言后，SQL 示例与路由测试复跑：12 passed。
- Conversation-first 定向检查：普通对话与工具路由、会话 ID、产品能力边界、知识追问路由共 53 passed。
- RAG 来源定位/编号与反序列化定向检查：`backend/tests/rag/test_chunk_pages_locality.py` 21 passed。
- 跨后端 RAG done.sources、来源定位、SQL SSE 结果、Reporter 降级披露和消息元数据/历史载荷定向组合：5 个文件 61 passed；其中新增检查确认引用编号、页码和 doc_id 从 RAG step output 到 SSE `done.sources`。
- 引用来源卡和 SQL 图表/结果卡定向检查：三个 Vitest 套件 13 passed；覆盖引用卡预览触发、引用编号/页码展示、图表选型、缺值回退、明细切换和截断提示。
- SSE/历史状态、引用和 SQL 结果卡相关前端 6 个套件：63 passed（包含修正夹具后的复跑）；SQL 回答区重复行数收敛的定向覆盖也在其中。
- 修正 `chat.test.ts` 两处过期的澄清事件测试夹具（补齐协议必需字段；保留原有断言）。最新 `npx tsc --noEmit --pretty false` 只剩一项客服页面测试既有类型错误，未修改客服模块；本次实现和会话 store 无类型错误。类型检查整体仍失败，不能记为通过。
- RAG smoke workflow 合同检查：`tests/evaluation/test_rag_ci_workflow_contracts.py` 6 passed；`git diff --check` 通过。
- git diff --check 通过；smoke 清单已加入结果卡、消息历史编解码和 SQL 示例/路由测试。
- 此前结果卡阶段的定向后端测试 50 passed；前端五个相关套件 57 passed；git diff --check 通过。
- 完整 TypeScript 检查曾报告 3 个不在本次改动范围的既有错误；不代表本次类型检查通过。

### 未完成/下一步

1. SQL Golden 静态与离线校验已过；真实数据库结果级准确性待共享运行安全窗口。
2. Conversation-first 单测与产品隔离定向测试已过；API/SSE/历史连续性和真实页面仍待验。
3. 对 RAG 检索与引用做只读核验：确认有效索引代次/文件、候选证据与用户可见引用；不改资料。
4. 完成企业助手回复的用户体验验收，区分组件测试与真实页面/API 验收。
5. 共享 Docker、真实业务数据和真实 Provider 链路未验收前，整体状态保持 UNVERIFIED。

### 本次续做状态

- 引用编号和来源卡的本地往返链路已验证；仍未证明实际在线 RAG 本轮引用来自当前有效索引中的正确段落。此前只确认过一次检索降级 Trace（重排器约 4 秒超时）；Trace 中实际文档身份尚未核验。
- SQL 语义示例/Golden 关联和自适应卡片已覆盖离线行为；真实 SQL 结果级正确性、实际 SSE 与历史会话恢复仍需安全运行窗口。
- 页面/API 全流程、真实多轮会话连续性尚未验收；这不是组件测试通过即可替代的项。
- 当前代码与离线测试可以继续推进；另一个会话占用共享资料链路验收期间，不启动或重建共享 Docker。

## 2026-11-15：继续实施与引用回看补齐

- SQL 示例匹配增加否定范围识别，避免“不要查库存低于安全库存”等反向约束仍误命中相似示例；同时覆盖“不要查退款次数，改查最近 30 天订单量”的后续正向意图。
- 增加 SC-117 SQL 示例与 Golden SQL 的归一化一致性检查，验证商品退款率按退款金额 / 商品销售额计算，并先聚合后关联。SQL 示例、离线评测和 Golden validator 合并定向复跑：29 passed；相关 Python 文件 `py_compile` 通过。
- 发现非 PDF 引用即使有 `doc_id` 也无法从用户界面回看原文。复用既有双重鉴权原文件接口，新增 Markdown、TXT、CSV、JSON、XML、HTML 的纯文本预览；PDF 仍走 pdfjs 页码预览。文本内容按 React 文本节点显示，不执行 HTML；超过 20 万字符时截断并提示。未给 DOCX/XLSX/PPTX 增加未经验证的预览行为。
- 来源卡片和预览抽屉定向测试：`npx vitest run src/components/chat/SourceCard.test.tsx src/components/chat/SourcePreviewDrawer.test.tsx`，6 passed；覆盖文本引用可打开、无文档 ID/不支持的二进制来源不可点、授权请求头与纯文本安全呈现。
- `git diff --check` 通过。全前端 `npx tsc --noEmit --pretty false` 仍被既有 `src/cs2/customer-service-page.test.tsx:118` 类型错误阻断；本轮企业助手变更没有新增类型诊断，整体类型检查不能标记通过。
- 最近只读环境检查：另一个资料链路线程仍为 active；共享 `agent` Compose 项目有 20 个 running、1 个 restarting 容器，Windows 可用内存约 3.09 GB，Redis DB 1 的 `rag_index=0`、`agent=0`。遵守不并行重启/重建共享服务的要求，本次没有发起共享 API、SQL、RAG 或浏览器业务验收，没有修改资料、索引或其他工作树。
- `.playwright-mcp/` 证据目录继续保留。整体仍为 UNVERIFIED：真实数据库结果、在线检索引用和 Trace、Conversation-first API/SSE/历史连续性、企业助手真实页面回复体验都需在资料验收线程释放共享运行环境后继续核验。
- 继续审查 SQL 结果图表选择时发现，英文列名子串 `time` 会把 `lifetime_value` 误判为日期轴，可能将数值误画成趋势图。已改为识别明确日期字段边界或日期值格式，不确定时回退表格，并增加 `lifetime_value` 与 `orderDate` 紧凑年月回归用例；`npx vitest run src/components/enterprise-assistant/sqlResultPresentation.test.ts src/components/enterprise-assistant/SQLResultCard.test.tsx`：12 passed。
- Conversation-first 复核发现切换会话或离开页面后旧 SSE 可能继续运行；并且切换时只清空流状态会丢掉已生成片段。现在按活动 session/request 立即中止前端流并请求 `/chat/agent/abort`，把部分回答与 Trace 固化到原会话；终态答案不再被部分文本覆盖。`npx vitest run src/hooks/useSSE.test.tsx src/store/chat.test.ts`：46 passed，覆盖切换、页面卸载、停止和迟到事件隔离。全前端 TypeScript 检查仍只有客服测试文件 `src/cs2/customer-service-page.test.tsx:118` 的既有错误；`git diff --check` 通过。
- 扩展完成态竞争用例后，SSE/store 合并复跑为 47 passed。后端取消路由定向检查首次复现 401 的真实原因是本机配置了 `GATEWAY_TRUST_SECRET`，旧测试夹具只发用户头、没有模拟网关信任头；已让夹具显式使用测试密钥并补上信任头，不改生产身份校验。`D:\Python\python.exe -m pytest backend/tests/api/test_chat_stream_hardening.py -k abort -vv --tb=short -x --timeout=60 --timeout-method=thread`：4 passed，13 deselected。
- 本轮最新环境复核：`验收资料覆盖、切分与 Trace` 仍是 active；共享 Compose 项目仍为 20 running、1 restarting，Windows 可用内存降至约 1.75 GB（低于 2 GB）。Redis 队列只读查询返回 `NOAUTH`，没有取用或暴露凭据，因此队列状态未知。未启动/重建共享服务；真实 SQL、RAG 与页面验收继续待共享安全窗口。
- 补充验证前端实际调用的 Agent 专属取消路由：新增用例构造正确产品、租户、用户、session、request 作用域，确认 `POST /chat/agent/abort` 只触发对应 stop event；单测 1 passed。此前 `/chat/abort` 前缀兼容与身份隔离用例 4 passed。
- SQL 结果载荷再次对照 `execute_sql_tool` 的统一成功封套，发现其业务计数键为 `data.total`，而结果卡只读 `row_count`。现兼容两种后端契约，新增“只带部分 rows、total 更大”回归，避免把展示行数冒充总行数；`D:\Python\python.exe -m pytest --noconftest -q backend/tests/orchestration/graph/test_sql_result_cards.py`：6 passed。
- 本轮重新检查资料验收线程仍 active；共享 Compose 为 20 running、1 restarting，Windows 可用内存约 2.25 GB。未启动服务或访问共享业务链路，在线验收继续等待安全窗口。

## 2026-11-15：SQL 回复卡片与文本去重

- 将 SQL 回复体验收敛为分层呈现：先保留自然语言结论，再展示自适应结果卡；只有能与结构化结果确认一致的 Markdown 表格、行数和截断说明才折叠。结果载荷不完整时继续披露实际展示范围。
- 对照 Reporter 与结果卡发现两个重复/误导点：超过 20 行时 Markdown “仅显示前 20 行”脚注与卡片重复；上游报告的总行数大于已返回行数时，固定“查询成功，共 X 行”可能把预览行数说成总数。现在按卡片总数/展示数匹配折叠固定提示；截断脚注还要求卡片确实含有同样数量的预览行，否则保留原文。
- SQL 回复展示定向验证：`npx vitest run src/components/enterprise-assistant/assistantAnswerPresentation.test.ts src/components/enterprise-assistant/sqlResultPresentation.test.ts src/components/enterprise-assistant/SQLResultCard.test.tsx`，3 个文件、21 tests passed；覆盖结论保留、重复表格/计数/截断脚注折叠及无法确认时保留提示。`git diff --check` 通过。
- 该验证是离线组件级验收，不替代真实 SQL 结果、SSE/历史恢复和浏览器中的完整用户体验验收；共享资料链路会话仍 active，本轮未触碰共享服务或数据。
- 继续核验 RAG 低置信提示时发现，它无条件建议“点击下方来源核实”，而页面在没有结构化引用卡时没有可点击目标。现在企业助手和普通聊天都按本条消息是否含来源卡选择提示：有来源时引导打开原文，无来源时建议补充资料/业务/时间范围；检索降级等稳定状态仍显示自己的专属处理建议。单独组件测试 5 passed；与 SQL 卡片/回复展示合并定向复跑：`npx vitest run src/components/enterprise-assistant/assistantAnswerPresentation.test.ts src/components/enterprise-assistant/sqlResultPresentation.test.ts src/components/enterprise-assistant/SQLResultCard.test.tsx src/components/shared/RagAnswerHint.test.tsx src/lib/ragAnswer.test.ts`，5 个文件、26 tests passed。全前端 `npx tsc --noEmit --pretty false` 仍只报告既有 `src/cs2/customer-service-page.test.tsx:118` 类型错误；`git diff --check` 通过。
- SQL 趋势/排名图使用明确带 `%` 的字符串数据时，数值解析原先会去掉百分号，坐标轴和悬浮提示也没有补回。现只依据该列值是否都显式带 `%` 决定展示后缀；没有猜测其他单位。SQL 回复与 RAG 提示定向套件复跑为 5 个文件、27 tests passed；`git diff --check` 通过。类型检查仍只有既有客服测试 `src/cs2/customer-service-page.test.tsx:118` 错误。
- 多指标时间趋势原来共用一条纵轴；销售金额和退款率等不同单位会被放在同一尺度比较。现在每个数值指标单独绘制趋势小图，标题带字段名，坐标轴按该列显式单位格式化；时间分类仍取自同一查询结果。加入“销售额（元）+退款率（%）”组件用例；SQL 回复与 RAG 提示定向套件 5 个文件、28 tests passed，`git diff --check` 通过。全前端类型检查仍被同一个既有客服测试错误阻断。

## 2026-11-15：历史恢复保留答案展示状态

- 对照 SSE 与历史恢复确认：结束会话时原先只持久化 SQL 结果卡；RAG 来源卡、拒答状态、置信度和回复归因仅在当前 SSE 中，刷新/恢复会话后丢失。
- 新增 SSE/持久化共用的答案展示元数据提取函数。Runner 保存同一份 SQL 结果、来源、RAG 状态/置信度和回复归因；历史 API 仅对白名单 assistant 字段输出，来源字段做数量、长度、页码、分数校验，不泄露其他内部元数据；前端恢复后重建来源卡与提示。
- 定向验证：`D:\Python\python.exe -m pytest --noconftest -q backend/tests/rag/test_rag_answer_status.py backend/tests/memory/test_message_codec.py backend/tests/orchestration/graph/test_runner_trace_finalize.py`：40 passed；`npx vitest run src/store/chat.test.ts src/components/shared/RagAnswerHint.test.tsx src/components/chat/SourceCard.test.tsx`：3 个文件、44 passed。`git diff --check` 通过。
- 全前端类型检查仍只报告既有 `src/cs2/customer-service-page.test.tsx:118` 错误。此项是离线 Runner/序列化/API payload/前端 store 验收；真实刷新页面、来源预览权限和在线 RAG Trace 仍待共享环境安全窗口。

## 2026-11-15：历史重复回答合并展示元数据

- 回看历史去重逻辑发现，旧前后端双写会生成内容相同的连续 assistant 消息；恢复时直接丢弃后一个副本，可能连同 SQL 结果卡、RAG 引用和置信提示一起丢失。
- 调整为仍只显示一条相同回答，但把后续非空的来源/SQL 结果和已记录的状态、置信度、回复归因并入保留消息，不改变用户消息去重行为。
- `frontend/src/store/chat.test.ts` 增加首个副本缺少元数据、后续副本包含 SQL/RAG 展示信息的回归用例；`npx vitest run src/store/chat.test.ts`：1 个文件、38 tests passed；`git diff --check` 通过。
- `npx tsc --noEmit --pretty false` 仍只报告既有客服测试错误 `src/cs2/customer-service-page.test.tsx:118`；未出现本次企业助手改动的新类型诊断。全量类型检查整体仍为失败状态。
- 该修复扩大了历史恢复的离线覆盖；在线会话历史与页面刷新仍待共享环境安全窗口核验。

## 2026-11-15：SQL 自然语言摘要带入实际结果

- 核对结构化 SQL 的摘要调用发现，原摘要上下文只有表名和行数，没有查询问题、时间字段或指标值；因此卡片虽有数据，正文的一句话结论却无法具体回答用户。
- 摘要现在读取最多 3 行、6 列的实际返回值，兼容 SQL Agent 直出和 `execute_sql_tool` 的 `data.total` 封套，并附上原问题。提示词要求只回答数据支持的内容，不猜单位、时间范围和趋势，空结果或信息不足时如实说明。
- 定向验证：`D:\Python\python.exe -m pytest --noconftest -q backend/tests/test_reporter_prompt_contract.py backend/tests/agents/test_reporter_result_kind.py`：19 passed；覆盖 SQL 工具封套与 Agent 直出值、真实列值、0 行、缺明细和“总数大于预览”时的准确描述。Reporter 与 Prompt Registry `py_compile` 通过。
- 这是提示词输入与摘要上下文的离线验证，尚未通过真实模型确认实际措辞；真实 SQL/用户端展示仍待共享运行环境释放后验收。
- PromptService 可读取数据库中的已发布模板覆盖 YAML 默认值；未修改共享提示词数据，线上/共享实例是否使用新文案需在安全窗口核对当前 prompt 版本并走项目发布流程。

## 2026-11-15：SQL 卡片拦截不安全的大整数

- 检查图表解析时发现，数字字符串中的超长整数会回退表格，但已被 JSON 解析成 JavaScript `number` 的不安全整数仍可能进入图表并被四舍五入；表格和 CSV 也会显示这个无法确认原值的数字。
- 不安全整数现在不参与图表；表格隐藏对应值并说明精度问题，同时禁用可能导出错误数值的 CSV。正常后端大整数以字符串传递时仍保留原值。
- 定向验证：`npx vitest run src/components/enterprise-assistant/sqlResultPresentation.test.ts src/components/enterprise-assistant/SQLResultCard.test.tsx`：2 个文件、16 tests passed；覆盖大整数图表回退、表格提示与 CSV 禁用。
- 全前端 `npx tsc --noEmit --pretty false` 仍仅有既有错误 `src/cs2/customer-service-page.test.tsx:118`；未出现此次 SQL 卡片改动的新类型诊断。
- 这是前端防止精度错误扩散的离线检查；真实页面与数据库返回格式仍需在线验收。

## 2026-11-15：续验环境状态

- 重新读取资料验收会话 `验收资料覆盖、切分与 Trace`：状态为 notLoaded，最近一轮标记 failed，原因是 Codex 用量限制；没有向该会话发送消息，也未操作它的工作树。
- 共享 Compose 仍为 20 个 running、1 个 restarting，主机可用内存约 1.84 GB（低于 2 GB）；本轮未发起 API/RAG/SQL 页面验收，未启动、重建或重启服务，也未读写共享知识库。
- `.playwright-mcp/` 继续保留；待共享 Redis/资源状态恢复且资料链路验收可协调后，再做真实 SQL 结果、RAG 引用/Trace 和 Conversation-first 页面验收。

## 2026-11-15：非拒答 RAG 状态仍提示低置信度

- 核对 RAG 状态码发现前端按“answerStatus 是否为空”判断是否提示低置信度；非拒答状态（如 `ok`）会压掉 0.6 以下的核实提示。
- 现仅在存在已知拒答行动建议时优先展示该建议；普通/未知状态仍按置信度显示核实提示，并根据是否有引用给出可执行的下一步。
- `npx vitest run src/components/shared/RagAnswerHint.test.tsx src/lib/ragAnswer.test.ts`：2 个文件、6 tests passed。
- 复跑全前端 `npx tsc --noEmit --pretty false` 后仍仅有既有客服测试 `src/cs2/customer-service-page.test.tsx:118` 类型错误；SQL 卡片和 RAG 提示没有新增类型诊断。

## 2026-11-15：SQL 非零总数不能误报为空结果

- 核对后端成功结果封套发现，`total` 可大于 0 而预览 `rows` 为空；前端旧逻辑只检查预览行数，会把这种情况显示成“没有匹配记录”。
- 现在卡片区分三种情况：总数为 0 才说无匹配；总数非零但无预览行时说明有结果、明细暂不可展示；载荷因消息上限被截断时说明展示受限。
- 后端结果卡提取测试：`D:\Python\python.exe -m pytest --noconftest -q backend/tests/orchestration/graph/test_sql_result_cards.py`，7 passed。前端卡片和图表测试：`npx vitest run src/components/enterprise-assistant/SQLResultCard.test.tsx src/components/enterprise-assistant/sqlResultPresentation.test.ts`，2 个文件、17 tests passed。
- 全前端 `npx tsc --noEmit --pretty false` 仍只有既有客服测试错误 `src/cs2/customer-service-page.test.tsx:118`；本轮 SQL 卡片改动没有新类型诊断。

## 2026-11-15：会话历史 SQL 结果限容与白名单

- 对照 RAG 来源历史 payload 的白名单检查，发现 SQL 结果却直接透传数据库里的 `sql_results`；旧/异常 metadata 可额外带内部 SQL 字段、嵌套对象或超大数据。
- 历史接口现在仅输出卡片字段，最多 3 个结果集、12 列、20 行、单元格 160 字符和 48 KiB；大整数转为文本，异常嵌套单元格清空并标记截断，截去的列数也会如实写入。
- 定向验证：`D:\Python\python.exe -m pytest --noconftest -q backend/tests/memory/test_message_codec.py`：7 passed，覆盖 SQL 内部字段剔除、结果维度/总字节数上限和异常单元格处理。

## 2026-11-15：多步 RAG 引用编号统一

- 离线复现 Reporter 的引用错配：每个 RAG 步骤都从 `[E1]` 重新编号，报告直接拼接参考文献，而 SSE `done.sources` 只提取第一步；多步问答可能让正文、来源清单和企业助手来源卡展示不同资料。
- 多步汇总前为来源分配整轮唯一编号，按文档和页码/章节定位复用相同证据；同步重写 RAG 正文标记、合并参考文献和来源卡数据。单步 RAG 快速透传保持不变；多步 RAG 改走统一汇总，涵盖 LLM 与无 LLM 两种路径。
- 新增回归覆盖两步输出都含 `[E1]`、局部 `[E2]` 映射、最终引用清单、来源卡编号，以及 LLM 提示输入中的统一引用编号。
- 加入“旧索引无 doc_id、不同步骤同名同页文件”回归：身份不确定时按步骤分别保留，避免把两个来源合并。`D:\Python\python.exe -m py_compile backend/agents/reporter/reporter.py backend/tests/agents/test_reporter_multi_rag_citations.py` 通过；Reporter、提示词契约、RAG 页码引用和回复归因组合定向测试 `D:\Python\python.exe -m pytest --noconftest -q backend/tests/agents/test_reporter_multi_rag_citations.py backend/tests/agents/test_reporter_result_kind.py backend/tests/test_reporter_prompt_contract.py backend/tests/rag/test_chunk_pages_locality.py backend/tests/orchestration/graph/test_reply_source.py`：62 passed；`git diff --check` 通过。
- 经 `make_done_event` 验证浏览器最终消费的 SSE 完成载荷：断言 `done.answer` 与 `done.sources` 同时保留统一编号；覆盖 LLM 汇总、无 LLM 回复和旧索引身份缺失情形。
- 此为离线引用映射验收，不证明真实检索命中了正确资料或有效索引。共享资料链路仍由另一会话占用；在线 RAG/Trace、真实 SQL 和完整 Conversation-first 页面验收继续标为 UNVERIFIED。

## 2026-11-15：SQL 高精度小数保真

- 核对 SQL SSE 载荷到前端图表选型的精度边界：`Decimal` 作为原始十进制文本传输；超过 15 位有效数字的金额不转成近似图表数值，退回表格展示。
- 新增后端 Decimal SSE 单测，锁定 `1234567890123456.7800` 的尾随零和全部有效位；新增前端表格回归，确认精度不够时不画图且明细仍逐字显示原值。
- `D:\Python\python.exe -m pytest --noconftest -q backend/tests/orchestration/graph/test_sql_result_cards.py`：8 passed；`npx vitest run src/components/enterprise-assistant/sqlResultPresentation.test.ts src/components/enterprise-assistant/SQLResultCard.test.tsx`：2 个文件、19 passed；相关 Python `py_compile` 和 `git diff --check` 通过。
- 这是载荷和前端组件级保真验证，仍未覆盖真实数据库驱动返回类型和真实页面；真实 SQL 结果级正确性继续为 UNVERIFIED。

## 2026-11-15：摘要不再把长数值截断后当成事实

- Reporter 原来把 SQL 样例值截到前 80 个字符后仍交给模型；长金额/高精度数值会变成错误前缀。现在这类值从摘要样例中省略并明确标记“值过长，未纳入摘要；请查看结果明细”，不提供不完整数字作为事实。
- 同时收敛摘要总长度：只保留完整事实段，超过 4000 字时明确说明后续结果未纳入；BusinessInsight 长摘要也整段省略，不再截断成可能失真的半句话。
- 摘要提示词明确要求模型不得引用被省略的值或内容，问题依赖时引导用户看明细；新增高精度 Decimal、总长度整段裁切和长 BusinessInsight 回归。
- Reporter 提示词契约、结果渲染和 SQL SSE 结果定向测试：`D:\Python\python.exe -m pytest --noconftest -q backend/tests/test_reporter_prompt_contract.py backend/tests/agents/test_reporter_result_kind.py backend/tests/orchestration/graph/test_sql_result_cards.py`：30 passed；Reporter 和测试 `py_compile` 通过；`git diff --check` 通过。
- PromptService 可能优先读取数据库中已发布模板；没有修改共享 Prompt 数据。代码侧已经不再把长值前缀传给模型，但部署环境的实际提示词版本及模型最终措辞仍需在安全窗口验证。

## 2026-11-15：SQL 摘要标清预览范围

- Reporter 只把最多 3 行交给一句话总结；此前没有说明它们是样例，模型可能把前三行当全量数据回答“最高/最低/趋势”。现在只有行数契约与已交付明细完全一致且不超过 3 行时标为“全部结果”，其余情况标为预览，并禁止据此下全量排名/趋势结论。
- 行数元数据小于实际返回明细时显式标记不一致；没有可信总行数的空明细只说明“无法确认是否有匹配记录”，不误报“无匹配”。提示词和回归覆盖完整结果、预览、行数不一致及未知总数空结果。
- Reporter 提示词契约、结果渲染和 SQL SSE 结果定向测试：`D:\Python\python.exe -m pytest --noconftest -q backend/tests/test_reporter_prompt_contract.py backend/tests/agents/test_reporter_result_kind.py backend/tests/orchestration/graph/test_sql_result_cards.py`：33 passed；Reporter 和测试 `py_compile` 通过；`git diff --check` 通过。
- PromptService 可能优先读取数据库中已发布模板；没有修改共享 Prompt 数据。代码侧已经不再把长值前缀传给模型，但部署环境的实际提示词版本及模型最终措辞仍需在安全窗口验证。

## 2026-11-15：SQL 结果总数未知时不再误报无匹配

- 复现结果卡误报：SQL 成功结果没有 `row_count`/`total` 且明细为空时，SSE 提取器把空数组长度当成可信总数 0，前端因此显示“本次查询没有匹配到记录”。
- 结果卡现在携带 `total_rows_known`；后端只有拿到非负总数且该总数不小于实际返回行数时才标记可信。缺少总数或行数矛盾时，前端显示“总数未知 / 无法确认是否有匹配记录”；只有可信总数为 0 才显示无匹配。
- 历史 API 白名单保留该标记。旧历史记录没有保存来源信息，统一按总数未知处理；会话恢复原样保留标记。这样避免把旧卡片里推算出的 0 当成数据库事实。
- 定向后端测试：`D:\Python\python.exe -m pytest --noconftest -q backend/tests/orchestration/graph/test_sql_result_cards.py backend/tests/memory/test_message_codec.py`：18 passed。前端结果卡和图表测试：`npx vitest run src/components/enterprise-assistant/SQLResultCard.test.tsx src/components/enterprise-assistant/sqlResultPresentation.test.ts`：2 个文件、21 passed。Python `py_compile` 通过。
- 新增会话恢复状态回归后，前端会话恢复/结果卡/图表定向测试 `npx vitest run src/store/chat.test.ts src/components/enterprise-assistant/SQLResultCard.test.tsx src/components/enterprise-assistant/sqlResultPresentation.test.ts`：3 个文件、59 passed；`git diff --check` 和相关 Python `py_compile` 通过。
- 此为离线契约和组件验收，真实数据库是否稳定提供总行数、在线页面实际文案仍待共享运行环境空闲后验证。

## 2026-11-15：同一文档多页引用不再串号

- 新增端到端离线回归后复现错配：同一 PDF 的第 1 页和第 4 页分别对应 `[E1]`、`[E2]`，解析器却按文件名去重丢掉 `[E2]`；后续 RAG 步骤的 FAQ 因而占用全局 `[E2]`，用户正文指向了错误资料。
- 来源解析器改为按引用编号保留条目；整轮映射仍按文档 ID、页码和章节决定是否复用来源。不同页会有独立来源卡，相同位置仍可复用同一个全局编号。
- 红测确认旧行为会把 FAQ 错标为 `[E2]`；修复后 Reporter 多步引用、RAG 原文定位/文本解析、提示词契约和回复归因定向测试：`D:\Python\python.exe -m pytest --noconftest -q backend/tests/agents/test_reporter_multi_rag_citations.py backend/tests/rag/test_chunk_pages_locality.py backend/tests/test_reporter_prompt_contract.py backend/tests/agents/test_reporter_result_kind.py backend/tests/orchestration/graph/test_reply_source.py`：70 passed。Python `py_compile` 和 `git diff --check` 通过。
- 该证据覆盖来源解析、正文编号、末尾参考文献和 SSE 来源卡的离线往返；真实在线检索段落与当前索引内容仍需授权运行时核验。

## 2026-11-15：悬空引用不再误指向后续来源

- 新增回归发现正文中无来源条目的 `[E#]` 会原样残留，并可能被后续步骤的全局来源编号占用；单步直出也有相同问题。Reporter 现在将无法对应的显式引用显示为“引用来源未能对应”，同时保留可解析且有效的编号；多步中无参考文献的 RAG 步骤也会进入校验。
- 覆盖“部分来源缺失但后续编号复用”“整步无参考文献”“单步悬空引用”及单步有效引用保留。进一步复现 LLM 综合答案新增不存在的编号；Reporter 现在校验非流式和流式最终答案，流式校验会缓存跨 token 的半截引用标记，并确保发出的 delta 与 `done.answer` 正文一致。Reporter、RAG 来源定位、提示词契约和回复归因定向复跑：`D:\Python\python.exe -m pytest --noconftest -q backend/tests/agents/test_reporter_multi_rag_citations.py backend/tests/rag/test_chunk_pages_locality.py backend/tests/test_reporter_prompt_contract.py backend/tests/agents/test_reporter_result_kind.py backend/tests/orchestration/graph/test_reply_source.py`：76 passed；`py_compile` 与 `git diff --check` 通过。
- 这是本地正文、参考文献和 `done.sources` 的离线一致性验证；真实检索命中和来源资料正确性仍未在线核验。
- Reporter 系统 Prompt 追加约束：模型只能保留输入中有来源对应的引用号，不能新增或借用编号；遇到“引用来源未能对应”不能改指另一来源。`backend/tests/test_reporter_prompt_contract.py` 与多步引用测试复跑：26 passed。数据库已发布 Prompt 可能覆盖 YAML 默认值，实际生效版本仍待安全窗口只读核对。

## 2026-11-15：过期历史请求不再抢当前会话

- Conversation-first 会话恢复复核发现一个导航竞态：请求恢复历史 A 后，用户切到 B 再切回原会话 C，旧请求只比较当前会话 ID，会误以为用户没有导航，随后把页面切到 A；旧请求失败时也可能把 A 的错误显示在 C 上。
- `chat` store 为新建、切换、删除当前会话和历史自动选中维护导航版本。历史响应仍可写回对应会话，但仅在发起后未发生导航时自动选中；过期失败不污染当前会话提示。
- 新增“切走再切回”成功和失败回归。主动停止、切换会话或离开页面时，前端保留已生成片段并明确显示“以上内容可能不完整”；首个回答片段到达前停止也不会留下空白气泡。
- `npx vitest run src/store/chat.test.ts src/hooks/useSSE.test.tsx`：2 个文件、52 passed；`git diff --check` 通过。
- 此为会话状态的离线验证；浏览器路由、真实 History API/SSE/Trace 连续性仍未在共享运行环境验收，Conversation-first 整体保持 UNVERIFIED。

## 2026-11-15：SQL 结果卡提高关键状态可读性

- 对照前端 UI 规范复核 SQL 结果卡，发现行数/截断状态、表头和主要操作只有 10–11px，关键查询信息在小屏上不易阅读。
- 沿用现有白底、灰色分隔和靛蓝选中态；将卡片标题提到 14px，将行数、截断说明、操作、表头和精度提示提到 12px，并把图表刻度调至 12px、为数值轴留出空间。没有增加新的装饰或样式系统。
- 新增字号契约断言。`npx vitest run src/components/enterprise-assistant/SQLResultCard.test.tsx src/components/enterprise-assistant/sqlResultPresentation.test.ts`：2 个文件、22 passed；`git diff --check` 通过。
- `npx tsc --noEmit --pretty false` 仍被既有的 `src/cs2/customer-service-page.test.tsx:118` 类型错误阻断；当前只报告这一项，未指向本轮企业助手文件。ESLint 本地二进制不可用，本轮未安装依赖。
- 现有 `.playwright-mcp` 截图不包含 SQL 结果卡；共享服务仍不允许并行验收，因此这轮只证明 SSR/组件输出与选择逻辑，桌面/手机真实视觉效果仍待安全窗口验收，状态为 UNVERIFIED。

## 2026-11-15：部分 RAG 检索显式传递降级状态

- 复核发现部分召回仍能回答时，正文会注明“部分检索路径未完成”，但此前没有写 `answer_status`；前端的降级行动提示、History 和 Trace 因而只能从自然语言猜测终态。
- 现在在保留可用证据答案及其不完整提示的同时，将 `rag_retrieval_degraded` 写入请求元数据和 Trace。现有 Pipeline 快照、RAGMETA、SSE 与 History 路径继续复用这份状态，不新增并行协议。
- 定向验证：`D:\Python\python.exe -m pytest --noconftest -q --no-cov backend/tests/rag/test_chain.py::test_partial_retrieval_answer_discloses_incomplete_retrieval backend/tests/rag/test_rag_answer_status.py backend/tests/api/test_rag_routes_regression.py::test_snapshot_answer_meta_merges_ctx_answer_status backend/tests/agents/test_reporter_result_kind.py`：34 passed；相关 Python `py_compile` 和 `git diff --check` 通过。
- 旧浏览器证据中“检索未能完成可靠核验/系统已尝试重新检索”的完整文案不在当前代码中，现有记录也无关联 Trace ID，来源待安全窗口核对；没有改数据库 Prompt 或共享资料。在线 RAG 召回与真实用户文案仍为 UNVERIFIED。

## 2026-11-15：单行多指标 SQL 结果改为指标卡

- 将 SQLBot 风格的自适应展示设计补入总任务验收：单行多指标按字段拆成独立指标卡，保留时间/分组上下文；不同指标各自显示，避免用一张表或共用坐标轴让用户自行比较不同单位。
- 复现原行为：一行返回订单数和销售额等多个数值时，原先退回普通表格。现在按每个字段显示一张指标卡，保留原始数值文本，并把可读视图标签从“图表”改成“指标”；用户仍可切换查看明细和导出 CSV。
- 定向验证：`npx vitest run src/components/enterprise-assistant/sqlResultPresentation.test.ts src/components/enterprise-assistant/SQLResultCard.test.tsx`：2 个文件、24 tests passed。覆盖指标选择、多指标独立展示、上下文保留与原值显示。
- `npx tsc --noEmit --pretty false` 仍只报既有客服测试类型错误 `src/cs2/customer-service-page.test.tsx:118`；本轮新增前端文件未出现诊断，但整体类型检查不能标为通过。
- 这是组件及展示选择的离线验证；在线 SQL 实际结果、模型摘要与历史恢复仍待安全运行窗口验收。

## 2026-11-15：趋势图不再隐藏分组或乱序展示

- 复现月份 + 区域 + 销售额会被折线图压成月份 + 销售额、静默丢掉区域；多于 4 个指标时也会漏画后续指标。现在趋势图要求只有一个唯一时间维度、没有额外非数值分组且所有指标都能展示；重复月份、缺失日期或指标过多时回退完整明细表。
- 图表数据按真实年月/日期升序排序，支持紧凑年月、常见 ISO/斜线/中文日期格式。新增分组维度、重复时间、指标超限、乱序日期和中文年月回归。
- 首轮回归发现重复时间桶落回通用柱状图；已收紧为只要识别到时间列但不满足趋势图条件，就回退明细表。`npx vitest run src/components/enterprise-assistant/sqlResultPresentation.test.ts src/components/enterprise-assistant/SQLResultCard.test.tsx`：2 个文件、29 tests passed。
- 这是图表选择和组件的离线验证；实际浏览器图表与真实 SQL 结果仍待共享环境安全窗口验收。

## 2026-11-15：助手错误提示去重且保留部分回答

- 沿着 SSE 错误与中断路径核对用户可见内容：服务端错误被同时写入 assistant 正文和红色错误提示；无部分回答的传输错误也重复一次。中断前已有回答时，正文包含内联中断说明，错误提示又显示相同原因。
- 增加精确的展示选择：错误正文是固定错误模板时只显示红色提示；正文有部分回答和内联中断说明时保留整段回答并隐藏重复提示；答案内容不同于错误时继续同时显示，避免吞掉有效内容。错误提示补上 `role="alert"`。
- 定向验证：`npx vitest run src/components/enterprise-assistant/assistantAnswerPresentation.test.ts src/hooks/useSSE.test.tsx`：2 个文件、25 tests passed，覆盖 SSE 错误去重、网络失败、部分回答和不同错误信息。
- `npx tsc --noEmit --pretty false` 仍只报既有客服测试类型错误 `src/cs2/customer-service-page.test.tsx:118`，本轮企业助手文件无新增诊断。真实页面错误/中断终态和历史恢复仍待共享运行环境安全窗口验收。

## 2026-11-15：缺少总数标记时不再声称查询为空

- 复核 SQL 卡片的兼容字段时发现，`total_rows_known` 缺失会被前端当成可信；旧历史或不完整 payload 的空行/`total_rows: 0` 因而可能显示“没有匹配记录”。
- 改为只有 `total_rows_known: true` 才展示可信总数或确认零行；`false` 和字段缺失都明确显示“总数未知/无法确认”。更新普通已知总数夹具，新增缺字段空结果和非空结果回归。
- 定向验证：`npx vitest run src/components/enterprise-assistant/SQLResultCard.test.tsx src/components/enterprise-assistant/sqlResultPresentation.test.ts`：2 个文件、31 tests passed。类型检查仍只报告既有客服测试错误 `src/cs2/customer-service-page.test.tsx:118`；当前企业助手文件没有新增诊断。
- 后端历史白名单和 SSE 契约已在既有离线测试覆盖；真实历史页面仍待共享环境安全窗口核验。

## 2026-11-15：SQL Skill 到 SSE 结果卡契约复核

- 按实际 SQLSkill 实现核对 `SQLResult.model_dump()`：输出包含 SQL/表名等内部字段，`rows` 为字典行，结果数键为 `row_count`；`execute_sql_tool` 则是 `data.rows` 字典行与 `data.total`。现有 SSE 提取器兼容两者，并只下发结果卡白名单字段。
- 新增直接由 SQL Skill Pydantic 模型构造输出、再进入 SSE 结果卡提取器的回归，覆盖 Decimal 原值保留和 SQL/表名不泄露。
- 定向验证：`D:\Python\python.exe -m pytest --noconftest -q backend/tests/orchestration/graph/test_sql_result_cards.py`：11 passed。
- 这是 SQL Skill→SSE 结果卡契约的离线验证；真实模型生成和数据库执行仍待共享环境安全窗口验收。

## 2026-11-15：SQL 结果卡防止不完整数据误导

- 将回复设计原则写入总任务：先给有证据的自然语言结论，再用自适应结果卡展示数据；单位/时间范围不明确时不猜；不完整或行数矛盾时说明边界；失败、降级、空结果与成功清楚区分。
- 复核用户展示边界后发现两处风险：已知总行数小于可见明细时卡片仍会照信该总数；已截断的时间序列仍可能画成完整趋势；图表坐标和提示把所有小数固定舍入到两位，可能把 0.004 显示为 0。现在行数矛盾会降为无法确认，不完整结果默认显示明细表，图表数值保留最多 15 位有效数字。
- 定向验证：在 `frontend` 目录运行 `npx vitest run src/components/enterprise-assistant/SQLResultCard.test.tsx src/components/enterprise-assistant/sqlResultPresentation.test.ts`：2 个文件、34 tests passed；`git diff --check` 通过。
- `npx tsc --noEmit --pretty false` 复核仍仅报既有客服测试类型错误 `src/cs2/customer-service-page.test.tsx:118`；整体类型检查不通过，但没有新增企业助手文件诊断。
- 以上是组件和展示逻辑的离线验收；浏览器真实页面、SQL 数据库返回和会话历史恢复仍待共享运行环境安全窗口核验。

## 2026-11-15：空明细不能被摘要提示误说成零条

- Reporter 的数据摘要已把“空明细且总数未知”表达为“无法确认是否有匹配记录”，但快速总结模板同时要求“结果为空时明确说没有匹配记录”，存在会诱导模型把未知当成 0 行的冲突。
- 修正 `reporter.summary` 默认提示：只有已核实总数为 0 才能说没有匹配记录；空明细、总数未确认时必须说明无法确认。增加对真实渲染提示的契约断言。
- 定向验证：最初单测 1 passed；加入“已确认 0 行仍明确报告无匹配”回归后，`D:\Python\python.exe -m pytest --noconftest -q backend/tests/test_reporter_prompt_contract.py`：19 passed。
- 此修复更新的是 YAML 默认 Prompt；数据库中已发布的 Prompt 可能覆盖默认值，实际运行时生效版本待共享环境安全窗口只读核对。

## 2026-11-15：区分 SQL 返回行数与底层匹配总数

- 沿 SQL executor 和 LIMIT 校验确认：`row_count/total` 是这次 SQL 实际返回的行数，可能已经受到 SQL LIMIT 限制，不代表底层符合条件的所有业务记录数。结果卡原先显示“共 N 行”，容易让用户把两者混为一谈。
- 结果卡改为“查询返回 N 行/展示 N 行”，未知时显示“查询返回数未确认”；异常行数不一致也只说本次查询返回量无法确认。Reporter 摘要中“全部结果”也改为“本次查询返回”，避免自然语言和卡片都把 SQL 返回行数说成底层匹配总量。同步更新类型说明和总任务验收口径，不改 SSE 字段以保持历史兼容。
- 定向验证：前端 `SQLResultCard` 与展示选择 2 个文件、34 tests passed；`D:\Python\python.exe -m pytest --noconftest -q backend/tests/test_reporter_prompt_contract.py`：19 passed；Reporter 与测试文件 `py_compile` 通过；`git diff --check` 通过。

## 2026-11-15：同一文件不同页保留各自 RAG 引用

- 沿 CitationFormatter 到 Reporter 来源卡的离线路径发现：同一 PDF 的不同页会分配不同引用编号，但参考文献、结构化来源和 citation_evidence 原先分别按文件名或文件/章节合并，可能让正文 `[E2]` 丢失页码或对应来源。
- 对正文已引用的来源改为按引用编号保留参考文献和来源卡；无引用时继续按文件名折叠候选卡。私有证据记录按文档、页码、章节和版本区分同一文件的不同页，同页同章节的重复 chunk 仍可合并。
- 新增同名 PDF 两个页码、同一章节、答案分别引用 `[E1]`/`[E2]` 的回归，串过 formatter→参考文献文本→Reporter 来源解析→结构化来源，并检查私有证据页码；也验证无引用兜底仍去重。两个定向测试均通过：`backend/tests/rag/test_chunk_pages_locality.py::test_same_file_different_pages_keep_cited_references_and_sources` 与 `backend/tests/rag/test_rag_answer_status.py::test_make_done_event_keeps_same_file_citations_for_different_pages` 各 1 passed；相关文件 `py_compile` 和 `git diff --check` 通过。
- 随后复跑 Reporter 单步/多步引用编号、同 PDF 双页引用和 SSE `done.sources` 的 4 个跨模块定向用例：4 passed。
- 这是离线 formatter/解析链路验证；共享库中的真实文档页码、在线检索命中和浏览器来源卡仍待资料验收会话结束后核对。

## 2026-11-15：企业助手来源卡补齐资料版本与生效期

- 追踪 RAG 来源字段后确认：检索元数据和直接来源提取包含 `version_id`，但主助手把引用转成参考文献文本、再由 Reporter 解析时，只保留文件/页码/章节/doc_id；来源卡与历史 API 因此拿不到版本和生效日期。
- 在引用行现有隐藏注释协议中加入经过 URL 编码的版本、生效/失效日期；Reporter 仅解析这三个白名单字段。结构化来源提取和历史消息白名单同步透传日期，历史接口不暴露内部的 `supersedes_version_id`。来源卡新增版本及有效期文字标签，沿用原有标签样式；字段缺失的旧索引与历史消息保持兼容。
- 更新总任务验收项，要求有登记信息时，在线来源卡和历史恢复都能展示资料版本/日期。
- 定向验证：`D:\Python\python.exe -m pytest --noconftest -q backend/tests/rag/test_chunk_pages_locality.py backend/tests/agents/test_reporter_multi_rag_citations.py backend/tests/memory/test_message_codec.py`：42 passed，包含中文和注释结束符编码往返；`npx vitest run src/components/chat/SourceCard.test.tsx`：1 个文件、5 passed；涉及 Python 源码和测试 `py_compile` 通过；`git diff --check` 通过。`npx tsc --noEmit --pretty false` 仍仅报已有的 `src/cs2/customer-service-page.test.tsx:118` 类型错误，未指向本轮来源卡或类型文件。
- 为 Conversation-first 补上版本字段的跨层往返断言：Runner 保存的来源与 SSE `done.sources` 相同；历史 API 白名单输出与 SSE 来源、状态/置信度相同；前端切换会话恢复时保留版本与有效期。
- 该跨层定向验证：`D:\Python\python.exe -m pytest --noconftest -q backend/tests/rag/test_rag_answer_status.py::test_answer_presentation_metadata_matches_sse_for_history_restore backend/tests/orchestration/graph/test_runner_trace_finalize.py::test_normal_completion_persists_the_same_rag_display_metadata_as_sse backend/tests/memory/test_message_codec.py::test_history_api_payload_only_exposes_allowlisted_assistant_metadata`：3 passed；`npx vitest run src/store/chat.test.ts`：1 个文件、40 passed。
- 进一步对照索引发布代码，未声明 `version_id` 时它会回退为 `uuid4().hex[:16]` 的随机索引代次。来源卡现在不把这类代次误标为业务版本；chunk 同时带有 `index_generation` 时按两字段相同识别，旧 chunk 再按已确认的 16 位十六进制生成格式兜底过滤。已登记的 `v2` 和生效日期仍展示。
- 版本过滤修改后的定向复跑：`D:\Python\python.exe -m pytest --noconftest -q backend/tests/rag/test_chunk_pages_locality.py backend/tests/agents/test_reporter_multi_rag_citations.py backend/tests/rag/test_rag_answer_status.py backend/tests/orchestration/graph/test_runner_trace_finalize.py backend/tests/memory/test_message_codec.py`：79 passed；Python `py_compile` 与 `git diff --check` 通过。前端来源卡 5 tests、会话 store 40 tests 的本轮证据仍有效（本次只改了后端来源选择逻辑和 Python 用例）。
- 这是离线元数据传递、API payload 组装和组件/store 验收。真实索引中的版本字段、在线检索实际选中的版本、真实 History API/页面刷新及浏览器视觉仍未核验；资料验收会话仍在使用运行环境，本轮没有重建或重启服务。

## 2026-11-15：退款率排名排除未定义分母

- 复核退款率最高商品的 SQL 示例和 SC-117 后发现：销售额可为 0 或 NULL，`NULLIF` 会产生 NULL 退款率；PostgreSQL 的 `DESC` 默认将 NULL 排在有效值之前，所以 `LIMIT 1` 可能选中无法计算退款率的商品。[PostgreSQL 排序规则](https://www.postgresql.org/docs/current/queries-order.html)
- 最小修复是在候选条件中要求商品销售额大于 0，并显式写 `NULLS LAST`；同时将这条退款率口径写入 SQL 生成约束。没有假设业务表会自动保证正销售额，迁移表也没有这样的 CHECK 约束。
- 按数据集不可变规则保留 `sql_v2`，创建 `sql_v3` 45 条版本化候选，只修正 SC-117，manifest hash 为 `84c9822e0bf23956`。默认 `sql` 评测和业务库执行尚未接入/运行，待 SQL 结果级验证后决定是否准入。
- 定向验证：`D:\Python\python.exe -m pytest --no-cov --noconftest -q backend/tests/sql/test_sql_router_examples.py backend/tests/sql/test_golden_validator_gate.py backend/tests/prompts/test_registry_defaults.py`：30 passed；Python `py_compile` 与 `git diff --check` 通过。离线核对确认 v3 共 45 条、仅 SC-117 相对锁定 v2 有变化，manifest hash `84c9822e0bf23956`。
- 以上验证证明 SQL 示例、生成约束、Prompt 默认模板和新版数据锁一致；没有在共享 PostgreSQL 执行，也没有验证数据库中生效的 Prompt 覆盖，因此结果级 SQL 验收仍为 UNVERIFIED。共享服务未启动或重建。

## 2026-11-15：Gold SQL 失败不再被表路由命中掩盖

- 复核 SQL Live Runner 发现，参考 `gold_sql` 校验或执行失败时会退回 `router_hit == 1.0` 并记录 PASS；即使没有可比较的真实结果，也可能给模型质量评测贡献通过样本。
- 移除这条降级通过路径。Gold SQL 校验失败记为数据集错误；执行失败按权限/环境、数据库基础设施分类，写入 `error_stage=sql_gold`。只要 SQL 评测中有此类错误，整轮被判为相应 `INVALID_*`，不能作为结果准确性的 PASS 证据。同步更新评测治理文档和 RAG Smoke 定向测试清单。
- 定向验证：`D:\Python\python.exe -m pytest --no-cov --noconftest -q backend/tests/evaluation/test_sql_eval.py backend/tests/evaluation/test_release_gate_module_aware.py backend/tests/sql/test_sql_router_examples.py backend/tests/sql/test_golden_validator_gate.py backend/tests/prompts/test_registry_defaults.py tests/evaluation/test_rag_ci_workflow_contracts.py tests/test_rag_smoke_path_filter.py`：113 passed；相关 Python `py_compile` 与 `git diff --check` 通过。
- 资料验收会话仍在运行，当前共享 Redis 为 restarting；按项目规则没有重建本机服务。当前证明是离线 Runner/有效性分类回归，真实 SQL 结果仍为 UNVERIFIED，后续需在共享服务稳定且无并发资料验收时进行运行时重建和结果级验收。

## 2026-11-15：SQL 版本化候选可显式进入结果级评测

- 追查发现通用 `--dataset` 路径固定交给 RAG runner，SQL v3 虽有 Gold SQL runner，却无法通过 CLI 对候选集做实际结果比较。
- 保持现有默认用法兼容，仅当用户同时指定 `--module sql --dataset ...` 时按 SQL runner 执行；E0 schema preflight 校验 SQL 样本，报告记录候选文件和版本。显式加载 `cases.jsonl` 时同步验证旁边 manifest 的 content hash，避免绕过版本锁。
- 候选结果级命令记录在 `backend/evaluation/datasets/README.md`：`D:\Python\python.exe -m backend.evaluation.cli --module sql --dataset sql_v3/cases.jsonl --live --no-ragas`。该命令会调用真实 SQL Agent/数据库，本轮未运行；共享资料验收尚未结束、Redis restarting，真实结果仍为 UNVERIFIED。
- 定向验证：`D:\Python\python.exe -m pytest --no-cov --noconftest -q backend/tests/evaluation/test_sql_eval.py backend/tests/evaluation/test_eval_preflight.py backend/tests/evaluation/test_release_gate_module_aware.py backend/tests/sql/test_sql_router_examples.py backend/tests/sql/test_golden_validator_gate.py backend/tests/prompts/test_registry_defaults.py tests/evaluation/test_rag_ci_workflow_contracts.py tests/test_rag_smoke_path_filter.py`：129 passed。覆盖 SQL v3 schema preflight、候选 hash 漂移拦截、显式 SQL runner 路由/报告版本记录，以及 Gold SQL 失败有效性门禁；相关 Python `py_compile` 和 `git diff --check` 通过。未连接数据库。

## 2026-11-15：SQL Golden 自然月与空集合语义

- 对照 SQL v3 的全部金额/比率/时间查询时发现两处可复现的 Golden 口径缺陷：SC-121 的下界从上月开始但没有上界，不能保证仅比较上月与本月；SC-127 的 `SUM` 在本月无订单时返回 NULL，而且没有排除今天之后的数据。
- 沿不可变数据集规则创建 sql_v4，不覆盖 v3：SC-121 用两个月桶并限定 `[上月月初, 下月月初)`，缺少销售额的月份保留但退款率为 NULL；SC-127 将无销量聚合明确为 0，并将订单时间限制到今天结束。同步补充 SQL 生成约束，区分“没有记录即 0”和“分母无效即未知”。
- 定向验证：同上一节命令，131 passed；覆盖 v4 的 manifest/hash、全套 SQL schema preflight、两条时间/空集语义断言及生成提示约束；Python `py_compile` 与 `git diff --check` 通过。业务库结果与真实 SQL Agent 的一致性尚未运行，仍为 UNVERIFIED。

## 2026-11-15：SQL 执行结果比较不再吞掉精度和 NULL 差异

- 检查结果集比较器发现两处会造成假 PASS 的归一化：所有 Decimal/float 都被转成 float 并四舍五入到 4 位；`None` 和空字符串都被归一成 `""`。这会掩盖小额财务差异、大数精度差异，以及“无值”和“空文本”的区别。
- 改为保留 Decimal 系数/指数的精确数值身份，整数/Decimal/float 只有数值相等才匹配；同时给 NULL、字符串、布尔值、日期和数字使用区分开的类型标记。该比较仍兼容 Decimal `1.5000` 与 float `1.5` 的数值相等情形。
- 新增小数精度、大额小数 0.01 差异、Decimal/float 等值和 NULL/空字符串回归。定向验证：同 SQL 定向命令 133 passed；相关 Python `py_compile` 和 `git diff --check` 通过。真实业务库数据仍未触及。
- 用户展示层定向复验：在 `frontend/` 运行 SQL 结果卡、回答排版、来源/预览卡、无资料提示、会话 store 和 SSE 相关 8 个 Vitest 文件，108 tests passed。该证据覆盖组件和状态契约，不替代共享服务上的浏览器视觉、真实 SSE/History/Trace 验收。
- 同轮发现并修复 SQL 卡片的状态更新边界：结果从完整趋势更新为截断/行数矛盾时，现强制切回明细表；新增同一组件实例 props 更新回归。复跑相同 8 个 Vitest 文件，109 tests passed；`git diff --check` 通过。浏览器真实视觉仍待共享环境释放。

## 2026-11-15：会话、引用定向复验与 API 测试夹具修正

- 复跑企业助手 SSE、History、Runner Trace、RAG 引用和 Reporter 结果类型定向测试时，首次出现 3 个产品入口 API 用例 401、其余 101 项通过。检查发现测试夹具固定设置了 `GATEWAY_TRUST_SECRET`，但该三条模拟请求缺少对应的 `X-Gateway-Trust`；这是测试请求未满足网关契约，不是业务路由回归。
- 为测试请求补上固定信任头，没有放宽生产身份校验。重跑相同定向组：`D:\Python\python.exe -m pytest --no-cov --noconftest -q backend/tests/api/test_chat_stream_hardening.py backend/tests/memory/test_message_codec.py backend/tests/orchestration/graph/test_runner_trace_finalize.py backend/tests/rag/test_rag_answer_status.py backend/tests/rag/test_chunk_pages_locality.py backend/tests/agents/test_reporter_multi_rag_citations.py backend/tests/agents/test_reporter_result_kind.py`：104 passed。仍是隔离测试证据，不代表在线 Trace、真实知识库命中或浏览器历史恢复已验收。

## 2026-11-15：SQL Golden 聚合改用实体主键

- 检查 SQL v4 数据所依赖的建表定义后确认：`customer.customers.name`、`product.products.product_name`、`product.categories.name` 和竞品名称都没有唯一约束。v4 中 15 条查询仅按展示名分组/去重，遇到同名客户、商品、分类或竞品记录会合并成一个统计对象。
- 沿版本锁规则新增 sql_v5，不改 v2/v3/v4：客户、商品、分类聚合使用主键加名称；竞品聚合增加竞品记录 ID；分类 `DISTINCT ON` 改用 category ID，并加商品 ID 作为稳定并列排序条件。SQL 生成提示同步要求实体聚合包含稳定主键，防止同类误合并。
- 定向验证：SQL 评测/数据预检/Golden/prompt 合并组 134 passed；覆盖 sql_v5 全集 schema preflight、manifest hash、15 条实体分组与分类去重断言；Python `py_compile` 通过。`npx tsc --noEmit --pretty false` 仍只报既有客服测试文件 `src/cs2/customer-service-page.test.tsx:118` 错误；未连接共享业务数据库。
- 最新线程状态复核显示资料验收会话仍 active；其 9081 隔离预览已停止，尚不代表共享服务可供并行使用。没有操作另一工作树、共享浏览器、Docker 或知识库数据。
- 进一步验证 SQL 生成真正调用 `prompt_service.render_sync` 时，日期边界、空 `SUM` 与稳定主键约束会进入传给 Prompt Registry 的 `question`；定向 `backend/tests/sql/test_sql_router_examples.py`：18 passed。首次断言漏写 `SUM` 的协议反引号，修正测试文本后通过；`git diff --check` 通过。

## 2026-11-15：完整验收缺口与共享环境状态复核

- 复核 Reporter SQL 摘要路径：`{status, data}` 形式会递归解包，缺失行数不会被说成 0；没有发现新的离线代码缺陷，也没有新增代码改动。
- 只读查看资料验收会话：仍为 active，当前正核对资料上传错误与 Trace 数量差异；最新状态称共享 Redis 仍在重启、BGE 服务不可达。没有进入该会话的工作树、操作 Docker/浏览器或写入共享知识库。
- 完整验收仍待：①在共享服务可用窗口执行锁定的 `sql_v5` 45 条结果级 Golden，并确认候选 manifest hash 与报告；②真实页面验证 SQL 指标/多指标/趋势/排名/明细、精度和截断提示、导出及历史恢复；③用授权账号核对 RAG 实际召回、引用段落/页码/版本、来源卡与 Trace；④端到端核验会话新建/切换/追问/停止/迟到 SSE 归属和 History/Trace 一致；⑤人工检查成功、追问、无资料、降级、SQL 空结果/失败等用户可见回复是否准确、清楚且不重复。
- 以上在线项目当前均为 UNVERIFIED；等资料验收会话结束且共享依赖恢复后，再安排一次有序的共享运行验收与受影响服务健康检查。离线单测通过不等同于完整验收。

## 2026-11-15：不完整 SQL 展示载荷禁用自动图表

- 前端 SQL 卡片审查发现：行数未确认但刚好有可画图的行、结果列被裁掉或单元格值被截短时，卡片仍可能自动渲染趋势/排名图，图表会隐藏完整性不足的风险。
- 新增 4 个回归条件，先确认现状全部失败；随后将不完整列/单元格载荷切换为明细表，并要求趋势/排名图的行数已确认。单值/多指标在其他完整性条件满足时仍可走指标卡。
- 定向验证：在 `frontend/` 执行 `node_modules/.bin/vitest.cmd run src/components/enterprise-assistant/SQLResultCard.test.tsx src/components/enterprise-assistant/sqlResultPresentation.test.ts`：2 个文件、39 tests passed。当前工作树的 `git diff --check` 通过；共享页面运行验收仍因资料验收会话占用而未执行。

## 2026-11-15：Reporter 兼容旧版已发布摘要模板

- 组合测试暴露出 Prompt Registry 会优先使用数据库里的已发布版本；只更新 YAML 默认模板不能保证运行中的旧版摘要模板包含用户问题及 SQL 事实约束。旧模板模拟此前未覆盖这一情况。
- Reporter 现在在调用层保证用户问题进入摘要提示，并追加不会被已发布模板覆盖的事实边界：只根据核实数据作答、不推算数值或范围、预览不用于全量排名、空明细不能冒充零条记录、省略数据不得猜测。没有写入或更新共享 Prompt 数据。
- 新增旧模板兼容回归；Reporter 定向测试 20 passed，SQL 评测/预检/Golden/Prompt 组合 134 passed，SQL 结果卡片 39 passed。离线回归证明调用契约；共享数据库里当前启用的 Prompt 版本、真实 SQL 结果和浏览器回复仍为 UNVERIFIED。

## 2026-11-15：PR #471 合并后对齐验收分支

- 资料链路会话的 PR #471（`codex/file-quality-main-followup-20261114`）已合并，merge SHA 为 `08413877d0b44fa3701fe06066261f59871df380`。复核该会话的工作树仍停在 `cad34bb`，仅保留未跟踪 `.playwright-mcp/`；当前会话未修改或同步该工作树。其最新记录说明 CI 和安全检查通过，但没有部署、真实 API 验收或写共享知识库。
- 将最新 `origin/main`（`0841387`）合入本分支，生成合并提交 `316d4c0`。两分支只共同修改 `.github/workflows/rag_smoke.yml`，合并树预检无冲突；保留了双方不同的测试项。本工作树的 `.playwright-mcp/` 仍未跟踪、未提交。
- 在整合后的分支复跑：SQL 评测/预检/Golden/Prompt 134 passed；Reporter 提示契约 20 passed；会话、RAG、引用和 Trace 后端 104 passed；前端 8 个定向文件 113 passed；`git diff --check` 通过。
- 当前企业助手分支自己的 PR 尚未创建/合并。在线 SQL v5、真实 RAG 召回与引用、浏览器体验、完整 Conversation-first 流程仍为 UNVERIFIED；PR #471 的合并不替代这些验收。

## 2026-11-16：修复 PR #472 Review 意见

- Review 指出 Reporter 多步引用和 SQL 摘要契约测试没有进入 RAG Smoke 定向清单；已加入 `test_reporter_multi_rag_citations.py` 和 `test_reporter_prompt_contract.py`。
- Review 复现了单步 RAG 正文保留 `[E3]`、SSE `done.sources` 却重编号为 1 的错位。Reporter 现在复用单步快速路径判定，并让来源提取保留原编号；新增回归断言正文、来源卡及 `done.sources` 都对应编号 3。
- 修复后的 Reporter 相关测试 38 passed，RAG Smoke 路径/工作流契约测试 28 passed，Python `py_compile` 与 `git diff --check` 通过。修复提交推送后仍需复核 PR #472 最新 HEAD 的 CI 和 Review；真实 API/运行验收仍为 UNVERIFIED。

## 2026-11-16：处理 PR #472 离线 CI 回归

- PR #472 的 `acb9df9` 离线预检失败于两个既有契约：同一文档的不同章节应合并成一张 SourceCard，而不同文档版本仍需分别显示。问题来自引用时按引用编号去重，与来源卡片按文档聚合的既有行为冲突；章节级引用证据仍由独立证据提取逻辑保留。
- 提交 `fe14a27` 首次按文档 ID（缺失时按文件名）和版本 ID 去重，并增加跨版本来源卡回归。本地 `test_citation_formatter.py` 与 `test_cs_eval_kb_contract.py` 共 59 passed；新 HEAD 离线 CI 为 2369 passed、1 failed，唯一失败是同文档不同页的显式引用必须分别保留页码来源卡。
- 当前修正仅在回答显式引用来源时将页码纳入去重键：不同页的引用定位分别显示；没有正文引用时仍按文档版本合并候选卡。章节级事实证据仍由独立提取逻辑保留。三个引用相关测试文件 84 passed，Reporter 多步引用/提示契约/结果类型 38 passed；修正尚待提交并重新等待 PR #472 CI；真实 API/运行验收仍为 UNVERIFIED。


## 2026-11-16：本轮固定验收标准与 PR 状态校准

### 固定范围与可检查标准

本轮只验收用户指定的四项。先固定标准，再按标准收集运行证据；四项分别给出 PASS、FAIL 或 BLOCKED。

| 项目 | 可检查的验收标准 |
| --- | --- |
| SQL 问数结果正确性和结果展示 | 在授权的真实业务数据库上运行锁定的 sql_v5 45 条候选，逐条确认 Golden SQL 可执行、结果集与参考结果一致，并人工核对指标定义、筛选、自然月边界、空集合/NULL、实体主键与用户问题相符；空、部分、异常或数据不足时不得把缺失说成 0 或推算未返回值。真实页面至少核对单值、多指标、趋势、排名、明细、截断/大数、展开/导出和历史恢复；结论、卡片、SSE、历史载荷一致，并展示范围及限制。 |
| RAG 检索、正文结论与引用质量 | 用授权账号提出代表性问题，保存实际问题、实际回答和 Trace；逐项区分检索候选与正文实际引用，确认结论能被引用段落支持，并核对文件、版本/生效日期、章节、页码与来源卡编号。检查历史恢复后正文编号和来源仍对应；无资料、降级或来源定位失败不得冒充有证据。 |
| Conversation-first 多轮、历史、SSE 与 Trace | 在用户端新建会话、发问、流式接收、追问、切换、停止并刷新恢复；记录 conversation_id、request_id 和 Trace，确认 SSE、迟到事件、消息、SQL/RAG 展示元数据和 Trace 始终属于正确会话，历史恢复结果与当时页面一致。 |
| 回复文字准确性、清晰度与体验 | 用真实页面覆盖成功、需澄清、无资料、检索降级、SQL 空结果/失败及数据不足；保存代表性输入和完整实际输出。逐项判断是否先讲结论、表达直白、指标/范围有依据、限制与缺失明确、引用可核对、状态不混淆且不重复；静态截图和组件测试不能替代运行回复。 |

### GitHub 与基线校准

- 已在本工作树 fetch；`origin/main` 与本轮基线均为 `05176213ae1ed84cfb2cdb146060915c01a83b2d`，提交标题为合并 PR #472。
- GitHub 当前记录 #471、#472 均已 merged；#472 合并提交是 `05176213`，PR head 为 `b15052bc11cf07a61b96b1093f8788be42d9e418`。因此旧记录“PR #472 CI/Review 尚待确认”已被当前状态取代。
- #472 的两个 Review thread 均为 resolved。没有重复发起相同 Review。
- GitHub 对 PR #472 head 的最新检查：RAG Smoke (8 cases)、离线 preflight、Evaluation V2 管理端构建/测试、Evaluation V2 free contract、contract-check 与 scan 均 success；“RAG Smoke Evaluation (8 cases, real API)”为 skipped。检查详情：[PR #472 检查](https://github.com/Jayus-07/agent/actions/runs/43735864253)。
- #471 head `cad34bb` 的 8 项检查中，7 项成功（RAG Smoke、离线 preflight、scan、Detect RAG changes、admin-observability-auth、frontend-admin-security、frontend-admin-functional），真实 API Evaluation 为 skipped。检查详情：[PR #471 检查](https://github.com/Jayus-07/agent/actions/runs/43731536972)。
- 上述 CI 证据证明合并前离线门禁通过，不证明真实业务数据库、真实 RAG、当前部署版本或真实页面流程通过；这些仍按本表标准单独验收。

## 2026-11-16：在线验收取证与最终结论

### 运行环境检查证据

- 只读执行 `docker compose ls`、`docker stats --no-stream`、`docker ps` 和 Windows 内存检查：共享 Compose 项目 `agent` 为 20 个运行、1 个 restarting；可用内存约 3.21 GB。
- `agent-redis-1` 状态为 `Restarting (1)`。只读执行 `docker exec agent-redis-1 redis-cli PING` 时容器无法连接；因此没有取得索引队列长度，不能报告队列为空或空闲。
- `agent-app-1` 和 `agent-frontend-1` 的 Compose 工作目录均指向 `C:\Users\wh\.codex\worktrees\evaluation-center-ui\agent`。本轮开始时该工作树是 `codex/file-quality-main-followup-20261114` / `cad34bb`，带有未跟踪 `.playwright-mcp/`；终检时状态已变为 `codex/evaluation-acceptance-20261116` / `05176213`，`.playwright-mcp/` 仍在。并行会话进度显示它在该目录切换到了最新 main 分支。本轮没有对该工作树执行切换、复原或文件修改。Compose 标签只能确认工作目录，不能确认当前镜像的源码 SHA；因此无法证明共享服务运行的是本轮代码版本。
- Codex 线程列表显示另一项“知识库与 Trace 总验收”仍为 active。等待 60 秒后线程仍为 active；不进入其工作树、不操作共享资料、不重启或重建服务。
- Playwright 浏览器列表读取失败，提示其 Chrome 配置已被其他会话占用。本轮没有接管或关闭该浏览器，也没有调用共享企业助手页面。
- 本轮没有执行真实 SQL、RAG、API 或浏览器业务请求；没有写共享数据库、知识库、索引或 Prompt。共享服务未执行 start/stop/restart/build。

### 四项验收结果

| 项目 | 实际证据 | 结论 | 未解决问题及解除条件 |
| --- | --- | --- | --- |
| SQL 问数结果正确性和结果展示 | PR #472 head `b15052bc` 的离线 SQL 评测/Golden/Prompt 定向记录为 134 passed；当前 PR 检查中离线门禁成功。真实结果级命令 `D:\Python\python.exe -m backend.evaluation.cli --module sql --dataset sql_v5/cases.jsonl --live --no-ragas` 本轮未运行；没有真实数据库结果或浏览器结果卡证据。共享 Redis restarting，且另一会话仍在使用同一共享栈。 | **BLOCKED** | 另一会话结束并释放共享栈后，确认 Redis 健康、索引/任务队列可读；确认连接到授权的真实业务数据且使用只读权限，再运行锁定 sql_v5 45 条结果级评测，并完成真实页面展示核对。若当前库不是实际业务数据，需提供真实数据环境与只读访问。 |
| RAG 检索、正文结论与引用质量 | PR #472 的离线 Reporter/引用检查通过，单步引用编号错位已由合并 Review 修复且 Review thread resolved；当前 PR 的真实 API RAG Evaluation 检查为 skipped。本轮没有真实问题、回答、Trace、有效索引代次或来源卡对应证据。另一会话正在验收同一知识库/Trace，Redis 队列也无法读取。 | **BLOCKED** | 待另一会话完成；Redis 和索引任务状态稳定可读；通过可用的授权账号在确认过的索引上做只读查询。保留实际问答与 Trace，逐项核对候选来源、正文引用、版本、章节、页码、来源卡和历史恢复。 |
| Conversation-first 多轮、历史、SSE 与 Trace | PR #472 的会话/RAG/Trace 后端定向记录为 104 passed，相关 CI 门禁成功。本轮没有从真实用户端记录新建、追问、切换、停止、刷新恢复的 conversation_id/request_id、SSE 事件和 Trace。当前共享容器来自另一工作树，浏览器自动化实例被占用。 | **BLOCKED** | 需在无并发验收窗口，把共享服务切换到可确认版本 `05176213` 的安全部署/构建，健康检查通过后，使用可访问的授权测试账号完成端到端流程并保存事件与 Trace 对照。 |
| 回复文字准确性、清晰度与体验 | PR #472 的前端定向套件已有 8 个文件、113 passed 的记录，SQL 卡与引用/提示的组件检查覆盖离线展示。当前 CI 的真实 API 评测被 skipped。本轮没有取得成功、追问、无资料、降级、SQL 空结果/失败等真实页面输入和输出，不能评判实际回复。 | **BLOCKED** | 解除浏览器占用并确认运行版本后，使用代表性真实问题完成页面验收；保存每个终态的输入、输出和来源/结果卡，按本节固定标准核对依据、范围、限制、状态及重复信息。 |

### 收敛结论

- 四项均已有标准、当前证据、明确结论和可执行的解除条件；本轮未发现可据实判为 FAIL 的在线功能结果。
- **验收流程：已完成（已收敛）**。四项均为 BLOCKED，表示流程完成了分类与外部依赖定位。
- **总目标：未全部通过**。没有任何一项因本轮在线验收而达到 PASS。
- 下一步由共享运行环境的当前使用方完成知识库/Trace 验收并释放工作树、Docker 与浏览器；随后恢复 Redis 并确认队列状态。之后在一个不并发的窗口，从本任务分支构建/确认运行版本，按上述四项解除条件逐项取证。缺少真实业务库、只读权限或授权测试账号时，需由用户提供或指定。

## 2026-11-18：修复 SQL 空明细误报为 0 行

- 新工作树 `C:\Users\wh\.codex\worktrees\assistant-quality-implementation-20261118`，分支 `codex/assistant-quality-implementation-20261118`，基于 `origin/main` / `1a025f87`（PR #483）。未修改已有工作树；本分支改动未提交。
- 复现 Reporter 确定性回复路径：当 SQL 返回 `rows: []`，但没有可信 `is_empty` 或行数时，`_result_kind` 仍判为 `no_data`，用户会看到“没有符合条件的数据（0 行）”。这绕过了数据摘要路径已有的“无法确认是否有匹配记录”保护。
- Reporter 现沿 `{status, data}` 封套汇总空标记和行数事实；空明细本身不证明 0 行。只有明确空标记或一致的零行数才回复无匹配；有已确认行数但明细缺失时披露缺失明细，计数冲突时明确无法确认。RAG 检索故障提示统一为“知识库检索服务暂时不可用”。
- Reporter 定向测试：`D:\Python\python.exe -m pytest --no-cov --noconftest -q backend/tests/agents/test_reporter_result_kind.py backend/tests/test_reporter_prompt_contract.py backend/tests/test_reporter_degraded.py --tb=short`：69 passed（5.36 秒）。RAG 引用、历史元数据和 Trace 定向组合（`test_rag_answer_status.py`、`test_chunk_pages_locality.py`、`test_reporter_multi_rag_citations.py`、`test_runner_trace_finalize.py`、`test_message_codec.py`）：80 passed（20.54 秒）。Reporter 源码和新增测试 `py_compile` 通过。
- SQL 离线评测、预检、Golden 与 Prompt 六个定向文件：106 passed（7.00 秒），未连接业务数据库。`git diff --check` 通过。
- GitHub 状态校准：PR #471、#472、#483 当前均为 merged；此前“PR #472 尚待提交/CI”的记录是当时进度，不能作为当前待办。本工作树起点是 #483 合并后的 `main` / `1a025f87`，没有重复 cherry-pick 或合并上述 PR。
- 共享运行环境只读检查：`agent` Compose 项目有 21 个运行中容器，配置混合多个工作树；`agent-rag-service-1` 使用 494.2/512 MiB（96.5%），索引 worker CPU 约 78%，宿主机可用内存 3.77 GB。Redis `PING` 返回 `NOAUTH Authentication required`，因此索引队列状态未知；未取用凭据、未运行真实业务请求、未重建或重启服务。源码标签显示 app/RAG/index worker 来自 `pr481-deploy-main-20261118`，前端来自 `upload-allowlist-budget-ux-20261118/agent`，均不是本分支代码。
- 四项总验收仍为 UNVERIFIED：SQL v5 真实数据库结果与结果卡浏览器验收未做；RAG 真实召回/正文引用/页码版本与 Trace 未做；Conversation-first ADR-0002 明确 Batch 1–3 仍未完成，真实多轮 API/SSE/History/Trace 未做；本次 Reporter 回复缺陷的离线测试通过，但真实页面回复体验仍未做。
- 下一步：继续做可离线复现的最小缺陷修复；待共享栈、索引队列和会话使用情况明确且资源安全后，再一次性安排受控的 SQL v5、RAG 来源、Conversation-first 与浏览器回复验收。未有运行证据前不把总目标标成通过。

## 2026-11-18：补齐 SQL 结果语义与结果卡单位

- 基于独立的 `assistant_qa` PostgreSQL（宿主端口 5434、容器内存上限 512 MiB）导入现有演示种子；没有写共享业务库或知识库。样例问题见 `SQL-UX-ACCEPTANCE.md`。
- 对照隔离数据复现三处展示/口径缺口，源工作树当时创建候选 `sql_v6`（45 条，hash `28eca709dbf1970c`）：SC-002 加仓库字段，SC-107 按 7 个自然日补齐 0 退款日期，SC-112 改为本月累计与上月同期比较并返回百分数。后续主线又把 20 条零售 ERP 合成用例并入 v6，当前 v6 为 65 条；本段隔离库证据仍只覆盖当时 45 条候选。
- v6 候选 42 条只读 Gold SQL 全部在隔离库执行成功，3 条安全/非 SQL 样本不执行。v5→v6 对比：SC-002 均 15 行，v6 从 3 列增加到 4 列；SC-107 从 4 个有退款日期变成 7 日完整序列（3 个 0 日、合计 4 笔）；SC-112 从单个比例值变成本月金额、上月同期金额和增长百分数，样例为 8.69%。
- SQL 生成约束同步明确完整自然日趋势的零值填充、未结束月份按同期比较，以及 `_rate`/`_ratio` 比例与 `_percent` 百分数的单位契约。
- SQL 结果卡现在对比率指标、走势图、明细表和 CSV 按明确列名显示百分数；比率比例以十进制字符串精确移位，避免高精度值经浏览器浮点数舍入。同期销售额为零时仍显示不可计算的百分比指标为“—”。前端定向 Vitest：2 个文件、46 passed；SQL router/Golden/manifest/schema preflight 定向 pytest：42 passed；Python `py_compile` 与 `git diff --check` 通过。
- 浏览器真实发问与视觉验收仍 UNVERIFIED：Playwright 浏览器正被占用；隔离 Windows 浏览器因 URL 策略不支持而不能继续控制。未重建混合版本的共享栈。隔离数据库容器仍运行，当前使用约 63 MiB，宿主机可用内存约 2.83 GB。
- 下一步：在可用且版本一致的服务窗口运行 sql_v6 SQL Agent Live 评测，并用 Q1–Q11、追问脚本和授权的现行知识资料验收真实回复、卡片、导出、历史恢复、RAG 引用与 Trace；完成前四项总验收保持 UNVERIFIED。

## 2026-11-18：当前分支 SQL 结果卡浏览器验收

- 为绕过登录而只读展示卡片，在当前工作树临时建了 `/acceptance-sql` 路由；使用本地仅前端有效的临时会话标记，载入隔离数据库生成的 7 组 SQL 结果，不请求后端、不访问共享服务。验收后会删除临时路由和 JSON，不保留演示入口。
- Playwright 在桌面 1920px 和手机 390px 检查当前分支组件：SC-001 单指标 `43`、SC-002 含仓库的 15 行明细、SC-107 7 日退款趋势（含 3 个 0 值日）、SC-109 排名柱图、SC-112 三项指标与 `8.69%`、SC-117 `1.0000` 显示 `100%` 并保留商品上下文、SC-128 的 0 订单数。手机端文档宽度等于视口，无横向溢出；排名图与明细按钮可切换，表格核对到 5 行。
- 浏览器控制台没有卡片或 Recharts 运行错误，只有开发服务器未配置 favicon 的 404。截图保存在未跟踪的 `.playwright-mcp/` 证据目录（桌面全页、手机全页及手机排名图卡）。
- 本轮重跑的后端 SQL、Reporter、RAG 引用、来源元数据、History/Trace 编解码定向组合：10 个测试文件、191 passed；前端 `SQLResultCard` 与展示选择两个 Vitest 文件：46 passed。
- 复跑命令：后端从仓库根目录执行 `D:\Python\python.exe -m pytest --no-cov --noconftest -q`，后接上述 10 个测试文件；前端从 `frontend/` 执行 `npx vitest run src/components/enterprise-assistant/SQLResultCard.test.tsx src/components/enterprise-assistant/sqlResultPresentation.test.ts`。
- 该浏览器验收证明当前分支的卡片能展示真实隔离 SQL 输出，不证明真实 SQL Agent 自然语言生成、Reporter 回复、CSV 下载、正式 `/agent` SSE/历史恢复。先前“浏览器无法控制”的记录是本次使用 Playwright 前的状态，现由以上局部证据更新；四项总目标仍不能标为全部通过。
- 当前结论：SQL v6 Gold SQL 隔离库结果与 SQL 卡片局部视觉/交互为 PASS；真实 SQL Agent 结果正确性和整体问答回复为 UNVERIFIED。真实 RAG 召回与引用、完整 Conversation-first 多轮/SSE/History/Trace、Reporter 真实文本与正式页面仍需版本一致且安全的运行窗口。

## 2026-11-18：正式页面复现并修复 SQL 日趋势错路由

- 在当前分支前端本地页通过共享 API 实测 Q1、Q4。Q1 返回 54 个在售商品，正文和卡片都清晰显示；Q4 要求七个自然日退款单数，却由 `daily_report` 工作流返回销售日报，属于真实业务答案错误。SSE 为 HTTP 200，Trace `de75c18b8046`；不是接口请求失败。
- 复开同一会话链接后，历史接口和按会话筛选的任务接口返回 HTTP 200，Q1/Q4 两轮消息及 Q1 结果卡均恢复。此为 Conversation-first 历史恢复局部 PASS，不证明追问承接或 Trace 归属；共享旧前端恢复的 SQL 卡仍显示原始字段名。
- 共享后端运行提交为 `fc5f94a`；本分支路由模块与该运行版本一致，尚未包含本轮修复。未重建、重启或写入共享服务/数据库。
- 根因是 `RuleRouter` 把单独出现的“每天/每日”认作工作流信号；“退款”又让模糊路由偏向 RAG。修复后，只有出现业务指标和查询/聚合信号时才把日频问句稳定路由到 `sql.query`；显式“每天生成销售日报”仍留在原工作流。
- 路由定向 5 个测试文件 66 passed；Python `py_compile` 通过。前端答案/卡片/展示定向 3 个测试文件 64 passed。页面在 390px 检查无横向溢出，卡片标题从被按钮挤成省略号改为完整显示；控制台无错误。截图及逐题状态见 `SQL-UX-ACCEPTANCE.md`。
- 当前结论：Q1 真实页面局部 PASS；Q4 真实共享服务 FAIL，当前分支的路由修复离线 PASS、在线部署与复验 UNVERIFIED。Conversation-first 历史恢复局部 PASS，追问承接与 Trace 归属 UNVERIFIED。不能据此宣称 SQL 总体验收通过。接下来需等待安全的版本一致服务窗口验证修复后的 Q4，再继续只读 Q5/Q6/Q9；RAG 仍未验收。
- 收尾核查：Q4 错路由确实走入日报生成；Trace `de75c18b8046` 的邮件 span 以 `confirmation_required` 失败，审批模式为 `required`，因此邮件未发送。只删除了该 Trace 的单条 `delivery_failed` 日报记录和唯一关联图表文件，Trace 保留；日报删除数 1、图表已移除。未操作共享业务库或知识库。

## 2026-11-18：Q2–Q6 正式页面复核与本地修复

- 继续用当前分支前端和共享 API 复测企业常见问法。Q2 `f20f6159299e` 查询数为 3，页面指标卡正确，但正文没有重述“最近 30 天”；Q3 `a0a3b13bb619` 漏过滤取消订单，旧页面显示 49、44、40、40、38，SC-109 Gold SQL 只读复算为 48、39、38、36、34，且前端把销量字段标成“销售额”；Q5 `25ac4608ba6a` 错误追问时间范围；Q6 `597a54a28e79` 在 SQL 校验阶段失败并把内部失败显示为“请求参数有误”。详情和页面截图记录在 `SQL-UX-ACCEPTANCE.md`。
- 从只读 PostgreSQL 核对 Reporter Prompt 与 Trace：`reporter.summary` 当前生产发布版为 v1（指纹 `6146f08b00c3417f`），四条 Trace 都实际使用 v1；该模板没有要求正文重述时间范围。本分支增强 Reporter 默认模板和调用层规则，但未改共享 Prompt。
- 本地修复：销量排名问句选入 `order.orders` 并按 SC-109 过滤取消订单；库存明细问句稳定路由 SQL；本月同期比较改为校验器可接受的嵌套 SQL，保留 SC-112 同期边界；validator 只跳过 CASE 下的 `exp.If`，裸 `IF()` 仍拒绝；`total_qty` 列名显示为“销量”。Reporter 摘要要求在有依据时重述用户范围，并对完整排名概括首项。
- 真实只读业务查询（`transaction_read_only=on`）执行 SC-109 Gold SQL 和经 SQL validator 输出的 SC-112 示例。Q3 结果与 SC-109 口径一致；Q6 的范围为 2026-11-01 至 2026-11-19，对比 2026-10-01 至 2026-10-19，本月销售额 1057.00、上月同期 24630.00、增长 -95.71%。未写业务库或知识库。
- 定向验证：`test_sql_router_examples.py`、`test_sql_validator_hardening.py`、`test_router_determinism.py`、`test_routing_engine.py` 共 69 passed；Reporter 提示契约 20 passed；前端 `sqlResultPresentation.test.ts` 21 passed。另一个需 `guard` 夹具的 SQL 安全回归因测试连接本机 PostgreSQL 未提供密码而阻塞，未记为通过。
- 页面验收：390px 视口无横向溢出，控制台 0 错误；历史、任务和 SSE 请求 HTTP 200，Trace 数据表中 Q2、Q3、Q5、Q6 的 Trace 归属同一会话。HTTP 200 不代表业务正确，旧服务上的 Q3/Q5/Q6 仍是失败结果。Q1–Q2 有局部通过，Q3/Q4/Q5/Q6 需在版本一致的服务上复测；RAG、完整多轮追问/停止/迟到事件、CSV 实际下载仍未验收。未重启或重建共享服务，没有写共享知识库。
- RAG 运行前资源检查：共享 Compose 项目 21 个容器运行中；主机可用内存约 3 GB；`agent-rag-service-1` 使用 `486/512 MiB`，四个主要队列长度均为 0。因检索服务已接近内存上限，本轮没有发 RAG 请求；等待资源安全窗口后再做真实召回/引用验收。

## 2026-11-18：Q6 失败提示语校正

- 根因确认：SQL Agent 把生成 SQL 未通过白名单/规则校验记为 `validation_error`；Reporter 将其归类为 `invalid_request`，因此 Q6 显示“请求参数有误”，实际不是用户输入参数格式错误。
- 当前分支修复为：`sql.query` 的 `validation_error` 显示“数据库查询未能通过当前规则校验，暂时没有返回结果”，并提示换种问法或确认数据是否已接入；RAG 等入口的真实请求参数错误文案保持原样。回归覆盖 SQL 校验失败同时带有 `tool_status=invalid_request` 的误分类情形。
- Reporter 定向验证：`test_reporter_result_kind.py`、`test_reporter_degraded.py`、`test_reporter_prompt_contract.py` 共 70 passed。修复尚未加载到共享后端，Q6 页面新提示仍为 UNVERIFIED。
- 不重建共享服务：先前资源检查显示 RAG 容器为 486/512 MiB，且已有约束要求资料验收期间不并行重启共享服务。等安全、版本一致的服务窗口再做正式页面和 Trace 复测。

## 2026-11-19：统一销售排名取消订单口径

- 用户确认：后续销量/销售额排名统一排除已取消订单；用户明确要求纳入取消订单时仍按明确筛选条件处理。
- 源工作树当时新增候选 `sql_v7`（45 条，内容锁 `3fc673c5a7377c46`，parent=`sql_v6`）只修正了 SC-125。其在隔离库的 Gold SQL 复跑与真实 SQL Agent / 页面在线复测尚未执行。

## 2026-11-20：对齐当前 main 的 SQL 质量候选

- 以最新 `origin/main` / `8e042d9` 为基线，将归档的 SQL/Reporter/回复体验改动放入专用分支；不改本地 `main`、不改其他工作树或共享业务库/知识库。
- 归档中的 SQL v6/v7 文件基于 ERP 合并前的 45 条数据。本分支从当前 v6 重新构建 65 条 v7，保留全部 20 条 ERP 合成用例和竞品来源拒答样例，合入 SC-002、SC-107、SC-112、SC-125 修正；hash 见 v7 manifest。默认 SQL 数据集未改变。
- 合并冲突保留了 main 的 ERP 专属表路由和竞品退役规则，也接入订单域取消订单过滤。另加回归防止 POS 排名混入旧 demo 的订单表。
- 定向验证：后端 9 个文件 189 passed；前端结果卡、值展示和回答呈现 3 个文件 64 passed。`git diff --check` 和 v7 manifest hash 检查通过。这些是离线验证，不等于真实页面和真实业务结果验收。
- 尚未对重建后的 65 条 v7 执行隔离库结果级评测；未用版本一致的真实后端复测 SQL、RAG、Conversation-first 或回复文案；共享服务未重建、重启。该分支尚未提交或合并。

## 2026-11-20：P1 扫码回调守卫与 P2 存量库补齐修复

- P1（登录扫码回调拦截）：`AuthGate.tsx` 公开页清单缺 `/login/sso/callback`；回调页要用 code 换 token、加载时必然无 token，未登录用户扫码回来会在 `completeSsoLogin` 之前被弹回统一门户，扫码闭环断裂。已放行该路径，`AuthGate.test.tsx` 补回调页公开与续期失败不弹回两组用例（9 passed）。
- P2（旧数据库补齐）：隔离旧库副本两阶段验证发现比"漏 008"更深的两层问题：① `MEMORY_MIGRATIONS` 手工清单与 `init_db.MIGRATION_TARGETS` 唯一事实源漂移——151 的 `auth.users` schema 是 008→131 一串迁移演化的，只补 008 后 151 仍因缺 `tenant_id` 列失败（已复现）；② `ensure_dbs._apply_migration` 简化裸执行路径不登记跟踪表，存量库重跑 003/031 因 ON CONFLICT 约束重建/引用列变更而报错（幂等重跑复现）。
- 修复：memory 清单改为从 `discover_migrations()` 动态派生（134 个，排除运行时托管 049），应用统一委托 `init_db.apply_migration`（跟踪表 checksum、冻结校验、逐语句降级继承），memory 循环前建 `public.schema_migrations`；business 权限链清单与 NOLOGIN 门控不变。
- 隔离验证（本机 PG 5432 临时库，全程未触碰现有库，已清理）：阶段一只跑 151 复现 `auth` schema 缺失失败；阶段二派生清单建齐 134/134 applied、auth 系 11 表与 151 唯一索引全部建出；第二遍存量重跑 134/134 skipped 零 error。
- 定向测试：`test_auth_sso_migration.py` + `test_startup_validation.py` 63 passed；前端 AuthGate 9 passed。Docker Desktop 未预启动，本机验证未动共享栈；共享栈由 Docker Desktop 自恢复拉起，本轮未重建、未写入。
- 修复尚未提交；P1/P2 改动与既有 26 个暂存文件同工作树未提交状态共存，等待用户确认提交。


## 2026-12-06：企业助手 /agent 整页验收（面试演示）

- 独立工作树 `D:/Program Files/workplace/agent-enterprise-fullpage-qa-20261206`，分支 `codex/enterprise-fullpage-qa-20261206`，基线 `8b8903d`。只使用合成记录；未向共享服务发送问答/SQL、未触发付费模型、未写共享库、未改共享栈、未提交或部署。
- **该出现**（普通授权用户）：顶栏应标明当前会话及可操作入口；任务栏应支持搜索并清楚区分未加载/为空/失败；消息区要先呈现回答或失败、可核查的引用及下一步；输入区支持提交、继续提问、停止和额度提示；刷新后内容及来源应与原会话一致。整页 DOM 夹具核验输入、引用和失败反馈；SSE/历史存储定向回归用于覆盖停止和恢复合同，不是正式浏览器/数据库通过。
- **不该出现**：未收到步骤终态不能显示「已完成」；内部工具标识、原始调试日志、检索分数和文档 ID 不属于用户进度或来源区。已筛除上述进度噪声，仅用识别的步骤/结果帧，真实失败继续提示，未确认不标成功。未更改产品已显式提供的跨域建议跳转，不把它视为跨域执行；需真实授权角色复验。
- 修复三处并以改前红、改后绿锁定行为：中文输入法按回车选词误发送；参考来源丢失正文原编号、章节及页码（同名文档多个位置无法区分）；缺终态步骤误标完成及暴露无关调试日志。
- 定向 Vitest 4 文件 / 58 项通过：`AgentWorkspace.test.tsx`、`useSSE.test.tsx`、`chat.test.ts`、`chatInputLimit.test.ts`；包含 3 项整页 DOM 合成场景。
- **剩余缺口**：#500 有意取消专门 SQL 结果展示，#515 清理遗留卡片实现；SSE 与 History 仍有受限结构化结果，当前页面只读答复正文，未验独立结果、限制、导出体验。管理端同请求 Trace、真实知识库引用、业务库只读结果、多轮浏览器及 390px 整页视图、空/加载/拒绝完整矩阵仍待实际复验。共享 app/RAG 的镜像 revision 为 `c7d6729`，用户端 Compose 工作目录为旧客服工作树，不能替代本隔离版本；宿主可用内存约 2.2 GiB 且其他验收在运行，不并起全栈。待分配版本一致的隔离端口、授权合成账号及数据后，录制成功/可控业务失败的请求与管理端 Trace 逐笔核对。

## 2026-12-07 11:40 本机真实浏览器：模型依赖故障

- 前端为 8b8903d 的工作树验收构建 FAELxN6SGYy1ufQDbaUN0；后端和 worker 使用同 SHA 的正式发布镜像。APISIX、PostgreSQL、Redis 独立，服务不出网，只用合成普通用户。没有模型输出或真实业务数据。
- 应出现：登录直达 /agent、空历史、新建和输入；发出「你好」后处理状态和停止入口出现，实际失败时显示「依赖服务暂时不可用，请稍后重试」而不是成功。原场景出现失败文案重复，刷新后应继续展示提问和失败状态。
- 不应出现：初次失败文案同时作为答案标题和异常提示重复；刷新后只剩空「新对话」，刚建却显示「8小时前」。未发现原始错误栈出现在页面。
- 网关与后端请求号末尾 0428，POST SSE HTTP 200 只是流建立；模型连接被拒，首帧前重试一次后终止。隔离数据库：会话 1、消息 0、现有 Trace 6b6a1dcf076e 状态 error。两类编号不同，尚未核实管理端的同请求关联，不能算前后台 Trace 对账已通过。
- 已修复同一失败说明在答案和提示重复显示，加入回归；失败会话刷新恢复、时间显示和真实成功场景待修/复验。不把合成或缺供应商的失败测试算成完整验收。

## 2026-12-07 12:10 失败提示复验与 Trace 关联

- 本机真实浏览器用同一普通角色、同一问句重验：失败只出现一次，不再以答案标题重复出现。旧缓存环境再次实证零对话消息、现有 Trace 状态 error，错误码 UPSTREAM_UNAVAILABLE。
- 修补候选：图执行的终态错误先收尾 Trace 再向 SSE 发送同一业务 Trace ID；浏览器的失败消息读取该 ID。12 项后端、58 项前端测试通过。管理端实际对账未跑，不能把网关请求号与业务 Trace ID 当成同一个字段。
- 刷新丢失独立待修：现有 Graph dispatcher 仅在成功路径 end_turn，history API 只投影已存消息。不要把错误文案写入正常模型上下文，也不默认把私密原问题存浏览器。需要为失败尝试增加与会话 owner/tenant/product 绑定、按请求去重的历史投影，并覆盖失败后刷新、成功无重复、正常取消区别、未授权不可见。先做真实错误 ID 对账，再接此改动。

## 2026-12-07 12:39 失败 Trace 本机实测

- Windows 前端构建 vglkHXdsQrXFWxIUdKcER；8b8903d 发布镜像加单文件补丁的本机 Docker 镜像 844d68f2eeb968ec4cbf47f228a1440d6db195f19aa1e5c4ca929bad24085723。未推送、未部署；原 Docker 容器未改动，临时容器和网络已清理。
- 普通账号从真实 BFF 提交「你好」：SSE 失败帧 UPSTREAM_UNAVAILABLE、Trace f1abfacd3c6a。隔离数据库同 ID 为 error；管理员凭正常登录，通过应用转发层查询同 ID 返回 200，错误码一致、根步骤为 error。普通账号访问运维 Trace 返回 403。直连缺转发层配置曾返回 401，不代表已授权管理员无权访问。
- 只算本机真实 HTTP、数据库与管理员接口通过，不把接口当管理端整页；失败历史、成功对话和管理页面复验仍待。

## 2026-12-07 13:35 next acceptance slot

- Windows host model preflight used one benign synthetic request per endpoint on localhost only. Embedding returned 1,024 dimensions; reranking placed the password-reset passage above an unrelated train sentence (0.158304 vs 0.000016). This is model-service acceptance only, not a RAG, conversational model or server-to-PC acceptance. No credentials or paid requests.
- Refresh-loss implementation scope confirmed: GraphRunner writes completed turns via end_turn; both stream timeout and execution error finalize Trace without writing a conveyable user-history outcome. The same chat_messages repository also feeds model context and summaries, while the history API already has tenant/user/product ownership checks. Do not place failure messages in shared model history, reuse the admin Trace API, or copy raw Trace. Next add a scoped display-only terminal history record (typed public failure code, server request/Trace identity, timestamp), and keep existing successful turn and cancellation paths independent. Reuse the existing owner-checked history entry point; retain the input only through a deliberately scoped history design, not through admin Trace or browser storage. Include explicit deleted-session handling and dashboard operations out of scope for this fix.
- Acceptance: one failed request restored with ordinary-user refresh; a concurrent/replayed terminal cannot add a second badge; cross-owner and cross-tenant sessions do not expose it; a successful retry remains a normal completed answer and doesn't feed the prior failure into retrieval/prompt/summary. Compare browser, history storage and same Trace for success/failure. Implementation not yet verified. Docker stayed idle with original 13 containers.

## 2026-12-07 13:42 — Candidate: restore terminal failure after refresh

- Candidate base: `8b8903d`, enterprise isolated worktree only. Main Agent terminal error/timeout dispatch keeps the established Trace ID and records the display-only outcome before emitting the terminal frame. Added a bounded receipt list (20 per conversation) with migration `161_agent_failed_attempt_history.sql`, targeting the memory DB. A scoped PostgreSQL row lock serializes retained receipt writes; the code never creates a session during a late failure. Late reads cannot resurrect a session deleted in the local UI.
- Should appear: on the authenticated owner's same conversation after reload, a single friendly failure notice with recovery guidance for that attempt. A later successful retry remains a regular answer, not a failure.
- Should not appear: raw exception, request/Trace ID, original failed question from internal Trace, fake success or failure content in model context, notices belonging to another account/tenant/product, or a restored notice in a deleted session. No receipt for explicit cancellation.
- Offline: 39 backend tests passed (stream/Trace, memory API, bounded projection, private SQLite service exercise, migration registry). 64 frontend tests passed (including dedupe, deleted session, restored role alert) and TypeScript passed. New failure history module/test lint and diff check passed. Pre-existing lint warnings in unrelated existing lines remain. No shared PG, no Docker, no paid/model requests, no commit or deploy in this implementation.
- Still required: apply 161 only to isolated PostgreSQL, re-run the same synthetic dependency-failure request from a normal browser account, verify stable session URL and one failure notice after refresh, confirm same Trace ID in isolated storage/admin and 0 model-history messages, then test cancel and successful retry separately. Offline SQLite does not prove PostgreSQL row-lock concurrency; verify concurrent dedupe/late deletion in the isolated candidate before claiming full browser acceptance.

## 2026-12-07 local candidate browser refresh

- Frontend Build ID qWEJ-0SWXqv1c2LSppF47; backend candidate sha256:4100ccb42a3766821f31d806111792c855af33f61adb1ac36b566cbe20c816f7 from base 8b8903d; local isolated PostgreSQL/Redis/worker/APISIX. Model disabled by isolation. Synthetic ordinary account submitted a greeting, saw one understandable failure alert, then reloaded the same session _XT1TeX1ANtDHov9X8XJf. One useful failure notice survived; composer remained available. No raw error code, internal log, successful answer, or original question appeared in the restored failure-only receipt.
- Isolated PostgreSQL verified the same session, one UNAVAILABLE receipt with internal trace ID 667cf1fe6548, and zero rows in normal chat_messages. Direct query of the PG mirror ai.trace_records did not return the corresponding row during the run; admin endpoint for this latest Trace was not rechecked. Do not count full Trace cross-check, real model success, other states or full acceptance as complete.

## Second isolated run: canonical Trace cross-check

Same frontend/revision and candidate image. Normal same-origin test auth, viewer and administrator. Synthetic greeting failed through BFF with SSE UPSTREAM_UNAVAILABLE, trace d983351a2678, session 83db6de023e74b1a92a21. Canonical agent_memory.public.trace_store returned error for the same ID and same session; the protected administrator BFF endpoint returned the same ID, code and root error, while viewer received 403. One durable failure receipt and zero normal chat_messages. This is a new test run; it complements the previous browser refresh with the exact same artifacts but not its older Trace ID. No chat-model success, stop/retry/authority full-page verdict or deployment claimed.

## 2026-12-19 接手复核：离线回归重跑（ZCode）

- 按 AGENTS.md 长任务续工规则恢复。分支 `codex/enterprise-fullpage-qa-20261206`，HEAD `8b8903d`（2026-12-19 核对仍等于远端 main）；工作区保持未提交，没有推送、合并、构建镜像或部署，也没有连接 Docker、共享数据库、服务器或模型。
- 后端重跑（主仓库 `.venv`；进程内设 `PGHOST=127.0.0.1 PGPORT=1 REDIS_URL=redis://127.0.0.1:1/0`，使任何连库尝试立即失败）：`backend/tests/memory/test_failure_history_projection.py`、`backend/tests/memory/test_migration_registration.py`、`backend/tests/api/test_memory_routes.py`、`backend/tests/orchestration/graph/test_runner_trace_finalize.py` 共 `39 passed`，与 12-07 记录一致。日志显示会话收尾钩子尝试连库被拒后跳过，未触达任何数据库。
- 前端重跑：`AgentWorkspace.test.tsx`、`AgentWorkspace.success-multiturn.test.tsx`、`useSSE.test.tsx`、`store/chat.test.ts` 共 `63 passed`，`lib/chatInputLimit.test.ts` `3 passed`（合计 66；12-07 记录为 64）；`tsc --noEmit --incremental false` 退出码 0。已改 Python 文件 `py_compile` 与 `git diff --check` 通过。本轮未修改任何源码或测试。
- 文档滞后补记：工作区内 2026-12-08 22:56–23:35 新增的 `qa-fixtures/`（合成文档、批验收脚本、向量、静态检查）与 `runtime/`（单槽隔离验收栈 compose、README、启动输入校验脚本）此前没有进度条目；本条只登记其存在与时间，其 live 验收仍未运行（脚本自述离线验证不冒充在线实测）。
- 未完成项不变：迁移 161 只在隔离库应用过，且与另外两个候选任务的迁移编号冲突（`mcp-enterprise-hardening` 的 `160_mcp_local_oauth_authorization_server.sql`、`travel-delivery-acceptance` 的 `160_travel_v2_ai_edit_pending_confirmation.sql`），进 main 前须由维护者确定编号顺序，并同步 `scripts/init_db.py` 登记与迁移登记测试；停止/取消路径、成功重试、权限整页矩阵、PostgreSQL 行锁并发去重与迟到删除仍未在隔离 PG 验证；Trace 对账最短复验步骤见 TRACE-RECHECK-20261207.md。
- 状态：`PAUSED`（离线就绪，等待维护者确认迁移编号、提交与 PR）。

## 2026-12-20 接手收尾：提交与 PR（ZCode）

- 按维护者指示接手旧工作树处理（只保留 `enterprise-p0` 在途树）。本树改动分组提交到分支 `codex/enterprise-fullpage-qa-20261206` 并开 PR：https://github.com/Jayus-07/agent/pull/628 。未合并 main、未构建镜像、未部署、未连接 Docker 或共享数据库。
- 提交拆分：`b8810f3` 后端失败回执（含迁移 161、`scripts/init_db.py` 登记与测试）；`1af7670` 前端刷新恢复与展示收敛；`c53ef6b` 验收套件（`qa-fixtures/`、`runtime/`、TRACE-RECHECK）；进度文档单独提交。
- 提交前处理：`frontend/next-env.d.ts` 是 Next 构建自动改写的生成文件（引用路径在 `.next-dev` 与 `.next` 间翻转），已回退不入库；启动清单 `runtime/manifest/launch-input.enterprise-qa.json` 中对应的源码锁条目一并移除（生成文件不属于候选源码），README 中前端源码锁数量由 6 更正为 5，清单其余内容与 12-07 原稿逐键相等（程序比对）。清单所在目录名命中 `.gitignore` 的 `MANIFEST`（Python 打包产物规则），以强制添加入库；清单只含变量名，不含任何密钥值。
- 本轮验证（2026-12-20 重跑）：后端 4 个测试文件 `39 passed`（进程内 `PGHOST=127.0.0.1 PGPORT=1`，连库即失败）；前端 5 个测试文件 `66 passed`；`tsc --noEmit --incremental false` 退出码 0；夹具静态检查 `check_enterprise_u2_u3_fixture.py` 7 项通过；`test_verify_enterprise_u2_u3_batch.py` 离线 `8 passed`；`validate_launch_input.py`（不带 `--check-docker-image`）`16/16` 通过——只证明本机当时的候选源码与本机构建产物未漂移，换到新检出会因缺少本机镜像与 `.next/standalone` 产物而失败，不代表可移植。`py_compile`、`git diff --check` 通过；新增行密钥形态扫描与 GitHub secret scanning 无告警。
- 未完成项（不变）：迁移编号冲突仍需维护者在合并前定序（当前建议 mcp=160、本任务=161、旅游=162）；live 模式批验收未运行；停止/取消、成功重试、权限整页矩阵、PostgreSQL 行锁并发去重与迟到删除未在隔离 PG 验证；Trace 对账见 TRACE-RECHECK-20261207.md。README 与清单中的绝对路径指向原工作树，工作树移除后重新执行需替换为新检出位置。
- 状态：`PAUSED`（已开 PR，等待评审、迁移定序与合并确认）。
