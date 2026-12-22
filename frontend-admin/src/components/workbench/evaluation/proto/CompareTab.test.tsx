import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { expect, it, vi } from 'vitest'
import { evaluationService } from '@/api/evaluation'
import CompareTab from './CompareTab'

vi.mock('@/lib/auth', () => ({ atLeast: () => true }))
vi.mock('@/components/workbench/evaluation/EvaluationHumanReviewButton', () => ({
  default: ({ runId, caseId }: { runId: string; caseId: string }) => <div data-testid="human-review" data-run-id={runId} data-case-id={caseId} />,
}))

const baselineRunId = '11111111-1111-4111-8111-111111111111'
const candidateRunId = '22222222-2222-4222-8222-222222222222'

it('用例详情挂载人工评审，并明确标记不进入自动门禁', async () => {
  (globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true
  vi.spyOn(evaluationService, 'listV2Runs').mockResolvedValue([
    { run_id: baselineRunId, suite_version_id: '33333333-3333-4333-8333-333333333333', suite_name: 'suite', suite_key: 'suite', job_status: 'completed', total_cases: 1, completed_cases: 1, passed_cases: 0 },
    { run_id: candidateRunId, suite_version_id: '44444444-4444-4444-8444-444444444444', suite_name: 'suite', suite_key: 'suite', job_status: 'completed', total_cases: 1, completed_cases: 1, passed_cases: 1 },
    { run_id: '2026-12-03T20-28-25-93e1f0', suite_version_id: '', suite_name: 'E2E (CLI/门禁)', suite_key: 'e2e', module: 'e2e', source: 'manual', job_status: 'completed', total_cases: 25, completed_cases: 25, passed_cases: 25 },
  ] as Awaited<ReturnType<typeof evaluationService.listV2Runs>>)
  vi.spyOn(evaluationService, 'compareV2Runs').mockResolvedValue({
    comparable: true, reasons: [], baseline_run_id: baselineRunId, candidate_run_id: candidateRunId, metrics: [], slices: [], slices_truncated: 0, pass_rate_inference: null,
    cases: [{ case_id: 'case-1', question: '测试问题', baseline: 'fail', candidate: 'pass', scores: { baseline: { score: 0 }, candidate: { score: 1 } } }],
  })
  vi.spyOn(evaluationService, 'getV2RunCaseDetail').mockResolvedValue({
    run_id: candidateRunId, case_id: 'case-1', case_revision: 1, result: {
      status: 'pass', expected: { expected_answer: '期望答案', required_facts: ['关键事实'] }, actual: { question: '测试问题', generated_answer: '实际回答' }, metrics: {}, duration_ms: 100,
    }, case_snapshot: { module: 'rag', input: { query: '测试问题' }, expected: { reference_answer: '期望答案', required_facts: ['关键事实'] }, evidence: [] }, cost_status: 'unavailable',
  })

  const container = document.createElement('div')
  document.body.appendChild(container)
  const root = createRoot(container)
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false, refetchOnWindowFocus: false } } })
  try {
    await act(async () => { root.render(<QueryClientProvider client={queryClient}><CompareTab /></QueryClientProvider>) })
    const selects = container.querySelectorAll('select')
    expect(Array.from((selects[1] as HTMLSelectElement).options).map(option => option.value)).not.toContain('2026-12-03T20-28-25-93e1f0')
    await act(async () => {
      ;(selects[1] as HTMLSelectElement).value = baselineRunId
      selects[1].dispatchEvent(new Event('change', { bubbles: true }))
      ;(selects[2] as HTMLSelectElement).value = candidateRunId
      selects[2].dispatchEvent(new Event('change', { bubbles: true }))
    })
    expect(container.querySelector('[role="status"]')?.textContent).toContain('开始后会先检查题集版本、快照和样本口径')
    const compare = Array.from(container.querySelectorAll('button')).find(button => button.textContent?.trim() === '校验并对比')
    await act(async () => { compare!.click() })
    expect(Array.from(container.querySelectorAll('button')).some(button => button.textContent?.trim() === '双侧回答')).toBe(true)
    const detail = Array.from(container.querySelectorAll('button')).find(button => button.textContent?.includes('详情'))
    await act(async () => { detail!.click() })
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 0)) })

    expect(container.textContent).toContain('人工评审仅作校准记录，不进入自动门禁。')
    expect(container.querySelector('[role="dialog"]')?.getAttribute('aria-label')).toBe('用例详情（对比侧）')
    expect(container.querySelector('[role="dialog"]')?.textContent).toContain('问题：测试问题')
    expect(container.querySelector('[role="dialog"]')?.textContent).toContain('期望答案：期望答案（必需事实：关键事实）')
    expect(container.querySelector('[role="dialog"]')?.textContent).toContain('实际回答：实际回答')
    const review = container.querySelector('[data-testid="human-review"]')
    expect(review?.getAttribute('data-run-id')).toBe(candidateRunId)
    expect(review?.getAttribute('data-case-id')).toBe('case-1')
  } finally {
    await act(async () => root.unmount())
    queryClient.clear()
    container.remove()
    vi.restoreAllMocks()
  }
})
