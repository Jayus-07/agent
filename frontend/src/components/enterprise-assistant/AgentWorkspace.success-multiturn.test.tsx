/**
 * 企业助手 SYN-HR-LV-04173（U2/U3）成功多轮对话、逐轮引用与刷新恢复离线契约测试。
 *
 * 注意：本测试使用合成记忆夹具离线验证 AgentWorkspace + useChatStore.loadHistory 的整页渲染契约，
 * 不连接真实后端、数据库或 GLM 模型，不能替代在线实测结果。
 */
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { useChatStore } from '@/store/chat'
import AgentWorkspace from './AgentWorkspace'

const mocks = vi.hoisted(() => ({
  send: vi.fn(async () => {}),
  stopStream: vi.fn(async () => {}),
  router: { push: vi.fn(), replace: vi.fn() },
  sessionParam: '' as string | null,
  getSessionMessages: vi.fn(),
}))

vi.mock('next/navigation', () => ({
  usePathname: () => '/agent',
  useRouter: () => mocks.router,
  useSearchParams: () => new URLSearchParams(mocks.sessionParam ? `session=${mocks.sessionParam}` : ''),
}))
vi.mock('@/lib/api', () => ({
  listLLMModels: async () => ({ models: [] }),
  getCurrentLLM: async () => ({ model: '' }),
}))
vi.mock('@/lib/auth', () => ({ getCachedUser: () => ({ id: 'syn-u-owner', username: 'syn_owner', role: 'viewer' }) }))
vi.mock('@/hooks/useBudgetStatus', () => ({ useBudgetStatus: () => ({ status: null }) }))
vi.mock('@/hooks/useChat', () => ({ useSendMessage: () => ({ send: mocks.send, stopStream: mocks.stopStream }) }))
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
  restoreAgentTasks: vi.fn(async () => {}),
}))
vi.mock('@/api/memory', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/memory')>()
  return {
    ...actual,
    getSessionMessages: (...args: unknown[]) => mocks.getSessionMessages(...args),
  }
})

const SOURCE_FILE = 'SYN-HR-LV-04173-青禾演示员工假期管理办法.md'

beforeAll(() => {
  ;(globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true
  if (typeof window.matchMedia !== 'function') {
    Object.defineProperty(window, 'matchMedia', {
      writable: true,
      value: () => ({ matches: false, addEventListener: () => {}, removeEventListener: () => {} }),
    })
  }
  if (!HTMLElement.prototype.scrollTo) {
    HTMLElement.prototype.scrollTo = () => {}
  }
})

let root: Root | undefined
let container: HTMLDivElement | undefined
const initialState = useChatStore.getState()

async function renderWorkspace() {
  const element = document.createElement('div')
  document.body.append(element)
  container = element
  root = createRoot(element)
  await act(async () => {
    root!.render(<AgentWorkspace />)
  })
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0))
  })
  return element
}

function unmountWorkspace() {
  if (root) act(() => root!.unmount())
  container?.remove()
  root = undefined
  container = undefined
}

afterEach(() => {
  unmountWorkspace()
  mocks.sessionParam = null
  mocks.getSessionMessages.mockReset()
  useChatStore.setState(initialState)
  vi.clearAllMocks()
})

describe('/agent 成功多轮、逐轮引用与刷新恢复（SYN-HR-LV-04173 离线契约）', () => {
  it('U2 三轮成功追问按原顺序呈现，逐轮来源卡准确归属且不泄露内部 ID/分数/Trace', async () => {
    const now = Date.now()
    const traceIds = ['a1b2c3d4e501', 'a1b2c3d4e502', 'a1b2c3d4e503']
    useChatStore.setState({
      currentId: 'syn-u2-session',
      sessions: [{
        id: 'syn-u2-session',
        title: '请先比较正式员工年假和病假',
        mode: 'rag',
        createdAt: now,
        updatedAt: now,
        messages: [
          { id: 'u2-q1', role: 'user', content: '请先比较正式员工年假和病假，按这个顺序说明天数与要求。', timestamp: now },
          {
            id: 'u2-a1', role: 'assistant', timestamp: now + 1, trace_id: traceIds[0],
            content: '正式员工年假每年 10 天，无需提交证明材料，提前 3 个工作日提交 [1]；病假每年 15 天，须提供二级及以上医院证明，休假开始后 2 个工作日内可补交 [2]。',
            sources: [
              { index: 1, filename: SOURCE_FILE, section: '1.1 正式员工年假', score: 0.9421, doc_type: 'md', type_label: 'Markdown', doc_id: 'internal-doc-11' },
              { index: 2, filename: SOURCE_FILE, section: '2.1 病假天数与证明', score: 0.8876, doc_type: 'md', type_label: 'Markdown', doc_id: 'internal-doc-21' },
            ],
          },
          { id: 'u2-q2', role: 'user', content: '前者呢？它需要证明吗，要提前多久申请？', timestamp: now + 2 },
          {
            id: 'u2-a2', role: 'assistant', timestamp: now + 3, trace_id: traceIds[1],
            content: '正式员工年假无需提交证明材料，须提前 3 个工作日提交 [1]。',
            sources: [
              { index: 1, filename: SOURCE_FILE, section: '1.1 正式员工年假', score: 0.9512, doc_type: 'md', type_label: 'Markdown', doc_id: 'internal-doc-11' },
            ],
          },
          { id: 'u2-q3', role: 'user', content: '后者呢？要什么证明，最晚什么时候补交申请？', timestamp: now + 4 },
          {
            id: 'u2-a3', role: 'assistant', timestamp: now + 5, trace_id: traceIds[2],
            content: '病假须提供二级及以上医院出具的病假证明，可在休假开始后 2 个工作日内补交申请 [1]。',
            sources: [
              { index: 1, filename: SOURCE_FILE, section: '2.1 病假天数与证明', score: 0.9308, doc_type: 'md', type_label: 'Markdown', doc_id: 'internal-doc-21' },
            ],
          },
        ],
      }],
    })

    const page = await renderWorkspace()
    const articles = Array.from(page.querySelectorAll('article'))
    expect(articles).toHaveLength(6)
    expect(articles[0].textContent).toContain('请先比较正式员工年假和病假')
    expect(articles[2].textContent).toContain('前者呢？')
    expect(articles[4].textContent).toContain('后者呢？')

    const assistantArticles = [articles[1], articles[3], articles[5]]
    const turnSourceTexts = assistantArticles.map(
      (article) => article.querySelector('[aria-label="参考来源"]')?.textContent ?? '',
    )
    // 第 1 轮同时引用 1.1 和 2.1；第 2 轮仅引用 1.1；第 3 轮仅引用 2.1（绝不串轮错引）
    expect(turnSourceTexts[0]).toContain(SOURCE_FILE)
    expect(turnSourceTexts[0]).toContain('1.1 正式员工年假')
    expect(turnSourceTexts[0]).toContain('2.1 病假天数与证明')

    expect(turnSourceTexts[1]).toContain('1.1 正式员工年假')
    expect(turnSourceTexts[1]).not.toContain('2.1 病假天数与证明')

    expect(turnSourceTexts[2]).toContain('2.1 病假天数与证明')
    expect(turnSourceTexts[2]).not.toContain('1.1 正式员工年假')

    // 页面不得泄露内部 doc_id、检索分数或 Trace ID，也不应出现错误提示
    expect(page.querySelector('[role="alert"]')).toBeNull()
    expect(page.textContent).not.toMatch(/internal-doc-11|internal-doc-21|0\.9421|0\.8876|0\.9512|0\.9308|a1b2c3d4e50[123]/)
  })

  it('U3 两轮会话模拟整页刷新（卸载重置并经 ?session= 恢复历史）保持顺序、去重合并引用且不混入其他会话内容', async () => {
    const persistedU3 = [
      { role: 'user', content: '按青禾的假期管理办法，正式员工年假每年几天，须提前多久提交？', created_at: '2026-12-08T10:00:00Z' },
      // 模拟历史双写副本：首个副本缺 sources，第二个同内容副本携带 sources；恢复后应仅展示一条且保留引用
      { role: 'assistant', content: '正式员工年假每年 10 天，须提前 3 个工作日提交 [1]。', created_at: '2026-12-08T10:00:02Z' },
      {
        role: 'assistant',
        content: '正式员工年假每年 10 天，须提前 3 个工作日提交 [1]。',
        created_at: '2026-12-08T10:00:02Z',
        sources: [{ index: 1, filename: SOURCE_FILE, section: '1.1 正式员工年假', score: 0.91, doc_type: 'md', type_label: 'Markdown' }],
        reply_source: 'knowledge_base',
      },
      { role: 'user', content: '换成试用期员工呢？请按试用期条款说明天数和提前多久。', created_at: '2026-12-08T10:01:00Z' },
      {
        role: 'assistant',
        content: '试用期员工每年享有 3 天带薪年假，须提前 1 个工作日提交 [1]。',
        created_at: '2026-12-08T10:01:02Z',
        sources: [{ index: 1, filename: SOURCE_FILE, section: '1.2 试用期员工年假', score: 0.92, doc_type: 'md', type_label: 'Markdown' }],
        reply_source: 'knowledge_base',
      },
    ]

    // 模拟刷新前本地残留其他会话内容，刷新后重置 store 并通过 ?session=syn-u3-refresh 恢复
    useChatStore.setState({
      currentId: 'other-stale-session',
      sessions: [{
        id: 'other-stale-session',
        title: '他人或旧会话',
        mode: 'chat',
        createdAt: 1,
        updatedAt: 1,
        messages: [
          { id: 'other-q', role: 'user', content: 'SYN-OTHER-USER-CONTENT-MUST-NOT-LEAK', timestamp: 1 },
          { id: 'other-a', role: 'assistant', content: '其他会话回答内容', timestamp: 2 },
        ],
      }],
    })
    mocks.sessionParam = 'syn-u3-refresh'
    mocks.getSessionMessages.mockResolvedValue(persistedU3)

    const page = await renderWorkspace()
    expect(mocks.getSessionMessages).toHaveBeenCalledExactlyOnceWith('syn-u3-refresh')

    const articles = Array.from(page.querySelectorAll('article'))
    // 2 轮问答共 4 条消息，不能因双写出现第 5 条，也不能丢轮
    expect(articles).toHaveLength(4)
    expect(articles[0].textContent).toContain('正式员工年假每年几天')
    expect(articles[1].textContent).toContain('10 天')
    expect(articles[2].textContent).toContain('换成试用期员工呢')
    expect(articles[3].textContent).toContain('3 天')

    const turn1Sources = articles[1].querySelector('[aria-label="参考来源"]')?.textContent ?? ''
    const turn2Sources = articles[3].querySelector('[aria-label="参考来源"]')?.textContent ?? ''
    expect(turn1Sources).toContain(SOURCE_FILE)
    expect(turn1Sources).toContain('1.1 正式员工年假')
    expect(turn1Sources).not.toContain('1.2 试用期员工年假')

    expect(turn2Sources).toContain(SOURCE_FILE)
    expect(turn2Sources).toContain('1.2 试用期员工年假')
    expect(turn2Sources).not.toContain('1.1 正式员工年假')

    expect(page.textContent).not.toContain('SYN-OTHER-USER-CONTENT-MUST-NOT-LEAK')
    expect(page.textContent).not.toContain('其他会话回答内容')
    expect(page.querySelector('[role="alert"]')).toBeNull()
  })
})
