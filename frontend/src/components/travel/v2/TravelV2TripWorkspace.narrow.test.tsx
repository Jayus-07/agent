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
  createTravelV2IdempotencyKey: mocks.createKey,
}))

// 会话历史的存取换成内存实现；useTravelConversation 用真实实现，
// 「刷新后恢复草案」走真实的 sessionStorage 路径。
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
vi.mock('./TravelV2EditDialog', () => ({ default: () => null }))
vi.mock('./TravelV2Frame', () => ({ TravelBottomNav: () => null }))
vi.mock('next/navigation', () => ({ useRouter: () => ({ push: vi.fn() }) }))

import TravelV2TripWorkspace from './TravelV2TripWorkspace'

;(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true

// 虚构两日行程：第 1 天上午湖畔、下午博物馆，第 2 天上午公园；草案只换第 1 天下午。
const tripId = '00000000-0000-4000-8000-000000000521'
const conversationId = 'conv-linlan-narrow-0001'
const operationKey = 'operation-key-narrow-0001'
const MUSEUM = '临澜博物馆'
const GALLERY = '临澜美术馆'
const galleryRequest = '把第一天的临澜博物馆换成临澜美术馆'
// 故意不从 v1 开始：断言一律按「当前 Revision」推导，不绑定样本版本号。
const baseRevision = 7

type Afternoon = typeof MUSEUM | typeof GALLERY

function makeTrip(revision: number, afternoon: Afternoon, startDate: string | null = '2026-12-19'): TravelTripV2 {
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
        origin: '云洲', destination: '临澜', timezone: 'Asia/Shanghai', start_date: startDate, day_count: 2,
        travelers: { adults: 2, children: 0 }, budget: { amount: 2000, currency: 'CNY' },
        pace: 'balanced', interests: [], requirements: [],
      },
      selections: [],
      days: [
        { day_id: 'day-1', date: startDate ?? '', title: '湖畔与博物馆', legs: [], items: [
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

/**
 * 合成接口：只复刻工作台依赖的后端契约形状——同一 pending_id 的确认只提交一次、
 * 权威状态按 operation_key 可查。「去重是否真的成立」由后端测试与隔离环境验证，
 * 本替身不作为证据。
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
  mocks.createKey.mockImplementation(() => operationKey)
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
        base_revision: draft.baseRevision, new_revision: baseRevision + 1,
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

function savedToasts(): string[] {
  return mocks.toastShow.mock.calls.map((call) => String(call[0]))
}

// happy-dom 不计算布局：桌面（≥821px）与窄屏（<821px）两套节点同时在 DOM 里。
// 下面按各自的导航容器定位，分别断言用户在对应视口实际看到的那一套。
function desktopTimeline(container: HTMLElement): HTMLElement {
  return container.querySelector('nav[aria-label="行程与查询"]')!.closest('section') as HTMLElement
}

function narrowBlock(container: HTMLElement): HTMLElement {
  return container.querySelector('nav[aria-label="行程和查询切换"]')!.parentElement as HTMLElement
}

/** 窄屏摘要卡：窄屏块的首个节点（标题、日期人数、版本胶囊、人数/预算/节奏）。 */
function narrowSummaryCard(container: HTMLElement): HTMLElement {
  const card = narrowBlock(container).firstElementChild as HTMLElement
  expect(card.tagName).toBe('SECTION')
  return card
}

describe('V2 工作台窄屏：如实天气与正式行程标识', () => {
  beforeEach(() => {
    for (const mock of Object.values(mocks)) mock.mockReset()
    window.sessionStorage.clear()
    window.localStorage.clear()
  })

  afterEach(() => {
    for (const page of mounted.splice(0)) act(() => page.root.unmount())
    window.sessionStorage.clear()
    window.localStorage.clear()
    vi.clearAllMocks()
  })

  it.each([
    { label: '已确定出发日期', startDate: '2026-12-19' },
    { label: '未确定出发日期', startDate: null },
  ])('时间轴天气位不出现固定天气（$label）：桌面与窄屏都只说明没有行程日期的预报数据', async ({ startDate }) => {
    const server = createSyntheticServer()
    server.trip = makeTrip(baseRevision, MUSEUM, startDate)
    const page = mountPage()
    await waitFor(() => page.container.querySelector('textarea') !== null)

    // 天气与行程数据无关地写死为「多云 18℃~25℃」，属于没有数据源的假预报；
    // 修正后两套时间轴都只如实说明没有预报，不带温度、降水或出行建议。
    const fabricated = /多云|℃|降水概率|舒适宜人|🌤/
    expect(narrowBlock(page.container).textContent).not.toMatch(fabricated)
    expect(desktopTimeline(page.container).textContent).not.toMatch(fabricated)
    expect(narrowBlock(page.container).textContent).toContain('天气 · 暂无行程日期的预报数据')
    expect(desktopTimeline(page.container).textContent).toContain('天气 · 暂无行程日期的预报数据')
  })

  it('窄屏摘要卡标明正式行程与版本，不再声称自动保存', async () => {
    createSyntheticServer()
    const page = mountPage()
    await waitFor(() => page.container.querySelector('textarea') !== null)

    const card = narrowSummaryCard(page.container)
    expect(card.textContent).toContain('正式行程 · 修改确认后保存')
    expect(card.textContent).toContain(`v${baseRevision}`)
    expect(page.container.textContent).not.toContain('自动保存')
  })
})

describe('V2 工作台窄屏：正式行程与待确认草案的区分', () => {
  beforeEach(() => {
    for (const mock of Object.values(mocks)) mock.mockReset()
    window.sessionStorage.clear()
    window.localStorage.clear()
  })

  afterEach(() => {
    for (const page of mounted.splice(0)) act(() => page.root.unmount())
    window.sessionStorage.clear()
    window.localStorage.clear()
    vi.clearAllMocks()
  })

  /** 窄屏上「正式行程」这一侧的不变量：摘要卡标明正式版本，时间轴仍是正式内容。 */
  function expectFormalUnchanged(container: HTMLElement, revision: number) {
    const card = narrowSummaryCard(container)
    expect(card.textContent).toContain('正式行程 · 修改确认后保存')
    expect(card.textContent).toContain(`v${revision}`)
    const block = narrowBlock(container)
    expect(block.textContent).not.toContain('自动保存')
    expect(block.textContent).toContain(MUSEUM)
    expect(block.textContent).not.toContain(GALLERY)
  }

  it('待确认与刷新恢复：摘要卡始终是正式版本，草案只在助手里并注明正式行程尚未改变', async () => {
    const server = createSyntheticServer()
    const page = mountPage()
    await waitFor(() => page.container.querySelector('textarea') !== null)

    await submit(page.container, galleryRequest)
    await waitFor(() => page.container.querySelector('[aria-label="AI 修改草案"]') !== null)

    expect(page.container.querySelector('[aria-label="AI 修改草案"]')!.textContent)
      .toContain(`正式行程 v${baseRevision} 尚未改变`)
    expectFormalUnchanged(page.container, baseRevision)
    expect(server.formalCommits).toBe(0)
    expect(savedToasts()).toEqual([])

    // 刷新 = 整页重挂载：正式行程从服务端重读，草案从会话恢复，不再调用生成请求。
    unmountPage(page)
    const refreshed = mountPage()
    await waitFor(() => refreshed.container.querySelector('[aria-label="AI 修改草案"]') !== null)

    expect(mocks.applyEdit).toHaveBeenCalledOnce()
    expectFormalUnchanged(refreshed.container, baseRevision)
    expect(server.formalCommits).toBe(0)
    expect(savedToasts()).toEqual([])
  })

  it('应用失败（503）：不报已保存、摘要卡版本不变，草案仍可应用；再次应用成功后才前进', async () => {
    const server = createSyntheticServer()
    const page = mountPage()
    await waitFor(() => page.container.querySelector('textarea') !== null)
    await submit(page.container, galleryRequest)
    await waitFor(() => page.container.querySelector('[aria-label="AI 修改草案"]') !== null)

    mocks.confirmDraft.mockImplementationOnce(async () => {
      throw new ApiError('行程没有保存，请稍后重试', 503, { code: 'TRAVEL_V2_PERSISTENCE_UNAVAILABLE' })
    })
    await act(async () => { button(page.container, '应用这项修改')!.click() })
    await waitFor(() => button(page.container, '应用这项修改')?.disabled === false)

    expect(server.formalCommits).toBe(0)
    expect(savedToasts()).toEqual([])
    expect(page.container.textContent).toContain(`V2 正式行程 · v${baseRevision}`)
    expectFormalUnchanged(page.container, baseRevision)

    await act(async () => { button(page.container, '应用这项修改')!.click() })
    await waitFor(() => savedToasts().some((text) => text.includes('AI 对话修改已保存')))

    expect(server.formalCommits).toBe(1)
    expect(page.container.textContent).toContain(`V2 正式行程 · v${baseRevision + 1}`)
    const card = narrowSummaryCard(page.container)
    expect(card.textContent).toContain(`v${baseRevision + 1}`)
    const block = narrowBlock(page.container)
    expect(block.textContent).toContain(GALLERY)
    expect(block.textContent).not.toContain(MUSEUM)
  })

  it('刷新后草案基于的版本已被其它写入推进：按过期收口且不提供应用，摘要卡显示当前正式版本', async () => {
    const server = createSyntheticServer()
    const page = mountPage()
    await waitFor(() => page.container.querySelector('textarea') !== null)
    await submit(page.container, galleryRequest)
    await waitFor(() => page.container.querySelector('[aria-label="AI 修改草案"]') !== null)

    // 另一个标签页先完成了一项正式修改：服务端已是 v{base+1}，这份草案仍基于 v{base}。
    server.trip = makeTrip(baseRevision + 1, MUSEUM)
    server.revisions = [
      revisionEntry(baseRevision + 1, baseRevision, server.trip.document, 'structured_edit', '第二天公园改到 10:00'),
      ...server.revisions,
    ]

    unmountPage(page)
    const refreshed = mountPage()
    await waitFor(() => refreshed.container.textContent.includes('草案已过期'))

    expect(refreshed.container.textContent).toContain(`当前正式行程已是 v${baseRevision + 1}`)
    expect(refreshed.container.querySelector('[aria-label="AI 修改草案"]')).toBeNull()
    expect(button(refreshed.container, '应用这项修改')).toBeUndefined()
    const card = narrowSummaryCard(refreshed.container)
    expect(card.textContent).toContain('正式行程 · 修改确认后保存')
    expect(card.textContent).toContain(`v${baseRevision + 1}`)
    expect(narrowBlock(refreshed.container).textContent).not.toContain('自动保存')
    expect(mocks.applyEdit).toHaveBeenCalledOnce()
    expect(server.confirmRequests).toBe(0)
    expect(server.formalCommits).toBe(0)
    expect(savedToasts()).toEqual([])
  })
})
