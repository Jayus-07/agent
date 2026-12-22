import { act, useState } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'

const navigation = vi.hoisted(() => ({ pathname: '/evaluations/center', query: '', push: vi.fn(), replace: vi.fn() }))
const datasetsState = vi.hoisted(() => ({ mounts: 0 }))
const datasetsProps = vi.hoisted(() => ({ last: {} as Record<string, unknown> }))
vi.mock('next/navigation', () => ({
  usePathname: () => navigation.pathname,
  useRouter: () => ({ push: navigation.push, replace: navigation.replace }),
  useSearchParams: () => new URLSearchParams(navigation.query),
}))
vi.mock('./EvaluationDatasetWorkspace', () => ({ default: function MockDatasetWorkspace(props: { domain?: string; onSelectDomain?: (domain: string) => void }) {
  const [instance] = useState(() => ++datasetsState.mounts)
  datasetsProps.last = { domain: props.domain || 'all', onSelectDomain: props.onSelectDomain }
  return <div data-panel="datasets" data-instance={instance} data-domain={props.domain || 'all'}><button type="button" onClick={() => props.onSelectDomain?.('sql')}>进入 SQL</button>数据集</div>
} }))
const tracesProps = vi.hoisted(() => ({ last: {} as Record<string, unknown> }))
vi.mock('./proto/FailedTracesTab', () => ({
  default: (props: { domain?: string }) => {
    tracesProps.last = { domain: props.domain ?? null }
    return <div data-panel="traces" data-domain={props.domain || ''}>失败 Trace</div>
  },
}))
const runsProps = vi.hoisted(() => ({ last: {} as Record<string, unknown> }))
vi.mock('./proto/RunsTab', () => ({ default: (props: React.ComponentProps<typeof import('./proto/RunsTab').default>) => {
  runsProps.last = { promptPrefill: props.promptPrefill ?? null, domain: props.domain ?? null, focusRunId: props.focusRunId, historyTargetPrefill: props.historyTargetPrefill, historyPagePrefill: props.historyPagePrefill, historyOpen: props.historyOpen, onRunLocationChange: props.onRunLocationChange }
  return <div data-panel="runs" data-prompt={props.promptPrefill?.key || ''} data-pv={props.promptPrefill?.version || ''} data-domain={props.domain || ''}>运行评测</div>
} }))
vi.mock('./proto/CompareTab', () => ({ default: (props: { domain?: string }) => <div data-panel="compare" data-domain={props.domain || ''}>结果对比</div> }))
vi.mock('@/lib/auth', () => ({ atLeast: () => true }))

import EvaluationCenter from './EvaluationCenter'

beforeAll(() => { (globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true })
afterEach(() => {
  document.body.innerHTML = ''
  navigation.query = ''
  navigation.push.mockClear()
  navigation.replace.mockClear()
  datasetsState.mounts = 0
  datasetsProps.last = {}
  runsProps.last = {}
})
function mount(): { root: Root; container: HTMLDivElement } {
  const container = document.createElement('div')
  document.body.appendChild(container)
  const root = createRoot(container)
  act(() => root.render(<EvaluationCenter />))
  return { root, container }
}

describe('EvaluationCenter', () => {
  it('默认进入数据集模块总览，并在数据集页显示统一模块导航', () => {
    const { root, container } = mount()
    expect(container.textContent).toContain('评测中心')
    expect(container.textContent).toContain('数据集')
    expect(container.querySelectorAll('[role="tabpanel"]')).toHaveLength(4)
    expect(container.querySelector('[data-panel="runs"]')).toBeNull()
    expect(container.querySelector('[data-panel="traces"]')).toBeNull()
    expect(container.querySelectorAll('[role="tab"]')).toHaveLength(4)
    expect(container.querySelector('[data-overview="bar"]')).toBeNull()
    const moduleNavigation = container.querySelector('[aria-label="评测业务模块"]')
    expect(moduleNavigation).not.toBeNull()
    expect(moduleNavigation?.querySelectorAll('button')).toHaveLength(5)
    expect(moduleNavigation?.querySelector('button[aria-pressed="true"]')?.textContent).toBe('全部')
    act(() => root.unmount())
  })

  it('切换功能区后保留已打开页面及筛选、分页所在的组件状态', () => {
    const { root, container } = mount()
    const datasetInstance = container.querySelector('[data-panel="datasets"]')?.getAttribute('data-instance')
    const traceTab = Array.from(container.querySelectorAll('[role="tab"]')).find(tab => tab.textContent === '失败 Trace')
    act(() => traceTab?.dispatchEvent(new MouseEvent('click', { bubbles: true })))
    expect(navigation.push).toHaveBeenCalledWith('/evaluations/center?tab=traces')

    navigation.query = 'tab=traces'
    act(() => root.render(<EvaluationCenter />))
    expect(container.querySelector('#evaluation-panel-traces')?.hasAttribute('hidden')).toBe(false)
    expect(container.querySelector('[data-panel="traces"]')).not.toBeNull()

    navigation.query = 'tab=datasets'
    act(() => root.render(<EvaluationCenter />))
    expect(container.querySelector('[data-panel="datasets"]')?.getAttribute('data-instance')).toBe(datasetInstance)
    expect(container.querySelector('#evaluation-panel-traces')?.hasAttribute('hidden')).toBe(true)
    act(() => root.unmount())
  })
  it('旧入口映射到明确功能区，结果对比保留为正式入口', () => {
    navigation.query = 'tab=feedback'
    const feedback = mount()
    expect(feedback.container.querySelector('[data-panel="datasets"]')).not.toBeNull()
    act(() => feedback.root.unmount())

    navigation.query = 'tab=results'
    const results = mount()
    expect(results.container.querySelector('#evaluation-panel-runs')?.getAttribute('aria-label')).toBe('运行评测')
    act(() => results.root.unmount())

    navigation.query = 'tab=gates'
    const gates = mount()
    expect(gates.container.querySelector('[data-panel="runs"]')).not.toBeNull()
    act(() => gates.root.unmount())

    // 旧对比链接继续进入单独的结果对比工作区。
    navigation.query = 'tab=compare'
    const compare = mount()
    expect(compare.container.querySelector('[data-panel="compare"]')).not.toBeNull()
    act(() => compare.root.unmount())

    navigation.query = 'tab=comparison'
    const comparison = mount()
    expect(comparison.container.querySelector('[data-panel="compare"]')).not.toBeNull()
    act(() => comparison.root.unmount())
  })
  it('失败 Trace 深链进入 Trace 功能区并透传业务域', () => {
    navigation.query = 'tab=traces&domain=sql'
    const traces = mount()
    expect(traces.container.querySelector('[data-panel="traces"]')).not.toBeNull()
    expect(traces.container.querySelector('[data-panel="traces"]')?.getAttribute('data-domain')).toBe('sql')
    expect(traces.container.querySelector('#evaluation-panel-traces')?.getAttribute('aria-label')).toBe('失败 Trace')
    act(() => traces.root.unmount())

    navigation.query = 'tab=traces'
    const defaultTraces = mount()
    expect(defaultTraces.container.querySelector('[data-panel="traces"]')?.getAttribute('data-domain')).toBe('all')
    act(() => defaultTraces.root.unmount())
  })
  it('Prompt 治理深链预填运行参数', () => {
    navigation.query = 'tab=runs&prompt=rag.qa&pv=23'
    const deep = mount()
    const runs = deep.container.querySelector('[data-panel="runs"]')
    expect(runs?.getAttribute('data-prompt')).toBe('rag.qa')
    expect(runs?.getAttribute('data-pv')).toBe('23')
    act(() => deep.root.unmount())

    navigation.query = 'tab=runs&prompt=rag.qa'
    const noVersion = mount()
    expect(noVersion.container.querySelector('[data-panel="runs"]')?.getAttribute('data-pv')).toBe('')
    act(() => noVersion.root.unmount())
  })
  it('域导航：URL ?domain= 传入 RunsTab，非法值回落全部', () => {
    navigation.query = 'tab=runs&domain=sql'
    const sql = mount()
    expect(sql.container.querySelector('[data-panel="runs"]')?.getAttribute('data-domain')).toBe('sql')
    act(() => sql.root.unmount())

    navigation.query = 'tab=runs&domain=bogus'
    const bogus = mount()
    // 非法域值回落全部（RunsTab 默认 domain='all'）
    expect(bogus.container.querySelector('[data-panel="runs"]')?.getAttribute('data-domain')).toBe('all')
    act(() => bogus.root.unmount())

    navigation.query = 'tab=runs'
    const none = mount()
    expect(none.container.querySelector('[data-panel="runs"]')?.getAttribute('data-domain')).toBe('all')
    act(() => none.root.unmount())
  })
  it('同一个业务域筛选同时传给数据集、Trace 和运行页', () => {
    navigation.query = 'tab=datasets&domain=sql'
    const datasets = mount()
    expect(datasets.container.querySelector('[data-panel="datasets"] [data-domain]')?.getAttribute('data-domain')).toBe('sql')
    expect(datasetsProps.last).toMatchObject({ domain: 'sql' })
    expect(datasets.container.querySelector('[aria-label="评测业务模块"] button[aria-pressed="true"]')?.textContent).toBe('SQL')
    expect(datasets.container.textContent).not.toContain('← 全部模块')
    act(() => datasets.root.unmount())

    navigation.query = 'tab=traces&domain=sql'
    const traces = mount()
    expect(traces.container.querySelector('[data-panel="traces"]')?.getAttribute('data-domain')).toBe('sql')
    act(() => traces.root.unmount())

    navigation.query = 'tab=runs&domain=sql'
    const runs = mount()
    expect(runs.container.querySelector('[data-panel="runs"]')?.getAttribute('data-domain')).toBe('sql')
    act(() => runs.root.unmount())
  })
  it('四个功能区都显示同一模块导航并保留当前模块', () => {
    for (const tab of ['datasets', 'traces', 'runs', 'compare']) {
      navigation.query = `tab=${tab}&domain=sql`
      const { root, container } = mount()
      const moduleNavigation = container.querySelector('[aria-label="评测业务模块"]')
      expect(moduleNavigation).not.toBeNull()
      expect(moduleNavigation?.querySelectorAll('button')).toHaveLength(5)
      expect(moduleNavigation?.querySelector('button[aria-pressed="true"]')?.textContent).toBe('SQL')
      act(() => root.unmount())
    }
  })
  it('从模块总览进入模块时清除上一个模块遗留的筛选和历史状态', () => {
    navigation.query = 'tab=datasets&domain=cs&dataset_q=FAQ&dataset_page=2&run=old-run&target=old-target&view=history&run_page=3&suite_version_id=old-suite&dataset_id=old-dataset&dataset_view=candidates'
    const { root, container } = mount()
    const sql = Array.from(container.querySelectorAll('button')).find(button => button.textContent?.trim() === '进入 SQL')
    act(() => sql?.dispatchEvent(new MouseEvent('click', { bubbles: true })))
    expect(navigation.push).toHaveBeenCalledWith('/evaluations/center?tab=datasets&domain=sql')
    act(() => root.unmount())
  })
  it('没有真实数据时不会显示写死的雷达图和入库数量', () => {
    const { root, container } = mount()
    expect(container.querySelector('[data-panel="datasets"]')).not.toBeNull()
    expect(container.textContent).not.toMatch(/RAG 五维核心质量雷达|已入库 36 份|36 份评测基准语料|TEST-CS-001/)
    act(() => root.unmount())
  })

  it('直接打开运行地址能恢复对象历史和详情，返回记录保留对象', () => {
    navigation.query = 'tab=runs&view=history&target=travel-provider&run=run-123'
    const { root } = mount()
    expect(runsProps.last).toMatchObject({ historyOpen: true, historyTargetPrefill: 'travel-provider', historyPagePrefill: 0, focusRunId: 'run-123' })
    act(() => (runsProps.last.onRunLocationChange as Function)('', 'travel-provider', true, 0))
    expect(navigation.replace).toHaveBeenCalledWith('/evaluations/center?tab=runs&view=history&target=travel-provider')
    act(() => root.unmount())
  })

  it('刷新后恢复对象历史页码并把下一页写进链接', () => {
    navigation.query = 'tab=runs&view=history&target=sql&run_page=2'
    const { root } = mount()
    expect(runsProps.last).toMatchObject({ historyOpen: true, historyTargetPrefill: 'sql', historyPagePrefill: 2 })
    act(() => (runsProps.last.onRunLocationChange as Function)('', 'sql', true, 3))
    expect(navigation.replace).toHaveBeenCalledWith('/evaluations/center?tab=runs&view=history&target=sql&run_page=3')
    act(() => root.unmount())
  })
})
