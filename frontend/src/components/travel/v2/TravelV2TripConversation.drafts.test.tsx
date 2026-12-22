import { act, createElement, useState } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '@/api/client'
import { useTravelConversation } from '@/components/travel/useTravelConversation'
import type { TravelConversationMessage } from '@/components/travel/useTravelConversation'
import type { TravelAIEditResponseV2, TravelTripV2 } from '@/api/travelV2'

const mocks = vi.hoisted(() => ({
  applyEdit: vi.fn(),
  getStatus: vi.fn(),
  getPending: vi.fn(),
  resolvePending: vi.fn(),
  cancelPending: vi.fn(),
  confirmDraft: vi.fn(),
  cancelDraft: vi.fn(),
  fetchTrip: vi.fn(),
  fetchTripConversation: vi.fn(),
  loadConversation: vi.fn(async () => ({
    messages: [] as Array<{ id: string | number; role: 'user' | 'assistant'; content: string }>,
  })),
  saveConversation: vi.fn(async () => ({ saved: 0 })),
  stream: vi.fn(),
}))

vi.mock('@/api/travelV2', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/travelV2')>()),
  applyTravelTripAIEditV2: mocks.applyEdit,
  fetchTravelTripAIEditStatusV2: mocks.getStatus,
  fetchTravelTripAIPendingResolutionV2: mocks.getPending,
  resolveTravelTripAIPendingResolutionV2: mocks.resolvePending,
  cancelTravelTripAIPendingResolutionV2: mocks.cancelPending,
  confirmTravelTripAIDraftV2: mocks.confirmDraft,
  cancelTravelTripAIDraftV2: mocks.cancelDraft,
  fetchTravelTripV2: mocks.fetchTrip,
  fetchTravelTripConversationV2: mocks.fetchTripConversation,
  createTravelV2IdempotencyKey: () => 'operation-key-0001',
}))

vi.mock('@/api/travel', () => ({
  getTravelConversationMessages: mocks.loadConversation,
  saveTravelConversationMessages: mocks.saveConversation,
  streamTravelPlanV2: mocks.stream,
}))

// 打字机是纯展示动画（useTypewriter.test.tsx 专项覆盖）；这里直显，只断言最终文本。
vi.mock('@/components/travel/useTypewriter', () => ({
  useTypewriter: (text: string) => text,
}))

import TravelV2TripConversation from './TravelV2TripConversation'

;(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true

// 虚构两日行程：第 1 天上午湖边、下午博物馆，第 2 天上午公园。
const tripId = '00000000-0000-4000-8000-000000000311'
const conversationId = `travel-v2-trip-${tripId}`
const museumItemId = `${tripId}-museum`
const operationKey = 'operation-key-0001'
const galleryRequest = '把第一天的临澜博物馆换成临澜美术馆'
// 故意不从 v1 开始：断言一律按「当前 Revision + 1」推导，不绑定样本版本号。
const baseRevision = 7

function makeTrip(revision: number): TravelTripV2 {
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
          item(museumItemId, '临澜博物馆', '14:00', 120, 30.02),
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

interface SyntheticDraft {
  pendingId: string
  operationKey: string
  baseRevision: number
  state: 'pending' | 'consumed'
  newRevision?: number
}

/**
 * 合成接口：只复刻前端依赖的后端契约形状（同一 pending_id 的确认只提交一次正式
 * Revision、权威状态可按 operation_key 查询、确认与状态读取都可能丢回执）。
 * 「去重是否真的成立」由后端测试与隔离环境验证，本替身不作为那方面的证据。
 */
function createSyntheticServer() {
  const server = {
    trip: makeTrip(baseRevision),
    draft: null as SyntheticDraft | null,
    confirmRequests: 0,
    formalCommits: 0,
    statusReads: 0,
    loseNextConfirmResponse: false,
    loseNextStatusRead: false,
  }
  const pendingContract = (draft: SyntheticDraft) => ({
    pending_id: draft.pendingId, status: 'pending_confirmation' as const,
    base_revision: draft.baseRevision, expires_at: '2026-12-19T10:00:00Z',
    change_summary: '第一天下午改为临澜美术馆',
    diff: { changes: [
      { item_id: museumItemId, item_title: '临澜博物馆', field: 'title', before: '临澜博物馆', after: '临澜美术馆' },
      {
        item_id: museumItemId, item_title: '临澜美术馆', field: 'place',
        before: { name: '临澜博物馆', address: '临澜市虚构区临澜博物馆路' },
        after: { name: '临澜美术馆', address: '临澜市虚构区示例路 2 号' },
      },
    ] },
  })
  const pendingResponse = (draft: SyntheticDraft): TravelAIEditResponseV2 => ({
    status: 'pending_confirmation', saved: false, trip_id: tripId,
    operation_key: draft.operationKey, base_revision: draft.baseRevision,
    pending_id: draft.pendingId, pending_confirmation: pendingContract(draft),
  })

  mocks.applyEdit.mockImplementation(async (_id: string, input: { expected_revision: number }, key: string) => {
    server.draft = server.draft ?? {
      pendingId: 'pending-gallery-0001', operationKey: key,
      baseRevision: input.expected_revision, state: 'pending',
    }
    return pendingResponse(server.draft)
  })
  mocks.confirmDraft.mockImplementation(async (id: string, _pendingId: string) => {
    server.confirmRequests += 1
    const draft = server.draft!
    const replayed = draft.state === 'consumed'
    if (!replayed) {
      server.formalCommits += 1
      server.trip = { ...server.trip, revision: server.trip.revision + 1 }
      draft.state = 'consumed'
      draft.newRevision = server.trip.revision
    }
    const response: TravelAIEditResponseV2 = {
      status: 'succeeded', saved: true, trip_id: id, operation_key: draft.operationKey,
      base_revision: draft.baseRevision, new_revision: draft.newRevision,
      pending_id: draft.pendingId,
    }
    if (server.loseNextConfirmResponse) {
      server.loseNextConfirmResponse = false
      throw new TypeError('Failed to fetch')
    }
    return { ...response, new_revision: replayed ? draft.newRevision : response.new_revision }
  })
  mocks.getStatus.mockImplementation(async (id: string, key: string) => {
    server.statusReads += 1
    if (server.loseNextStatusRead) {
      server.loseNextStatusRead = false
      throw new TypeError('Failed to fetch')
    }
    const draft = server.draft
    if (!draft || draft.operationKey !== key) throw new ApiError('没有该编辑操作', 404, null, 'AI_EDIT_OPERATION_NOT_FOUND')
    if (draft.state === 'pending') return pendingResponse(draft)
    return {
      status: 'succeeded', saved: true, trip_id: id, operation_key: key,
      base_revision: draft.baseRevision, new_revision: draft.newRevision,
    } as TravelAIEditResponseV2
  })
  mocks.fetchTrip.mockImplementation(async () => makeTrip(server.trip.revision))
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

function Tab({
  initialMessages, onTripSaved, onRefreshTrip, trip,
}: {
  initialMessages: TravelConversationMessage[]
  onTripSaved: (revision: number) => Promise<void> | void
  onRefreshTrip?: () => Promise<void> | void
  trip: TravelTripV2
}) {
  // 每个标签页各自持有会话状态，相当于各自独立的 sessionStorage。
  const [messages, setMessages] = useState(initialMessages)
  return <TravelV2TripConversation
    trip={trip}
    conversationId={conversationId}
    conversation={{ messages, setMessages, syncError: '' }}
    onTripSaved={onTripSaved}
    onRefreshTrip={onRefreshTrip}
  />
}

function FreshSessionTab() {
  const conversation = useTravelConversation(conversationId)
  return <TravelV2TripConversation
    trip={makeTrip(baseRevision)}
    conversationId={conversationId}
    conversation={conversation}
    onTripSaved={vi.fn()}
  />
}

const mounted: Array<{ root: Root; container: HTMLDivElement }> = []

function mountTab(options: {
  messages?: TravelConversationMessage[]
  trip?: TravelTripV2
  onTripSaved?: (revision: number) => Promise<void> | void
  onRefreshTrip?: () => Promise<void> | void
} = {}) {
  const container = document.createElement('div')
  const root = createRoot(container)
  mounted.push({ root, container })
  const onTripSaved = options.onTripSaved ?? vi.fn()
  const onRefreshTrip = options.onRefreshTrip ?? vi.fn()
  act(() => root.render(createElement(Tab, {
    initialMessages: options.messages ?? [],
    trip: options.trip ?? makeTrip(baseRevision),
    onTripSaved,
    onRefreshTrip,
  })))
  return { container, onTripSaved, onRefreshTrip }
}

function mountFreshSessionTab() {
  const container = document.createElement('div')
  const root = createRoot(container)
  mounted.push({ root, container })
  act(() => root.render(createElement(FreshSessionTab)))
  return { container }
}

async function settle() {
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)) })
}

async function waitFor(check: () => boolean) {
  for (let attempt = 0; attempt < 200 && !check(); attempt += 1) {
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

describe('V2 AI 草案确认：两个标签页与不确定回执', () => {
  beforeEach(() => {
    for (const mock of Object.values(mocks)) mock.mockReset()
    window.sessionStorage.clear()
  })

  afterEach(() => {
    for (const tab of mounted.splice(0)) act(() => tab.root.unmount())
    vi.clearAllMocks()
    window.sessionStorage.clear()
  })

  it('复制标签使用同一操作键和草案差异：确认只提交一次正式 Revision', async () => {
    const server = createSyntheticServer()
    // 先建立真实草案记录，再复制标签的会话状态；两个副本都只读同一条草案。
    await mocks.applyEdit(tripId, { expected_revision: baseRevision }, operationKey)
    const copiedMessages = restoredDraftMessages()
    const tabA = mountTab({ messages: structuredClone(copiedMessages) })
    const tabB = mountTab({ messages: structuredClone(copiedMessages) })
    await settle()

    // 两份标签副本读取相同操作键、同一 pending ID 与同一差异，且都没有提前写正式版。
    expect(mocks.applyEdit).toHaveBeenCalledOnce()
    expect(mocks.applyEdit).toHaveBeenCalledWith(tripId, { expected_revision: baseRevision }, operationKey)
    expect(mocks.getStatus).toHaveBeenCalledTimes(2)
    expect(mocks.getStatus.mock.calls).toEqual([
      [tripId, operationKey],
      [tripId, operationKey],
    ])
    expect(server.draft).toMatchObject({
      pendingId: 'pending-gallery-0001', operationKey, baseRevision, state: 'pending',
    })
    expect(server.trip.revision).toBe(baseRevision)
    expect(server.formalCommits).toBe(0)
    for (const tab of [tabA, tabB]) {
      expect(tab.container.querySelector('[aria-label="AI 修改草案"]')).not.toBeNull()
      expect(tab.container.textContent).toContain(`正式行程 v${baseRevision} 尚未改变`)
      expect(tab.container.textContent).toContain('建议改为：临澜美术馆')
      expect(tab.onTripSaved).not.toHaveBeenCalled()
    }
    expect(server.confirmRequests).toBe(0)

    const applyA = button(tabA.container, '应用这项修改')!
    const applyB = button(tabB.container, '应用这项修改')!
    await act(async () => {
      applyA.click()
      applyB.click()
    })
    await waitFor(() => button(tabA.container, '应用这项修改') === undefined
      && button(tabB.container, '应用这项修改') === undefined)
    await settle()

    expect(server.confirmRequests).toBe(2)
    expect(server.formalCommits).toBe(1)
    for (const tab of [tabA, tabB]) {
      expect(tab.container.textContent).toContain(`服务端操作账本已确认保存到 v${baseRevision + 1}`)
      expect(tab.container.textContent).not.toContain('修改建议预览')
      expect(tab.onTripSaved).toHaveBeenCalledOnce()
      expect(tab.onTripSaved).toHaveBeenCalledWith(baseRevision + 1)
    }
  })

  it('全新浏览器上下文从已关联的服务端会话恢复草案，正式 Revision 保持不变', async () => {
    const server = createSyntheticServer()
    await mocks.applyEdit(tripId, { expected_revision: baseRevision }, operationKey)
    // 新上下文没有本地 sessionStorage；同一 Trip 的服务端会话历史保留原操作标记。
    expect(window.sessionStorage.length).toBe(0)
    mocks.loadConversation.mockResolvedValue({ messages: [
      {
        id: 'server-user-1', role: 'user',
        content: `${galleryRequest}\n[[travel-v2-ai-edit:${operationKey}:${baseRevision}]]`,
      },
      {
        id: 'server-assistant-1', role: 'assistant',
        content: `修改建议已保存为草案。请先核对实际差异，再选择应用或取消。正式行程尚未改变。\n[[travel-v2-ai-result:${operationKey}:pending_confirmation]]`,
      },
    ] })

    const tab = mountFreshSessionTab()
    await waitFor(() => tab.container.querySelector('[aria-label="AI 修改草案"]') !== null)

    expect(mocks.loadConversation).toHaveBeenCalledWith(conversationId)
    expect(mocks.applyEdit).toHaveBeenCalledOnce()
    expect(mocks.getStatus).toHaveBeenCalledWith(tripId, operationKey)
    expect(server.draft).toMatchObject({
      pendingId: 'pending-gallery-0001', operationKey, baseRevision, state: 'pending',
    })
    expect(tab.container.textContent).toContain(`正式行程 v${baseRevision} 尚未改变`)
    expect(tab.container.textContent).toContain('建议改为：临澜美术馆')
    expect(server.trip.revision).toBe(baseRevision)
    expect(server.formalCommits).toBe(0)
    expect(button(tab.container, '应用这项修改')).toBeDefined()
  })

  it('确认已提交但回执丢失：凭权威账本收敛，不重复发送确认', async () => {
    const server = createSyntheticServer()
    server.loseNextConfirmResponse = true
    const tab = mountTab({ messages: restoredDraftMessages() })
    await settle()

    await act(async () => { button(tab.container, '应用这项修改')!.click() })
    await waitFor(() => tab.container.textContent.includes(`服务端操作账本已确认保存到 v${baseRevision + 1}`))

    expect(server.confirmRequests).toBe(1)
    expect(server.formalCommits).toBe(1)
    expect(server.statusReads).toBeGreaterThan(0)
    expect(tab.onTripSaved).toHaveBeenCalledOnce()
    expect(tab.onTripSaved).toHaveBeenCalledWith(baseRevision + 1)
    expect(button(tab.container, '应用这项修改')).toBeUndefined()
  })

  it('确认回执与状态查询同时失败：显示待核实，只允许继续查询原操作而不盲发确认', async () => {
    const server = createSyntheticServer()
    server.loseNextConfirmResponse = true
    const tab = mountTab({ messages: restoredDraftMessages() })
    await settle()
    expect(button(tab.container, '应用这项修改')).toBeDefined()

    // 只丢确认之后的那次状态查询；挂载时恢复草案的查询保持正常。
    server.loseNextStatusRead = true
    await act(async () => { button(tab.container, '应用这项修改')!.click() })
    await waitFor(() => button(tab.container, '继续查询原操作') !== undefined)

    // 结果未知时不报成功、不刷新正式行程，也不保留会再次提交确认的入口。
    expect(tab.container.textContent).toContain('结果待核实')
    expect(tab.container.textContent).not.toContain('已确认保存')
    expect(button(tab.container, '应用这项修改')).toBeUndefined()
    expect(tab.onTripSaved).not.toHaveBeenCalled()
    expect(server.confirmRequests).toBe(1)

    await act(async () => { button(tab.container, '继续查询原操作')!.click() })
    await waitFor(() => tab.container.textContent.includes(`服务端操作账本已确认保存到 v${baseRevision + 1}`))

    expect(server.confirmRequests).toBe(1)
    expect(server.formalCommits).toBe(1)
    expect(tab.onTripSaved).toHaveBeenCalledOnce()
    expect(tab.onTripSaved).toHaveBeenCalledWith(baseRevision + 1)
  })

  it('确认遇到服务端暂时不可用（503，行程未写入）：不报成功，草案保留可再次应用', async () => {
    const server = createSyntheticServer()
    mocks.confirmDraft.mockImplementationOnce(async () => {
      server.confirmRequests += 1
      throw new ApiError(
        '行程没有保存，请稍后重试', 503,
        { code: 'TRAVEL_V2_PERSISTENCE_UNAVAILABLE' },
      )
    })
    const tab = mountTab({ messages: restoredDraftMessages() })
    await settle()

    await act(async () => { button(tab.container, '应用这项修改')!.click() })
    await waitFor(() => !tab.container.textContent.includes('正在验证草案有效期'))

    // 真正失败且可重试：没有成功反馈、没有刷新正式行程，权威状态仍是待确认。
    expect(server.formalCommits).toBe(0)
    expect(tab.container.textContent).not.toContain('已确认保存')
    expect(tab.onTripSaved).not.toHaveBeenCalled()
    expect(tab.container.querySelector('[aria-label="AI 修改草案"]')).not.toBeNull()
    expect(button(tab.container, '应用这项修改')).toBeDefined()

    await act(async () => { button(tab.container, '应用这项修改')!.click() })
    await waitFor(() => tab.container.textContent.includes(`服务端操作账本已确认保存到 v${baseRevision + 1}`))

    expect(server.confirmRequests).toBe(2)
    expect(server.formalCommits).toBe(1)
    expect(tab.onTripSaved).toHaveBeenCalledOnce()
  })

  it('重新载入时草案基于的版本已被其它写入推进：按过期提示重新载入，不提供应用', async () => {
    const server = createSyntheticServer()
    await mocks.applyEdit('', { expected_revision: baseRevision }, operationKey)
    // 另一个标签页先完成了一项正式修改：正式行程前进到 base + 1，草案仍基于 base。
    server.trip = makeTrip(baseRevision + 1)
    const tab = mountTab({ messages: restoredDraftMessages(), trip: makeTrip(baseRevision + 1) })
    await settle()

    expect(tab.container.textContent).toContain('草案已过期')
    expect(tab.container.textContent).toContain(`当前正式行程已是 v${baseRevision + 1}`)
    expect(tab.container.textContent).toContain('重新载入')
    expect(button(tab.container, '应用这项修改')).toBeUndefined()
    expect(button(tab.container, '取消草案')).toBeUndefined()
    expect(server.confirmRequests).toBe(0)
    expect(tab.onTripSaved).not.toHaveBeenCalled()
  })

  it.each([
    { reached: 'reached-server' as const, expectedRequests: 1 },
    { reached: 'not-reached' as const, expectedRequests: 2 },
  ])('提交草案的请求回执未达（$reached）：恢复路径不换幂等键', async ({ reached, expectedRequests }) => {
    const server = createSyntheticServer()
    if (reached === 'reached-server') {
      // 请求已到服务端并落了草案，只是回执在途中丢失。
      mocks.applyEdit.mockImplementationOnce(async (_id: string, input: { expected_revision: number }, key: string) => {
        server.draft = {
          pendingId: 'pending-gallery-0001', operationKey: key,
          baseRevision: input.expected_revision, state: 'pending',
        }
        throw new TypeError('Failed to fetch')
      })
    } else {
      // 请求根本没到服务端：账本查不到（404），组件用同一幂等键重发原请求。
      mocks.applyEdit.mockImplementationOnce(async () => { throw new TypeError('Failed to fetch') })
    }
    const tab = mountTab()
    await settle()

    await submit(tab.container, galleryRequest)
    await waitFor(() => tab.container.querySelector('[aria-label="AI 修改草案"]') !== null)

    expect(mocks.applyEdit).toHaveBeenCalledTimes(expectedRequests)
    // 每次请求都是同一个幂等键与同一段文本；绝不换键生成第二份草案。
    for (const call of mocks.applyEdit.mock.calls) {
      expect(call[1]).toEqual({ expected_revision: baseRevision, user_message: galleryRequest, conversation_id: conversationId })
      expect(call[2]).toBe(operationKey)
    }
    expect(tab.container.textContent).toContain('建议改为：临澜美术馆')
    expect(tab.onTripSaved).not.toHaveBeenCalled()
  })
})
