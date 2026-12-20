import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { expect, it, vi } from 'vitest'
import { evaluationService, type DomainOverviewItem } from '@/api/evaluation'
import { promptsService } from '@/api/prompts'
import DomainOverviewBar from './DomainOverviewBar'

const authState = vi.hoisted(() => ({ superAdmin: true }))
vi.mock('@/lib/auth', () => ({ atLeast: () => authState.superAdmin }))

it.each([
  ['cancelled', '已取消', false],
  ['running', '运行中', false],
  ['failed', '执行失败', false],
  ['completed', '通过率 50.0%', true],
] as const)('renders status-aware domain summary for %s', async (status, label, quality) => {
  const item: DomainOverviewItem = { domain: 'rag', status, pass_rate: 0.5, time: '2026-12-07T10:00:00Z',
    running: status === 'running', source: 'eval-center', run_id: 'run', total_cases: 2, passed_cases: 1 }
  const get = vi.spyOn(evaluationService, 'getDomainOverview').mockResolvedValue({ rag: item })
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  const node = document.createElement('div')
  const root = createRoot(node)
  const client = new QueryClient()
  try {
    await act(async () => root.render(<QueryClientProvider client={client}><DomainOverviewBar domain="all" onSelectDomain={() => {}} /></QueryClientProvider>))
    await vi.waitFor(async () => {
      await act(async () => {})
      expect(node.textContent).toContain(label)
    })
    expect(node.textContent).toContain('管理端运行')
    expect(node.textContent?.includes('50.0%')).toBe(quality)
  } finally {
    await act(async () => root.unmount())
    client.clear()
    get.mockRestore()
  }
})

it('labels a historical CLI rate so it is not mistaken for a management run', async () => {
  const item: DomainOverviewItem = { domain: 'rag', status: 'completed', pass_rate: 0.87,
    time: '2026-12-04T08:26:00Z', running: false, source: 'manual', run_id: 'cli-run',
    total_cases: 10, passed_cases: 9 }
  const get = vi.spyOn(evaluationService, 'getDomainOverview').mockResolvedValue({ rag: item })
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  const node = document.createElement('div')
  const root = createRoot(node)
  const client = new QueryClient()
  try {
    await act(async () => root.render(<QueryClientProvider client={client}><DomainOverviewBar domain="all" onSelectDomain={() => {}} /></QueryClientProvider>))
    await vi.waitFor(async () => {
      await act(async () => {})
      expect(node.textContent).toContain('CLI 台账')
    })
    expect(node.textContent).toContain('通过率 87.0%')
    expect(node.textContent).not.toContain('管理端运行')
  } finally {
    await act(async () => root.unmount())
    client.clear()
    get.mockRestore()
  }
})

it('completed invalid gate shows recorded count without a quality pass rate', async () => {
  const item: DomainOverviewItem = {
    domain: 'sql', status: 'completed', gate_verdict: 'INVALID', pass_rate: null,
    time: '2026-12-09T08:47:28Z', running: false, source: 'v2',
    run_id: 'run-sql-contract-check', total_cases: 1, passed_cases: 1,
    completed_cases: 1,
  }
  const get = vi.spyOn(evaluationService, 'getDomainOverview').mockResolvedValue({ sql: item })
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  const node = document.createElement('div')
  const root = createRoot(node)
  const client = new QueryClient()
  try {
    await act(async () => root.render(<QueryClientProvider client={client}><DomainOverviewBar domain="sql" onSelectDomain={() => {}} /></QueryClientProvider>))
    await vi.waitFor(async () => {
      await act(async () => {})
      expect(node.textContent).toContain('结果无效 · 已记录 1 / 1 题')
    })
    expect(node.textContent).not.toContain('通过率 100.0%')
  } finally {
    await act(async () => root.unmount())
    client.clear()
    get.mockRestore()
  }
})

it('域摘要区分加载中和确实没有记录', async () => {
  let resolveOverview!: (value: Awaited<ReturnType<typeof evaluationService.getDomainOverview>>) => void
  const overview = vi.spyOn(evaluationService, 'getDomainOverview').mockImplementation(() => new Promise(resolve => { resolveOverview = resolve }))
  const releases = vi.spyOn(promptsService, 'listAllReleases').mockResolvedValue([] as never)
  const ledger = vi.spyOn(evaluationService, 'listRuns').mockResolvedValue([])
  const runs = vi.spyOn(evaluationService, 'listV2Runs').mockResolvedValue([])
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  const node = document.createElement('div')
  const root = createRoot(node)
  const client = new QueryClient()
  try {
    await act(async () => root.render(<QueryClientProvider client={client}><DomainOverviewBar domain="all" onSelectDomain={() => {}} /></QueryClientProvider>))
    expect(node.textContent).toContain('正在读取…')
    expect(node.textContent).not.toContain('暂无评测')
    await act(async () => { resolveOverview({}) })
    await vi.waitFor(async () => {
      await act(async () => {})
      expect(node.textContent).toContain('暂无评测')
    })
  } finally {
    await act(async () => root.unmount())
    client.clear()
    overview.mockRestore()
    releases.mockRestore()
    ledger.mockRestore()
    runs.mockRestore()
  }
})

it('备用摘要接口失败时显示读取失败，不伪装成无记录', async () => {
  vi.spyOn(evaluationService, 'getDomainOverview').mockRejectedValue(new Error('endpoint unavailable'))
  vi.spyOn(promptsService, 'listAllReleases').mockRejectedValue(new Error('release read failed'))
  vi.spyOn(evaluationService, 'listRuns').mockRejectedValue(new Error('ledger read failed'))
  vi.spyOn(evaluationService, 'listV2Runs').mockRejectedValue(new Error('run read failed'))
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  const node = document.createElement('div')
  const root = createRoot(node)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  try {
    await act(async () => root.render(<QueryClientProvider client={client}><DomainOverviewBar domain="all" onSelectDomain={() => {}} /></QueryClientProvider>))
    await vi.waitFor(async () => {
      await act(async () => {})
      expect(node.textContent).toContain('读取失败')
    })
    expect(node.textContent).not.toContain('暂无评测')
  } finally {
    await act(async () => root.unmount())
    client.clear()
    vi.restoreAllMocks()
  }
})

it('普通管理员仍可筛选业务域，但不读取或显示跨域运行摘要', async () => {
  authState.superAdmin = false
  const get = vi.spyOn(evaluationService, 'getDomainOverview')
  const selectDomain = vi.fn()
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  const node = document.createElement('div')
  const root = createRoot(node)
  const client = new QueryClient()
  try {
    await act(async () => root.render(<QueryClientProvider client={client}><DomainOverviewBar domain="all" onSelectDomain={selectDomain} /></QueryClientProvider>))
    expect(node.textContent).toContain('全部')
    expect(node.textContent).toContain('RAG')
    expect(node.textContent).toContain('历史兼容资产')
    expect(node.textContent).not.toContain('暂无评测')
    expect(get).not.toHaveBeenCalled()
    const sql = Array.from(node.querySelectorAll('button')).find(button => button.textContent === 'SQL')
    await act(async () => sql?.dispatchEvent(new MouseEvent('click', { bubbles: true })))
    expect(selectDomain).toHaveBeenCalledWith('sql')
  } finally {
    await act(async () => root.unmount())
    client.clear()
    authState.superAdmin = true
    get.mockRestore()
  }
})

