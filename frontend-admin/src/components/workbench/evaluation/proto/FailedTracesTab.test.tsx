import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  listTracesPage: vi.fn(),
  listV2Datasets: vi.fn(),
  createV2Candidate: vi.fn(),
}))

vi.mock('@/api/observability', () => ({ listTracesPage: mocks.listTracesPage }))
vi.mock('@/api/evaluation', () => ({ evaluationService: {
  listV2Datasets: mocks.listV2Datasets,
  createV2Candidate: mocks.createV2Candidate,
} }))
vi.mock('@/api/client', () => ({ errMessage: (error: unknown) => error instanceof Error ? error.message : '请求失败' }))
vi.mock('@/lib/auth', () => ({ atLeast: () => true }))

import FailedTracesTab, { traceToDomain } from './FailedTracesTab'

beforeEach(() => {
  mocks.listTracesPage.mockResolvedValue({
    traces: [{
      id: 'trace-error-1', request_id: 'req-1', timestamp: '2026-11-12T09:00:00Z', session_id: 'session-1',
      question: '退款多久到账？', answer_preview: '通常一天到账。', answer_len: 9, duration_ms: 850,
      model: { name: 'doubao', provider: 'provider' }, usage: {}, cost: {}, error: { message: '回答与证据不一致' },
      metadata: {}, spans: [], workflow_name: 'rag_agent', status: 'error', source: 'ai_assistant',
    }],
    total: 1, offset: 0, limit: 10, has_more: false, retention_limit: 5000,
  })
  mocks.listV2Datasets.mockResolvedValue([{
    dataset_id: 'dataset-rag-1', dataset_key: 'rag-support', name: '客服知识库回答集', domain: 'rag',
  }])
  mocks.createV2Candidate.mockResolvedValue({ candidate_id: 'candidate-1' })
})

afterEach(() => vi.clearAllMocks())

async function flushQueries() {
  for (let index = 0; index < 4; index += 1) {
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 0)) })
  }
}

it('读取真实异常 Trace 并按数据集创建未核验候选，不把实际回答当作真值', async () => {
  (globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true
  const container = document.createElement('div')
  document.body.appendChild(container)
  const root = createRoot(container)
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false, refetchOnWindowFocus: false } } })
  try {
    await act(async () => { root.render(<QueryClientProvider client={queryClient}><FailedTracesTab /></QueryClientProvider>) })
    await flushQueries()
    expect(container.textContent).toContain('退款多久到账？')
    expect(mocks.listTracesPage).toHaveBeenCalledWith(expect.objectContaining({ status: 'error', limit: 10, offset: 0 }))

    const open = Array.from(container.querySelectorAll('button')).find(button => button.textContent?.includes('查看 / 收录'))
    await act(async () => { open!.click() })
    await flushQueries()
    expect(container.textContent).toContain('不能作为标准答案')

    const submit = Array.from(container.querySelectorAll('button')).find(button => button.textContent?.trim() === '创建待核验候选')
    await act(async () => { submit!.click() })
    await flushQueries()
    expect(mocks.createV2Candidate).toHaveBeenCalledWith(expect.objectContaining({
      source_kind: 'manual',
      idempotency_key: 'trace-trace-error-1-dataset-rag-1',
      payload: expect.objectContaining({
        input: { query: '退款多久到账？' },
        observed_answer: '通常一天到账。',
        metadata: expect.objectContaining({ source: 'production_trace', ground_truth_verified: false, dataset_key: 'rag-support', target_module: 'rag', origin_module: 'rag', origin_source: 'ai_assistant', origin_workflow_name: 'rag_agent' }),
        source_ref: expect.objectContaining({ trace_id: 'trace-error-1', dataset_key: 'rag-support', target_module: 'rag', origin_module: 'rag', origin_source: 'ai_assistant' }),
      }),
    }))
    expect(container.textContent).toContain('已创建待核验候选')
  } finally {
    await act(async () => root.unmount())
    queryClient.clear()
    container.remove()
  }
})

it('traceToDomain 纯函数能准确将 Trace 归入对应业务域', () => {
  expect(traceToDomain({ id: '1', request_id: 'r1', timestamp: '', workflow_name: 'rag_agent' } as any)).toBe('rag')
  expect(traceToDomain({ id: '2', request_id: 'r2', timestamp: '', workflow_name: 'knowledge_index' } as any)).toBe('rag')
  expect(traceToDomain({ id: '3', request_id: 'r3', timestamp: '', workflow_name: 'sql_eval' } as any)).toBe('sql')
  expect(traceToDomain({ id: '4', request_id: 'r4', timestamp: '', workflow_name: 'customer_service', source: 'cs' } as any)).toBe('cs')
  expect(traceToDomain({ id: '5', request_id: 'r5', timestamp: '', workflow_name: 'travel_planner', source: 'travel' } as any)).toBe('travel')
  expect(traceToDomain({ id: '6', request_id: 'r6', timestamp: '', workflow_name: 'agent', source: 'ai_assistant' } as any)).toBe('agent')
  expect(traceToDomain({ id: '7', request_id: 'r7', timestamp: '', workflow_name: 'agent', metadata: { domain: 'e2e' } } as any)).toBe('e2e')
  expect(traceToDomain({ id: '8', request_id: 'r8', timestamp: '', workflow_name: 'planner_run' } as any)).toBe('planner')
})

it('传入非 RAG 领域（如 CS）时，按对应 source 筛选并支持收录到 CS 业务域数据集', async () => {
  (globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true
  mocks.listTracesPage.mockResolvedValueOnce({
    traces: [{
      id: 'trace-cs-1', request_id: 'req-cs-1', timestamp: '2026-11-12T09:00:00Z', session_id: 'session-cs-1',
      question: '订单为什么被取消了？', answer_preview: '抱歉，系统检测到风控拦截。', answer_len: 15, duration_ms: 1200,
      model: { name: 'qwen', provider: 'provider' }, usage: {}, cost: {}, error: { message: '客服策略降级' },
      metadata: {}, spans: [], workflow_name: 'customer_service', status: 'degraded', source: 'cs',
    }],
    total: 1, offset: 0, limit: 10, has_more: false, retention_limit: 5000,
  })
  mocks.listV2Datasets.mockResolvedValueOnce([
    { dataset_id: 'dataset-rag-1', dataset_key: 'rag-support', name: 'RAG 数据集', domain: 'rag' },
    { dataset_id: 'dataset-cs-1', dataset_key: 'cs-rules', name: '客服决策层评测集', domain: 'cs' },
  ])
  mocks.createV2Candidate.mockResolvedValueOnce({ candidate_id: 'candidate-cs-88' })

  const container = document.createElement('div')
  document.body.appendChild(container)
  const root = createRoot(container)
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false, refetchOnWindowFocus: false } } })
  try {
    await act(async () => { root.render(<QueryClientProvider client={queryClient}><FailedTracesTab domain="cs" /></QueryClientProvider>) })
    await flushQueries()

    expect(mocks.listTracesPage).toHaveBeenCalledWith(expect.objectContaining({
      evalDomain: 'cs',
      limit: 10,
      offset: 0,
    }))
    expect(container.textContent).toContain('订单为什么被取消了？')

    const open = Array.from(container.querySelectorAll('button')).find(button => button.textContent?.includes('查看 / 收录'))
    await act(async () => { open!.click() })
    await flushQueries()

    const submit = Array.from(container.querySelectorAll('button')).find(button => button.textContent?.trim() === '创建待核验候选')
    await act(async () => { submit!.click() })
    await flushQueries()

    expect(mocks.createV2Candidate).toHaveBeenCalledWith(expect.objectContaining({
      source_kind: 'manual',
      payload: expect.objectContaining({
        input: { query: '订单为什么被取消了？' },
        observed_answer: '抱歉，系统检测到风控拦截。',
        metadata: expect.objectContaining({ module: 'cs', target_module: 'cs', origin_module: 'cs', origin_source: 'cs', origin_workflow_name: 'customer_service', dataset_key: 'cs-rules' }),
        source_ref: expect.objectContaining({ trace_id: 'trace-cs-1', module: 'cs', target_module: 'cs', origin_module: 'cs', origin_source: 'cs', dataset_key: 'cs-rules' }),
      }),
    }))
    expect(container.textContent).toContain('已创建待核验候选')
  } finally {
    await act(async () => root.unmount())
    queryClient.clear()
    container.remove()
  }
})

it('业务域 Trace 分页使用服务端过滤后的总数', async () => {
  (globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true
  const rows = Array.from({ length: 10 }, (_, index) => ({
    id: `trace-rag-${index}`,
    request_id: `request-rag-${index}`,
    timestamp: '2026-12-10T09:00:00Z',
    session_id: `session-rag-${index}`,
    question: `RAG 合成问题 ${index}`,
    answer_preview: '',
    answer_len: 0,
    duration_ms: 100,
    model: { name: 'synthetic', provider: 'test' },
    usage: {},
    cost: {},
    error: { message: '合成失败样例' },
    metadata: { domain: 'rag' },
    spans: [],
    workflow_name: 'rag_eval',
    status: 'error',
    source: '',
  }))
  mocks.listTracesPage.mockImplementation(async (options: { offset?: number } = {}) => ({
    traces: rows,
    total: 46,
    offset: options.offset || 0,
    limit: 10,
    has_more: (options.offset || 0) + 10 < 46,
    retention_limit: 5000,
  }))

  const container = document.createElement('div')
  document.body.appendChild(container)
  const root = createRoot(container)
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false, refetchOnWindowFocus: false } } })
  try {
    await act(async () => { root.render(<QueryClientProvider client={queryClient}><FailedTracesTab domain="rag" /></QueryClientProvider>) })
    await flushQueries()

    expect(mocks.listTracesPage).toHaveBeenCalledWith(expect.objectContaining({
      evalDomain: 'rag',
      offset: 0,
      limit: 10,
    }))
    expect(container.textContent).toContain('共 46 条')
    expect(container.textContent).toContain('第 1 / 5 页')

    const next = Array.from(container.querySelectorAll('button')).find(button => button.textContent?.trim() === '下一页')
    expect(next?.disabled).toBe(false)
    await act(async () => { next!.click() })
    await flushQueries()

    expect(mocks.listTracesPage).toHaveBeenLastCalledWith(expect.objectContaining({
      evalDomain: 'rag',
      offset: 10,
      limit: 10,
    }))
    expect(container.textContent).toContain('第 2 / 5 页')
  } finally {
    await act(async () => root.unmount())
    queryClient.clear()
    container.remove()
  }
})

it('trace_page 深链恢复页码，翻页把页码回写地址', async () => {
  (globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true
  const rows = Array.from({ length: 10 }, (_, index) => ({
    id: `trace-rag-${index}`,
    request_id: `request-rag-${index}`,
    timestamp: '2026-12-10T09:00:00Z',
    session_id: `session-rag-${index}`,
    question: `RAG 合成问题 ${index}`,
    answer_preview: '',
    answer_len: 0,
    duration_ms: 100,
    model: { name: 'synthetic', provider: 'test' },
    usage: {},
    cost: {},
    error: { message: '合成失败样例' },
    metadata: { domain: 'rag' },
    spans: [],
    workflow_name: 'rag_eval',
    status: 'error',
    source: '',
  }))
  mocks.listTracesPage.mockImplementation(async (options: { offset?: number } = {}) => ({
    traces: rows,
    total: 46,
    offset: options.offset || 0,
    limit: 10,
    has_more: (options.offset || 0) + 10 < 46,
    retention_limit: 5000,
  }))
  const onPageLocationChange = vi.fn()

  const container = document.createElement('div')
  document.body.appendChild(container)
  const root = createRoot(container)
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false, refetchOnWindowFocus: false } } })
  try {
    await act(async () => {
      root.render(<QueryClientProvider client={queryClient}>
        <FailedTracesTab domain="rag" pagePrefill={1} onPageLocationChange={onPageLocationChange} />
      </QueryClientProvider>)
    })
    await flushQueries()

    expect(mocks.listTracesPage).toHaveBeenCalledWith(expect.objectContaining({
      evalDomain: 'rag',
      offset: 10,
      limit: 10,
    }))
    expect(container.textContent).toContain('第 2 / 5 页')

    const prev = Array.from(container.querySelectorAll('button')).find(button => button.textContent?.trim() === '上一页')
    await act(async () => { prev!.click() })
    await flushQueries()

    expect(mocks.listTracesPage).toHaveBeenLastCalledWith(expect.objectContaining({ offset: 0 }))
    expect(container.textContent).toContain('第 1 / 5 页')
    expect(onPageLocationChange).toHaveBeenLastCalledWith(0)
  } finally {
    await act(async () => root.unmount())
    queryClient.clear()
    container.remove()
  }
})

it('Trace 来源模块没有对应题集时不回退到其他模块', async () => {
  (globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true
  mocks.listTracesPage.mockResolvedValueOnce({
    traces: [{
      id: 'trace-sql-1', request_id: 'req-sql-1', timestamp: '2026-11-12T09:00:00Z', session_id: 'session-sql-1',
      question: '查找订单总数', answer_preview: '共 4 个', answer_len: 6, duration_ms: 900,
      model: { name: 'doubao', provider: 'provider' }, usage: {}, cost: {}, error: { message: '执行失败' },
      metadata: {}, spans: [], workflow_name: 'sql_agent', status: 'error', source: 'ai_assistant',
    }],
    total: 1, offset: 0, limit: 10, has_more: false, retention_limit: 5000,
  })
  mocks.listV2Datasets.mockResolvedValueOnce([
    { dataset_id: 'dataset-rag-1', dataset_key: 'rag-support', name: 'RAG 数据集', domain: 'rag' },
  ])

  const container = document.createElement('div')
  document.body.appendChild(container)
  const root = createRoot(container)
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false, refetchOnWindowFocus: false } } })
  try {
    await act(async () => { root.render(<QueryClientProvider client={queryClient}><FailedTracesTab /></QueryClientProvider>) })
    await flushQueries()
    const open = Array.from(container.querySelectorAll('button')).find(button => button.textContent?.includes('查看 / 收录'))
    await act(async () => { open!.click() })
    await flushQueries()

    expect(container.textContent).toContain('目前没有对应的管理端题集')
    expect(container.textContent).toContain('不能转存到其他模块')
    expect(Array.from(container.querySelectorAll('button')).find(button => button.textContent?.trim() === '创建待核验候选')?.disabled).toBe(true)
    expect(mocks.createV2Candidate).not.toHaveBeenCalled()
  } finally {
    await act(async () => root.unmount())
    queryClient.clear()
    container.remove()
  }
})
