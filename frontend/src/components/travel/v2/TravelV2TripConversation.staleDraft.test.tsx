import { act, createElement, useState, type Dispatch, type SetStateAction } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { flushSync } from 'react-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { TravelConversationMessage } from '@/components/travel/useTravelConversation'
import type { TravelAIEditResponseV2, TravelTripRevisionV2, TravelTripV2 } from '@/api/travelV2'

const mocks = vi.hoisted(() => ({
  applyEdit: vi.fn(),
  getStatus: vi.fn(),
  confirmDraft: vi.fn(),
  applyStructuralEdit: vi.fn(),
  fetchTrip: vi.fn(),
  fetchTripConversation: vi.fn(),
  fetchRevisions: vi.fn(),
  loadConversation: vi.fn(),
  saveConversation: vi.fn(),
  toastShow: vi.fn(),
}))

vi.mock('@/api/travelV2', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/travelV2')>()),
  applyTravelTripAIEditV2: mocks.applyEdit,
  fetchTravelTripAIEditStatusV2: mocks.getStatus,
  confirmTravelTripAIDraftV2: mocks.confirmDraft,
  applyTravelTripEditV2: mocks.applyStructuralEdit,
  fetchTravelTripV2: mocks.fetchTrip,
  fetchTravelTripConversationV2: mocks.fetchTripConversation,
  fetchTravelTripRevisionsV2: mocks.fetchRevisions,
  createTravelV2IdempotencyKey: () => operationKey,
}))

vi.mock('@/api/travel', () => ({
  getTravelConversationMessages: mocks.loadConversation,
  saveTravelConversationMessages: mocks.saveConversation,
  streamTravelPlanV2: vi.fn(),
}))

// 打字机是纯展示动画（useTypewriter.test.tsx 专项覆盖）；这里直显，只断言最终文本。
vi.mock('@/components/travel/useTypewriter', () => ({
  useTypewriter: (text: string) => text,
}))

vi.mock('@/components/shared/Toast', () => ({
  useToast: () => ({ show: mocks.toastShow }),
}))

vi.mock('./TravelSearchPanel', () => ({ default: () => null }))
vi.mock('./TravelV2Map', () => ({ default: () => null }))
vi.mock('./TravelV2Frame', () => ({ TravelBottomNav: () => null }))
vi.mock('next/navigation', () => ({ useRouter: () => ({ push: vi.fn() }) }))

// 手动编辑弹窗换成一个提交按钮：只用来触发工作台自己的正式写入路径。
vi.mock('./TravelV2EditDialog', () => ({
  default: ({ onEdit }: { onEdit: (operation: unknown, summary: string) => Promise<boolean> }) =>
    createElement('button', {
      type: 'button',
      onClick: () => void onEdit(
        { op: 'update_item', item_id: `${tripId}-museum`, start_time: '16:00' },
        '已更新时间',
      ),
    }, '提交手动编辑'),
}))

import TravelV2TripConversation from './TravelV2TripConversation'
import TravelV2TripWorkspace from './TravelV2TripWorkspace'

;(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true

// 虚构两日行程：第 1 天上午湖畔、下午博物馆，第 2 天上午公园；草案只换第 1 天下午。
const tripId = '00000000-0000-4000-8000-000000000631'
const conversationId = 'conv-linlan-stale-0001'
const operationKey = 'operation-key-stale-0001'
const MUSEUM = '蓝窗馆'
const GALLERY = '临澜美术馆'
const galleryRequest = '把第一天的蓝窗馆换成临澜美术馆'
// 故意不从 v1 开始：断言一律按「当前 Revision」推导，不绑定样本版本号。
const baseRevision = 7

type Afternoon = typeof MUSEUM | typeof GALLERY

function makeTrip(revision: number, afternoon: Afternoon, afternoonStart = '14:00'): TravelTripV2 {
  const item = (itemId: string, title: string, start: string, duration: number, lat: number) => ({
    item_id: itemId, kind: 'place' as const, title, start_time: start, duration_min: duration,
    fixed_start: false, must_visit: false, locked: false, note: '',
    place: { place_id: itemId, name: title, lat, lng: 120.01, address: `临澜市虚构区${title}路`, facts: { verification: 'estimated' as const } },
  })
  return {
    trip_id: tripId, title: '临澜两日 · 湖畔与湿地', status: 'active', revision,
    source_template_id: null, source_template_version: null,
    created_at: '2026-12-06T00:00:00Z', updated_at: '2026-12-06T00:00:00Z',
    document: {
      schema_version: 2,
      brief: {
        origin: '云洲', destination: '临澜', timezone: 'Asia/Shanghai', start_date: '2026-12-19', day_count: 2,
        travelers: { adults: 2, children: 0 }, budget: { amount: 2000, currency: 'CNY' },
        pace: 'balanced', interests: [], requirements: [],
      },
      selections: [],
      days: [
        { day_id: 'day-1', date: '2026-12-19', title: '湖畔与博物馆', legs: [], items: [
          item(`${tripId}-lake`, '镜泊湖畔', '09:00', 150, 30.01),
          item(`${tripId}-museum`, afternoon, afternoonStart, 120, 30.02),
        ] },
        { day_id: 'day-2', date: '2026-12-20', title: '湿地晨行', legs: [], items: [
          item(`${tripId}-park`, '白鹭湿地公园', '09:30', 120, 30.03),
        ] },
      ],
      arrangements: { lodgings: [], intercity_trains: [] },
      totals: { currency: 'CNY', estimated_cost: null, transit_min: 0, distance_m: null },
      health: { status: 'ok', issues: [] },
    } as unknown as TravelTripV2['document'],
  }
}

function revisionEntry(
  revision: number, parent: number | null, document: TravelTripV2['document'],
  changeType: string, summary: string,
): TravelTripRevisionV2 {
  return {
    trip_id: tripId, revision, parent_revision: parent, snapshot: document,
    change_type: changeType, change_summary: summary, actor_id: 'owner-linlan',
    created_at: '2026-12-08T00:00:00Z',
  }
}

/**
 * 合成接口：只复刻前端依赖的契约形状。草案基于 v{base}，确认后正式行程到 v{base+1}。
 * 「去重与版本校验是否成立」由后端测试与隔离环境验证，本替身不作为证据。
 */
function createSyntheticServer() {
  const original = makeTrip(baseRevision, MUSEUM)
  const confirmed = makeTrip(baseRevision + 1, GALLERY)
  const server = {
    trip: original,
    confirmed,
    revisions: [
      revisionEntry(baseRevision, baseRevision - 1, original.document, 'structured_edit', '第二天公园改到 09:30'),
      revisionEntry(baseRevision - 1, null, original.document, 'create', '创建行程'),
    ],
    draftConsumed: false,
    confirmRequests: 0,
  }
  const pendingResponse = (): TravelAIEditResponseV2 => ({
    status: 'pending_confirmation', saved: false, trip_id: tripId,
    operation_key: operationKey, base_revision: baseRevision,
    pending_id: 'pending-gallery-0001',
    pending_confirmation: {
      pending_id: 'pending-gallery-0001', status: 'pending_confirmation',
      base_revision: baseRevision, expires_at: '2026-12-19T10:00:00Z',
      change_summary: '第一天下午改为临澜美术馆',
      diff: { changes: [
        { item_id: `${tripId}-museum`, item_title: MUSEUM, field: 'title', before: MUSEUM, after: GALLERY },
      ] },
    },
  })
  mocks.applyEdit.mockImplementation(async () => pendingResponse())
  mocks.getStatus.mockImplementation(async () => server.draftConsumed
    ? {
      status: 'succeeded', saved: true, trip_id: tripId, operation_key: operationKey,
      base_revision: baseRevision, new_revision: baseRevision + 1,
    } as TravelAIEditResponseV2
    : pendingResponse())
  mocks.confirmDraft.mockImplementation(async () => {
    server.confirmRequests += 1
    server.trip = structuredClone(confirmed)
    server.revisions = [
      revisionEntry(baseRevision + 1, baseRevision, confirmed.document, 'ai_edit', '第一天下午改为临澜美术馆'),
      ...server.revisions,
    ]
    server.draftConsumed = true
    return {
      status: 'succeeded', saved: true, trip_id: tripId, operation_key: operationKey,
      base_revision: baseRevision, new_revision: baseRevision + 1, pending_id: 'pending-gallery-0001',
    } as TravelAIEditResponseV2
  })
  mocks.fetchTrip.mockImplementation(async () => structuredClone(server.trip))
  mocks.fetchRevisions.mockImplementation(async () => ({ trip_id: tripId, revisions: structuredClone(server.revisions) }))
  mocks.fetchTripConversation.mockImplementation(async (id: string) => ({
    trip_id: id, conversation_id: conversationId, linked: true, server_now: '2026-12-08T00:00:00Z',
  }))
  mocks.loadConversation.mockImplementation(async () => ({ messages: [] }))
  mocks.saveConversation.mockImplementation(async () => ({ saved: 0 }))
  return server
}

/** 标签页从服务端会话恢复到的消息：用户请求带操作标记，助手已给出草案提示。 */
function restoredDraftMessages(): TravelConversationMessage[] {
  return [
    {
      id: 'turn-1:user', conversationId, turnId: 'turn-1', role: 'user',
      text: `${galleryRequest}\n[[travel-v2-ai-edit:${operationKey}:${baseRevision}]]`,
    },
    {
      id: 'turn-1:assistant', conversationId, turnId: 'turn-1', role: 'assistant',
      text: `修改建议已保存为草案。请先核对实际差异，再选择应用或取消。正式行程尚未改变。\n[[travel-v2-ai-result:${operationKey}:pending_confirmation]]`,
      tag: '待你确认', tone: 'warn',
    },
  ]
}

const mounted: Array<{ root: Root; container: HTMLDivElement }> = []

function mount(node: React.ReactElement) {
  const container = document.createElement('div')
  document.body.appendChild(container)
  const root = createRoot(container)
  mounted.push({ root, container })
  act(() => root.render(node))
  return { root, container }
}

async function waitFor(check: () => boolean) {
  for (let attempt = 0; attempt < 300 && !check(); attempt += 1) {
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 10)) })
  }
  expect(check()).toBe(true)
}

function button(container: HTMLElement, text: string): HTMLButtonElement | undefined {
  return [...container.querySelectorAll('button')].find((item) => item.textContent?.includes(text))
}

async function submit(container: HTMLElement, text: string) {
  const textarea = container.querySelector('textarea')!
  const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')?.set
  await act(async () => {
    setter?.call(textarea, text)
    textarea.dispatchEvent(new Event('input', { bubbles: true }))
  })
  await act(async () => {
    container.querySelector('form')?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
    await new Promise((resolve) => setTimeout(resolve, 0))
  })
}

// 助手消息的每一次变化都记下来：一闪而过的误判不会留在最终 DOM 里，只能从中途回执发现。
const assistantTrace: string[] = []
let setTripState: Dispatch<SetStateAction<TravelTripV2>> | null = null

/** 每个标签页各自持有会话与正式行程状态，相当于各自独立的页面实例。 */
function Tab({ initialMessages, onTripSaved }: {
  initialMessages: TravelConversationMessage[]
  onTripSaved: (revision: number) => Promise<void> | void
}) {
  const [trip, setTrip] = useState(makeTrip(baseRevision, MUSEUM))
  const [messages, setMessages] = useState(initialMessages)
  setTripState = setTrip
  const recordMessages: typeof setMessages = (update) => setMessages((current) => {
    const next = typeof update === 'function' ? update(current) : update
    for (const message of next) if (message.role === 'assistant') assistantTrace.push(message.text)
    return next
  })
  return <TravelV2TripConversation
    trip={trip} conversationId={conversationId}
    conversation={{ messages, setMessages: recordMessages, syncError: '' }}
    onTripSaved={onTripSaved} />
}

function mountTab(options: { messages?: TravelConversationMessage[]; onTripSaved?: (revision: number) => Promise<void> | void } = {}) {
  const onTripSaved = options.onTripSaved ?? vi.fn()
  const page = mount(createElement(Tab, { initialMessages: options.messages ?? [], onTripSaved }))
  return { ...page, onTripSaved }
}

describe('同页正式版本前进时的旧草案', () => {
  beforeEach(() => {
    for (const mock of Object.values(mocks)) mock.mockReset()
    window.sessionStorage.clear()
    window.localStorage.clear()
    assistantTrace.length = 0
    setTripState = null
  })

  afterEach(() => {
    for (const page of mounted.splice(0)) {
      act(() => page.root.unmount())
      page.container.remove()
    }
    vi.clearAllMocks()
    window.sessionStorage.clear()
    window.localStorage.clear()
  })

  it('同页正式版本前进：旧草案立即按过期收口，应用不可用，不等刷新也不靠重新查询', async () => {
    createSyntheticServer()
    const tab = mountTab({ messages: restoredDraftMessages() })
    await waitFor(() => button(tab.container, '应用这项修改')?.disabled === false)
    const statusReadsAfterRestore = mocks.getStatus.mock.calls.length

    // 同一标签页里完成了一项正式写入（手动编辑、选入、恢复都一样）：正式行程 v7 → v8。
    await act(async () => { setTripState?.(makeTrip(baseRevision + 1, MUSEUM, '15:00')) })
    await waitFor(() => tab.container.textContent.includes('草案已过期'))

    // 立即收口：没有额外查询，没有确认请求，只凭页面已持有的正式版本判定。
    expect(mocks.getStatus.mock.calls.length).toBe(statusReadsAfterRestore)
    expect(mocks.confirmDraft).not.toHaveBeenCalled()
    expect(tab.onTripSaved).not.toHaveBeenCalled()
    expect(tab.container.textContent).toContain(`当前正式行程已是 v${baseRevision + 1}`)
    // 页面已是最新正式版本，不需要再让用户刷新。
    expect(tab.container.textContent).not.toContain('重新载入')
    expect(tab.container.querySelector('[aria-label="AI 修改草案"]')).toBeNull()
    expect(button(tab.container, '应用这项修改')).toBeUndefined()
    expect(button(tab.container, '取消草案')).toBeUndefined()
    expect(tab.container.querySelector('textarea')?.disabled).toBe(false)
  })

  it('确认成功的回执过渡不会被误判成过期', async () => {
    const server = createSyntheticServer()
    // 模拟工作台在确认流程收尾之前就把正式行程切到新版本，并强制同步渲染：
    // 「草案基于 v7、页面已是 v8」在这一刻成立，但它来自本次确认，不是别的写入。
    const onTripSaved = vi.fn(async (revision: number) => {
      flushSync(() => setTripState?.(structuredClone(server.confirmed)))
      expect(revision).toBe(baseRevision + 1)
    })
    const tab = mountTab({ messages: restoredDraftMessages(), onTripSaved })
    await waitFor(() => button(tab.container, '应用这项修改')?.disabled === false)

    await act(async () => { button(tab.container, '应用这项修改')!.click() })
    await waitFor(() => tab.container.textContent.includes(`服务端操作账本已确认保存到 v${baseRevision + 1}`))

    expect(onTripSaved).toHaveBeenCalledOnce()
    expect(server.confirmRequests).toBe(1)
    // 中途回执里没有出现过「过期」：既没有一闪而过的过期提示，也没有把草案标成过期。
    expect(assistantTrace.some((text) => text.includes('草案已过期') || text.includes(':expired]'))).toBe(false)
    expect(tab.container.textContent).not.toContain('草案已过期')
    expect(button(tab.container, '应用这项修改')).toBeUndefined()
  })

  it('工作台内手动编辑让正式版本前进：助手里的旧草案立即失效', async () => {
    const server = createSyntheticServer()
    const page = mount(createElement(TravelV2TripWorkspace, { tripId }))
    await waitFor(() => page.container.querySelector('textarea') !== null)
    await submit(page.container, galleryRequest)
    await waitFor(() => button(page.container, '应用这项修改')?.disabled === false)

    // 同一页面里把蓝窗馆从 14:00 手动改到 16:00，正式版本只前进一次。
    const manual = makeTrip(baseRevision + 1, MUSEUM, '16:00')
    mocks.applyStructuralEdit.mockImplementation(async () => {
      server.trip = structuredClone(manual)
      server.revisions = [
        revisionEntry(manual.revision, baseRevision, manual.document, 'structured_edit', '已更新时间'),
        ...server.revisions,
      ]
      return { saved: true, trip_id: tripId, revision: manual.revision, document: manual.document, status: 'active' }
    })
    await act(async () => { button(page.container, '编辑行程')!.click() })
    await act(async () => { button(page.container, '提交手动编辑')!.click() })
    await waitFor(() => page.container.textContent.includes(`V2 正式行程 · v${baseRevision + 1}`))
    await waitFor(() => page.container.textContent.includes('草案已过期'))
    expect(page.container.textContent).toContain('16:00')

    // 页面实例没有重挂载：草案靠页面已持有的正式版本立即失效。
    expect(server.trip.revision).toBe(baseRevision + 1)
    expect(server.trip.document.days[0].items.find((item) => item.item_id === `${tripId}-museum`))
      .toMatchObject({ title: MUSEUM, start_time: '16:00' })
    expect(server.revisions.filter((entry) => entry.revision > baseRevision)).toHaveLength(1)
    expect(page.container.querySelector('[aria-label="AI 修改草案"]')).toBeNull()
    expect(page.container.textContent).toContain(`当前正式行程已是 v${baseRevision + 1}`)
    expect(button(page.container, '应用这项修改')).toBeUndefined()
    expect(button(page.container, '取消草案')).toBeUndefined()
    expect(page.container.querySelector('textarea')?.disabled).toBe(false)
    expect(mocks.confirmDraft).not.toHaveBeenCalled()
    expect(mocks.applyEdit).toHaveBeenCalledOnce()
    // 没有任何「AI 修改已保存」的反馈：前进的是手动编辑。
    const toasts = mocks.toastShow.mock.calls.map((call) => String(call[0]))
    expect(toasts.some((text) => text.includes('AI 对话修改已保存'))).toBe(false)
    expect(toasts.some((text) => text.includes(`已保存到 v${baseRevision + 1}`))).toBe(true)
  })
})
