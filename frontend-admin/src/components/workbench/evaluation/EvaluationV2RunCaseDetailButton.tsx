'use client'

import { useEffect, useRef, useState, type ReactNode } from 'react'
import { useQuery } from '@tanstack/react-query'
import { evaluationService, type EvaluationV2RunCaseDetail } from '@/api/evaluation'
import { ApiError } from '@/api/client'
import { buildEvaluationTraceHref } from '@/lib/observability/traceNavigation'
import { StatusBadge, TableWrap, Td, Th, ctl } from './proto/evalUi'

const RAG_QUERY_TYPE_LABELS: Record<string, string> = {
  single_hop_specific: '单跳具体',
  multi_hop_abstract: '多跳抽象',
  multi_hop_specific: '多跳具体',
}

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : {}
}

function firstValue(source: Record<string, unknown>, keys: string[]): unknown {
  for (const key of keys) {
    const value = source[key]
    if (value !== undefined && value !== null && value !== '') return value
  }
  return null
}

function textValue(value: unknown, limit = 1200): string {
  if (Array.isArray(value)) {
    return value.slice(0, 5).filter(item => typeof item === 'string')
      .map(item => textValue(item, 240)).join('\n') || '—'
  }
  if (typeof value === 'string') {
    const text = value.trim()
    return text ? text.slice(0, limit) + (text.length > limit ? '…' : '') : '—'
  }
  if (typeof value === 'number' && Number.isFinite(value) || typeof value === 'boolean') return String(value)
  return '—'
}

function selectedJson(source: Record<string, unknown>, keys: string[]): string {
  const selected = Object.fromEntries(keys
    .filter(key => source[key] !== undefined)
    .map(key => [key, source[key]]))
  return Object.keys(selected).length > 0 ? JSON.stringify(selected, null, 2) || '—' : '—'
}

function evidenceRecords(value: unknown): Record<string, unknown>[] {
  return Array.isArray(value) ? value.slice(0, 5).flatMap(item =>
    typeof item === 'string' ? [{ snippet: item }] : Object.keys(asRecord(item)).length ? [asRecord(item)] : [],
  ) : typeof value === 'string' ? [{ snippet: value }] : []
}

function DetailBlock({ title, children }: { title: string; children: ReactNode }) {
  return <section className="rounded-md border border-border-subtle bg-surface-base p-3">
    <h4 className="text-xs font-medium text-text-muted">{title}</h4>
    <div className="mt-1.5 whitespace-pre-wrap break-words text-sm leading-6 text-text-primary">{children}</div>
  </section>
}

function EvidenceList({ items }: { items: Record<string, unknown>[] }) {
  return <div className="space-y-2">
    {items.map((item, index) => {
      const title = firstValue(item, ['title', 'canonical_id', 'doc_id', 'chunk_id'])
      const snippet = firstValue(item, ['snippet', 'page_content', 'text', 'content'])
      const score = item.rerank_score
      return <article key={`${String(item.doc_id || item.chunk_id || index)}-${index}`} className="rounded-md bg-bg-elevated p-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
          <span className="font-medium text-text-primary">{title === null ? `证据 ${index + 1}` : textValue(title)}</span>
          <span className="flex items-center gap-2 text-text-muted">
            {item.permission_denied === true && <span className="text-amber-700">权限拒绝</span>}
            {typeof score === 'number' && <span>重排分 {score.toFixed(3)}</span>}
          </span>
        </div>
        {item.permission_denied !== true && snippet !== null && <p className="mt-1.5 whitespace-pre-wrap break-words text-xs leading-5 text-text-secondary">{textValue(snippet)}</p>}
      </article>
    })}
  </div>
}

function MetricsTable({ title, items }: { title: string; items: Array<[string, unknown]> }) {
  return <section className="space-y-2">
    <h4 className="text-xs font-medium text-text-muted">{title}</h4>
    {items.length === 0
      ? <p className="rounded-md bg-bg-elevated p-2.5 text-xs text-text-muted">本次运行未返回此类评分指标。</p>
      : <TableWrap minWidth={360}>
        <thead className="bg-bg-elevated"><tr><Th>指标</Th><Th end>得分</Th></tr></thead>
        <tbody className="divide-y divide-border-subtle">
          {items.map(([key, value]) => <tr key={key}><Td>{key}</Td><Td end>{typeof value === 'number' ? value.toFixed(4) : textValue(value)}</Td></tr>)}
        </tbody>
      </TableWrap>}
  </section>
}

function PartialCaseDetailContent({ detail, runId }: { detail: EvaluationV2RunCaseDetail; runId: string }) {
  const status = String(detail.result.status).toLowerCase()
  const trace = typeof detail.trace_id === "string" && /^[a-zA-Z0-9_-]{1,64}$/.test(detail.trace_id)
    ? detail.trace_id
    : null

  return <div className="space-y-3 p-4">
    <div className="flex flex-wrap gap-x-5 gap-y-2 rounded-md bg-bg-elevated p-3 text-xs text-text-secondary">
      <span>用例修订：r{detail.case_revision}</span>
      <span>已保存状态：<StatusBadge status={status} /></span>
      <span>时延：{typeof detail.latency_ms === "number" ? String(detail.latency_ms) + " ms" : "—"}</span>
      <span>费用：{detail.cost_status === "not_reported_by_legacy_runner" ? "未归因" : [detail.cost_amount, detail.cost_currency].filter(Boolean).join(" ") || "—"}</span>
      {detail.failure_stage && <span>失败阶段：{detail.failure_stage}</span>}
    </div>
    <p role="status" className="rounded-md border border-border-subtle p-3 text-xs text-text-secondary">
      运行已取消。以下只显示已保存的状态、评分和 Trace；完整回答和证据没有保存，因此不会显示。
    </p>
    <MetricsTable title="已保存的评分" items={Object.entries(detail.result.metrics || {})} />
    {trace
      ? <p className="break-all text-xs text-text-muted">Trace：
        <a className="ml-1 text-accent hover:underline" href={buildEvaluationTraceHref(runId, trace)}>{trace}</a>
      </p>
      : <p className="text-xs text-text-muted">此用例没有可查看的 Trace。</p>}
  </div>
}

function CaseDetailContent({ detail, caseStatus, runId }: { detail: EvaluationV2RunCaseDetail; caseStatus?: string; runId: string }) {
  if (detail.partial) return <PartialCaseDetailContent detail={detail} runId={runId} />

  const runCase = asRecord(detail.case_snapshot)
  const caseInput = asRecord(runCase.input)
  const resultExpected = asRecord(detail.result.expected)
  const expected = Object.keys(resultExpected).length > 0
    ? resultExpected
    : asRecord(runCase.expected)
  const actual = asRecord(detail.result.actual)
  const pipeline = asRecord(actual.pipeline)
  const query = firstValue(expected, ['query', 'question'])
    ?? firstValue(actual, ['query', 'question'])
    ?? firstValue(caseInput, ['query', 'question', 'user_question', 'prompt'])
  const queryType = firstValue(pipeline, ['query_type']) ?? firstValue(actual, ['query_type'])
  const reference = firstValue(expected, ['reference_answer', 'expected_answer', 'ground_truth', 'answer', 'expected_behavior'])
  const requiredFacts = firstValue(expected, ['required_facts', 'facts'])
  const expectedEvidence = firstValue(expected, ['evidence', 'ground_truth_context', 'citations', 'evidence_refs'])
  const retrievalDetails = evidenceRecords(actual.details)
  const retrievedEvidence = firstValue(actual, ['retrieved_contexts', 'contexts', 'retrieved_docs', 'actual_doc_strs'])
    ?? firstValue(asRecord(actual.ragas_input), ['contexts'])
  const answer = firstValue(actual, ['generated_answer', 'final_answer', 'answer', 'output', 'response'])
  const requiredFactCheck = asRecord(actual.required_fact_check)
  const missingRequiredFacts = Array.isArray(requiredFactCheck.missing_facts)
    ? requiredFactCheck.missing_facts.filter((fact): fact is string => typeof fact === 'string')
    : []
  const status = String(caseStatus ?? detail.result.status).toLowerCase()
  const executionFailed = ['error', 'timeout', 'failed'].includes(status)
  const trace = typeof detail.trace_id === 'string' && /^[a-zA-Z0-9_-]{1,64}$/.test(detail.trace_id) ? detail.trace_id : null
  const metrics = Object.entries(detail.result.metrics || {}).filter(([key, value]) => /^[a-zA-Z0-9_@.-]{1,64}$/.test(key) && (typeof value === 'number' && Number.isFinite(value) || typeof value === 'boolean')).slice(0, 40)
  const retrievalMetrics = metrics.filter(([key]) => {
    const normalized = key.toLowerCase()
    return /^(recall@|precision@|context_noise|mrr$|ndcg@|chunk_|top1_accuracy$|reject_top1_accuracy$|dept_leak$|multi_hop_success$|sem_context_|retrieval)/.test(normalized)
  })
  const answerMetrics = metrics.filter(([key]) => {
    const normalized = key.toLowerCase()
    return /^(gen_|sem_(answer|faithfulness)|required_fact|false_answer|citation_|reject_accuracy$|judge_|ragas|answer_)/.test(normalized)
      || /answer|faithfulness|correctness|judge|citation/.test(normalized)
  })
  const otherMetrics = metrics.filter(([key]) => !retrievalMetrics.some(([candidate]) => candidate === key) && !answerMetrics.some(([candidate]) => candidate === key))
  const isSql = runCase.module === 'sql' || firstValue(expected, ['gold_sql']) !== null
  const isPlanner = runCase.module === 'planner'
  const plannerOutcome = asRecord(actual.planner_outcome)
  const errorStage = detail.result.error_stage || detail.failure_stage || ''
  const plannerExecutionScope = detail.evaluation_mode === 'planner_live'
    ? '调用模型生成并检查计划；不会执行计划中的工具或业务动作。'
    : '只检查已发布题集的计划结构；不调用模型，也不产出质量分。'
  const sqlProblems = Array.isArray(actual.problems) ? actual.problems : null
  const sqlTables = firstValue(expected, ['expected_tables'])
  const sqlGold = firstValue(expected, ['gold_sql'])
  return <div className="space-y-3 p-4">
    <div className="flex flex-wrap gap-x-5 gap-y-2 rounded-md bg-bg-elevated p-3 text-xs text-text-secondary">
      <span>用例修订：r{detail.case_revision}</span>
      <span>状态：<StatusBadge status={status} /></span>
      {queryType !== null && <span>RAG 题型：{RAG_QUERY_TYPE_LABELS[textValue(queryType)] || '其他'}</span>}
      <span>时延：{typeof detail.latency_ms === 'number' ? `${detail.latency_ms} ms` : '—'}</span>
      <span>费用：{detail.cost_status === 'not_reported_by_legacy_runner' ? '旧 Runner 未归因' : `${detail.cost_amount ?? '—'} ${detail.cost_currency ?? ''}`.trim()}</span>
    </div>

    <DetailBlock title="用户问题">{textValue(query)}</DetailBlock>
    {isSql ? <>
      <DetailBlock title="标准 SQL（gold_sql）">{textValue(sqlGold)}</DetailBlock>
      <DetailBlock title="期望数据表（expected_tables）">{textValue(sqlTables)}</DetailBlock>
      <DetailBlock title="离线检查结果">
        {sqlProblems !== null
          ? sqlProblems.length > 0 ? textValue(sqlProblems) : '没有发现安全或契约问题。'
          : '检查器没有返回问题明细。'}
      </DetailBlock>
      <p className="rounded-md bg-bg-elevated p-3 text-xs text-text-secondary">
        {detail.execution_semantics === 'contract_only' || detail.evaluation_mode === 'offline'
          ? '本次运行只做 SQL 规则与契约检查，不连接业务数据库、不执行查询，也没有模型生成结果。'
          : '本次运行没有记录可确认的 SQL 执行范围，不应视为真实数据库查询验收。'}
      </p>
    </> : isPlanner ? <>
      <p className="rounded-md bg-bg-elevated p-3 text-xs text-text-secondary">{plannerExecutionScope}</p>
      <DetailBlock title="题集里的计划约束">
        {selectedJson(expected, ['capabilities', 'should_not_contain', 'min_steps', 'max_steps', 'edges', 'params'])}
      </DetailBlock>
      <DetailBlock title={detail.evaluation_mode === 'planner_live' ? '本次生成的计划摘要' : '离线契约检查结果'}>
        {selectedJson(actual, ['contract_valid', 'quality_scored', 'message', 'capabilities', 'node_count', 'edges', 'params', 'edge_match', 'step_count_ok', 'plan_contract_errors'])}
      </DetailBlock>
      {Object.keys(plannerOutcome).length > 0 && <DetailBlock title="Planner 调用状态">
        {selectedJson(plannerOutcome, ['status', 'source', 'error_category', 'error_code', 'runtime_adjusted', 'errors'])}
      </DetailBlock>}
      {status === 'fail' && detail.result.error_msg && <DetailBlock title="未通过原因">{textValue(detail.result.error_msg)}</DetailBlock>}
      {executionFailed && <p role="alert" className="rounded-md border border-amber-200 p-3 text-xs">
        执行未完成，没有质量结论。{plannerOutcome.error_category ? `失败类别：${textValue(plannerOutcome.error_category)}。` : ''}{plannerOutcome.error_code ? `错误代码：${textValue(plannerOutcome.error_code)}。` : ''}
      </p>}
    </> : <>
      <DetailBlock title="标准答案 / 预期行为">
        {reference !== null ? textValue(reference) : '未提供可展示的参考答案。'}
        {requiredFacts !== null && <p className="mt-2 text-xs text-text-secondary">必需事实：{textValue(requiredFacts)}</p>}
      </DetailBlock>
      <DetailBlock title="模型回答">{textValue(answer) !== '—' ? textValue(answer) : '本用例没有可展示的生成答案。'}</DetailBlock>
      {requiredFactCheck.status === 'verified' && <DetailBlock title="必需事实覆盖核对">
        <p>覆盖 {textValue(requiredFactCheck.covered_count)}/{textValue(requiredFactCheck.fact_count)} 条</p>
        {missingRequiredFacts.length > 0
          ? <div className="mt-2">
            <p className="font-medium text-amber-800">未覆盖的必需事实</p>
            <ul className="mt-1 list-disc space-y-1 pl-5 text-amber-900">
              {missingRequiredFacts.map((fact, index) => <li key={`${fact}-${index}`}>{textValue(fact, 600)}</li>)}
            </ul>
          </div>
          : <p className="mt-1 text-text-secondary">全部必需事实已覆盖。</p>}
      </DetailBlock>}
    </>}
    {retrievalDetails.length > 0
      ? <DetailBlock title="检索结果与命中证据"> <EvidenceList items={retrievalDetails} /> </DetailBlock>
      : evidenceRecords(retrievedEvidence).length > 0 && <DetailBlock title="检索结果与命中证据">{<EvidenceList items={evidenceRecords(retrievedEvidence)} />}</DetailBlock>}
    {evidenceRecords(expectedEvidence).length > 0 && <DetailBlock title="标准证据">{<EvidenceList items={evidenceRecords(expectedEvidence)} />}</DetailBlock>}
    <MetricsTable title="检索质量评分" items={retrievalMetrics} />

    <MetricsTable title="答案质量评分" items={answerMetrics} />

    {otherMetrics.length > 0 && <MetricsTable title="其他评分指标" items={otherMetrics} />}

    {executionFailed ? <p role="alert" className="rounded-md border border-amber-200 p-3 text-xs">执行未完成，未得出质量结论。{trace ? "可查看 Trace 定位原因。" : "可重新运行，或联系管理员确认原因。"}</p> : status === "fail" && <p className="text-xs text-text-muted">执行已完成，但未达到评测标准。</p>}

    {trace ? <p className="break-all text-xs text-text-muted">Trace：
      <a className="ml-1 text-accent hover:underline" href={buildEvaluationTraceHref(runId, trace)}>{trace}</a>
    </p> : <p className="text-xs text-text-muted">此用例没有可查看的 Trace。</p>}
  </div>
}

export default function EvaluationV2RunCaseDetailButton({ runId, caseId, caseStatus }: { runId: string; caseId: string; caseStatus?: string }) {
  const [open, setOpen] = useState(false)
  const triggerRef = useRef<HTMLButtonElement>(null)
  const closeRef = useRef<HTMLButtonElement>(null)
  const drawerRef = useRef<HTMLElement>(null)
  const titleId = `evaluation-case-detail-${runId}-${caseId}`
  const detailQuery = useQuery({
    queryKey: ['admin', 'evaluation-v2-run-case-detail', runId, caseId],
    queryFn: () => evaluationService.getV2RunCaseDetail(runId, caseId),
    enabled: open,
    retry: false,
    staleTime: 30_000,
  })

  const notFound = detailQuery.error instanceof ApiError && detailQuery.error.status === 404

  useEffect(() => {
    if (!open) return
    const trigger = triggerRef.current
    const previousOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    closeRef.current?.focus()

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault()
        setOpen(false)
        return
      }
      if (event.key !== 'Tab') return
      const focusable = Array.from(drawerRef.current?.querySelectorAll<HTMLElement>(
        'button:not([disabled]), a[href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
      ) || [])
      if (focusable.length === 0) return
      const first = focusable[0]
      const last = focusable[focusable.length - 1]
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault()
        last.focus()
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault()
        first.focus()
      }
    }
    document.addEventListener('keydown', onKeyDown)
    return () => {
      document.removeEventListener('keydown', onKeyDown)
      document.body.style.overflow = previousOverflow
      trigger?.focus()
    }
  }, [open])

  return <>
    <button ref={triggerRef} type="button" onClick={() => setOpen(true)} className={ctl} aria-label={`查看用例 ${caseId} 详情`}>
      查看
    </button>
    <div
      className={`fixed inset-0 z-50 ${open ? 'visible' : 'invisible'}`}
      aria-hidden={!open}
      onMouseDown={event => { if (event.target === event.currentTarget) setOpen(false) }}
    >
      <div className={`absolute inset-0 bg-black/40 transition-opacity duration-200 motion-reduce:transition-none ${open ? 'opacity-100' : 'opacity-0'}`} onMouseDown={() => setOpen(false)} />
      <section
        ref={drawerRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
        className={`absolute inset-y-0 right-0 flex h-full w-full max-w-[42rem] flex-col border-l border-border-subtle bg-surface-base shadow-2xl transition-transform duration-200 ease-out motion-reduce:transition-none ${open ? 'translate-x-0' : 'translate-x-full'}`}
      >
        <header className="flex shrink-0 items-start justify-between gap-4 border-b border-border-subtle bg-surface-base px-5 py-4">
          <div className="min-w-0">
            <h3 id={titleId} className="text-sm font-semibold text-text-primary">逐题详情</h3>
            <p className="mt-1 break-all font-mono text-[11px] text-text-muted">Run {runId.slice(0, 8)} · Case {caseId}</p>
          </div>
          <button ref={closeRef} type="button" onClick={() => setOpen(false)} className={ctl} aria-label="关闭用例详情">关闭</button>
        </header>
        <div className="min-h-0 flex-1 overflow-y-auto">
          {detailQuery.isPending && <p role="status" className="p-5 text-sm text-text-secondary">正在读取脱敏后的逐题详情…</p>}
          {detailQuery.isError && <div className="space-y-3 p-5">
            <p role="alert" className="rounded-md border border-red-200 p-3 text-sm text-red-800">{notFound ? '没有找到该用例可查看的已保存详情，请返回运行详情核对。' : '暂时无法读取用例详情，请重试或返回运行详情。'}</p>
            <div className="flex flex-wrap gap-2">
              {!notFound && <button type="button" className={ctl} onClick={() => void detailQuery.refetch()}>重新读取</button>}
              <button type="button" className={ctl} onClick={() => setOpen(false)}>返回运行详情</button>
            </div>
          </div>}
          {detailQuery.data && <CaseDetailContent detail={detailQuery.data} caseStatus={caseStatus} runId={runId} />}
        </div>
      </section>
    </div>
  </>
}
