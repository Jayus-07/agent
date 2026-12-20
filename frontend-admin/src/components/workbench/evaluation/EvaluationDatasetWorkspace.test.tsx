import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { EvaluationV2Candidate, EvaluationV2Dataset } from '@/api/evaluation'

const navigation = vi.hoisted(() => ({ query: 'dataset_view=candidates', replace: vi.fn() }))
const mocks = vi.hoisted(() => ({
  listDatasets: vi.fn(),
  listV2Datasets: vi.fn(),
  listV2Candidates: vi.fn(),
  getProjectDatasetSource: vi.fn(),
}))

vi.mock('next/navigation', () => ({
  usePathname: () => '/evaluations/center',
  useRouter: () => ({ replace: navigation.replace }),
  useSearchParams: () => new URLSearchParams(navigation.query),
}))
vi.mock('@/api/evaluation', () => ({
  evaluationService: {
    listDatasets: mocks.listDatasets,
    listV2Datasets: mocks.listV2Datasets,
    listV2Candidates: mocks.listV2Candidates,
    getProjectDatasetSource: mocks.getProjectDatasetSource,
  },
}))
vi.mock('@/lib/auth', () => ({ atLeast: () => true }))
vi.mock('./DatasetManagementDrawers', () => ({
  CandidateReviewDrawer: () => null,
  CreateDatasetDialog: (props: { initialKey?: string; initialName?: string }) => props.initialKey
    ? <div role="dialog" aria-label="Planner 目标题集创建">{props.initialKey} · {props.initialName}</div>
    : null,
  CreateEvaluationPlanDialog: () => null,
  DatasetVersionsDrawer: () => null,
  GenerateRagasDialog: () => null,
  ImportDatasetDialog: (props: { initialFile?: File | null; initialDatasetId?: string; projectSource?: { dataset_id: string; version: string } | null }) => props.initialFile
    ? <div role="dialog" aria-label="项目题集导入预填">{props.initialFile.name} · {props.projectSource?.dataset_id} v{props.projectSource?.version} · 目标 {props.initialDatasetId}</div>
    : null,
}))

import EvaluationDatasetWorkspace from './EvaluationDatasetWorkspace'

const ragDataset = {
  dataset_id: 'dataset-rag-1', dataset_key: 'rag-enterprise', name: '企业知识问答集', domain: 'rag',
} as EvaluationV2Dataset
const sqlDataset = {
  dataset_id: 'dataset-sql-1', dataset_key: 'sql-readonly', name: '只读 SQL 验证集', domain: 'sql',
} as EvaluationV2Dataset
const plannerDataset = {
  dataset_id: 'dataset-planner-1', dataset_key: 'planner-project-v2', name: 'Planner 项目题集', domain: 'planner',
} as EvaluationV2Dataset
const plannerProjectDataset = {
  dataset_id: 'planner', module: 'planner', dataset_version: '2.0', case_count: 20,
  content_hash: 'a'.repeat(64),
} as import('@/api/evaluation').DatasetCatalogItem
const traceCandidate = {
  candidate_id: 'candidate-trace-1', source_kind: 'manual', review_status: 'in_review', revision: 1,
  promoted_case_id: null, promoted_case_revision: null, created_by: 'qa', created_at: '2026-12-10T00:00:00Z',
  payload_json: {
    input: { query: '查企业差旅规定' },
    metadata: { source: 'production_trace', dataset_key: 'rag-enterprise', target_module: 'rag' },
    source_ref: { trace_id: 'trace-1', dataset_key: 'rag-enterprise', target_module: 'rag', origin_module: 'cs', workflow_name: 'customer_service' },
  },
} as EvaluationV2Candidate
const sqlCandidate = {
  candidate_id: 'candidate-sql-1', source_kind: 'import', review_status: 'needs_evidence', revision: 1,
  promoted_case_id: null, promoted_case_revision: null, created_by: 'qa', created_at: '2026-12-09T00:00:00Z',
  payload_json: {
    input: { query: '统计有效订单数' },
    metadata: { dataset_key: 'sql-readonly', target_module: 'sql' },
  },
} as EvaluationV2Candidate

beforeEach(() => {
  (globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true
  navigation.query = 'dataset_view=candidates'
  mocks.listDatasets.mockResolvedValue([])
  mocks.listV2Datasets.mockResolvedValue([ragDataset, sqlDataset])
  mocks.listV2Candidates.mockImplementation(async (status: string) => status === 'in_review' ? [traceCandidate] : [sqlCandidate])
  mocks.getProjectDatasetSource.mockReset()
})

afterEach(() => {
  document.body.innerHTML = ''
  vi.clearAllMocks()
})

async function flushEffects() {
  for (let index = 0; index < 4; index += 1) {
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 0)) })
  }
}

it('候选池显示目标模块与评测对象，并把 Trace 来源和目标去向分开', async () => {
  const container = document.createElement('div')
  document.body.appendChild(container)
  const root = createRoot(container)
  const onGoRuns = vi.fn()
  try {
    await act(async () => { root.render(<EvaluationDatasetWorkspace domain="all" onGoRuns={onGoRuns} />) })
    await flushEffects()

    expect(container.textContent).toContain('目标模块 / 评测对象')
    expect(container.textContent).toContain('失败 Trace')
    expect(container.textContent).toContain('发生于：客服 · customer_service')
    expect(container.textContent).toContain('企业知识问答集')
    expect(container.textContent).toContain('只读 SQL 验证集')

    await act(async () => { root.render(<EvaluationDatasetWorkspace domain="rag" onGoRuns={onGoRuns} />) })
    expect(container.textContent).toContain('企业知识问答集')
    expect(container.textContent).not.toContain('只读 SQL 验证集')
  } finally {
    await act(async () => root.unmount())
    container.remove()
  }
})

it('候选来源子页签显示计数，切到失败 Trace 显示专属警示并写入地址', async () => {
  navigation.query = 'dataset_view=candidates'
  const container = document.createElement('div')
  document.body.appendChild(container)
  const root = createRoot(container)
  try {
    await act(async () => { root.render(<EvaluationDatasetWorkspace domain="all" onGoRuns={vi.fn()} onGoTraces={vi.fn()} />) })
    await flushEffects()

    const tablist = container.querySelector('[aria-label="候选来源分页"]')
    expect(tablist).not.toBeNull()
    const tabs = [...tablist!.querySelectorAll('[role="tab"]')]
    expect(tabs).toHaveLength(5)
    // 全部 = trace 1 条 + 文件导入 1 条
    expect(tabs[0].textContent).toContain('全部')
    expect(tabs[0].textContent).toContain('2')
    const traceTab = tabs.find((tab): tab is HTMLElement => tab.textContent?.includes('失败 Trace') ?? false)
    expect(traceTab?.textContent).toContain('1')
    // 页签里不再提供业务反馈入口
    expect(tabs.some(tab => tab.textContent?.includes('业务反馈'))).toBe(false)
    expect(container.textContent).not.toContain('失败 Trace 回流的题目在这里核验')

    await act(async () => { traceTab!.click() })
    await flushEffects()
    // 路由 replace 被打桩为 no-op：手动同步地址后重渲染，模拟真实导航结果
    const replaceUrls = navigation.replace.mock.calls.map(call => String(call[0]))
    expect(replaceUrls.some(url => url.includes('candidate_source=trace'))).toBe(true)
    navigation.query = 'dataset_view=candidates&candidate_source=trace'
    await act(async () => { root.render(<EvaluationDatasetWorkspace domain="all" onGoRuns={vi.fn()} onGoTraces={vi.fn()} />) })
    await flushEffects()

    expect(container.textContent).toContain('失败 Trace 回流的题目在这里核验')
    expect(container.textContent).not.toContain('统计有效订单数')
  } finally {
    await act(async () => root.unmount())
    container.remove()
  }
})

it('业务反馈筛选为空时不把用户带去失败 Trace', async () => {
  navigation.query = 'domain=rag&dataset_view=candidates&candidate_source=feedback'
  const container = document.createElement('div')
  document.body.appendChild(container)
  const root = createRoot(container)
  try {
    await act(async () => { root.render(<EvaluationDatasetWorkspace domain="rag" onGoRuns={vi.fn()} onGoTraces={vi.fn()} />) })
    await flushEffects()

    expect(container.textContent).toContain('当前没有待核验的业务反馈候选')
    expect(container.textContent).toContain('此页只核验已经进入候选池的反馈')
    expect([...container.querySelectorAll('button')].some(button => button.textContent === '去失败 Trace 页挑选错题')).toBe(false)
  } finally {
    await act(async () => root.unmount())
    container.remove()
  }
})

it('默认总览按四个日常模块分组，不显示已移除的 Planner 与 E2E 卡片', async () => {
  navigation.query = ''
  const container = document.createElement('div')
  document.body.appendChild(container)
  const root = createRoot(container)
  const onSelectDomain = vi.fn()
  try {
    await act(async () => { root.render(<EvaluationDatasetWorkspace domain="all" onGoRuns={vi.fn()} onSelectDomain={onSelectDomain} />) })
    await flushEffects()

    expect(container.textContent).toContain('按业务模块查看')
    expect(container.textContent).toContain('客服')
    expect(container.textContent).toContain('旅游')
    expect(container.textContent).toContain('项目题集')
    expect(container.textContent).toContain('管理端题集')
    expect(container.textContent).not.toContain('企业助手 E2E')
    expect(container.textContent).not.toContain('Planner / Tool')
    expect(container.textContent).not.toContain('尚无发布版')
    expect(container.textContent).not.toContain('版本数')
    expect(container.querySelectorAll('[data-module-key]')).toHaveLength(4)

    const ragModule = container.querySelector<HTMLButtonElement>('[data-module-key="rag"]')
    expect(ragModule).not.toBeNull()
    await act(async () => { ragModule?.click() })
    expect(onSelectDomain).toHaveBeenCalledWith('rag')
  } finally {
    await act(async () => root.unmount())
    container.remove()
  }
})

it('模块题集卡片说明空题集是可继续操作的容器，并提供直接导入入口', async () => {
  navigation.query = 'dataset_view=managed'
  mocks.listV2Candidates.mockResolvedValue([])
  const container = document.createElement('div')
  document.body.appendChild(container)
  const root = createRoot(container)
  try {
    await act(async () => { root.render(<EvaluationDatasetWorkspace domain="rag" onGoRuns={vi.fn()} />) })
    await flushEffects()

    expect(container.textContent).toContain('空题集 · 尚未导入用例')
    expect(container.textContent).toContain('这是一个空题集，不是评测失败')
    expect(container.textContent).not.toContain('← 全部模块')
    expect(container.textContent).toContain('导入到此题集')
    expect(container.textContent).not.toContain('尚无发布版')
    expect(container.textContent).not.toContain('版本数')
    expect(container.textContent).not.toContain('待核验 0')
  } finally {
    await act(async () => root.unmount())
    container.remove()
  }
})

it('管理端题集深链打开第二页时，等列表加载后再校正页码', async () => {
  navigation.query = 'domain=rag&dataset_page=1'
  navigation.replace.mockClear()
  mocks.listV2Datasets.mockResolvedValue(Array.from({ length: 11 }, (_, index) => ({
    ...ragDataset,
    dataset_id: `dataset-rag-${index + 1}`,
    name: `RAG 数据集 ${index + 1}`,
  })))
  mocks.listV2Candidates.mockResolvedValue([])
  const container = document.createElement('div')
  document.body.appendChild(container)
  const root = createRoot(container)
  try {
    await act(async () => { root.render(<EvaluationDatasetWorkspace domain="rag" onGoRuns={vi.fn()} />) })
    await flushEffects()

    expect(container.textContent).toContain('第 2 / 2 页')
    expect(container.textContent).toContain('RAG 数据集 11')
    expect(navigation.replace).not.toHaveBeenCalled()
  } finally {
    await act(async () => root.unmount())
    container.remove()
  }
})

it('Planner 项目题集可预填到管理端普通预检导入流程', async () => {
  navigation.query = 'dataset_view=project'
  mocks.listDatasets.mockResolvedValue([plannerProjectDataset])
  mocks.listV2Datasets.mockResolvedValue([plannerDataset])
  mocks.listV2Candidates.mockResolvedValue([])
  mocks.getProjectDatasetSource.mockResolvedValue({
    dataset_id: 'planner', version: '2.0', content_hash: 'a'.repeat(64),
    filename: 'planner-2.0.jsonl', content: '{"id":"P001"}\n',
  })
  const container = document.createElement('div')
  document.body.appendChild(container)
  const root = createRoot(container)
  try {
    await act(async () => { root.render(<EvaluationDatasetWorkspace domain="planner" onGoRuns={vi.fn()} />) })
    await flushEffects()
    const importButton = [...container.querySelectorAll('button')].find(button => button.textContent?.includes('导入候选'))
    expect(importButton).toBeDefined()
    await act(async () => { importButton?.click() })
    await flushEffects()

    expect(mocks.getProjectDatasetSource).toHaveBeenCalledWith(plannerProjectDataset)
    expect(container.querySelector('[aria-label="项目题集导入预填"]')).not.toBeNull()
    expect(container.textContent).toContain('planner-2.0.jsonl · planner v2.0 · 目标 dataset-planner-1')
  } finally {
    await act(async () => root.unmount())
    container.remove()
  }
})

it('没有 Planner 管理端题集时，先打开预填目标信息的新建流程', async () => {
  navigation.query = 'dataset_view=project'
  mocks.listDatasets.mockResolvedValue([plannerProjectDataset])
  mocks.listV2Datasets.mockResolvedValue([])
  mocks.listV2Candidates.mockResolvedValue([])
  const container = document.createElement('div')
  document.body.appendChild(container)
  const root = createRoot(container)
  try {
    await act(async () => { root.render(<EvaluationDatasetWorkspace domain="planner" onGoRuns={vi.fn()} />) })
    await flushEffects()
    const importButton = [...container.querySelectorAll('button')].find(button => button.textContent?.includes('导入候选'))
    await act(async () => { importButton?.click() })

    expect(container.querySelector('[aria-label="Planner 目标题集创建"]')).not.toBeNull()
    expect(container.textContent).toContain('planner_project_2_0')
    expect(container.textContent).toContain('Planner / Tool项目题集 · v2.0')
    expect(mocks.getProjectDatasetSource).not.toHaveBeenCalled()
  } finally {
    await act(async () => root.unmount())
    container.remove()
  }
})
