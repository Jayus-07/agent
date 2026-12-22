import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { expect, it, vi } from 'vitest'
import { evaluationService, type EvaluationV2RunCaseDetail } from '@/api/evaluation'
import EvaluationV2ComparisonCaseDetailButton from './EvaluationV2ComparisonCaseDetailButton'

const baselineRunId = '11111111-1111-4111-8111-111111111111'
const candidateRunId = '22222222-2222-4222-8222-222222222222'
const caseId = '33333333-3333-4333-8333-333333333333'

function detail(runId: string, question: string, answer: string, traceId: string): EvaluationV2RunCaseDetail {
  return {
    run_id: runId,
    case_id: caseId,
    case_revision: 1,
    case_snapshot: {
      module: 'rag',
      input: { query: question },
      expected: { reference_answer: '锁定的标准答案', required_facts: ['必须说明审批人'] },
      evidence: [],
    },
    evaluation_mode: 'semantic',
    result: {
      status: 'fail',
      expected: { expected_answer: '锁定的标准答案', required_facts: ['必须说明审批人'] },
      actual: { question, generated_answer: answer },
      metrics: { required_fact_coverage: 0.5 },
      duration_ms: 100,
    },
    trace_id: traceId,
    cost_status: 'unavailable',
  }
}

async function mountAndOpen() {
  (globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true
  const container = document.createElement('div')
  document.body.appendChild(container)
  const root = createRoot(container)
  await act(async () => { root.render(<EvaluationV2ComparisonCaseDetailButton baselineRunId={baselineRunId} candidateRunId={candidateRunId} caseId={caseId} />) })
  const open = container.querySelector('button[aria-label="查看用例 33333333-3333-4333-8333-333333333333 的基准与对比回答"]') as HTMLButtonElement
  await act(async () => { open.click(); await Promise.resolve() })
  return { container, root }
}

it('按运行 ID 分别展示基准侧和对比侧的回答与 Trace', async () => {
  const request = vi.spyOn(evaluationService, 'getV2RunCaseDetail').mockImplementation(async runId => (
    runId === baselineRunId
      ? detail(baselineRunId, '基准题目', '基准侧回答', 'trace-baseline')
      : detail(candidateRunId, '对比题目', '对比侧回答', 'trace-candidate')
  ))
  const { container, root } = await mountAndOpen()
  try {
    const baseline = container.querySelector('[data-testid="基准侧-side"]')!
    const candidate = container.querySelector('[data-testid="对比侧-side"]')!
    expect(baseline.textContent).toContain('问题：基准题目')
    expect(baseline.textContent).toContain('实际回答：基准侧回答')
    expect(baseline.textContent).toContain('trace-baseline')
    expect(candidate.textContent).toContain('问题：对比题目')
    expect(candidate.textContent).toContain('实际回答：对比侧回答')
    expect(candidate.textContent).toContain('trace-candidate')
    expect(request).toHaveBeenNthCalledWith(1, baselineRunId, caseId)
    expect(request).toHaveBeenNthCalledWith(2, candidateRunId, caseId)
  } finally {
    await act(async () => root.unmount())
    container.remove()
    vi.restoreAllMocks()
  }
})

it('一侧详情读取失败时明确留空，不复制另一侧回答', async () => {
  vi.spyOn(evaluationService, 'getV2RunCaseDetail').mockImplementation(async runId => {
    if (runId === baselineRunId) throw new Error('not found')
    return detail(candidateRunId, '对比题目', '只属于对比侧的回答', 'trace-candidate')
  })
  const { container, root } = await mountAndOpen()
  try {
    const baseline = container.querySelector('[data-testid="基准侧-side"]')!
    const candidate = container.querySelector('[data-testid="对比侧-side"]')!
    expect(baseline.textContent).toContain('该侧详情无法读取，未用另一侧结果代替。')
    expect(baseline.textContent).not.toContain('只属于对比侧的回答')
    expect(candidate.textContent).toContain('实际回答：只属于对比侧的回答')
    expect(candidate.textContent).toContain('trace-candidate')
  } finally {
    await act(async () => root.unmount())
    container.remove()
    vi.restoreAllMocks()
  }
})
