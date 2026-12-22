import { act, createElement } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '@/api/client'
import type { TravelAIEditResponseV2, TravelTripRevisionV2, TravelTripV2 } from '@/api/travelV2'

const mocks = vi.hoisted(() => ({
  fetchTrip: vi.fn(),
  fetchTripConversation: vi.fn(),
  fetchRevisions: vi.fn(),
  applyEdit: vi.fn(),
  getStatus: vi.fn(),
  confirmDraft: vi.fn(),
  cancelDraft: vi.fn(),
  restoreTrip: vi.fn(),
  createKey: vi.fn(),
  loadConversation: vi.fn(),
  saveConversation: vi.fn(),
  toastShow: vi.fn(),
}))

vi.mock('@/api/travelV2', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/travelV2')>()),
  fetchTravelTripV2: mocks.fetchTrip,
  fetchTravelTripConversationV2: mocks.fetchTripConversation,
  fetchTravelTripRevisionsV2: mocks.fetchRevisions,
  applyTravelTripAIEditV2: mocks.applyEdit,
  fetchTravelTripAIEditStatusV2: mocks.getStatus,
  confirmTravelTripAIDraftV2: mocks.confirmDraft,
  cancelTravelTripAIDraftV2: mocks.cancelDraft,
  restoreTravelTripV2: mocks.restoreTrip,
  createTravelV2IdempotencyKey: mocks.createKey,
}))

// 会话历史的存取换成内存实现；useTravelConversation 本身用真实实现，
// 这样「刷新后恢复草案」走的是真实的 sessionStorage + 服务端合并路径。
vi.mock('@/api/travel', () => ({
  getTravelConversationMessages: mocks.loadConversation,
  saveTravelConversationMessages: mocks.saveConversation,
  streamTravelPlanV2: vi.fn(),
}))

vi.mock('@/components/travel/useTypewriter', () => ({
  useTypewriter: (text: string) => text,
}))

vi.mock('@/components/shared/Toast', () => ({
  useToast: () => ({ show: mocks.toastShow }),
}))

vi.mock('./TravelSearchPanel', () => ({ default: () => null }))
vi.mock('./TravelV2Map', () => ({ default: () => null }))
vi.mock('./TravelV2EditDialog', () => ({ default: () => null }))
vi.mock('./TravelV2Frame', () => ({ TravelBottomNav: () => null }))
vi.mock('next/navigation', () => ({ useRouter: () => ({ push: vi.fn() }) }))

import TravelV2TripWorkspace from './TravelV2TripWorkspace'

;(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true

// 虚构两日行程：第 1 天上午湖边、下午博物馆，第 2 天上午公园；草案只换第 1 天下午。
const tripId = '00000000-0000-4000-8000-000000000411'
const conversationId = 'conv-linlan-two-day-0001'
const galleryRequest = '把第一天的临澜博物馆换成临澜美术馆'
const MUSEUM = '临澜博物馆'
const GALLERY = '临澜美术馆'
// 故意不从 v1 开始：断言一律按「当前 Revision」推导，不绑定样本版本号。
const baseRevision = 7

type Afternoon = typeof MUSEUM | typeof GALLERY

function makeTrip(revision: number, afternoon: Afternoon): TravelTripV2 {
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
          item(`${tripId}-museum`, afternoon, '14:00', 120, 30.02),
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

interface SyntheticDraft {
  pendingId: string
  operationKey: string
  baseRevision: number
  consumed: boolean
}

type RestoreResponse = {
  saved: true; trip_id: string; revision: number
  document: TravelTripV2['document']; status: 'active'; replayed: boolean
}

/**
 * 合成接口：只复刻工作台依赖的后端契约形状——同一 pending_id 的确认只提交一次、
 * 权威状态按 operation_key 可查、恢复请求「同键同载荷重放 / 同键异载 409 / 过期版本 409」、
 * 回执可能在途中丢失。「去重是否真的成立」由后端测试与隔离环境验证，本替身不作为证据。
 */
function createSyntheticServer() {
  const original = makeTrip(baseRevision, MUSEUM)
  const confirmed = makeTrip(baseRevision + 1, GALLERY)
  const server = {
    trip: original,
    revisions: [
      revisionEntry(baseRevision, baseRevision - 1, original.document, 'structured_edit', '第二天公园改到 09:30'),
      revisionEntry(baseRevision - 1, null, original.document, 'create', '创建行程'),
    ],
    draft: null as SyntheticDraft | null,
    confirmRequests: 0,
    formalCommits: 0,
    restoreCommits: 0,
    restoreRequests: [] as Array<{ key: string; expected: number; target: number }>,
    loseNextRestoreResponse: false,
  }
  const lastRestore: { key: string; expected: number; target: number; response: RestoreResponse | null } = {
    key: '', expected: 0, target: 0, response: null,
  }
  const pendingResponse = (draft: SyntheticDraft): TravelAIEditResponseV2 => ({
    status: 'pending_confirmation', saved: false, trip_id: tripId,
    operation_key: draft.operationKey, base_revision: draft.baseRevision,
    pending_id: draft.pendingId,
    pending_confirmation: {
      pending_id: draft.pendingId, status: 'pending_confirmation',
      base_revision: draft.baseRevision, expires_at: '2026-12-19T10:00:00Z',
      change_summary: '第一天下午改为临澜美术馆',
      diff: { changes: [
        { item_id: `${tripId}-museum`, item_title: MUSEUM, field: 'title', before: MUSEUM, after: GALLERY },
      ] },
    },
  })

  mocks.fetchTrip.mockImplementation(async () => structuredClone(server.trip))
  mocks.fetchRevisions.mockImplementation(async () => ({ trip_id: tripId, revisions: structuredClone(server.revisions) }))
  mocks.fetchTripConversation.mockImplementation(async (id: string) => ({
    trip_id: id, conversation_id: conversationId, linked: true, server_now: '2026-12-08T00:00:00Z',
  }))
  mocks.loadConversation.mockImplementation(async () => ({ messages: [] }))
  mocks.saveConversation.mockImplementation(async () => ({ saved: 0 }))
  mocks.applyEdit.mockImplementation(async (_id: string, input: { expected_revision: number }, key: string) => {
    server.draft ??= {
      pendingId: 'pending-gallery-0001', operationKey: key,
      baseRevision: input.expected_revision, consumed: false,
    }
    return pendingResponse(server.draft)
  })
  mocks.getStatus.mockImplementation(async (_id: string, key: string) => {
    const draft = server.draft
    if (!draft || draft.operationKey !== key) {
      throw new ApiError('没有该编辑操作', 404, null, 'AI_EDIT_OPERATION_NOT_FOUND')
    }
    return draft.consumed
      ? {
        status: 'succeeded', saved: true, trip_id: tripId, operation_key: key,
        base_revision: draft.baseRevision, new_revision: draft.baseRevision + 1,
      } as TravelAIEditResponseV2
      : pendingResponse(draft)
  })
  mocks.confirmDraft.mockImplementation(async (_id: string, pendingId: string) => {
    server.confirmRequests += 1
    const draft = server.draft!
    if (pendingId !== draft.pendingId) {
      throw new ApiError('没有该 AI 草案', 404, null, 'AI_EDIT_DRAFT_NOT_FOUND')
    }
    if (!draft.consumed) {
      server.formalCommits += 1
      server.trip = structuredClone(confirmed)
      server.revisions = [
        revisionEntry(baseRevision + 1, baseRevision, confirmed.document, 'ai_edit', '第一天下午改为临澜美术馆'),
        ...server.revisions,
      ]
      draft.consumed = true
    }
    return {
      status: 'succeeded', saved: true, trip_id: tripId, operation_key: draft.operationKey,
      base_revision: draft.baseRevision, new_revision: baseRevision + 1, pending_id: draft.pendingId,
    } as TravelAIEditResponseV2
  })
  mocks.restoreTrip.mockImplementation(async (
    _id: string, input: { expected_revision: number; target_revision: number }, key: string,
  ): Promise<RestoreResponse> => {
    server.restoreRequests.push({ key, expected: input.expected_revision, target: input.target_revision })
    let response: RestoreResponse
    if (lastRestore.key === key && lastRestore.response
      && lastRestore.expected === input.expected_revision && lastRestore.target === input.target_revision) {
      response = { ...lastRestore.response, replayed: true }
    } else {
      if (lastRestore.key === key) {
        throw new ApiError('Idempotency-Key 已用于不同的编辑请求', 409, null, 'IDEMPOTENCY_CONFLICT')
      }
      if (server.trip.revision !== input.expected_revision) {
        throw new ApiError('行程版本已变化，请刷新后重试', 409, null, 'VERSION_CONFLICT')
      }
      const target = server.revisions.find((entry) => entry.revision === input.target_revision)
      if (!target) throw new ApiError('历史版本不存在', 404, null, 'NOT_FOUND')
      server.restoreCommits += 1
      server.trip = {
        ...server.trip, revision: input.expected_revision + 1,
        document: structuredClone(target.snapshot),
      }
      server.revisions = [
        revisionEntry(server.trip.revision, input.expected_revision, target.snapshot, 'restore_revision', `恢复版本 ${input.target_revision}`),
        ...server.revisions,
      ]
      response = {
        saved: true, trip_id: tripId, revision: server.trip.revision,
        document: server.trip.document, status: 'active', replayed: false,
      }
      Object.assign(lastRestore, {
        key, expected: input.expected_revision, target: input.target_revision, response,
      })
    }
    if (server.loseNextRestoreResponse) {
      server.loseNextRestoreResponse = false
      throw new TypeError('Failed to fetch')
    }
    return response
  })
  return server
}

const mounted: Array<{ root: Root; container: HTMLDivElement }> = []

function mountPage() {
  const container = document.createElement('div')
  const root = createRoot(container)
  mounted.push({ root, container })
  act(() => root.render(createElement(TravelV2TripWorkspace, { tripId })))
  return { root, container }
}

function unmountPage(page: { root: Root }) {
  act(() => page.root.unmount())
  const index = mounted.findIndex((entry) => entry.root === page.root)
  if (index >= 0) mounted.splice(index, 1)
}

async function settle() {
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)) })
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

/** 正式时间轴（桌面与窄屏各渲染一份）上某个行程项的编辑入口数量。 */
function timelineEntries(container: HTMLElement, title: string): number {
  return container.querySelectorAll(`button[aria-label="打开「${title}」的编辑与候选"]`).length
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

function savedToasts(): string[] {
  return mocks.toastShow.mock.calls.map((call) => String(call[0]))
}

describe('V2 工作台：AI 草案确认与撤销', () => {
  let keyCounter = 0

  beforeEach(() => {
    for (const mock of Object.values(mocks)) mock.mockReset()
    window.sessionStorage.clear()
    window.localStorage.clear()
    keyCounter = 0
    mocks.createKey.mockImplementation(() => `stable-key-${++keyCounter}`)
  })

  afterEach(() => {
    for (const page of mounted.splice(0)) act(() => page.root.unmount())
    window.sessionStorage.clear()
    window.localStorage.clear()
    vi.clearAllMocks()
  })

  it('AI 只产草案：正式时间轴与版本不变；刷新后恢复草案且不重发生成请求', async () => {
    const server = createSyntheticServer()
    const page = mountPage()
    await waitFor(() => page.container.querySelector('textarea') !== null)
    expect(timelineEntries(page.container, MUSEUM)).toBe(2)

    await submit(page.container, galleryRequest)
    await waitFor(() => page.container.querySelector('[aria-label="AI 修改草案"]') !== null)

    // 草案只存在于助手里：正式时间轴、版本号都没有变，也没有任何保存成功的反馈。
    const draftCard = page.container.querySelector('[aria-label="AI 修改草案"]')!
    expect(draftCard.textContent).toContain(`正式行程 v${baseRevision} 尚未改变`)
    expect(draftCard.textContent).toContain('建议改为：临澜美术馆')
    expect(timelineEntries(page.container, MUSEUM)).toBe(2)
    expect(timelineEntries(page.container, GALLERY)).toBe(0)
    expect(page.container.textContent).toContain(`V2 正式行程 · v${baseRevision}`)
    expect(server.formalCommits).toBe(0)
    expect(server.confirmRequests).toBe(0)
    expect(savedToasts()).toEqual([])
    const originalDraft = server.draft
    expect(originalDraft).not.toBeNull()
    const originalOperationKey = originalDraft!.operationKey
    const originalPendingId = originalDraft!.pendingId

    // 刷新 = 整页重挂载：正式行程从服务端重读，草案从会话恢复，不再调用生成请求。
    unmountPage(page)
    const refreshed = mountPage()
    await waitFor(() => refreshed.container.querySelector('[aria-label="AI 修改草案"]') !== null)

    expect(mocks.applyEdit).toHaveBeenCalledOnce()
    expect(mocks.getStatus).toHaveBeenCalledWith(tripId, originalOperationKey)
    expect(server.draft?.operationKey).toBe(originalOperationKey)
    expect(server.draft?.pendingId).toBe(originalPendingId)
    const refreshedDraft = refreshed.container.querySelector('[aria-label="AI 修改草案"]')!
    expect(refreshedDraft.textContent).toContain('原内容：临澜博物馆')
    expect(refreshedDraft.textContent).toContain('建议改为：临澜美术馆')
    expect(timelineEntries(refreshed.container, MUSEUM)).toBe(2)
    expect(timelineEntries(refreshed.container, GALLERY)).toBe(0)
    expect(refreshed.container.textContent).toContain(`V2 正式行程 · v${baseRevision}`)
    expect(server.trip.revision).toBe(baseRevision)
    expect(server.revisions).toHaveLength(2)
    expect(server.formalCommits).toBe(0)
    expect(server.confirmRequests).toBe(0)
    expect(savedToasts()).toEqual([])
  })

  it('应用草案后撤销：回执丢失时同键重试只提交一次，刷新后与服务端一致', async () => {
    const server = createSyntheticServer()
    const page = mountPage()
    await waitFor(() => page.container.querySelector('textarea') !== null)
    await submit(page.container, galleryRequest)
    await waitFor(() => page.container.querySelector('[aria-label="AI 修改草案"]') !== null)

    // 明确应用后，正式行程才前进到「第 1 天下午 = 美术馆」。
    await act(async () => { button(page.container, '应用这项修改')!.click() })
    await waitFor(() => savedToasts().some((text) => text.includes('AI 对话修改已保存')))
    expect(timelineEntries(page.container, GALLERY)).toBe(2)
    expect(timelineEntries(page.container, MUSEUM)).toBe(0)
    expect(page.container.textContent).toContain(`V2 正式行程 · v${baseRevision + 1}`)
    expect(server.formalCommits).toBe(1)
    const undo = page.container.querySelector<HTMLButtonElement>('button[aria-label="撤销最近一次正式变更"]')
    expect(undo).not.toBeNull()

    // 撤销请求已在服务端提交，但回执丢失；连点两次也只发出一个请求。
    server.loseNextRestoreResponse = true
    await act(async () => {
      undo!.dispatchEvent(new MouseEvent('click', { bubbles: true }))
      undo!.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    await waitFor(() => button(page.container, '使用同一请求安全重试') !== undefined)

    expect(server.restoreRequests).toEqual([
      { key: 'stable-key-2', expected: baseRevision + 1, target: baseRevision },
    ])
    expect(server.restoreCommits).toBe(1)
    // 结果待核实：页面保留上次确认的版本，不冒充成功也不回退显示。
    expect(page.container.textContent).toContain('状态待核实')
    expect(page.container.textContent).toContain('请使用同一请求安全重试')
    expect(timelineEntries(page.container, GALLERY)).toBe(2)
    expect(page.container.textContent).toContain(`V2 正式行程 · v${baseRevision + 1}`)
    expect(savedToasts().some((text) => text.includes('已恢复到 v'))).toBe(false)

    // 安全重试复用同一个幂等键与同一份载荷：服务端只重放，不再新增 Revision。
    await act(async () => { button(page.container, '使用同一请求安全重试')!.click() })
    await waitFor(() => savedToasts().some((text) => text.includes(`已恢复到 v${baseRevision} 的内容`)))

    expect(server.restoreRequests).toEqual([
      { key: 'stable-key-2', expected: baseRevision + 1, target: baseRevision },
      { key: 'stable-key-2', expected: baseRevision + 1, target: baseRevision },
    ])
    expect(server.restoreCommits).toBe(1)
    expect(server.trip.revision).toBe(baseRevision + 2)
    expect(server.revisions).toHaveLength(4)
    expect(timelineEntries(page.container, MUSEUM)).toBe(2)
    expect(timelineEntries(page.container, GALLERY)).toBe(0)
    expect(page.container.textContent).toContain(`V2 正式行程 · v${baseRevision + 2}`)

    // 刷新后与服务端一致：博物馆恢复为当前内容，且不再提供「撤销这次恢复」的快捷入口。
    unmountPage(page)
    const refreshed = mountPage()
    await waitFor(() => refreshed.container.querySelector('textarea') !== null)

    expect(timelineEntries(refreshed.container, MUSEUM)).toBe(2)
    expect(timelineEntries(refreshed.container, GALLERY)).toBe(0)
    expect(refreshed.container.textContent).toContain(`V2 正式行程 · v${baseRevision + 2}`)
    expect(refreshed.container.querySelector('button[aria-label="撤销最近一次正式变更"]')).toBeNull()
    expect(button(refreshed.container, '撤销')).toBeUndefined()

    await act(async () => {
      refreshed.container.querySelector<HTMLButtonElement>('button[aria-label="查看版本历史"]')!.click()
    })
    await waitFor(() => refreshed.container.querySelector('[role="dialog"] ol li') !== null)
    const current = [...refreshed.container.querySelectorAll('[role="dialog"] ol li')]
      .find((entry) => entry.textContent?.includes(`版本 v${baseRevision + 2}`))
    expect(current?.textContent).toContain('当前')
    expect(current?.textContent).toContain(`恢复版本 ${baseRevision}`)
    expect(server.restoreRequests).toHaveLength(2)
    expect(server.restoreCommits).toBe(1)
  })

  it('另一个标签页基于旧版本的重复撤销被版本冲突拒绝：不重复写入，显式刷新后不自动重放', async () => {
    const server = createSyntheticServer()
    const tabA = mountPage()
    await waitFor(() => tabA.container.querySelector('textarea') !== null)
    await submit(tabA.container, galleryRequest)
    await waitFor(() => tabA.container.querySelector('[aria-label="AI 修改草案"]') !== null)
    await act(async () => { button(tabA.container, '应用这项修改')!.click() })
    await waitFor(() => savedToasts().some((text) => text.includes('AI 对话修改已保存')))

    // 标签页 B 在撤销之前载入，停留在 v{base+1} 的视图上。
    const tabB = mountPage()
    await waitFor(() => tabB.container.querySelector('textarea') !== null)
    const undoB = tabB.container.querySelector<HTMLButtonElement>('button[aria-label="撤销最近一次正式变更"]')
    expect(undoB).not.toBeNull()
    expect(tabB.container.textContent).toContain(`V2 正式行程 · v${baseRevision + 1}`)

    await act(async () => {
      tabA.container.querySelector<HTMLButtonElement>('button[aria-label="撤销最近一次正式变更"]')!.click()
    })
    await waitFor(() => savedToasts().some((text) => text.includes(`已恢复到 v${baseRevision} 的内容`)))
    expect(server.restoreCommits).toBe(1)

    // 标签页 B 仍按旧版本 v{base+1} 发起撤销：服务端以版本冲突拒绝，不产生第二次写入。
    await act(async () => { undoB!.click() })
    await waitFor(() => button(tabB.container, '刷新最新版本并重新编辑') !== undefined)

    expect(server.restoreRequests).toHaveLength(2)
    expect(server.restoreRequests[1]).toMatchObject({ expected: baseRevision + 1, target: baseRevision })
    expect(server.restoreRequests[1].key).not.toBe(server.restoreRequests[0].key)
    expect(server.restoreCommits).toBe(1)
    expect(server.trip.revision).toBe(baseRevision + 2)
    expect(tabB.container.textContent).toContain('版本冲突')
    expect(tabB.container.textContent).toContain('行程 Revision 已变化，本次操作没有应用')
    // 冲突页保留自己上次确认的版本，不冒充已撤销，也不悄悄换成服务端最新内容。
    expect(tabB.container.textContent).toContain(`V2 正式行程 · v${baseRevision + 1}`)
    expect(timelineEntries(tabB.container, GALLERY)).toBe(2)

    await act(async () => { button(tabB.container, '刷新最新版本并重新编辑')!.click() })
    await waitFor(() => tabB.container.textContent.includes(`V2 正式行程 · v${baseRevision + 2}`))

    expect(tabB.container.textContent).toContain('原修改未自动重放')
    expect(timelineEntries(tabB.container, MUSEUM)).toBe(2)
    expect(server.restoreRequests).toHaveLength(2)
    expect(server.restoreCommits).toBe(1)
  })
})
