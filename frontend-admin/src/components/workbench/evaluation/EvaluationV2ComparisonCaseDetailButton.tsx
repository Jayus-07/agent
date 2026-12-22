'use client'

import { useState } from 'react'
import { evaluationService, type EvaluationV2RunCaseDetail } from '@/api/evaluation'

interface Props {
  baselineRunId: string
  candidateRunId: string
  caseId: string
}

interface DetailFields {
  question: string
  expectedAnswer: string
  requiredFacts: string[]
  actualAnswer: string
}

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : {}
}

function firstText(...values: unknown[]): string {
  return values.find((value): value is string => typeof value === 'string' && Boolean(value.trim()))?.trim() || '—'
}

function detailFields(detail: EvaluationV2RunCaseDetail): DetailFields {
  const expected = asRecord(detail.result.expected)
  const actual = asRecord(detail.result.actual)
  const snapshot = asRecord(detail.case_snapshot)
  const snapshotInput = asRecord(snapshot.input)
  const snapshotExpected = asRecord(snapshot.expected)
  const facts = Array.isArray(expected.required_facts) ? expected.required_facts : snapshotExpected.required_facts
  const requiredFacts = Array.isArray(facts) ? facts.filter((fact): fact is string => typeof fact === 'string') : []
  return {
    question: firstText(expected.query, actual.question, actual.query, snapshotInput.query),
    expectedAnswer: firstText(expected.reference_answer, expected.expected_answer, expected.answer, snapshotExpected.reference_answer, snapshotExpected.expected_answer, snapshotExpected.answer),
    requiredFacts,
    actualAnswer: firstText(actual.generated_answer, actual.final_answer, actual.answer, actual.output, actual.response),
  }
}

function SideCard({ label, detail, error }: { label: string; detail: EvaluationV2RunCaseDetail | null; error: boolean }) {
  if (error) return <article data-testid={`${label}-side`} className="rounded-md border border-amber-200 bg-amber-50 p-3">
    <h4 className="text-sm font-semibold text-text-primary">{label}</h4>
    <p role="alert" className="mt-2 text-xs text-amber-900">该侧详情无法读取，未用另一侧结果代替。</p>
  </article>

  if (!detail) return <article data-testid={`${label}-side`} className="rounded-md border border-border-subtle p-3">
    <h4 className="text-sm font-semibold text-text-primary">{label}</h4>
    <p className="mt-2 text-xs text-text-muted">该侧没有已保存的逐题详情。</p>
  </article>

  const fields = detailFields(detail)
  const status = detail.result.status === 'pass' ? '通过' : detail.result.status === 'fail' ? '未通过' : detail.result.status
  return <article data-testid={`${label}-side`} className="rounded-md border border-border-subtle p-3">
    <h4 className="text-sm font-semibold text-text-primary">{label}</h4>
    <p className="mt-2 text-xs text-text-muted">执行结果：{status}</p>
    <p className="mt-2 whitespace-pre-wrap text-xs text-text-secondary"><b className="text-text-primary">问题：</b>{fields.question}</p>
    <p className="mt-2 whitespace-pre-wrap text-xs text-text-secondary"><b className="text-text-primary">标准答案：</b>{fields.expectedAnswer === '—' ? '该侧没有保存标准答案文本' : fields.expectedAnswer}</p>
    {fields.requiredFacts.length > 0 && <p className="mt-2 whitespace-pre-wrap text-xs text-text-secondary"><b className="text-text-primary">必需事实：</b>{fields.requiredFacts.join('、')}</p>}
    <p className="mt-2 whitespace-pre-wrap text-xs text-text-secondary"><b className="text-text-primary">实际回答：</b>{fields.actualAnswer === '—' ? detail.partial ? '该运行只保存了结果摘要，没有保存回答正文。' : '该侧没有保存实际回答。' : fields.actualAnswer}</p>
    {detail.trace_id
      ? <p className="mt-2 break-all text-[11px] text-text-muted">Trace：<a className="font-mono text-accent hover:underline" href={`/observability/monitoring?tab=traces&q=${encodeURIComponent(detail.trace_id)}`}>{detail.trace_id}</a></p>
      : <p className="mt-2 text-[11px] text-text-muted">该侧没有关联 Trace。</p>}
  </article>
}

export default function EvaluationV2ComparisonCaseDetailButton({ baselineRunId, candidateRunId, caseId }: Props) {
  const [details, setDetails] = useState<{ baseline: EvaluationV2RunCaseDetail | null; candidate: EvaluationV2RunCaseDetail | null } | null>(null)
  const [errors, setErrors] = useState({ baseline: false, candidate: false })
  const [open, setOpen] = useState(false)
  const [loading, setLoading] = useState(false)

  const show = async () => {
    setOpen(true)
    setLoading(true)
    setDetails(null)
    setErrors({ baseline: false, candidate: false })
    const [baseline, candidate] = await Promise.allSettled([
      evaluationService.getV2RunCaseDetail(baselineRunId, caseId),
      evaluationService.getV2RunCaseDetail(candidateRunId, caseId),
    ])
    setDetails({
      baseline: baseline.status === 'fulfilled' ? baseline.value : null,
      candidate: candidate.status === 'fulfilled' ? candidate.value : null,
    })
    setErrors({ baseline: baseline.status === 'rejected', candidate: candidate.status === 'rejected' })
    setLoading(false)
  }

  return <>
    <button type="button" onClick={() => void show()} className="min-h-9 rounded border border-border-subtle px-3 text-xs text-accent hover:bg-bg-hover" aria-label={`查看用例 ${caseId} 的基准与对比回答`}>
      双侧回答
    </button>
    {open && <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4" onKeyDown={event => { if (event.key === 'Escape') setOpen(false) }} onMouseDown={event => { if (event.target === event.currentTarget) setOpen(false) }}>
      <section role="dialog" aria-modal="true" aria-labelledby={`evaluation-compare-detail-${caseId}`} className="max-h-[90vh] w-full max-w-5xl overflow-auto rounded-lg border border-border-subtle bg-surface-base p-5 shadow-xl">
        <header className="flex items-start justify-between gap-4 border-b border-border-subtle pb-4">
          <div className="min-w-0"><h3 id={`evaluation-compare-detail-${caseId}`} className="font-semibold text-text-primary">基准与对比的逐题结果</h3><p className="mt-1 break-all font-mono text-xs text-text-muted">{caseId}</p></div>
          <button type="button" autoFocus onClick={() => setOpen(false)} className="min-h-9 shrink-0 rounded border border-border-subtle px-3 text-sm text-text-secondary hover:bg-bg-hover">关闭</button>
        </header>
        {loading && <p role="status" className="py-6 text-sm text-text-secondary">正在读取基准和对比两侧的逐题结果…</p>}
        {details && <div className="mt-4 space-y-4">
          <div className="grid gap-3 md:grid-cols-2">
            <SideCard label="基准侧" detail={details.baseline} error={errors.baseline} />
            <SideCard label="对比侧" detail={details.candidate} error={errors.candidate} />
          </div>
          {details.baseline && details.candidate && <p className="rounded-md bg-bg-elevated p-3 text-xs text-text-muted">两侧分别读取自对应运行的已保存结果；缺少一侧时会单独标明，不会复制另一侧的回答。</p>}
        </div>}
      </section>
    </div>}
  </>
}
