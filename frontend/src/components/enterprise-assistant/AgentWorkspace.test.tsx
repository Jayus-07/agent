import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { useChatStore } from '@/store/chat'
import AgentWorkspace from './AgentWorkspace'

const mocks = vi.hoisted(() => ({
  send: vi.fn(async () => {}),
  stopStream: vi.fn(async () => {}),
  router: { push: vi.fn(), replace: vi.fn() },
}))

vi.mock('next/navigation', () => ({
  usePathname: () => '/agent',
  useRouter: () => mocks.router,
  useSearchParams: () => new URLSearchParams(),
}))
vi.mock('@/lib/api', () => ({
  listLLMModels: async () => ({ models: [] }),
  getCurrentLLM: async () => ({ model: '' }),
}))
vi.mock('@/lib/auth', () => ({ getCachedUser: () => null }))
vi.mock('@/hooks/useBudgetStatus', () => ({ useBudgetStatus: () => ({ status: null }) }))
vi.mock('@/hooks/useChat', () => ({ useSendMessage: () => mocks }))
vi.mock('@/hooks/useSSE', () => ({
  useSSE: () => ({ regenerate: vi.fn() }),
  useAbortStreamOnUnmount: () => {},
}))
vi.mock('@/lib/sessions-cache', () => ({
  getSessionPageCached: async () => ({ sessions: [], has_more: false }),
  invalidateSessionsCache: vi.fn(),
}))
vi.mock('@/api/agentTasks', () => ({
  listAgentTasks: async () => ({ tasks: [] }),
  restoreAgentTasks: vi.fn(),
}))

beforeAll(() => { (globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true })
let root: Root | undefined
let container: HTMLDivElement | undefined

async function renderWorkspace() {
  const element = document.createElement('div')
  document.body.append(element)
  container = element
  root = createRoot(element)
  await act(async () => { root!.render(<AgentWorkspace />) })
  return element
}

const initialState = useChatStore.getState()
afterEach(() => {
  if (root) act(() => root!.unmount())
  container?.remove()
  root = undefined
  container = undefined
  useChatStore.setState(initialState)
  vi.clearAllMocks()
})

describe('/agent 全页关键交互', () => {
  it('switches from Send to Stop during generation and restores the composer when it ends', async () => {
    const page = await renderWorkspace()
    const composer = page.querySelector('textarea')!
    const sendLabel = '\u53d1\u9001'
    const stopLabel = '\u505c\u6b62\u751f\u6210'
    const button = (name: string) => page.querySelector<HTMLButtonElement>('button[aria-label="' + name + '"]')
    expect(composer.disabled).toBe(false)
    expect(button(sendLabel)?.disabled).toBe(true)
    expect(button(stopLabel)).toBeNull()

    await act(async () => { useChatStore.setState({ isLoading: true }) })
    expect(composer.disabled).toBe(true)
    expect(button(sendLabel)).toBeNull()
    expect(button(stopLabel)?.disabled).toBe(false)
    await act(async () => { button(stopLabel)!.click() })
    expect(mocks.stopStream).toHaveBeenCalledTimes(1)
    expect(mocks.send).not.toHaveBeenCalled()

    await act(async () => { useChatStore.setState({ isLoading: false }) })
    expect(button(stopLabel)).toBeNull()
    expect(composer.disabled).toBe(false)
    expect(button(sendLabel)?.disabled).toBe(true)
  })

  it('中文输入法选词的 Enter 不发送，确认后再次按 Enter 正常发送', async () => {
    const page = await renderWorkspace()
    const input = page.querySelector('textarea')!
    const setValue = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!
    await act(async () => {
      setValue.call(input, '企业助手')
      input.dispatchEvent(new Event('input', { bubbles: true }))
    })
    expect(input.value).toBe('企业助手')
    await act(async () => {
      input.dispatchEvent(new KeyboardEvent('keydown', {
        key: 'Enter', bubbles: true, cancelable: true, isComposing: true,
      }))
    })
    expect(mocks.send).not.toHaveBeenCalled()
    expect(input.value).toBe('企业助手')
    await act(async () => {
      input.dispatchEvent(new KeyboardEvent('keydown', {
        key: 'Enter', bubbles: true, cancelable: true,
      }))
    })
    expect(mocks.send).toHaveBeenCalledExactlyOnceWith('企业助手')
  })

  it('正文引用编号对应文件和页码，不显示内部检索分数或 ID', async () => {
    const now = Date.now()
    useChatStore.setState({
      currentId: 'enterprise-reference-test',
      sessions: [{
        id: 'enterprise-reference-test', title: '来源核对', mode: 'rag', createdAt: now, updatedAt: now,
        messages: [{
          id: 'reference-answer', role: 'assistant', content: '请参考 [3] 与 [7]。',
          timestamp: now,
          sources: [
            { index: 3, filename: '规则.pdf', pages: [2], section: '售后退款', score: 0.981234, doc_type: 'pdf', type_label: 'PDF', doc_id: 'private-test-document-id' },
            { index: 7, filename: '规则.pdf', pages: [12, 13], score: 0.123456, doc_type: 'pdf', type_label: 'PDF' },
            { filename: '补充说明.md', score: null, doc_type: 'md', type_label: 'Markdown' },
          ],
        }],
      }],
    })
    const page = await renderWorkspace()
    const sourceList = page.querySelector('[aria-label="参考来源"]')
    expect(sourceList?.querySelectorAll('li')).toHaveLength(3)
    const rows = Array.from(sourceList!.querySelectorAll('li'), (row) => row.textContent)
    expect(rows[0]).toContain('[3]')
    expect(rows[0]).toContain('规则.pdf')
    expect(rows[0]).toContain('售后退款')
    expect(rows[0]).toContain('第 2 页')
    expect(rows[1]).toContain('[7]')
    expect(rows[1]).toContain('第 12、13 页')
    expect(rows[2]).not.toMatch(/\[\d+\]|页/)
    expect(sourceList!.textContent).not.toMatch(/0\.981234|0\.123456|private-test-document-id/)
  })
  it('不把缺失的步骤终态标为成功，也不在进度中显示调试日志', async () => {
    const now = Date.now()
    useChatStore.setState({
      currentId: 'process-test',
      sessions: [{
        id: 'process-test', title: '失败验收', mode: 'rag', createdAt: now, updatedAt: now,
        messages: [{
          id: 'failed-answer', role: 'assistant', content: '知识库检索暂时不可用。', timestamp: now,
          streamEvents: [
            { event: 'status', data: { node: 'sql_skill', phase: 'started', execution_id: 'status-open', ts: now / 1000 } },
            { event: 'log', data: { level: 'info', node: 'sql_skill', step_id: 'tool_start', message: '正在调用数据工具', payload: { phase: 'tool_start', tool: 'internal-sql-tool' }, ts: now / 1000 } },
            { event: 'log', data: { level: 'info', node: 'supervisor', step_id: 'dispatch', message: 'private debug detail', payload: {}, ts: now / 1000 } },
            { event: 'log', data: { level: 'error', node: 'rag_skill', step_id: 'result', message: '知识库检索超时', payload: { phase: 'tool_result', tool: 'internal-rag-tool' }, ts: now / 1000 } },
          ],
        }],
      }],
    })
    const page = await renderWorkspace()
    const process = Array.from(page.querySelectorAll('button')).find((button) => button.textContent?.includes('本轮过程'))
    expect(process).toBeDefined()
    await act(async () => { process!.click() })
    expect(page.textContent).toContain('知识库检索超时')
    expect(page.textContent).toContain('未收到步骤结果')
    expect(page.textContent).not.toMatch(/private debug detail|internal-(sql|rag)-tool|已完成/)
    expect(page.querySelector('[aria-label="步骤失败"]')).not.toBeNull()
  })

  it('renders an identical streamed failure only once and never as an answer', async () => {
    const now = Date.now()
    const reason = 'Model dependency is not available. Please retry later.'
    useChatStore.setState({
      currentId: 'single-error-test',
      error: new Error(reason),
      sessions: [{
        id: 'single-error-test', title: 'Failure display', mode: 'rag', createdAt: now, updatedAt: now,
        messages: [{
          id: 'failed-answer', role: 'assistant', content: `## ${reason}`, timestamp: now,
        }],
      }],
    })
    const page = await renderWorkspace()
    expect(page.querySelector('[role="alert"]')?.textContent).toContain(reason)
    expect(page.textContent?.split(reason)).toHaveLength(2)
    expect(Array.from(page.querySelectorAll('h2')).some(h => h.textContent?.includes(reason))).toBe(false)
  })
})


it('shows a restored failure as a safe status instead of rendering a model answer', async () => {
  const now = Date.now()
  useChatStore.setState({
    currentId: 'restored-failure',
    sessions: [{
      id: 'restored-failure', title: 'History', mode: 'chat', createdAt: now, updatedAt: now,
      messages: [{
        id: 'failed-' + 'a'.repeat(64), role: 'assistant', content: 'debug should never render',
        timestamp: now, restoredFailure: 'unavailable',
      }],
    }],
  })
  const page = await renderWorkspace()
  const alert = page.querySelector('[role="alert"]')
  expect(alert?.textContent).toContain('服务暂不可用')
  expect(page.textContent).not.toContain('debug should never render')
  expect(page.querySelector('textarea')?.disabled).toBe(false)
})
