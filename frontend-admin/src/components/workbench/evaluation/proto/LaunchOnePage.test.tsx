import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { expect, it, vi } from 'vitest'
import { evaluationService } from '@/api/evaluation'
import type { EvaluationLaunchDatasetVersion, EvaluationV2Run } from '@/api/evaluation'
import RunsTab from './RunsTab'

vi.mock('@/lib/auth', () => ({ atLeast: () => true }))
vi.mock('@/api/knowledge', () => ({ listKbAuthority: async () => ({ knowledge_bases: [{ kb_id: 'kb', active: true }] }) }))
vi.mock('@/api/prompts', () => ({
  promptsService: {
    list: async () => [],
    listAllReleases: async () => [],
    createRelease: async () => ({ release_id: 'rel-new' }),
  },
}))

function createTestQueryClient() {
  return new QueryClient({ defaultOptions: { queries: { retry: false, refetchOnWindowFocus: false } } })
}

async function flushQueries() {
  for (let index = 0; index < 5; index += 1) {
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 0)) })
  }
}

async function mountRunsTab(props: Record<string, unknown> = {}) {
  const container = document.createElement('div')
  document.body.appendChild(container)
  const root = createRoot(container)
  const queryClient = createTestQueryClient()
  await act(async () => { root.render(<QueryClientProvider client={queryClient}><RunsTab {...props} /></QueryClientProvider>) })
  await flushQueries()
  return { root, container, queryClient }
}

async function cleanup(root: ReturnType<typeof createRoot>, container: HTMLElement, queryClient: QueryClient) {
  await act(async () => root.unmount())
  queryClient.clear()
  container.remove()
  vi.restoreAllMocks()
}

function selectValue(container: HTMLElement, ariaLabel: string, value: string) {
  const select = container.querySelector(`[aria-label="${ariaLabel}"]`) as HTMLSelectElement
  if (!select) throw new Error(`select "${ariaLabel}" not found`)
  const setter = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value')!.set!
  return act(async () => { setter.call(select, value); select.dispatchEvent(new Event('change', { bubbles: true })) })
}

function clickText(container: HTMLElement, text: string) {
  const button = Array.from(container.querySelectorAll('button')).find(b => b.textContent?.includes(text))
  if (!button) throw new Error(`button "${text}" not found`)
  return act(async () => { button.click() })
}

const SQL_VERSION: EvaluationLaunchDatasetVersion = {
  dataset_id: 'ds-sql-1',
  dataset_key: 'sql_canonical_synth',
  name: 'SQL 合成题集',
  domain: 'sql',
  dataset_version_id: 'dv-sql-1.0.3',
  version: '1.0.3',
  case_count: 15,
  has_compatible_suite: true,
}

const RAG_VERSION: EvaluationLaunchDatasetVersion = {
  dataset_id: 'ds-rag-1',
  dataset_key: 'rag_smoke',
  name: 'RAG 冒烟题集',
  domain: 'rag',
  dataset_version_id: 'dv-rag-1.0.1',
  version: '1.0.1',
  case_count: 8,
}

function mockEmptyBaseline() {
  vi.spyOn(evaluationService, 'listV2Runs').mockResolvedValue([])
  vi.spyOn(evaluationService, 'listRuns').mockResolvedValue([])
  vi.spyOn(evaluationService, 'listSuites').mockResolvedValue([] as unknown as Awaited<ReturnType<typeof evaluationService.listSuites>>)
}

;(globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true

it('EVAL-008：SQL 对象只列兼容已发布版本，方式为离线规则校验且不冒充模型质量', async () => {
  mockEmptyBaseline()
  const versionsSpy = vi.spyOn(evaluationService, 'listLaunchDatasetVersions').mockImplementation(async module => module === 'sql' ? [SQL_VERSION] : [])
  const { root, container, queryClient } = await mountRunsTab()
  try {
    await selectValue(container, '一页发起评测对象', 'sql')
    await flushQueries()
    expect(versionsSpy).toHaveBeenCalledWith('sql')
    const datasetSelect = container.querySelector('[aria-label="一页发起题集版本"]') as HTMLSelectElement
    const options = Array.from(datasetSelect.querySelectorAll('option')).map(option => option.value)
    expect(options).toEqual(['', 'dv-sql-1.0.3'])
    await selectValue(container, '一页发起题集版本', 'dv-sql-1.0.3')
    // 离线规则校验文案：无方式下拉，明确「不调用模型 / 不是模型生成质量评分」
    expect(container.querySelector('[aria-label="一页发起评测方式"]')).toBeNull()
    const note = container.querySelector('[aria-label="一页发起离线方式说明"]')
    expect(note?.textContent).toContain('离线规则校验')
    expect(note?.textContent).toContain('不调用模型')
    expect(note?.textContent).toContain('不是模型生成质量评分')
    expect(note?.textContent).not.toContain('在线')
  } finally {
    await cleanup(root, container, queryClient)
  }
})

it('EVAL-008：切换对象清掉旧的不兼容选择', async () => {
  mockEmptyBaseline()
  vi.spyOn(evaluationService, 'listLaunchDatasetVersions').mockImplementation(async module => module === 'sql' ? [SQL_VERSION] : [RAG_VERSION])
  const { root, container, queryClient } = await mountRunsTab()
  try {
    await selectValue(container, '一页发起评测对象', 'sql')
    await flushQueries()
    await selectValue(container, '一页发起题集版本', 'dv-sql-1.0.3')
    await clickText(container, '生成确认单')
    expect(container.querySelector('[aria-label="一页发起确认单"]')).not.toBeNull()
    // 切到 RAG：SQL 的题集版本与确认单必须清掉
    await selectValue(container, '一页发起评测对象', 'rag')
    await flushQueries()
    const datasetSelect = container.querySelector('[aria-label="一页发起题集版本"]') as HTMLSelectElement
    expect(datasetSelect.value).toBe('')
    expect(container.querySelector('[aria-label="一页发起确认单"]')).toBeNull()
    expect(container.querySelector('[aria-label="一页发起评测方式"]')).not.toBeNull()
    // 切回 SQL：同样从空开始，旧 RAG 选择不残留
    await selectValue(container, '一页发起评测对象', 'sql')
    await flushQueries()
    const sqlSelect = container.querySelector('[aria-label="一页发起题集版本"]') as HTMLSelectElement
    expect(sqlSelect.value).toBe('')
    expect((container.querySelector('[aria-label="一页发起评测对象"]') as HTMLSelectElement).value).toBe('sql')
  } finally {
    await cleanup(root, container, queryClient)
  }
})

it('EVAL-008：RAG 检索与生成调用如实区分，在线必须显式选择', async () => {
  mockEmptyBaseline()
  vi.spyOn(evaluationService, 'listLaunchDatasetVersions').mockResolvedValue([RAG_VERSION])
  const { root, container, queryClient } = await mountRunsTab()
  try {
    await selectValue(container, '一页发起评测对象', 'rag')
    await flushQueries()
    await selectValue(container, '一页发起题集版本', 'dv-rag-1.0.1')
    const modeSelect = container.querySelector('[aria-label="一页发起评测方式"]') as HTMLSelectElement
    expect(modeSelect).not.toBeNull()
    expect(modeSelect.value).toBe('offline') // 默认离线，不自动切在线
    const labels = Array.from(modeSelect.querySelectorAll('option')).map(option => option.textContent || '')
    expect(labels.some(text => text.includes('在线') && text.includes('显式选择'))).toBe(true)
    const callNote = container.textContent || ''
    expect(callNote).toContain('本地嵌入/重排')
    expect(callNote).toContain('生成模型')
    expect(callNote).toContain('在线判分')
    expect(callNote).toContain('不会自动切换或回退在线')
    // RAG 必须填写知识库标识
    expect(container.querySelector('[aria-label="一页发起知识库标识"]')).not.toBeNull()
  } finally {
    await cleanup(root, container, queryClient)
  }
})

it('EVAL-008：无兼容已发布版本时有具体空态', async () => {
  mockEmptyBaseline()
  vi.spyOn(evaluationService, 'listLaunchDatasetVersions').mockResolvedValue([])
  const { root, container, queryClient } = await mountRunsTab()
  try {
    await selectValue(container, '一页发起评测对象', 'travel')
    await flushQueries()
    expect(container.textContent).toContain('该对象暂无兼容的已发布题集版本')
    expect(container.textContent).toContain('完成用例审核并发布不可变版本')
    const button = Array.from(container.querySelectorAll('button')).find(b => b.textContent?.includes('生成确认单')) as HTMLButtonElement
    expect(button.disabled).toBe(true)
  } finally {
    await cleanup(root, container, queryClient)
  }
})

it('EVAL-009：确认前取消不产生任何新增运行', async () => {
  mockEmptyBaseline()
  vi.spyOn(evaluationService, 'listLaunchDatasetVersions').mockResolvedValue([SQL_VERSION])
  const launchSpy = vi.spyOn(evaluationService, 'createV2Launch')
  const { root, container, queryClient } = await mountRunsTab()
  try {
    await selectValue(container, '一页发起评测对象', 'sql')
    await flushQueries()
    await selectValue(container, '一页发起题集版本', 'dv-sql-1.0.3')
    await clickText(container, '生成确认单')
    expect(container.querySelector('[aria-label="一页发起确认单"]')).not.toBeNull()
    // 已核实兼容方案：确认单明示复用、不新增资产
    expect(container.textContent).toContain('复用已兼容的已发布方案（不新增任何资产）')
    await clickText(container, '取消')
    expect(container.querySelector('[aria-label="一页发起确认单"]')).toBeNull()
    expect(launchSpy).not.toHaveBeenCalled()
    const datasetSelect = container.querySelector('[aria-label="一页发起题集版本"]') as HTMLSelectElement
    expect(datasetSelect.value).toBe('')
  } finally {
    await cleanup(root, container, queryClient)
  }
})

it('EVAL-009：确认发起双击只创建一条运行，并直达同一运行详情', async () => {
  mockEmptyBaseline()
  vi.spyOn(evaluationService, 'listLaunchDatasetVersions').mockResolvedValue([SQL_VERSION])
  const launchedRun = {
    run_id: 'run-launch-0001',
    suite_version_id: 'sv-1',
    module: 'sql',
    job_status: 'queued',
    total_cases: 15,
    completed_cases: 0,
    passed_cases: 0,
  } as EvaluationV2Run
  let resolveLaunch!: (value: { run: EvaluationV2Run; task: Record<string, unknown>; reused: boolean }) => void
  const launchSpy = vi.spyOn(evaluationService, 'createV2Launch').mockImplementation(
    () => new Promise(resolve => { resolveLaunch = resolve }),
  )
  vi.spyOn(evaluationService, 'getV2Run').mockResolvedValue({
    run: launchedRun,
    fingerprint: {
      source: 'eval-center-launch', evaluation_mode: 'offline', runner: 'legacy-sql-v1', module: 'sql',
      dataset_version_id: 'dv-sql-1.0.3', prompt_versions: {}, evaluator_versions: [],
      generation_model: '', embedding_model: '', rerank_model: '', corpus_snapshot_id: '', dataset_hash: '', corpus_hash: '',
    },
  })
  vi.spyOn(evaluationService, 'listV2RunResults').mockResolvedValue([])
  const { root, container, queryClient } = await mountRunsTab()
  try {
    await selectValue(container, '一页发起评测对象', 'sql')
    await flushQueries()
    await selectValue(container, '一页发起题集版本', 'dv-sql-1.0.3')
    await clickText(container, '生成确认单')
    const confirmButton = Array.from(container.querySelectorAll('button')).find(b => b.textContent?.includes('确认发起'))
    expect(confirmButton).toBeDefined()
    // 双击：同步互斥锁只放行第一次
    await act(async () => {
      confirmButton!.click()
      confirmButton!.click()
    })
    await act(async () => { resolveLaunch({ run: launchedRun, task: {}, reused: false }) })
    await flushQueries()
    expect(launchSpy).toHaveBeenCalledTimes(1)
    // 直达详情：同一运行 ID 出现在详情页
    expect(container.textContent).toContain('运行详情')
    expect(container.textContent).toContain('run-launch-0001')
    expect(container.textContent).toContain('SQL 数据查询')
    expect(container.textContent).toContain('dv-sql-1.0.3')
  } finally {
    await cleanup(root, container, queryClient)
  }
})

it('EVAL-008：发布评测卡切换 Prompt 后旧候选版本必须清掉（sql.generator@4 → rag.qa@2 → 切回）', async () => {
  mockEmptyBaseline()
  const { promptsService } = await import('@/api/prompts')
  vi.spyOn(promptsService, 'list').mockResolvedValue([
    { key: 'sql.generator', name: 'SQL 生成 Prompt', latest_version_number: 4 },
    { key: 'rag.qa', name: 'RAG 问答 Prompt', latest_version_number: 2 },
  ] as Awaited<ReturnType<typeof promptsService.list>>)
  const { root, container, queryClient } = await mountRunsTab()
  try {
    const inputSetter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
    await selectValue(container, '发布评测 Prompt', 'sql.generator')
    const versionInput = container.querySelector('[aria-label="发布评测候选版本"]') as HTMLInputElement
    await act(async () => { inputSetter.call(versionInput, '4'); versionInput.dispatchEvent(new Event('input', { bubbles: true })) })
    expect(versionInput.value).toBe('4')
    expect(container.textContent).toContain('sql_canonical')
    // 切到 rag.qa：SQL 的候选版本 4 属于不兼容残留，必须清掉
    await selectValue(container, '发布评测 Prompt', 'rag.qa')
    const ragInput = container.querySelector('[aria-label="发布评测候选版本"]') as HTMLInputElement
    expect(ragInput.value).toBe('')
    expect(container.textContent).toContain('desktop_upload_smoke')
    // 切回 SQL：同样从空开始
    await selectValue(container, '发布评测 Prompt', 'sql.generator')
    const backInput = container.querySelector('[aria-label="发布评测候选版本"]') as HTMLInputElement
    expect(backInput.value).toBe('')
  } finally {
    await cleanup(root, container, queryClient)
  }
})

it('EVAL-009：发起原因随确认单展示并随请求提交；无兼容方案时明示新增资产可停在提交前', async () => {
  mockEmptyBaseline()
  const unboundVersion: EvaluationLaunchDatasetVersion = { ...SQL_VERSION, has_compatible_suite: false }
  vi.spyOn(evaluationService, 'listLaunchDatasetVersions').mockImplementation(
    async module => module === 'sql' ? [unboundVersion] : [],
  )
  const launchedRun = {
    run_id: 'run-note-0001', suite_version_id: 'sv-1', module: 'sql', job_status: 'queued',
    total_cases: 15, completed_cases: 0, passed_cases: 0,
  } as EvaluationV2Run
  let resolveLaunch!: (value: { run: EvaluationV2Run; task: Record<string, unknown>; reused: boolean }) => void
  const launchSpy = vi.spyOn(evaluationService, 'createV2Launch').mockImplementation(
    () => new Promise(resolve => { resolveLaunch = resolve }),
  )
  vi.spyOn(evaluationService, 'getV2Run').mockResolvedValue({
    run: launchedRun,
    fingerprint: {
      source: 'eval-center-launch', evaluation_mode: 'offline', runner: 'legacy-sql-v1', module: 'sql',
      dataset_version_id: 'dv-sql-1.0.3', prompt_versions: {}, evaluator_versions: [],
      generation_model: '', embedding_model: '', rerank_model: '', corpus_snapshot_id: '', dataset_hash: '', corpus_hash: '',
    },
  })
  vi.spyOn(evaluationService, 'listV2RunResults').mockResolvedValue([])
  const { root, container, queryClient } = await mountRunsTab()
  try {
    await selectValue(container, '一页发起评测对象', 'sql')
    await flushQueries()
    await selectValue(container, '一页发起题集版本', 'dv-sql-1.0.3')
    const noteInput = container.querySelector('[aria-label="一页发起原因（可选）"]') as HTMLInputElement
    expect(noteInput).not.toBeNull()
    const inputSetter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
    await act(async () => { inputSetter.call(noteInput, '验收离线规则'); noteInput.dispatchEvent(new Event('input', { bubbles: true })) })
    await clickText(container, '生成确认单')
    // 无兼容方案：确认单明示将新增默认方案资产，操作者可停在提交前
    expect(container.textContent).toContain('系统将绑定默认方案（新增方案资产，题集数据不变）')
    expect(container.textContent).toContain('停止提交')
    expect(container.textContent).toContain('验收离线规则')
    const confirmButton = Array.from(container.querySelectorAll('button')).find(b => b.textContent?.includes('确认发起'))
    await act(async () => { confirmButton!.click() })
    await act(async () => { resolveLaunch({ run: launchedRun, task: {}, reused: false }) })
    await flushQueries()
    expect(launchSpy).toHaveBeenCalledWith(expect.objectContaining({ note: '验收离线规则' }))
  } finally {
    await cleanup(root, container, queryClient)
  }
})

it('EVAL-009：刷新后按 URL run 只读恢复详情，不重新提交', async () => {
  mockEmptyBaseline()
  const launchedRun = {
    run_id: 'run-refresh-0001',
    suite_version_id: 'sv-1',
    module: 'sql',
    job_status: 'completed',
    total_cases: 15,
    completed_cases: 15,
    passed_cases: 15,
  } as EvaluationV2Run
  vi.spyOn(evaluationService, 'getV2Run').mockResolvedValue({
    run: launchedRun,
    fingerprint: {
      source: 'eval-center-launch', evaluation_mode: 'offline', runner: 'legacy-sql-v1', module: 'sql',
      dataset_version_id: 'dv-sql-1.0.3', prompt_versions: {}, evaluator_versions: [],
      generation_model: '', embedding_model: '', rerank_model: '', corpus_snapshot_id: '', dataset_hash: '', corpus_hash: '',
    },
  })
  vi.spyOn(evaluationService, 'listV2RunResults').mockResolvedValue([])
  const launchSpy = vi.spyOn(evaluationService, 'createV2Launch')
  const { root, container, queryClient } = await mountRunsTab({ focusRunId: 'run-refresh-0001' })
  try {
    expect(container.textContent).toContain('运行详情')
    expect(container.textContent).toContain('run-refresh-0001')
    expect(launchSpy).not.toHaveBeenCalled()
  } finally {
    await cleanup(root, container, queryClient)
  }
})
