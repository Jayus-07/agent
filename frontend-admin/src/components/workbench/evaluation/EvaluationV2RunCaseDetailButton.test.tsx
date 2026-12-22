import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { expect, it, vi } from 'vitest'
import { evaluationService, type EvaluationV2RunCaseDetail } from '@/api/evaluation'
import { ApiError } from '@/api/client'
import DetailButton from './EvaluationV2RunCaseDetailButton'

async function setup(check: (dialog: HTMLElement, resolve: (v: EvaluationV2RunCaseDetail) => void) => Promise<void>, caseStatus?: string) {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  let settle!: (v: EvaluationV2RunCaseDetail) => void
  const query = vi.spyOn(evaluationService, 'getV2RunCaseDetail').mockImplementation(
    () => new Promise(resolve => { settle = resolve }),
  )
  const node = document.createElement('div')
  document.body.appendChild(node)
  const root = createRoot(node)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  try {
    await act(async () => root.render(<QueryClientProvider client={client}><DetailButton runId="run-1" caseId="case-1" caseStatus={caseStatus} /></QueryClientProvider>))
    expect(query).not.toHaveBeenCalled()
    await act(async () => node.querySelector('button')!.click())
    await check(node.querySelector('[role=dialog]')!, settle)
  } finally {
    await act(async () => root.unmount())
    query.mockRestore()
    client.clear()
    node.remove()
  }
}

function result(status: string, trace_id?: string, extra = {}): EvaluationV2RunCaseDetail {
  return {
    run_id: "run-1",
    case_id: "case-1",
    cost_status: "not_reported_by_legacy_runner",
    case_revision: 2,
    trace_id,
    result: { status, metrics: {}, duration_ms: 20, expected: { reference_answer: 'Expected answer' }, actual: { query: 'Fixture question', debug: { credential: 'PRIVATE_FIXTURE' }, ...extra }, ...status === 'error' ? { error_msg: 'RAW_STACK_PRIVATE', error_stage: 'RAW_PATH_PRIVATE' } : {} },
  }
}

async function deliver(resolve: (v: EvaluationV2RunCaseDetail) => void, detail: EvaluationV2RunCaseDetail) {
  await act(async () => { resolve(detail); await new Promise(r => setTimeout(r, 15)) })
}

it('shows loading, allowlisted details and a trace link after successful execution', async () => {
  await setup(async (dialog, resolve) => {
    expect(dialog.querySelector('[role=status]')).not.toBeNull()
    await deliver(resolve, result('pass', 'abcdef012345', { details: [{ title: 'Indexed file', snippet: 'Evidence snippet' }] }))
    expect(dialog.textContent).toContain('Expected answer')
    expect(dialog.textContent).toContain('Evidence snippet')
    expect(dialog.textContent).not.toContain('PRIVATE_FIXTURE')
    expect(dialog.querySelector('a')?.getAttribute('href')).toBe('/observability/traces/abcdef012345?returnTo=%2Fevaluations%2Fcenter%3Ftab%3Druns%26run%3Drun-1%26view%3Dhistory')
  })
})

it('shows the exact required facts that the answer omitted', async () => {
  const missingFact = '第三方服务商有自己的转款方式和收款频率，应向服务商确认'
  const detail = result('fail', 'trace-rag-required-fact', {
    generated_answer: '第三方支付网关付款的交易款项信息不会显示在 Shopify 后台。',
    required_fact_check: {
      status: 'verified',
      covered_count: 6,
      fact_count: 7,
      missing_facts: [missingFact],
    },
  })
  detail.result.expected = { reference_answer: 'Expected answer', required_facts: [missingFact] }

  await setup(async (dialog, resolve) => {
    await deliver(resolve, detail)
    expect(dialog.textContent).toContain('必需事实覆盖核对')
    expect(dialog.textContent).toContain('覆盖 6/7 条')
    expect(dialog.textContent).toContain('未覆盖的必需事实')
    expect(dialog.textContent).toContain(missingFact)
    expect(dialog.textContent).toContain('执行已完成，但未达到评测标准。')
  })
})

it('shows Planner constraints, generated plan summary and the reason a model plan failed', async () => {
  const expected = {
    capabilities: ['sql.query'],
    min_steps: 1,
    max_steps: 1,
    edges: [],
  }
  const detail = result('fail', 'trace-planner-case', {
    capabilities: ['rag.search'],
    node_count: 1,
    edges: [],
    planner_outcome: {
      status: 'invalid_output',
      source: 'model',
      error_category: 'contract_violation',
      errors: ['模型计划不符合题集约束'],
    },
  })
  detail.case_snapshot = { module: 'planner', input: { query: '查询本月销售额' }, expected, evidence: [] }
  detail.evaluation_mode = 'planner_live'
  detail.result.expected = expected
  detail.result.actual = {
    capabilities: ['rag.search'],
    node_count: 1,
    edges: [],
    planner_outcome: detail.result.actual?.planner_outcome,
  }
  detail.result.error_msg = '模型计划不符合题集约束'
  detail.result.error_stage = 'planner_output'

  await setup(async (dialog, resolve) => {
    await deliver(resolve, detail)
    expect(dialog.textContent).toContain('调用模型生成并检查计划')
    expect(dialog.textContent).toContain('不会执行计划中的工具或业务动作')
    expect(dialog.textContent).toContain('题集里的计划约束')
    expect(dialog.textContent).toContain('本次生成的计划摘要')
    expect(dialog.textContent).toContain('sql.query')
    expect(dialog.textContent).toContain('rag.search')
    expect(dialog.textContent).toContain('模型计划不符合题集约束')
    expect(dialog.textContent).toContain('执行已完成，但未达到评测标准。')
    expect(dialog.querySelector('a')?.getAttribute('href')).toBe('/observability/traces/trace-planner-case?returnTo=%2Fevaluations%2Fcenter%3Ftab%3Druns%26run%3Drun-1%26view%3Dhistory')
    expect(dialog.textContent).not.toContain('模型回答')
  })
})

it('labels Planner offline checks as contract-only with no quality score', async () => {
  const detail = result('skip')
  detail.case_snapshot = {
    module: 'planner',
    input: { query: '检查计划题结构' },
    expected: { capabilities: ['sql.query'], min_steps: 1, max_steps: 1, edges: [] },
    evidence: [],
  }
  detail.evaluation_mode = 'offline'
  detail.execution_semantics = 'contract_only'
  detail.result.actual = {
    contract_valid: true,
    quality_scored: false,
    message: '离线契约检查没有调用模型，也没有生成质量结论',
  }

  await setup(async (dialog, resolve) => {
    await deliver(resolve, detail)
    expect(dialog.textContent).toContain('离线契约检查结果')
    expect(dialog.textContent).toContain('不调用模型，也不产出质量分')
    expect(dialog.textContent).toContain('quality_scored')
    expect(dialog.textContent).toContain('false')
    expect(dialog.textContent).not.toContain('本次生成的计划摘要')
  })
})

it('shows the locked SQL question, golden query, table and offline scope', async () => {
  const detail = result('pass')
  detail.case_snapshot = {
    module: 'sql',
    input: { query: 'QA only: validate a safe SQL template' },
    expected: {
      gold_sql: 'SELECT COUNT(*) FROM product.products',
      expected_tables: ['product.products'],
    },
    evidence: [],
  }
  detail.execution_semantics = 'contract_only'
  detail.evaluation_mode = 'offline'
  detail.result.expected = {
    gold_sql: 'SELECT COUNT(*) FROM product.products',
    expected_tables: ['product.products'],
  }
  detail.result.actual = { problems: [] }

  await setup(async (dialog, resolve) => {
    await deliver(resolve, detail)
    expect(dialog.textContent).toContain('QA only: validate a safe SQL template')
    expect(dialog.textContent).toContain('SELECT COUNT(*) FROM product.products')
    expect(dialog.textContent).toContain('product.products')
    expect(dialog.textContent).toContain('不连接业务数据库、不执行查询')
    expect(dialog.textContent).not.toContain('模型回答')
  })
})

it('distinguishes low quality from errors and does not link a missing trace', async () => {
  await setup(async (dialog, resolve) => {
    await deliver(resolve, result('fail'))
    expect(dialog.textContent).toContain('执行已完成，但未达到评测标准。')
    expect(dialog.textContent).toContain('此用例没有可查看的 Trace。')
    expect(dialog.querySelector('a')).toBeNull()
    expect(dialog.querySelector('[role=alert]')).toBeNull()
  })
})

it('reports execution failure without rendering raw errors or a bogus trace link', async () => {
  await setup(async (dialog, resolve) => {
    await deliver(resolve, result('error', '/raw/error/'))
    expect(dialog.querySelector('[role=alert]')?.textContent).toContain('执行未完成')
    expect(dialog.textContent).not.toMatch(/RAW_|PRIVATE_FIXTURE|未达到评测标准/)
    expect(dialog.querySelector('a')).toBeNull()
  })
})


it('uses the indexed outcome instead of misreading a legacy report status', async () => {
  await setup(async (dialog, resolve) => {
    await deliver(resolve, result('failed'))
    expect(dialog.textContent).toContain('执行已完成，但未达到评测标准。')
    expect(dialog.textContent).not.toContain('执行未完成')
  }, 'fail')
})


it.each([
  [404, '没有找到该用例可查看的已保存详情', false],
  [503, '暂时无法读取用例详情', true],
] as const)('shows a clear failure and a way back when detail API returns %d', async (status, message, retry) => {
  const query = vi.spyOn(evaluationService, 'getV2RunCaseDetail').mockRejectedValue(new ApiError('PRIVATE-RAW', status))
  const node = document.createElement('div')
  const root = createRoot(node)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  try {
    await act(async () => root.render(<QueryClientProvider client={client}><DetailButton runId="run-1" caseId="case-1" /></QueryClientProvider>))
    await act(async () => node.querySelector('button')!.click())
    const dialog = node.querySelector('[role=dialog]')!
    await vi.waitFor(async () => {
      await act(async () => {})
      expect(dialog.textContent).toContain(message)
    })
    expect(dialog.querySelector('[role=alert]')).not.toBeNull()
    expect(dialog.textContent).toContain('返回运行详情')
    expect(dialog.textContent?.includes('重新读取')).toBe(retry)
    expect(dialog.textContent).not.toContain('PRIVATE-RAW')
    expect(dialog.querySelector('a')).toBeNull()
    expect(dialog.textContent).not.toContain('正在读取脱敏后的逐题详情')
  } finally {
    await act(async () => root.unmount())
    client.clear()
    query.mockRestore()
  }
})

it('shows only persisted fields for a cancelled partial result, without a final quality verdict', async () => {
  await setup(async (dialog, resolve) => {
    await deliver(resolve, {
      run_id: 'run-1',
      case_id: 'case-1',
      case_revision: 2,
      partial: true,
      trace_id: 'trace-synthetic-1',
      cost_status: 'not_reported_by_legacy_runner',
      result: { status: 'error', metrics: { recall_at_5: 0.5 }, expected: {}, actual: {} },
    })
    expect(dialog.textContent).toContain('运行已取消')
    expect(dialog.textContent).toContain('recall_at_5')
    expect(dialog.textContent).toContain('Trace')
    expect(dialog.textContent).not.toContain('模型回答')
    expect(dialog.textContent).not.toContain('标准答案')
    expect(dialog.textContent).not.toContain('最终质量结论')
    expect(dialog.textContent).not.toContain('正在读取脱敏后的逐题详情')
    expect(dialog.querySelector('a')?.getAttribute('href')).toContain('trace-synthetic-1')
  })
})
