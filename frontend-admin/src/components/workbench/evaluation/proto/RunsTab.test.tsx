import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { expect, it, vi } from 'vitest'
import { ApiError } from '@/api/client'
import { evaluationService, type EvaluationV2Run } from '@/api/evaluation'
import EvaluationV2RunCaseDetailButton from '../EvaluationV2RunCaseDetailButton'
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
  for (let index = 0; index < 4; index += 1) {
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

function clickText(container: HTMLElement, text: string, exact = false) {
  const button = Array.from(container.querySelectorAll('button')).find(b => exact ? b.textContent?.trim() === text : b.textContent?.includes(text))
  if (!button) throw new Error(`button "${text}" not found`)
  return act(async () => { button.click() })
}

it('发起评测默认渲染确认单，数据集方案入口冻结', async () => {
  (globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true
  vi.spyOn(evaluationService, 'listV2Runs').mockResolvedValue([])
  vi.spyOn(evaluationService, 'listRuns').mockResolvedValue([])
  vi.spyOn(evaluationService, 'listSuites').mockResolvedValue([] as unknown as Awaited<ReturnType<typeof evaluationService.listSuites>>)
  const { root, container, queryClient } = await mountRunsTab()
  try {
    expect(container.querySelector('[aria-label="发布评测 Prompt"]')).not.toBeNull()
    expect(container.querySelector('[aria-label="发起原因（可选）"]')).not.toBeNull()
    expect(container.querySelector('[aria-label="数据集"]')).toBeNull()
    expect(container.textContent).not.toContain('数据集方案评测')
    expect(container.textContent).not.toContain('选择已发布数据集方案')
  } finally {
    await cleanup(root, container, queryClient)
  }
})

it('没有 Planner 管理端方案时提示先发布题集，并给出项目题集入口', async () => {
  (globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true
  vi.spyOn(evaluationService, 'listV2Runs').mockResolvedValue([])
  vi.spyOn(evaluationService, 'listRuns').mockResolvedValue([])
  vi.spyOn(evaluationService, 'listSuites').mockResolvedValue([] as unknown as Awaited<ReturnType<typeof evaluationService.listSuites>>)
  const { root, container, queryClient } = await mountRunsTab({ domain: 'planner' })
  try {
    expect(container.textContent).toContain('当前没有已发布的 Planner 管理端方案')
    expect(container.textContent).toContain('先准备并发布 Planner 题集版本')
    expect(container.textContent).not.toContain('请先到数据集发布方案')
    expect(container.querySelector('a[href="/evaluations/center?tab=datasets&domain=planner&dataset_view=project"]')?.textContent).toContain('查看仓库里的项目题集')
  } finally {
    await cleanup(root, container, queryClient)
  }
})

it('Planner 方案可选离线契约或只规划在线模型模式，并锁定准确题集版本', async () => {
  ;(globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true
  const suiteId = '7604a82f-14e5-4c47-8c01-edbdf283ace2'
  const dataId = '8604a82f-14e5-4c47-8c01-edbdf283ace2'
  vi.spyOn(evaluationService, 'listV2Runs').mockResolvedValue([])
  vi.spyOn(evaluationService, 'listRuns').mockResolvedValue([])
  vi.spyOn(evaluationService, 'listSuites').mockResolvedValue([{
    suite_version_id: suiteId,
    dataset_version_id: dataId,
    name: 'Planner 内置计划题集',
    dataset_name: 'Planner 核心题集 v2.0',
    dataset_version: '2.0',
    module: 'planner',
    version: '1.0.0',
    case_count: 20,
    kb_id: '',
    evaluation_target: { id: 'planner', type: 'capability', version: 'legacy-planner-v1', assessment_kind: 'runtime' },
  }] as Awaited<ReturnType<typeof evaluationService.listSuites>>)
  const create = vi.spyOn(evaluationService, 'createV2Run').mockResolvedValue({
    run: {
      run_id: 'planner-v2-run-test',
      suite_version_id: suiteId,
      module: 'planner',
      job_status: 'running',
      total_cases: 20,
      completed_cases: 0,
      passed_cases: 0,
      evaluation_mode: 'planner_live',
    } as EvaluationV2Run,
    task: {},
    reused: false,
  })
  const { root, container, queryClient } = await mountRunsTab({ domain: 'planner' })
  try {
    await choose(container, '选择评测对象', 'planner')
    await choose(container, '选择评测集', dataId)
    await flushQueries()

    const mode = container.querySelector('[aria-label="Planner评测方式"]') as HTMLSelectElement
    expect(mode).not.toBeNull()
    expect(mode.value).toBe('offline')
    expect(container.querySelector('[aria-label="知识库标识"]')).toBeNull()
    expect(container.querySelector('[aria-label="SQL评测方式"]')).toBeNull()

    await choose(container, 'Planner评测方式', 'planner_live')
    expect(container.textContent).toContain('不会执行计划中的工具或业务动作')
    await clickText(container, '启动方案评测')
    expect(create).toHaveBeenCalledWith(expect.objectContaining({
      suite_version_id: suiteId,
      dataset_version_id: dataId,
      evaluation_target_id: 'planner',
      evaluation_mode: 'planner_live',
    }))
  } finally {
    await cleanup(root, container, queryClient)
  }
})

it('客服与旅游真实验收方式透传受控 live 模式', async () => {
  ;(globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true

  for (const item of [
    {
      module: 'cs',
      suiteId: '8604a82f-14e5-4c47-8c01-edbdf283ace2',
      datasetId: 'cs-dataset-live',
      datasetName: '客服只读 full_path 验收集',
      modeLabel: '客服评测方式',
      mode: 'cs_full_path_readonly',
      helper: '三道固定查询/拒答题',
    },
    {
      module: 'travel',
      suiteId: '9604a82f-14e5-4c47-8c01-edbdf283ace2',
      datasetId: 'travel-dataset-live',
      datasetName: '旅游规则图验收 · 2026-12-16',
      modeLabel: '旅游评测方式',
      mode: 'travel_live',
      helper: '真实腾讯/高德 POI 来源',
    },
  ]) {
    vi.spyOn(evaluationService, 'listV2Runs').mockResolvedValue([])
    vi.spyOn(evaluationService, 'listRuns').mockResolvedValue([])
    vi.spyOn(evaluationService, 'listSuites').mockResolvedValue([{
      suite_version_id: item.suiteId,
      dataset_version_id: item.datasetId,
      name: `${item.module} 隔离验收方案`,
      dataset_name: item.datasetName,
      dataset_version: '1.0.0',
      module: item.module,
      version: '1.0.0',
      case_count: item.module === 'cs' ? 3 : 2,
      kb_id: '',
      evaluation_target: {
        id: item.module,
        type: 'capability',
        version: `legacy-${item.module}-v1`,
        assessment_kind: 'runtime',
      },
    }] as Awaited<ReturnType<typeof evaluationService.listSuites>>)
    const create = vi.spyOn(evaluationService, 'createV2Run').mockResolvedValue({
      run: {
        run_id: `${item.module}-live-run`,
        suite_version_id: item.suiteId,
        module: item.module,
        job_status: 'running',
        total_cases: item.module === 'cs' ? 3 : 2,
        completed_cases: 0,
        passed_cases: 0,
        evaluation_mode: item.mode,
      } as EvaluationV2Run,
      task: {},
      reused: false,
    })

    const { root, container, queryClient } = await mountRunsTab({ domain: item.module })
    try {
      await choose(container, '选择评测对象', item.module)
      await choose(container, '选择评测集', item.datasetId)
      await flushQueries()
      await choose(container, item.modeLabel, item.mode)
      expect(container.textContent).toContain(item.helper)
      await clickText(container, '启动方案评测')
      expect(create).toHaveBeenCalledWith(expect.objectContaining({
        suite_version_id: item.suiteId,
        dataset_version_id: item.datasetId,
        evaluation_mode: item.mode,
      }))
    } finally {
      await cleanup(root, container, queryClient)
    }
  }
})

it('执行记录在首次读取期间不显示空态，空响应返回后才显示空态', async () => {
  (globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true
  let resolveV2!: (value: Awaited<ReturnType<typeof evaluationService.listV2Runs>>) => void
  let resolveLedger!: (value: Awaited<ReturnType<typeof evaluationService.listRuns>>) => void
  const v2 = vi.spyOn(evaluationService, 'listV2Runs').mockImplementation(() => new Promise(resolve => { resolveV2 = resolve }))
  const ledger = vi.spyOn(evaluationService, 'listRuns').mockImplementation(() => new Promise(resolve => { resolveLedger = resolve }))
  const { promptsService } = await import('@/api/prompts')
  let resolveReleases!: (value: Awaited<ReturnType<typeof promptsService.listAllReleases>>) => void
  const releases = vi.spyOn(promptsService, 'listAllReleases').mockImplementation(() => new Promise(resolve => { resolveReleases = resolve }))
  const container = document.createElement('div')
  document.body.appendChild(container)
  const root = createRoot(container)
  const queryClient = createTestQueryClient()
  await act(async () => { root.render(<QueryClientProvider client={queryClient}><RunsTab /></QueryClientProvider>) })
  try {
    await clickText(container, '执行记录')
    await act(async () => { await Promise.resolve() })
    expect(container.textContent).toContain('正在读取测评记录')
    expect(container.textContent).not.toContain('还没有测评记录')

    await act(async () => {
      resolveV2([])
      resolveLedger([])
      resolveReleases([] as never)
    })
    await flushQueries()
    expect(container.textContent).toContain('还没有测评记录')
  } finally {
    await cleanup(root, container, queryClient)
    v2.mockRestore()
    ledger.mockRestore()
    releases.mockRestore()
  }
})

it('SQL Prompt 展示自动推导口径与锁定文案，提交 offline + 发起原因进审计', async () => {
  (globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true
  vi.spyOn(evaluationService, 'listV2Runs').mockResolvedValue([])
  vi.spyOn(evaluationService, 'listRuns').mockResolvedValue([])
  vi.spyOn(evaluationService, 'listSuites').mockResolvedValue([] as unknown as Awaited<ReturnType<typeof evaluationService.listSuites>>)
  const { promptsService } = await import('@/api/prompts')
  vi.spyOn(promptsService, 'list').mockResolvedValue([
    { key: 'sql.generator', name: 'SQL 生成 Prompt', active_version: 3, latest_version_number: 5 },
    { key: 'rag.qa', name: 'RAG 问答 Prompt', active_version: 1, latest_version_number: 1 },
  ] as Awaited<ReturnType<typeof promptsService.list>>)
  const create = vi.spyOn(promptsService, 'createRelease').mockResolvedValue({
    release_id: 'rel-new-1234567890', status: 'pending',
  } as Awaited<ReturnType<typeof promptsService.createRelease>>)
  const { root, container, queryClient } = await mountRunsTab()
  try {
    const keySelect = container.querySelector('[aria-label="发布评测 Prompt"]') as HTMLSelectElement
    const selectSetter = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value')!.set!
    // RAG：四选评测方式真实生效
    await act(async () => { selectSetter.call(keySelect, 'rag.qa'); keySelect.dispatchEvent(new Event('change', { bubbles: true })) })
    expect(container.querySelector('[aria-label="发布评测方式"]')).not.toBeNull()
    // SQL：方式锁定 + 确认单摘要条
    await act(async () => { selectSetter.call(keySelect, 'sql.generator'); keySelect.dispatchEvent(new Event('change', { bubbles: true })) })
    expect(container.querySelector('[aria-label="发布评测方式"]')).toBeNull()
    expect(container.textContent).toContain('SQL 走 canonical 双跑对比门')
    expect(Array.from(keySelect.options).find(option => option.value === 'sql.generator')?.textContent).toContain('现网 v3 · 最新保存 v5')
    const brief = container.querySelector('[aria-label="自动推导口径"]')
    expect(brief).not.toBeNull()
    expect(brief!.textContent).toContain('对比基线：现网 v3')
    expect(brief!.textContent).toContain('sql_canonical')
    const versionInput = container.querySelector('[aria-label="发布评测候选版本"]') as HTMLInputElement
    const inputSetter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
    await act(async () => { inputSetter.call(versionInput, '6'); versionInput.dispatchEvent(new Event('input', { bubbles: true })) })
    const noteInput = container.querySelector('[aria-label="发起原因（可选）"]') as HTMLInputElement
    await act(async () => { inputSetter.call(noteInput, '修复退款率口径回归'); noteInput.dispatchEvent(new Event('input', { bubbles: true })) })
    await clickText(container, '开始评测')
    expect(create).toHaveBeenCalledWith('sql.generator', 6, expect.objectContaining({
      executor: 'local', evaluation_mode: 'offline', suite: 'sql_canonical',
      dataset_version: expect.objectContaining({ note: '修复退款率口径回归' }),
    }))
    // 提交成功自动切执行记录（引导项）
    await flushQueries()
    expect((container.querySelectorAll('button[role="tab"]')[1] as HTMLButtonElement).getAttribute('aria-selected')).toBe('true')
  } finally {
    await cleanup(root, container, queryClient)
  }
})

it('domain 过滤：SQL 域只显示 sql.* Prompt，全部域按域分组渲染', async () => {
  (globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true
  vi.spyOn(evaluationService, 'listV2Runs').mockResolvedValue([])
  vi.spyOn(evaluationService, 'listRuns').mockResolvedValue([])
  vi.spyOn(evaluationService, 'listSuites').mockResolvedValue([] as unknown as Awaited<ReturnType<typeof evaluationService.listSuites>>)
  const { promptsService } = await import('@/api/prompts')
  vi.spyOn(promptsService, 'list').mockResolvedValue([
    { key: 'sql.generator', name: 'SQL 生成 Prompt' },
    { key: 'rag.qa', name: 'RAG 问答 Prompt' },
    { key: 'router.llm', name: 'LLM 路由 Prompt' },
  ] as Awaited<ReturnType<typeof promptsService.list>>)
  const { root, container, queryClient } = await mountRunsTab({ domain: 'sql' })
  try {
    const keySelect = container.querySelector('[aria-label="发布评测 Prompt"]') as HTMLSelectElement
    const values = Array.from(keySelect.querySelectorAll('option')).map(option => option.value)
    expect(values).toContain('sql.generator')
    expect(values).not.toContain('rag.qa')
    expect(values).not.toContain('router.llm')
  } finally {
    await cleanup(root, container, queryClient)
  }
})

it('Prompt 发布评测切换业务域时清空旧选择，并阻止零版本启动', async () => {
  (globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true
  vi.spyOn(evaluationService, 'listV2Runs').mockResolvedValue([])
  vi.spyOn(evaluationService, 'listRuns').mockResolvedValue([])
  vi.spyOn(evaluationService, 'listSuites').mockResolvedValue([] as unknown as Awaited<ReturnType<typeof evaluationService.listSuites>>)
  const { promptsService } = await import('@/api/prompts')
  vi.spyOn(promptsService, 'list').mockResolvedValue([
    { key: 'sql.generator', name: 'SQL 生成 Prompt', latest_version_number: 3 },
    { key: 'rag.qa', name: 'RAG 问答 Prompt', latest_version_number: 1 },
  ] as Awaited<ReturnType<typeof promptsService.list>>)
  const create = vi.spyOn(promptsService, 'createRelease')
  const { root, container, queryClient } = await mountRunsTab({ domain: 'sql' })
  try {
    const keySelect = container.querySelector('[aria-label="发布评测 Prompt"]') as HTMLSelectElement
    const selectSetter = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value')!.set!
    await act(async () => { selectSetter.call(keySelect, 'sql.generator'); keySelect.dispatchEvent(new Event('change', { bubbles: true })) })
    const versionInput = container.querySelector('[aria-label="发布评测候选版本"]') as HTMLInputElement
    const inputSetter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
    await act(async () => { inputSetter.call(versionInput, '4'); versionInput.dispatchEvent(new Event('input', { bubbles: true })) })
    expect(container.querySelector('[aria-label="自动推导口径"]')?.textContent).toContain('sql_canonical')
    expect((Array.from(container.querySelectorAll('button')).find(button => button.textContent?.includes('开始评测')) as HTMLButtonElement).disabled).toBe(false)

    await act(async () => { inputSetter.call(versionInput, '0'); versionInput.dispatchEvent(new Event('input', { bubbles: true })) })
    expect((Array.from(container.querySelectorAll('button')).find(button => button.textContent?.includes('开始评测')) as HTMLButtonElement).disabled).toBe(true)
    expect(create).not.toHaveBeenCalled()

    await act(async () => {
      root.render(<QueryClientProvider client={queryClient}><RunsTab domain="rag" /></QueryClientProvider>)
    })
    await flushQueries()
    expect((container.querySelector('[aria-label="发布评测 Prompt"]') as HTMLSelectElement).value).toBe('')
    expect((container.querySelector('[aria-label="发布评测候选版本"]') as HTMLInputElement).value).toBe('')
    expect(container.querySelector('[aria-label="自动推导口径"]')).toBeNull()
    expect((Array.from(container.querySelectorAll('button')).find(button => button.textContent?.includes('开始评测')) as HTMLButtonElement).disabled).toBe(true)
    expect(container.querySelector('[aria-label="发布评测方式"]')).toBeNull()
    expect(create).not.toHaveBeenCalled()
  } finally {
    await cleanup(root, container, queryClient)
  }
})

it('执行记录统一列表：三来源混排按时间倒序 + 来源徽标', async () => {
  (globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true
  const v2Run = {
    run_id: 'run-v2-1', suite_version_id: 'suite-1', suite_name: '客服基线', suite_key: 'cs-baseline', suite_version: '2',
    job_status: 'completed', total_cases: 4, completed_cases: 4, passed_cases: 2, evaluation_mode: 'offline',
    module: 'cs', prompt_versions: {}, created_by: 'user:3', created_at: '2026-11-22T08:00:00Z', finished_at: '2026-11-22T08:01:00Z',
  } as Awaited<ReturnType<typeof evaluationService.listV2Runs>>[number]
  vi.spyOn(evaluationService, 'listV2Runs').mockResolvedValue([v2Run])
  vi.spyOn(evaluationService, 'listRuns').mockResolvedValue([
    { run_id: '2026-11-22T04-00', module: 'sql', pass_rate: 0.4, case_count: 15, status: 'completed', timestamp: '2026-11-22T12:05:00Z', trigger: 'manual' },
    { run_id: '2026-11-22T07-11', module: 'rag', pass_rate: 0.0, case_count: 8, status: 'completed', timestamp: '2026-11-22T15:13:00Z', trigger: 'prompt_publish' },
  ] as Awaited<ReturnType<typeof evaluationService.listRuns>>)
  const { promptsService } = await import('@/api/prompts')
  vi.spyOn(promptsService, 'listAllReleases').mockResolvedValue([
    {
      release_id: 'rel-b4677e33', prompt_key: 'sql.generator', version: 4,
      target_env: 'production', status: 'passed', eval_suite: 'sql_canonical',
      executor: 'local', dataset_provenance: {}, metrics: { candidate_pass_rate: 0.533, current_pass_rate: 0.4 },
      failure_reason: '', approved_by: 'user:3', published_by: '',
      created_at: '2026-11-22T13:47:00Z',
    },
    {
      release_id: 'rel-rag-run', prompt_key: 'rag.qa', version: 2,
      target_env: 'production', status: 'running', eval_suite: 'desktop_upload_smoke',
      executor: 'local', dataset_provenance: {}, metrics: {},
      failure_reason: '', approved_by: 'user:3', published_by: '',
      created_at: '2026-11-22T15:11:00Z',
    },
  ] as never)
  const { root, container, queryClient } = await mountRunsTab()
  try {
    await clickText(container, '执行记录')
    await flushQueries()
    // 三来源徽标全部出现
    expect(container.textContent).toContain('发布评测')
    expect(container.textContent).toContain('CLI 台账')
    expect(container.textContent).toContain('V2 运行')
    // 时间倒序：15:11 的 rag.qa release 排在 13:47 的 sql release 之前
    const body = container.querySelector('tbody')
    const rowTexts = Array.from(body?.querySelectorAll('tr') ?? []).map(tr => tr.textContent || '')
    const ragIdx = rowTexts.findIndex(t => t.includes('rag.qa') && t.includes('desktop_upload_smoke'))
    const sqlIdx = rowTexts.findIndex(t => t.includes('sql.generator') && t.includes('sql_canonical'))
    expect(ragIdx).toBeGreaterThanOrEqual(0)
    expect(sqlIdx).toBeGreaterThan(ragIdx)
  } finally {
    await cleanup(root, container, queryClient)
  }
})

it('SQL 域过滤：执行记录只显示 sql.* 行', async () => {
  (globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true
  vi.spyOn(evaluationService, 'listV2Runs').mockResolvedValue([])
  vi.spyOn(evaluationService, 'listRuns').mockResolvedValue([
    { run_id: '2026-11-22T04-00', module: 'sql', pass_rate: 0.4, case_count: 15, status: 'completed', timestamp: '2026-11-22T12:05:00Z', trigger: 'manual' },
    { run_id: '2026-11-22T07-11', module: 'rag', pass_rate: 0.0, case_count: 8, status: 'completed', timestamp: '2026-11-22T15:13:00Z', trigger: 'prompt_publish' },
  ] as Awaited<ReturnType<typeof evaluationService.listRuns>>)
  const { promptsService } = await import('@/api/prompts')
  vi.spyOn(promptsService, 'listAllReleases').mockResolvedValue([
    {
      release_id: 'rel-b4677e33', prompt_key: 'sql.generator', version: 4,
      target_env: 'production', status: 'passed', eval_suite: 'sql_canonical',
      executor: 'local', dataset_provenance: {}, metrics: { candidate_pass_rate: 0.533, current_pass_rate: 0.4 },
      failure_reason: '', approved_by: 'user:3', published_by: '',
      created_at: '2026-11-22T13:47:00Z',
    },
    {
      release_id: 'rel-rag-run', prompt_key: 'rag.qa', version: 2,
      target_env: 'production', status: 'running', eval_suite: 'desktop_upload_smoke',
      executor: 'local', dataset_provenance: {}, metrics: {},
      failure_reason: '', approved_by: 'user:3', published_by: '',
      created_at: '2026-11-22T15:11:00Z',
    },
  ] as never)
  const { root, container, queryClient } = await mountRunsTab({ domain: 'sql' })
  try {
    await clickText(container, '执行记录')
    await flushQueries()
    // sql release 与 sql 台账行可见；rag 来源行被域过滤排除
    expect(container.textContent).toContain('sql.generator')
    expect(container.textContent).toContain('sql_canonical')
    expect(container.textContent).toContain('40.0% · 15 题')
    expect(container.textContent).not.toContain('rag.qa')
    expect(container.textContent).not.toContain('0.0% · 8 题')
  } finally {
    await cleanup(root, container, queryClient)
  }
})

it('门禁详情行内展开人类可读，失败徽标提示原因', async () => {
  (globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true
  vi.spyOn(evaluationService, 'listV2Runs').mockResolvedValue([])
  vi.spyOn(evaluationService, 'listRuns').mockResolvedValue([])
  const { promptsService } = await import('@/api/prompts')
  vi.spyOn(promptsService, 'listAllReleases').mockResolvedValue([
    {
      release_id: 'rel-cbc7e63de348', prompt_key: 'sql.generator', version: 2,
      target_env: 'production', status: 'passed', eval_suite: 'sql_canonical_r3',
      executor: 'local', dataset_provenance: {}, metrics: {
        candidate_pass_rate: 0.4, current_pass_rate: 0.4,
        gate: {
          tier_pass: true, sample_pass: true, tier_gate_mode: 'display_only',
          ragas_applicable: false, absolute_floor_pass: true,
          candidate_regression: { threshold: 0.05, regression_pass: true, current_pass_rate: 0.4, candidate_pass_rate: 0.4 },
          candidate_regression_pass: true, blocked_rules: [],
        },
      },
      failure_reason: '', approved_by: 'user:3', published_by: '',
      created_at: '2026-11-22T03:16:00Z',
    },
    {
      release_id: 'rel-local-fail', prompt_key: 'sql.generator', version: 3,
      target_env: 'production', status: 'failed', eval_suite: 'sql_canonical',
      executor: 'local', dataset_provenance: {}, metrics: {},
      failure_reason: '评测执行超时：canonical 双跑 worker 丢失',
      approved_by: '', published_by: '',
      created_at: '2026-11-22T10:07:00Z',
    },
  ] as never)
  const { root, container, queryClient } = await mountRunsTab()
  try {
    await clickText(container, '执行记录')
    await flushQueries()
    // 精确点 sql_canonical_r3 行（有 gate 数据的那条）的门禁详情
    const gateBtn = Array.from(container.querySelectorAll('tr'))
      .find(tr => tr.textContent?.includes('sql_canonical_r3'))
      ?.querySelector('button')
    expect(gateBtn).not.toBeNull()
    await act(async () => { gateBtn!.click() })
    expect(container.textContent).toContain('不适用（未接入 RAGAS）')
    expect(container.textContent).toContain('候选 40.0% vs 现网 40.0%')
    expect(container.textContent).toContain('回归通过')
    expect(container.textContent).toContain('tier_gate_mode: display_only')
    expect(container.textContent).not.toContain('"display_only"')
    expect(container.textContent).not.toContain('[object Object]')
    // 失败行 title 提示失败原因
    expect(container.querySelector('span[title*="评测执行超时"]')).not.toBeNull()
  } finally {
    await cleanup(root, container, queryClient)
  }
})

it('CLI 台账行点逐题打开右侧抽屉，可关闭返回列表', async () => {
  (globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true
  vi.spyOn(evaluationService, 'listV2Runs').mockResolvedValue([])
  vi.spyOn(evaluationService, 'listRuns').mockResolvedValue([
    { run_id: '2026-11-22T04-00', module: 'sql', pass_rate: 0.4, case_count: 15, status: 'completed', timestamp: '2026-11-22T12:05:00Z', trigger: 'manual' },
  ] as Awaited<ReturnType<typeof evaluationService.listRuns>>)
  vi.spyOn(evaluationService, 'getRun').mockResolvedValue({
    run_id: '2026-11-22T04-00',
    report: {
      timestamp: '2026-11-22T12:05:00Z', module: 'sql', mode: 'live', smoke: false, tier: 'default',
      summaries: [{ module: 'sql', total: 15, passed: 6, failed: 9, errors: 0, skipped: 0, pass_rate: 0.4, metrics: {} }],
      results: [
        { case_id: 'SC-001', module: 'sql', status: 'fail', expected: { gold_sql: 'SELECT 1' }, actual: { sql: 'SELECT 2' }, metrics: { execution_match: 0 }, duration_ms: 100, error_msg: '生成 SQL 结果集与 gold_sql 不一致', error_stage: null },
        { case_id: 'SC-004', module: 'sql', status: 'pass', expected: {}, actual: {}, metrics: {}, duration_ms: 50, error_msg: null, error_stage: null },
      ],
      tier_summaries: [],
      metadata: {},
      prompt_versions: {},
    },
    meta: {},
    run_status: { status: 'completed' },
  } as Awaited<ReturnType<typeof evaluationService.getRun>>)
  const { root, container, queryClient } = await mountRunsTab()
  try {
    await clickText(container, '执行记录')
    await flushQueries()
    await clickText(container, '逐题')
    await flushQueries()
    const drawer = container.querySelector('[role="dialog"]')
    expect(drawer).not.toBeNull()
    expect(drawer?.textContent).toContain('评测详情')
    expect(drawer?.textContent).toContain('SC-001')
    expect(drawer?.textContent).toContain('6/15 通过')
    // 点击抽屉遮罩关闭（天然返回列表）
    const overlay = Array.from(container.querySelectorAll('button')).find(b => b.getAttribute('aria-label') === '关闭详情抽屉')
    expect(overlay).not.toBeNull()
    await act(async () => { overlay!.click() })
    expect(container.querySelector('[role="dialog"]')).toBeNull()
    expect(container.textContent).toContain('执行记录')
  } finally {
    await cleanup(root, container, queryClient)
  }
})

it('展示线上采样与 Gate 裁决，并提交最新 PASS 的 Gate 审批', async () => {
  (globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true
  const run = {
    run_id: 'run-online-1', suite_version_id: 'suite-1', suite_name: '线上评测', suite_key: 'online-suite', suite_version: '1',
    job_status: 'completed', source: 'online', gate_verdict: 'PASS', gate_reason: [{ metric: 'pass_rate', value: 1 }],
    total_cases: 1, completed_cases: 1, passed_cases: 1, evaluation_mode: 'offline', cost_amount: 0,
    started_at: null, finished_at: null, created_at: '2026-11-22T09:00:00Z',
  } as Awaited<ReturnType<typeof evaluationService.listV2Runs>>[number]
  vi.spyOn(evaluationService, 'listV2Runs').mockResolvedValue([run])
  vi.spyOn(evaluationService, 'listRuns').mockResolvedValue([])
  vi.spyOn(evaluationService, 'getV2Gate').mockResolvedValue({
    run_id: run.run_id, job_status: 'completed', verdict: 'PASS', reasons: [],
    decisions: [{ decision_id: 'gate-decision-1', run_id: run.run_id, policy_hash: 'hash', verdict: 'PASS', reasons_json: [], decided_by: 'admin', decided_at: '2026-11-05T00:00:00Z' }],
    approvals: [],
  })
  const createApproval = vi.spyOn(evaluationService, 'createV2GateApproval').mockResolvedValue({
    approval_id: 'approval-1', run_id: run.run_id, gate_decision_id: 'gate-decision-1', decision: 'approved',
    release_reference: 'release/2026.11', rationale: '通过门禁并完成发布核验', decided_by: 'admin', decided_at: '2026-11-05T00:00:00Z',
  })
  const { root, container, queryClient } = await mountRunsTab()
  try {
    await clickText(container, '执行记录')
    await flushQueries()
    expect(container.textContent).toContain('线上采样')
    const row = Array.from(container.querySelectorAll('tr')).find(tr => tr.textContent?.includes('线上评测'))
    expect(Array.from(row?.querySelectorAll('td') ?? [], cell => cell.textContent?.trim())).toEqual(expect.arrayContaining(['执行完成', '达标']))
    await clickText(container, 'Gate 审批')
    expect(evaluationService.getV2Gate).toHaveBeenCalledWith(run.run_id)

    const reference = container.querySelector('[aria-label="Gate 发布引用"]') as HTMLInputElement
    const rationale = container.querySelector('[aria-label="Gate 审批理由"]') as HTMLTextAreaElement
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(reference, 'release/2026.11')
      reference.dispatchEvent(new Event('input', { bubbles: true }))
      Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!.call(rationale, '通过门禁并完成发布核验')
      rationale.dispatchEvent(new Event('input', { bubbles: true }))
    })
    const submit = Array.from(container.querySelectorAll('button')).find(button => button.textContent?.trim() === '提交 Gate 审批')
    expect(submit).toBeDefined()
    await act(async () => { submit!.click() })
    expect(createApproval).toHaveBeenCalledWith(run.run_id, expect.objectContaining({
      gate_decision_id: 'gate-decision-1', decision: 'approved', release_reference: 'release/2026.11', rationale: '通过门禁并完成发布核验',
    }))
    expect(container.textContent).toContain('Gate 发布意见已记录：批准')
  } finally {
    await cleanup(root, container, queryClient)
  }
})

it('运行记录进入 V2 详情页，单条用例查看打开可关闭的右侧抽屉', async () => {
  (globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true
  const run = {
    run_id: 'run-detail-1', suite_version_id: 'suite-1', suite_name: '客服基线', suite_key: 'cs-baseline', suite_version: '2',
    job_status: 'completed', total_cases: 1, completed_cases: 1, passed_cases: 0, evaluation_mode: null,
    snapshot_json: { evaluation_mode: 'semantic' },
    cost_amount: '0.01', cost_currency: 'USD', started_at: '2026-11-12T01:00:00Z', finished_at: '2026-11-12T01:00:03Z',
    created_at: '2026-11-12T01:00:00Z', module: 'cs', prompt_versions: {},
  } as Awaited<ReturnType<typeof evaluationService.listV2Runs>>[number]
  vi.spyOn(evaluationService, 'listV2Runs').mockResolvedValue([run])
  vi.spyOn(evaluationService, 'listRuns').mockResolvedValue([])
  vi.spyOn(evaluationService, 'getV2Run').mockResolvedValue({ run, fingerprint: { runner: 'eval-v2', generation_model: 'doubao' } })
  vi.spyOn(evaluationService, 'listV2RunResults').mockResolvedValue([{
    result_id: 'result-1', case_id: 'case-1', case_revision: 3, status: 'fail', scores: { overall: 0.4 }, failure_stage: 'answer_quality', latency_ms: 230,
  }])
  vi.spyOn(evaluationService, 'getV2RunCaseDetail').mockResolvedValue({
    run_id: run.run_id, case_id: 'case-1', case_revision: 3,
    result: {
      status: 'fail',
      expected: { query: '退款多久到账？', reference_answer: '3–7 个工作日', evidence: [{ doc_id: 'refund-policy', quote: '退款处理需要 3–7 个工作日。' }] },
      actual: {
        generated_answer: '两个工作日',
        pipeline: { query_type: 'multi_hop_specific' },
        details: [{ title: '退款规则', source: 'refund-policy.md', snippet: '退款处理需要 3–7 个工作日。', rerank_score: 0.91 }],
      },
      metrics: { answer_quality: 0.4, 'recall@5': 0.5, multi_hop_success: 0.5 },
      duration_ms: 230,
    },
    trace_id: 'trace-case-1', latency_ms: 230, cost_amount: '0.01', cost_currency: 'USD', cost_status: 'available',
  })

  const { root, container, queryClient } = await mountRunsTab()
  try {
    await clickText(container, '执行记录')
    await flushQueries()
    const openRun = Array.from(container.querySelectorAll('button')).find(button => button.textContent?.trim() === '运行详情')
    expect(openRun).toBeDefined()
    await act(async () => { openRun!.click() })
    await flushQueries()
    expect(container.textContent).toContain('运行环境指纹')
    expect(container.textContent).toContain('运行方式在线自研')
    const openCase = Array.from(container.querySelectorAll('button')).find(button => button.textContent?.trim() === '查看')
    expect(openCase).toBeDefined()
    await act(async () => { openCase!.click() })
    await flushQueries()
    const drawer = container.querySelector('[role="dialog"]')
    expect(drawer).not.toBeNull()
    expect(drawer?.textContent).toContain('退款多久到账？')
    expect(drawer?.textContent).toContain('两个工作日')
    expect(drawer?.textContent).toContain('RAG 题型：多跳具体')
    expect(drawer?.textContent).toContain('退款处理需要 3–7 个工作日。')
    expect(drawer?.textContent).toContain('检索结果与命中证据')
    expect(drawer?.textContent).toContain('检索质量评分')
    expect(drawer?.textContent).toContain('答案质量评分')
    expect(drawer?.textContent).toContain('answer_quality')
    expect(drawer?.textContent).toContain('recall@5')
    expect(drawer?.textContent).toContain('multi_hop_success')
    expect(drawer?.textContent).toContain('0.5000')
    expect(drawer?.textContent).toContain('标准证据')
    expect(drawer?.textContent).toContain('trace-case-1')

    const close = Array.from(container.querySelectorAll('button')).find(button => button.getAttribute('aria-label') === '关闭用例详情')
    await act(async () => { close!.click() })
    expect(drawer?.parentElement?.getAttribute('aria-hidden')).toBe('true')
  } finally {
    await cleanup(root, container, queryClient)
  }
})

it('运行历史按后端原因区分超时，质量裁决保持未判定', async () => {
  (globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true
  const timedOutRun = {
    run_id: 'run-timeout-1', suite_version_id: 'suite-timeout', suite_name: 'RAG 超时评测',
    suite_key: 'rag-timeout', suite_version: '1', job_status: 'failed', gate_verdict: 'INVALID',
    invalid_reason: 'timeout', total_cases: 2, completed_cases: 1, passed_cases: 1,
    evaluation_mode: 'offline', module: 'rag', prompt_versions: {}, created_by: 'user:3',
    created_at: '2026-12-08T08:00:00Z', finished_at: '2026-12-08T08:01:00Z',
  } as Awaited<ReturnType<typeof evaluationService.listV2Runs>>[number]
  vi.spyOn(evaluationService, 'listV2Runs').mockResolvedValue([timedOutRun])
  vi.spyOn(evaluationService, 'listRuns').mockResolvedValue([])
  const { root, container, queryClient } = await mountRunsTab()
  try {
    await clickText(container, '执行记录')
    await flushQueries()
    const row = Array.from(container.querySelectorAll('tbody tr'))
      .find(item => item.textContent?.includes('RAG 超时评测'))
    expect(row?.textContent).toContain('执行超时')
    expect(row?.textContent).toContain('尚未判定')
    expect(row?.textContent).not.toContain('不达标')
    expect(row?.textContent).toContain('已记录 1/2')
  } finally {
    await cleanup(root, container, queryClient)
  }
})

it('逐题报告缺失时给出明确提示并隐藏无效重试', async () => {
  (globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true
  const apiMessage = '该运行的逐题报告文件未找到，无法查看完整回答和证据。请重新运行评测生成新报告。'
  const safeMessage = '没有找到该用例可查看的已保存详情，请返回运行详情核对。'
  vi.spyOn(evaluationService, 'getV2RunCaseDetail').mockRejectedValue(new ApiError(apiMessage, 404))

  const container = document.createElement('div')
  document.body.appendChild(container)
  const root = createRoot(container)
  const queryClient = createTestQueryClient()
  try {
    await act(async () => {
      root.render(<QueryClientProvider client={queryClient}>
        <EvaluationV2RunCaseDetailButton runId="run-missing-artifact" caseId="case-1" />
      </QueryClientProvider>)
    })
    const open = Array.from(container.querySelectorAll('button')).find(button => button.textContent?.trim() === '查看')
    await act(async () => { open!.click() })
    await flushQueries()

    const alertMessage = container.querySelector('[role="alert"]')?.textContent || ''
    expect(alertMessage).toContain(safeMessage)
    expect(alertMessage).not.toContain(apiMessage)
    expect(Array.from(container.querySelectorAll('button')).some(button => button.textContent?.includes('重新读取'))).toBe(false)
  } finally {
    await cleanup(root, container, queryClient)
  }
})

// ── 批次 6c：台账去重 + 发布评测对比入口 ───────────────

const RELEASE_WITH_RUN = {
  release_id: 'rel-a', prompt_key: 'sql.generator', version: 4,
  target_env: 'production', status: 'passed', eval_suite: 'sql_canonical',
  executor: 'local', dataset_provenance: {}, metrics: {},
  failure_reason: '', approved_by: 'user:3', published_by: '',
  created_at: '2026-11-22T13:47:00Z', eval_run_id: 'run-a',
}

it('台账去重：prompt_publish 触发的台账默认隐藏，开关可显示全部', async () => {
  ;(globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true
  vi.spyOn(evaluationService, 'listV2Runs').mockResolvedValue([])
  vi.spyOn(evaluationService, 'listRuns').mockResolvedValue([
    { run_id: '2026-11-22T04-00', module: 'sql', pass_rate: 0.4, case_count: 15, status: 'completed', timestamp: '2026-11-22T12:05:00Z', trigger: 'manual' },
    { run_id: '2026-11-22T07-11', module: 'sql', pass_rate: 0.4, case_count: 15, status: 'completed', timestamp: '2026-11-22T12:03:00Z', trigger: 'prompt_publish' },
  ] as Awaited<ReturnType<typeof evaluationService.listRuns>>)
  const { promptsService } = await import('@/api/prompts')
  vi.spyOn(promptsService, 'listAllReleases').mockResolvedValue([])
  const { root, container, queryClient } = await mountRunsTab()
  try {
    await clickText(container, '执行记录')
    await flushQueries()
    // 默认：manual 行保留（发起方=manual），prompt_publish 行隐藏（与发布评测来源重复）
    expect(container.textContent).toContain('manual')
    expect(container.textContent).not.toContain('prompt_publish')
    // 勾选「显示全部台账」后两条都出现
    const checkbox = Array.from(container.querySelectorAll('input[type=checkbox]')).find(box => box.closest('label')?.textContent?.includes('显示全部台账')) as HTMLInputElement
    expect(checkbox).toBeTruthy()
    await act(async () => { checkbox.click() })
    expect(container.textContent).toContain('prompt_publish')
  } finally {
    await cleanup(root, container, queryClient)
  }
})

it('发布评测行在同 prompt_key 有两条可选记录时出现「对比」入口', async () => {
  ;(globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true
  vi.spyOn(evaluationService, 'listV2Runs').mockResolvedValue([])
  vi.spyOn(evaluationService, 'listRuns').mockResolvedValue([])
  const { promptsService } = await import('@/api/prompts')
  vi.spyOn(promptsService, 'listAllReleases').mockResolvedValue([
    RELEASE_WITH_RUN,
    { ...RELEASE_WITH_RUN, release_id: 'rel-b', eval_run_id: 'run-b', version: 3 },
    // 另一个 prompt_key 只有单条：不出现对比按钮
    { ...RELEASE_WITH_RUN, release_id: 'rel-solo', prompt_key: 'rag.qa', eval_run_id: 'run-solo', version: 2 },
  ] as never)
  const { root, container, queryClient } = await mountRunsTab()
  try {
    await clickText(container, '执行记录')
    await flushQueries()
    // 同 key 两条记录（rel-a/rel-b）各带一个"对比"入口；rag.qa 单条记录无入口
    const compareButtons = Array.from(container.querySelectorAll('button')).filter(button => button.textContent?.trim() === '对比')
    expect(compareButtons).toHaveLength(2)
    await clickText(container, '对比')
    await flushQueries()
    const drawer = container.querySelector('[role="dialog"]')
    expect(drawer).not.toBeNull()
    expect(drawer?.textContent).toContain('发布评测对比')
  } finally {
    await cleanup(root, container, queryClient)
  }
})

it('发起评测表单挂载 RAG 五维黄金指标与联合 Ragas 可选评测配置', async () => {
  ;(globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true
  const { promptsService } = await import('@/api/prompts')
  vi.spyOn(promptsService, 'list').mockResolvedValue([
    { key: 'rag.qa', name: 'RAG 问答 Prompt', latest_version_number: 1 },
  ] as Awaited<ReturnType<typeof promptsService.list>>)
  const { root, container, queryClient } = await mountRunsTab({
    promptPrefill: { key: 'rag.qa', version: '2' },
    domain: 'rag',
  })
  try {
    expect(container.textContent).toContain('评测指标与评估套件')
    expect(container.textContent).toContain('RAG 五维核心黄金量化指标')
    expect(container.textContent).toContain('联合 Ragas 深度评测套件')
  } finally {
    await cleanup(root, container, queryClient)
  }
})

it('支持选择评测方案套件并一键发起 V2 综合评测运行', async () => {
  ;(globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true
  vi.spyOn(evaluationService, 'listV2Runs').mockResolvedValue([])
  vi.spyOn(evaluationService, 'listRuns').mockResolvedValue([])
  vi.spyOn(evaluationService, 'listSuites').mockResolvedValue([
    {
      name: 'Legacy test suite',
      version: '1.0.0',
      module: 'rag',
    } as unknown as Awaited<ReturnType<typeof evaluationService.listSuites>>[number],
    {
      suite_id: 'suite-smoke',
      suite_version_id: '7604a82f-14e5-4c47-8c01-edbdf283ace2',
      name: '链路冒烟方案',
      version: '1',
      module: 'rag',
      case_count: 5,
      kb_id: 'rag_eval_kb',
      dataset_version: 'ds-v1',
      thresholds: { pass_rate: 0.9 },
    } as unknown as Awaited<ReturnType<typeof evaluationService.listSuites>>[number],
  ])
  const createV2 = vi.spyOn(evaluationService, 'createV2Run').mockResolvedValue({
    run: {
      run_id: 'v2-run-test-id-12345678',
      suite_version_id: '7604a82f-14e5-4c47-8c01-edbdf283ace2',
      module: 'rag',
      job_status: 'running',
      total_cases: 5,
      completed_cases: 0,
      passed_cases: 0,
      evaluation_mode: 'offline',
      prompt_versions: {},
      created_by: 'super_admin',
      created_at: '2026-11-27T10:00:00Z',
    } as EvaluationV2Run,
    task: {},
    reused: false,
  })

  const { root, container, queryClient } = await mountRunsTab({
    suiteVersionPrefill: '7604a82f-14e5-4c47-8c01-edbdf283ace2',
  })
  try {
    const suiteSelect = container.querySelector('[aria-label="选择评测方案"]') as HTMLSelectElement
    expect(suiteSelect).not.toBeNull()
    expect(suiteSelect.textContent).not.toContain('Legacy test suite')
    expect(suiteSelect.value).toBe('7604a82f-14e5-4c47-8c01-edbdf283ace2')

    const kbInput = container.querySelector('[aria-label="知识库标识"]') as HTMLInputElement
    expect(kbInput).not.toBeNull()
    expect(kbInput.value).toBe('rag_eval_kb')

    await clickText(container, '启动方案评测')
    expect(createV2).toHaveBeenCalledWith(
      expect.objectContaining({
        suite_version_id: '7604a82f-14e5-4c47-8c01-edbdf283ace2',
        kb_id: 'rag_eval_kb',
        evaluation_mode: 'offline',
      })
    )

    await flushQueries()
    // 发起成功自动切执行记录
    expect((container.querySelectorAll('button[role="tab"]')[1] as HTMLButtonElement).getAttribute('aria-selected')).toBe('true')
  } finally {
    await cleanup(root, container, queryClient)
  }
})


function choose(container: HTMLElement, label: string, value: string) {
  const control = container.querySelector<HTMLSelectElement>('[aria-label="' + label + '"]')!
  return act(async () => {
    control.value = value
    control.dispatchEvent(new Event('change', { bubbles: true }))
  })
}

it('RAG 发起前摘要明确提示方案未绑定知识库', async () => {
  const rag = { id: 'rag', type: 'capability', version: 'rag-v2', assessment_kind: 'runtime' } as const
  const suiteId = '7604a82f-14e5-4c47-8c01-edbdf283ace2'
  const dataId = '6604a82f-14e5-4c47-8c01-edbdf283ace2'
  vi.spyOn(evaluationService, 'listSuites').mockResolvedValue([{
    suite_version_id: suiteId,
    dataset_version_id: dataId,
    name: '合成 RAG 方案',
    dataset_name: '合成 RAG 题集',
    dataset_version: '1.0.0',
    module: 'rag',
    version: '1',
    case_count: 1,
    kb_id: '',
    evaluation_target: rag,
  }] as Awaited<ReturnType<typeof evaluationService.listSuites>>)
  vi.spyOn(evaluationService, 'listV2Runs').mockResolvedValue([])
  vi.spyOn(evaluationService, 'listRuns').mockResolvedValue([])
  const create = vi.spyOn(evaluationService, 'createV2Run').mockResolvedValue({
    run: { run_id: 'unexpected-run', job_status: 'queued' } as EvaluationV2Run, task: {}, reused: false,
  })
  const { root, container, queryClient } = await mountRunsTab()
  try {
    await choose(container, '选择评测对象', 'rag')
    await choose(container, '选择评测集', dataId)
    await flushQueries()
    const summary = container.querySelector('[aria-label="套件方案概要"]')
    const kbInput = container.querySelector('[aria-label="知识库标识"]') as HTMLInputElement
    const launch = Array.from(container.querySelectorAll('button')).find(button => button.textContent?.includes('启动方案评测')) as HTMLButtonElement
    expect(summary?.textContent).toContain('运行方式：离线自研（不调用模型）')
    await choose(container, '套件评测方式', 'self+ragas')
    expect(summary?.textContent).toContain('运行方式：在线自研 + RAGAS（默认）')
    expect(kbInput.value).toBe('')
    expect(summary?.textContent).toContain('本次知识库：未填写')
    expect(summary?.textContent).toContain('方案未绑定')
    expect(summary?.textContent).toContain('填写与题目证据一致的库标识后才能运行')
    expect(launch.disabled).toBe(true)

    const inputSetter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
    await act(async () => { inputSetter.call(kbInput, 'qa-synth-test'); kbInput.dispatchEvent(new Event('input', { bubbles: true })) })
    expect(summary?.textContent).toContain('本次知识库：qa-synth-test')
    expect(summary?.textContent).toContain('方案未绑定知识库，请确认题目证据均来自此库')
    expect(launch.disabled).toBe(false)
    expect(create).not.toHaveBeenCalled()
  } finally {
    await cleanup(root, container, queryClient)
  }
})

it('仅显示与评测对象匹配的已发布题集，提交冻结关联', async () => {
  const cs = { id: 'cs', type: 'capability', version: 'legacy-cs-v1', assessment_kind: 'contract_check' } as const
  const travel = { id: 'travel', type: 'capability', version: 'legacy-travel-v1', assessment_kind: 'simulation' } as const
  const suiteId = '7604a82f-14e5-4c47-8c01-edbdf283ace2'
  const dataId = '6604a82f-14e5-4c47-8c01-edbdf283ace2'
  const fixture = { suite_version_id: suiteId, dataset_version_id: dataId, name: '客服预设', dataset_name: '客服退款规则', dataset_version: '2.0.1', module: 'cs', version: '1', case_count: 3, evaluation_target: cs }
  vi.spyOn(evaluationService, 'listSuites').mockResolvedValue([
    fixture,
    { ...fixture, suite_version_id: '9604a82f-14e5-4c47-8c01-edbdf283ace2', dataset_version_id: '8604a82f-14e5-4c47-8c01-edbdf283ace2', name: '旅游预设', dataset_name: '旅游草案', module: 'travel', evaluation_target: travel },
  ] as Awaited<ReturnType<typeof evaluationService.listSuites>>)
  vi.spyOn(evaluationService, 'listV2Runs').mockResolvedValue([])
  vi.spyOn(evaluationService, 'listRuns').mockResolvedValue([])
  const create = vi.spyOn(evaluationService, 'createV2Run').mockResolvedValue({
    run: { run_id: 'new-run', job_status: 'queued' } as EvaluationV2Run, task: {}, reused: false,
  })
  const { root, container, queryClient } = await mountRunsTab()
  try {
    await choose(container, '选择评测对象', 'cs')
    const datasets = container.querySelector('[aria-label="选择评测集"]')
    expect(datasets?.textContent).toContain('客服退款规则 · 版本 2.0.1')
    expect(datasets?.textContent).not.toContain('旅游草案')
    await choose(container, '选择评测集', dataId)
    expect(container.textContent).toContain('规则与契约检查')
    await clickText(container, '启动方案评测')
    expect(create).toHaveBeenCalledWith(expect.objectContaining({
      suite_version_id: suiteId, dataset_version_id: dataId, evaluation_target_id: 'cs',
    }))
  } finally {
    await cleanup(root, container, queryClient)
  }
})

it('对象历史按服务端筛选并排除未绑定旧记录', async () => {
  vi.spyOn(evaluationService, 'listSuites').mockResolvedValue([])
  const requested = vi.spyOn(evaluationService, 'listV2Runs').mockResolvedValue([
    { run_id: 'bound', suite_version_id: '1', suite_name: '已绑定客服方案', module: 'cs', job_status: 'completed', evaluation_target: { id: 'cs', type: 'capability', version: 'legacy-cs-v1', assessment_kind: 'contract_check' } },
    { run_id: 'old', suite_version_id: 'old-1', suite_name: '不应显示的旧客服方案', module: 'cs', job_status: 'completed' },
  ] as EvaluationV2Run[])
  const { root, container, queryClient } = await mountRunsTab({ historyOpen: true, historyTargetPrefill: 'cs' })
  try {
    expect(requested).toHaveBeenCalledWith(11, 0, 'cs')
    expect(container.textContent).toContain('已绑定客服方案')
    expect(container.textContent).not.toContain('不应显示的旧客服方案')
  } finally {
    await cleanup(root, container, queryClient)
  }
})

it('对象历史支持翻页并把页码写回运行位置', async () => {
  vi.spyOn(evaluationService, 'listSuites').mockResolvedValue([])
  const requested = vi.spyOn(evaluationService, 'listV2Runs').mockImplementation(async (limit, offset, targetId) => {
    if (offset === 0 && limit === 11 && targetId === 'cs') {
      return Array.from({ length: 11 }, (_, index) => ({
        run_id: `bound-${index}`,
        suite_version_id: `suite-${index}`,
        suite_name: `客服历史 ${index}`,
        module: 'cs',
        job_status: 'completed',
        evaluation_target: { id: 'cs', type: 'capability', version: 'cs-v1', assessment_kind: 'contract_check' },
      })) as EvaluationV2Run[]
    }
    return [{
      run_id: 'bound-older',
      suite_version_id: 'suite-older',
      suite_name: '客服更早历史',
      module: 'cs',
      job_status: 'completed',
      evaluation_target: { id: 'cs', type: 'capability', version: 'cs-v1', assessment_kind: 'contract_check' },
    }] as EvaluationV2Run[]
  })
  const location = vi.fn()
  const { root, container, queryClient } = await mountRunsTab({
    historyOpen: true,
    historyTargetPrefill: 'cs',
    historyPagePrefill: 0,
    onRunLocationChange: location,
  })
  try {
    expect(requested).toHaveBeenCalledWith(11, 0, 'cs')
    expect(container.textContent).toContain('第 1 页')
    expect(container.textContent).toContain('下一页')
    await clickText(container, '下一页', true)
    await flushQueries()
    expect(requested).toHaveBeenCalledWith(11, 10, 'cs')
    expect(container.textContent).toContain('客服更早历史')
    expect(container.textContent).toContain('第 2 页')
    expect(location).toHaveBeenLastCalledWith('', 'cs', true, 1)
  } finally {
    await cleanup(root, container, queryClient)
  }
})
