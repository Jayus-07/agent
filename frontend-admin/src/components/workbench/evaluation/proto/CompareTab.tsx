'use client'

/**
 * 结果对比 tab —— 严格按已定稿原型实现：
 * 数据集筛选 → 基准/对比两卡 → 指标分组表（自研 / RAGAS / 成本时延）→ 逐用例表 → 用例详情（含 Trace 跳转）。
 */

import { useCallback, useEffect, useMemo, useState } from 'react'
import { ArrowRight } from 'lucide-react'
import { useQuery } from '@tanstack/react-query'
import {
  evaluationService,
  type EvaluationV2Comparison,
  type EvaluationV2Run,
  type EvaluationV2RunCaseDetail,
} from '@/api/evaluation'
import { atLeast } from '@/lib/auth'
import EvaluationHumanReviewButton from '@/components/workbench/evaluation/EvaluationHumanReviewButton'
import EvaluationV2ComparisonCaseDetailButton from '@/components/workbench/evaluation/EvaluationV2ComparisonCaseDetailButton'
import { Badge, Card, ctl, ctlGhost, ctlPrimary, Drawer, Empty, modeShort, Pagination, TabHeading, TableWrap, Td, Th, timeShort } from './evalUi'
import { ALL_DOMAIN, domainLabel, moduleToDomain, type DomainFilter } from '../domains'

const GROUP_LABELS: Array<{ label: string; match: (key: string) => boolean }> = [
  { label: 'RAGAS 指标（LLM Judge 评分）', match: key => key.startsWith('ragas_') },
  { label: '成本与时延', match: key => /latency|token|cost|duration/i.test(key) },
  { label: '自研指标', match: () => true },
]
const METRIC_LABELS: Record<string, string> = {
  ragas_faithfulness: '忠实度 Faithfulness',
  ragas_answer_relevancy: '答案相关性 Answer Relevancy',
  ragas_context_precision: '上下文精确率 Context Precision',
  ragas_context_recall: '上下文召回率 Context Recall',
  pass_rate: '通过率',
  doc_mrr: 'MRR',
  top1_accuracy: 'Top-1 准确率',
}

/** 逐题主分数：不同 Runner 的分数键不统一，按优先级取第一个数值分 */
const PRIMARY_SCORE_KEYS = ['overall', 'score', 'pass_score', 'judge_score', 'total_score']
const CASE_PAGE_SIZE = 10
const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i

/** 对比接口只读取已落库的 V2 运行；旧 CLI / 门禁台账不能作为可比较运行。 */
function isComparableV2Run(run: EvaluationV2Run): boolean {
  return run.job_status === 'completed'
    && UUID_PATTERN.test(run.run_id)
    && UUID_PATTERN.test(run.suite_version_id)
}

function primaryScore(scores: Record<string, number | null> | undefined): number | null {
  if (!scores) return null
  for (const key of PRIMARY_SCORE_KEYS) {
    const value = scores[key]
    if (typeof value === 'number' && Number.isFinite(value)) return value
  }
  return null
}

function formatScore(value: number | null): string {
  return value === null ? '—' : value.toFixed(2)
}

function firstText(...values: unknown[]): string {
  return values.find((value): value is string => typeof value === 'string' && Boolean(value.trim()))?.trim() || '—'
}

export default function CompareTab({ focusRunId, domain = ALL_DOMAIN }: { focusRunId?: string | null; domain?: DomainFilter }) {
  const [runs, setRuns] = useState<EvaluationV2Run[]>([])
  const [suiteFilter, setSuiteFilter] = useState('all')
  const [baselineId, setBaselineId] = useState('')
  const [candidateId, setCandidateId] = useState('')
  const [comparison, setComparison] = useState<EvaluationV2Comparison | null>(null)
  const [selectedCaseId, setSelectedCaseId] = useState('')
  const [casePage, setCasePage] = useState(0)
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  const load = useCallback(async () => {
    if (!atLeast('super_admin')) { setLoading(false); return }
    setLoading(true); setError('')
    try { setRuns(await evaluationService.listV2Runs(100)) }
    catch (e) { setError(e instanceof Error ? e.message : '读取运行失败') }
    finally { setLoading(false) }
  }, [])
  useEffect(() => { void load() }, [load])
  useEffect(() => {
    if (!focusRunId) return
    setCandidateId(focusRunId)
  }, [focusRunId])

  const completed = useMemo(() => runs.filter(run => isComparableV2Run(run)
    && (domain === ALL_DOMAIN || moduleToDomain(run.module) === domain)), [runs, domain])
  useEffect(() => {
    const allowedIds = new Set(completed.map(run => run.run_id))
    if ((baselineId && !allowedIds.has(baselineId)) || (candidateId && !allowedIds.has(candidateId))) {
      setBaselineId('')
      setCandidateId('')
      setComparison(null)
      setSelectedCaseId('')
      setCasePage(0)
    }
  }, [baselineId, candidateId, completed])
  const suiteNames = useMemo(() => Array.from(new Set(completed.map(run => run.suite_name || run.suite_key || ''))).filter(Boolean), [completed])
  const filtered = useMemo(() => completed.filter(run => suiteFilter === 'all' || (run.suite_name || run.suite_key) === suiteFilter), [completed, suiteFilter])
  const caseDetailQuery = useQuery({
    queryKey: ['admin', 'evaluation-v2-run-case-detail', candidateId, selectedCaseId],
    queryFn: () => evaluationService.getV2RunCaseDetail(candidateId, selectedCaseId),
    enabled: Boolean(candidateId && selectedCaseId),
  })
  const caseDetail: EvaluationV2RunCaseDetail | undefined = caseDetailQuery.data
  const detailExpected = (caseDetail?.result.expected || {}) as Record<string, unknown>
  const snapshotExpected = (caseDetail?.case_snapshot?.expected || {}) as Record<string, unknown>
  const detailActual = (caseDetail?.result.actual || {}) as Record<string, unknown>
  const snapshotInput = (caseDetail?.case_snapshot?.input || {}) as Record<string, unknown>
  const detailQuestion = firstText(detailExpected.query, detailActual.question, detailActual.query, snapshotInput.query)
  const detailReference = firstText(
    detailExpected.reference_answer,
    detailExpected.expected_answer,
    detailExpected.answer,
    snapshotExpected.reference_answer,
    snapshotExpected.expected_answer,
    snapshotExpected.answer,
  )
  const detailAnswer = firstText(detailActual.generated_answer, detailActual.final_answer, detailActual.answer, detailActual.output, detailActual.response)
  const detailRequiredFacts = Array.isArray(detailExpected.required_facts)
    ? detailExpected.required_facts as string[]
    : Array.isArray(snapshotExpected.required_facts) ? snapshotExpected.required_facts as string[] : []
  const visibleCases = comparison?.cases.slice(casePage * CASE_PAGE_SIZE, (casePage + 1) * CASE_PAGE_SIZE) || []
  const compareHint = filtered.length === 1
    ? '当前评测集只有 1 次已完成运行；至少需要 2 次才能比较。'
    : !baselineId || !candidateId
      ? '请选择两次已完成的运行，分别作为基准和对比。'
      : baselineId === candidateId
        ? '基准和对比必须选择两次不同的运行。'
        : '已选两次运行；开始后会先检查题集版本、快照和样本口径。'

  const compare = () => {
    if (!baselineId || !candidateId || baselineId === candidateId) return
    setBusy(true); setError(''); setComparison(null); setSelectedCaseId(''); setCasePage(0)
    evaluationService.compareV2Runs(baselineId, candidateId)
      .then(setComparison)
      .catch((e: unknown) => setError(e instanceof Error ? e.message : '对比失败'))
      .finally(() => setBusy(false))
  }

  const grouped = useMemo(() => {
    if (!comparison) return []
    return GROUP_LABELS.map(group => ({
      label: group.label,
      metrics: comparison.metrics.filter(metric => group.match(metric.key)),
    })).filter(group => group.metrics.length > 0)
  }, [comparison])

  const openCase = (caseId: string) => { if (candidateId) setSelectedCaseId(caseId) }

  if (!atLeast('super_admin')) return <p className="p-5 text-sm text-text-secondary">结果对比沿用任务授权，仅超级管理员可查看。</p>

  return <div className="space-y-4">
    <TabHeading
      eyebrow="评测结果分析"
      title="结果对比"
      description={domain === 'all' ? '查看整体指标变化，再逐题定位变好或变差的用例。' : `查看${domainLabel(domain)}的整体指标变化，再逐题定位差异。`}
    />
    {error && <p role="alert" className="rounded-md border border-red-200 p-2.5 text-xs text-red-700">{error}</p>}

    {loading ? <Card title="正在读取运行" subtitle="稍后会显示可以对比的已完成记录。"><Empty text="正在加载运行记录…" /></Card>
      : completed.length === 0 ? <Card
        title={error ? '运行记录读取失败' : '暂无可对比的运行'}
        subtitle={error ? '运行记录暂时没有读到，请重试。' : `当前${domain === 'all' ? '' : domainLabel(domain)}没有可用于逐题对比的已完成管理端运行。`}
        actions={error ? <button type="button" className={ctlGhost} onClick={() => void load()}>重试</button> : undefined}
      >
        <div className="flex flex-wrap items-center justify-between gap-3">
          <Empty text={error ? '读取失败时不会把它当成“没有运行”。' : 'CLI / 发布门禁记录只读展示，不能在这里逐题对比；请先完成一次管理端方案运行。'} />
          {!error && <a className={`${ctlPrimary} inline-flex items-center`} href={domain === ALL_DOMAIN ? '/evaluations/center?tab=runs' : `/evaluations/center?tab=runs&domain=${encodeURIComponent(domain)}`}>去发起评测</a>}
        </div>
      </Card> : <Card title="选择比较范围" subtitle="选择同一评测集下两次已完成运行，分别作为基准和对比。">
        <div className="flex flex-wrap items-center gap-2">
          <label className="flex items-center gap-2 text-xs text-text-secondary">评测集
            <select aria-label="切换对比数据集" value={suiteFilter} onChange={e => { setSuiteFilter(e.target.value); setBaselineId(''); setCandidateId(''); setComparison(null); setSelectedCaseId(''); setCasePage(0) }} className={ctl}>
              <option value="all">全部</option>
              {suiteNames.map(name => <option key={name} value={name}>{name}</option>)}
            </select>
          </label>
        </div>
        <div className="grid gap-3 sm:grid-cols-2">
          {[{ label: '基准', value: baselineId, set: setBaselineId }, { label: '对比', value: candidateId, set: setCandidateId }].map(slot => {
            const run = filtered.find(item => item.run_id === slot.value)
            return <div key={slot.label} className={`rounded-lg border bg-surface-base p-3.5 ${slot.label === '对比' && slot.value ? 'border-accent' : 'border-border-subtle'}`}>
              <Badge text={slot.label} tone={slot.label === '对比' ? 'accent' : 'gray'} />
              <select aria-label={`${slot.label}运行`} value={slot.value} onChange={e => { slot.set(e.target.value); setComparison(null); setSelectedCaseId(''); setCasePage(0) }} className={`${ctl} mt-2 w-full`}>
                <option value="">选择运行</option>
                {filtered.map(item => <option key={item.run_id} value={item.run_id}>{item.run_id.slice(0, 8)} · {item.suite_name} · {timeShort(item.finished_at)}</option>)}
              </select>
              {run && <p className="mt-2 text-xs text-text-muted">{run.suite_name} · {modeShort(run.evaluation_mode, run.module)} · {timeShort(run.finished_at)} · 通过 {run.passed_cases}/{run.total_cases}</p>}
            </div>
          })}
        </div>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <p role="status" className="text-xs text-text-muted">{compareHint}</p>
          <button type="button" className={ctlGhost} disabled={busy || !baselineId || !candidateId || baselineId === candidateId} onClick={compare}>{busy ? '校验中…' : '校验并对比'}</button>
        </div>
      </Card>}

    {comparison && !comparison.comparable && <Card title="口径校验未通过" subtitle="两次运行不可直接对比的原因：">
      <ul className="list-disc pl-5 text-xs text-text-secondary">{comparison.reasons.map((reason, i) => <li key={i}>{typeof reason === 'string' ? reason : JSON.stringify(reason)}</li>)}</ul>
    </Card>}

    {comparison?.comparable && <>
      <Card title="指标对比" subtitle="错误与跳过的用例不参与质量分；口径不同会先行拒绝。">
        {grouped.length === 0 ? <Empty text="本次对比没有可展示的数值指标。" /> : grouped.map(group => <div key={group.label} className="mb-4 last:mb-0">
          <p className="mb-1.5 text-xs font-medium text-text-muted">{group.label}</p>
          <TableWrap minWidth={560}>
            <thead className="bg-bg-elevated"><tr><Th>指标</Th><Th end>基准</Th><Th end>对比</Th><Th end>变化</Th></tr></thead>
            <tbody className="divide-y divide-border-subtle">
              {group.metrics.map(metric => {
                const good = metric.delta > 0
                return <tr key={metric.key}>
                  <Td><span className="text-text-primary">{METRIC_LABELS[metric.key] || metric.key}</span></Td>
                  <Td end>{metric.baseline.toFixed(4)}</Td>
                  <Td end>{metric.candidate.toFixed(4)}</Td>
                  <Td end><span className={`font-medium ${metric.delta > 0 ? 'text-emerald-600' : metric.delta < 0 ? 'text-red-600' : 'text-text-muted'}`}>{metric.delta > 0 ? '↑' : metric.delta < 0 ? '↓' : '→'} {metric.delta >= 0 ? '+' : ''}{metric.delta.toFixed(4)}</span></Td>
                </tr>
              })}
            </tbody>
          </TableWrap>
        </div>)}
        {comparison.pass_rate_inference && <p className="mt-2 text-xs text-text-muted">配对推断（McNemar）：不一致样本 {comparison.pass_rate_inference.discordant_count}/{comparison.pass_rate_inference.sample_count}，通过率变化 {comparison.pass_rate_inference.pass_rate_delta >= 0 ? '+' : ''}{(comparison.pass_rate_inference.pass_rate_delta * 100).toFixed(1)}pp，p={comparison.pass_rate_inference.p_value.toFixed(4)}。</p>}
      </Card>

      <Card title="逐用例结果" subtitle="点击详情查看对比侧回答、证据和 Trace；分数为该题主评分（无主分的 Runner 显示 —）。">
        {comparison.cases.length === 0 ? <Empty text="没有逐用例记录。" /> : <TableWrap minWidth={960}>
          <thead className="bg-bg-elevated"><tr><Th>用例</Th><Th>问题</Th><Th>基准状态</Th><Th>对比状态</Th><Th end>基准分</Th><Th end>对比分</Th><Th end>变化</Th><Th end>操作</Th></tr></thead>
          <tbody className="divide-y divide-border-subtle">
            {visibleCases.map(item => {
              const improved = item.baseline !== 'pass' && item.candidate === 'pass'
              const regressed = item.baseline === 'pass' && item.candidate !== 'pass'
              const baselineScore = primaryScore(item.scores?.baseline)
              const candidateScore = primaryScore(item.scores?.candidate)
              return <tr key={item.case_id}>
                <Td mono>{item.case_id.slice(0, 8)}</Td>
                <Td className="max-w-[280px] truncate" >{item.question || '—'}</Td>
                <Td><Badge text={item.baseline === 'pass' ? '通过' : item.baseline === 'fail' ? '未通过' : item.baseline} tone={item.baseline === 'pass' ? 'good' : item.baseline === 'fail' ? 'bad' : 'warn'} /></Td>
                <Td><Badge text={item.candidate === 'pass' ? '通过' : item.candidate === 'fail' ? '未通过' : item.candidate} tone={item.candidate === 'pass' ? 'good' : item.candidate === 'fail' ? 'bad' : 'warn'} /></Td>
                <Td end className="tabular-nums">{formatScore(baselineScore)}</Td>
                <Td end className="tabular-nums">{formatScore(candidateScore)}</Td>
                <Td end><span className={improved ? 'font-medium text-emerald-600' : regressed ? 'font-medium text-red-600' : 'text-text-muted'}>{improved ? '↑ 改善' : regressed ? '↓ 退步' : '→ 持平'}</span></Td>
                <Td end><div className="flex flex-wrap justify-end gap-1"><button type="button" className={ctlGhost} onClick={() => openCase(item.case_id)}>对比侧详情<ArrowRight size={11} className="ml-1 inline" aria-hidden="true" /></button><EvaluationV2ComparisonCaseDetailButton baselineRunId={baselineId} candidateRunId={candidateId} caseId={item.case_id} /></div></Td>
              </tr>
            })}
          </tbody>
        </TableWrap>}
        <Pagination page={casePage} pageSize={CASE_PAGE_SIZE} total={comparison.cases.length} onPageChange={setCasePage} />
      </Card>

      <Drawer open={Boolean(selectedCaseId)} title="用例详情（对比侧）" subtitle={caseDetail ? `修订 r${caseDetail.case_revision} · ${caseDetail.result.status === 'pass' ? '通过' : caseDetail.result.status === 'fail' ? '未通过' : caseDetail.result.status}` : '读取该次运行的答案、评分和证据。'} onClose={() => setSelectedCaseId('')} width="max-w-3xl">
        {caseDetailQuery.isPending && <Empty text="正在读取用例详情…" />}
        {caseDetailQuery.isError && <div className="space-y-2"><p role="alert" className="text-xs text-red-700">{caseDetailQuery.error instanceof Error ? caseDetailQuery.error.message : '读取用例详情失败'}</p><button type="button" className={ctlGhost} onClick={() => void caseDetailQuery.refetch()}>重试</button></div>}
        {caseDetail && <div className="space-y-4">
        <div className="space-y-1.5 text-xs text-text-secondary">
          {caseDetail.trace_id && <p>Trace：<code className="rounded bg-bg-elevated px-1 py-0.5 font-mono text-[11px]">{caseDetail.trace_id}</code>
            <a className="ml-2 text-accent hover:underline" href={`/observability/monitoring?tab=traces&q=${encodeURIComponent(caseDetail.trace_id)}`}>查看完整 Trace</a>
            <span className="ml-2">时延 {caseDetail.latency_ms ?? '—'} ms · 费用 {caseDetail.cost_status === 'available' ? `${caseDetail.cost_amount} ${caseDetail.cost_currency || ''}` : '未归因'}</span></p>}
          <p><b className="text-text-primary">问题：</b>{detailQuestion}</p>
          <p><b className="text-text-primary">期望答案：</b>{detailReference === '—' && !detailRequiredFacts.length ? '—' : `${detailReference === '—' ? '（无参考答案文本）' : detailReference}${detailRequiredFacts.length ? `（必需事实：${detailRequiredFacts.join('、')}）` : ''}`}</p>
          <p><b className="text-text-primary">实际回答：</b>{detailAnswer}</p>
          <p><b className="text-text-primary">评分理由：</b>{(() => {
            const actual = caseDetail.result.actual as Record<string, unknown> | null
            const reason = String(actual?.reason ?? actual?.rationale ?? actual?.judge_reason ?? '').trim()
            if (reason) return reason
            const metrics = caseDetail.result.metrics || {}
            const entries = Object.entries(metrics).map(([key, value]) => `${key}=${typeof value === 'number' ? value.toFixed(3) : '—'}`)
            return entries.length ? `（无评语，按指标判分：${entries.join(' · ')}）` : '无数值'
          })()}</p>
          {caseDetail.result.error_stage && <p><b className="text-text-primary">失败阶段：</b>{caseDetail.result.error_stage}</p>}
        </div>
        {(() => {
          const expectedObj = caseDetail.result.expected as Record<string, unknown> | null
          const anchors = (expectedObj?.evidence as Array<{ doc_id?: string }> | undefined) || []
          const truthDocs = new Set(anchors.map(a => String(a.doc_id || '')))
          const details = ((caseDetail.result.actual as Record<string, unknown> | null)?.details as Array<Record<string, unknown>> | undefined) || []
          if (!details.length) return null
          return <div className="mt-3">
            <p className="mb-1.5 text-xs font-medium text-text-muted">检索命中与判分裁决</p>
            <TableWrap minWidth={640}>
              <thead className="bg-bg-elevated"><tr><Th>#</Th><Th>文档 / 切片</Th><Th end>Rerank 分</Th><Th>判分裁决</Th><Th>摘要</Th></tr></thead>
              <tbody className="divide-y divide-border-subtle">
                {details.map((hit, i) => {
                  const denied = Boolean(hit.permission_denied)
                  const versionHidden = hit.version_visible === false
                  const verdict = denied
                    ? { text: '✕ 越权剔除 · 仅留痕', tone: 'bad' as const }
                    : versionHidden
                      ? { text: '⚠ 版本不可见 · 剔除判分', tone: 'warn' as const }
                      : truthDocs.has(String(hit.doc_id || ''))
                        ? { text: '✓ 计入召回', tone: 'good' as const }
                        : { text: '– 未命中真值', tone: 'gray' as const }
                  return <tr key={String(hit.chunk_id || i)}>
                    <Td end>{i + 1}</Td>
                    <Td><span className="block font-mono text-[11px] text-text-muted">{String(hit.doc_id || '')}</span>{String(hit.title || '')}</Td>
                    <Td end>{typeof hit.rerank_score === 'number' ? hit.rerank_score.toFixed(2) : '—'}</Td>
                    <Td><Badge text={verdict.text} tone={verdict.tone} /></Td>
                    <Td className="max-w-[260px]">{String(hit.snippet || String(hit.page_content || '')).slice(0, 120)}{String(hit.snippet || String(hit.page_content || '')).length > 120 ? '…' : ''}</Td>
                  </tr>
                })}
              </tbody>
            </TableWrap>
            <p className="mt-1.5 text-xs text-text-muted">越权与版本不可见的切片仍保留在命中列表供审计，但不参与召回判分。</p>
          </div>
        })()}
        <div className="mt-4 flex flex-wrap items-center gap-2 rounded-md border border-border-subtle bg-bg-elevated p-3">
          <div className="mr-auto"><p className="text-xs font-medium text-text-primary">人工评审</p><p className="text-[11px] text-text-muted">人工评审仅作校准记录，不进入自动门禁。</p></div>
          <EvaluationHumanReviewButton runId={candidateId} caseId={caseDetail.case_id} />
        </div>
        </div>}
      </Drawer>

      <p className="text-xs text-text-muted">对比仅在相同数据集版本与相同评测方式的运行间有效；RAGAS 指标仅在该运行的评测方式包含 RAGAS 时产出。</p>
    </>}
  </div>
}
