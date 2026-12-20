import { act, type ComponentProps } from 'react'
import { createRoot } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { expect, it, vi } from 'vitest'
import { evaluationService, type EvaluationV2Run, type EvaluationV2RunResult } from '@/api/evaluation'
import RunHistoryDetail from './RunHistoryDetail'

type RunEnvelope = Awaited<ReturnType<typeof evaluationService.getV2Run>>

const runId = 'isolated-progress'
const runKey = ['admin', 'evaluation-v2-run', runId]
const options = { defaultOptions: { queries: { retry: false, refetchOnWindowFocus: false } } }
const run = (changes: Partial<EvaluationV2Run> = {}): RunEnvelope => ({
  run: {
    run_id: runId,
    suite_name: '测试方案',
    suite_version_id: 'fixture',
    job_status: 'running',
    total_cases: 4,
    completed_cases: 2,
    passed_cases: 1,
    ...changes,
  },
  fingerprint: {},
})

const sample = (id: string, status: EvaluationV2RunResult['status'], score: number): EvaluationV2RunResult => ({
  result_id: id,
  case_id: id,
  case_revision: 1,
  status,
  scores: { score },
})

async function withDetail(initial: RunEnvelope, results: EvaluationV2RunResult[], check: (
  node: HTMLElement, client: QueryClient, request: ReturnType<typeof vi.fn>,
) => Promise<void> | void, props: Partial<ComponentProps<typeof RunHistoryDetail>> = {}) {
  (globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true
  const mount = document.createElement('div')
  const root = createRoot(mount)
  const client = new QueryClient(options)
  const request = vi.fn(async () => results)
  vi.spyOn(evaluationService, 'getV2Run').mockResolvedValue(initial)
  vi.spyOn(evaluationService, 'listV2RunResults').mockImplementation(request)
  try {
    await act(async () => {
      root.render(<QueryClientProvider client={client}><RunHistoryDetail runId={runId} onBack={() => {}} {...props} /></QueryClientProvider>)
    })
    await until(() => mount.querySelector('[role="status"]') !== null && (results.length === 0 || Boolean(mount.textContent?.includes(results[results.length - 1].case_id))))
    await check(mount, client, request)
  } finally {
    await act(async () => root.unmount())
    client.clear()
    vi.restoreAllMocks()
  }
}

async function until(condition: () => boolean) {
  await vi.waitFor(async () => {
    await act(async () => {})
    expect(condition()).toBe(true)
  })
}

it('shows a real phase and recorded count while partial rows appear without issuing a verdict', async () => {
  await withDetail(run({ gate_verdict: 'PASS', dataset_name: '客服评测集', dataset_version: '2026-12', evaluation_target: { id: 'cs', type: 'workflow', version: 'workflow-v2', assessment_kind: 'simulation' } }), [sample('case-one', 'pass', 0.8), sample('case-two', 'error', 0)], node => {
    expect(node.querySelector('[aria-current="step"]')?.textContent).toBe('执行')
    expect(node.querySelector('[role="status"]')?.textContent).toContain('已记录 2 / 4 题 · 达标 1 题')
    expect(node.querySelector('progress')?.value).toBe(2)
    expect(node.querySelector('progress')?.max).toBe(4)
    expect(node.textContent).toContain('尚未判定')
    expect(node.textContent).toContain('case-two')
    expect(node.textContent).toContain('执行失败')
    expect(node.textContent).not.toContain('0.00')
    expect(node.querySelector('details')?.open).toBe(false)
    expect(node.textContent).toContain('评测集客服评测集 · 2026-12')
    expect(node.textContent).toContain('评测对象客服对话与处理 · workflow-v2')
  })
})

it('hides the progress bar when the total is unknown', async () => {
  await withDetail(run({ total_cases: 0, completed_cases: 0, passed_cases: 0, job_status: 'queued' }), [], node => {
    expect(node.querySelector('[aria-current="step"]')?.textContent).toBe('排队')
    expect(node.querySelector('[role="status"]')?.textContent).toContain('总数未确认')
    expect(node.querySelector('progress')).toBeNull()
    expect(node.textContent).not.toContain('0%')
  })
})

it('refreshes case results once on terminal transition and does not issue a gate on cancellation', async () => {
  await withDetail(run(), [sample('existing', 'pass', 1)], async (node, client, request) => {
    expect(request).toHaveBeenCalledTimes(1)
    request.mockResolvedValue([sample('existing', 'pass', 1), sample('skipped', 'skip', 0)])
    await act(async () => {
      client.setQueryData(runKey, run({ job_status: 'cancelled', gate_verdict: 'FAIL', invalid_reason: 'cancelled' }))
    })
    await until(() => Boolean(node.textContent?.includes('skipped')))
    expect(request).toHaveBeenCalledTimes(2)
    expect(node.textContent).toContain('后端已确认取消')
    expect(node.textContent).toContain('未执行（跳过）')
    expect(node.textContent).toContain('尚未判定')
    expect(node.textContent).not.toContain('不达标')
    expect(node.querySelector('[aria-current="step"]')).toBeNull()
    expect(node.textContent).not.toContain('联系管理员')
  })
})

it('allows requesting cancellation without claiming a terminal status', async () => {
  const onCancel = vi.fn()
  await withDetail(run(), [], async node => {
    const cancel = [...node.querySelectorAll('button')].find(button => button.textContent?.includes('取消运行'))
    expect(cancel).toBeDefined()
    await act(async () => cancel?.click())
    expect(onCancel).toHaveBeenCalledWith(expect.objectContaining({ run_id: runId, job_status: 'running' }))
    expect(node.querySelector('[aria-current="step"]')?.textContent).toBe('执行')
    expect(node.textContent).not.toContain('后端已确认取消')
  }, { onCancel })
  await withDetail(run(), [], node => {
    const pending = [...node.querySelectorAll('button')].find(button => button.textContent?.includes('取消待确认'))
    expect(pending?.disabled).toBe(true)
    expect(node.textContent).toContain('等待后端确认取消')
    expect(node.textContent).not.toContain('后端已确认取消')
  }, { onCancel, cancelPending: true })
  await withDetail(run({ job_status: 'cancelled' }), [], node => {
    expect(node.textContent).not.toContain('取消待确认')
    expect(node.textContent).not.toContain('取消运行')
    expect(node.textContent).toContain('后端已确认取消')
  }, { onCancel, cancelPending: true })
})

it('does not claim there are no cases when the completed run has recorded cases', async () => {
  await withDetail(run({ job_status: 'completed', completed_cases: 1 }), [], async (node, _client, request) => {
    await until(() => node.textContent?.includes('逐题明细暂未返回') === true)
    expect(node.textContent).not.toContain('没有逐题结果可查看')
    const retry = Array.from(node.querySelectorAll('button')).find(button => button.textContent === '重新读取')
    expect(retry).toBeDefined()
    request.mockResolvedValue([sample('arrived-after-summary', 'fail', 0)])
    await act(async () => { retry?.click() })
    await until(() => node.textContent?.includes('arrived-after-summary') === true)
  })
})

it('shows timeout separately and keeps the completed case without a quality verdict', async () => {
  const completed = sample('completed-before-timeout', 'pass', 1)
  await withDetail(run({
    job_status: 'failed',
    gate_verdict: 'INVALID',
    invalid_reason: 'timeout',
    total_cases: 2,
    completed_cases: 1,
    passed_cases: 1,
  }), [completed], node => {
    expect(node.querySelector('[role="status"]')?.textContent).toContain('执行超时')
    expect(node.textContent).toContain('completed-before-timeout')
    expect(node.textContent).toContain('尚未判定')
    expect(node.textContent).toContain('未完成题目不计入')
    expect(node.textContent).not.toContain('不达标')
    expect(node.querySelector('[aria-current="step"]')).toBeNull()
  })
})
