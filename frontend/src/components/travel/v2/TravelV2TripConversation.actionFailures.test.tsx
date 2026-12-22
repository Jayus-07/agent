import { act, createElement, useState } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '@/api/client'
import type { TravelConversationMessage } from '@/components/travel/useTravelConversation'
import type { TravelAIEditResponseV2, TravelTripV2 } from '@/api/travelV2'

const mocks = vi.hoisted(() => ({
  applyEdit: vi.fn(),
  getStatus: vi.fn(),
  getPending: vi.fn(),
  confirmDraft: vi.fn(),
  cancelDraft: vi.fn(),
  resolvePending: vi.fn(),
  cancelPending: vi.fn(),
  fetchTrip: vi.fn(),
}))

vi.mock('@/api/travelV2', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/travelV2')>()),
  applyTravelTripAIEditV2: mocks.applyEdit,
  fetchTravelTripAIEditStatusV2: mocks.getStatus,
  fetchTravelTripAIPendingResolutionV2: mocks.getPending,
  confirmTravelTripAIDraftV2: mocks.confirmDraft,
  cancelTravelTripAIDraftV2: mocks.cancelDraft,
  resolveTravelTripAIPendingResolutionV2: mocks.resolvePending,
  cancelTravelTripAIPendingResolutionV2: mocks.cancelPending,
  fetchTravelTripV2: mocks.fetchTrip,
  createTravelV2IdempotencyKey: () => operationKey,
}))

vi.mock('@/api/travel', () => ({ streamTravelPlanV2: vi.fn() }))

// 打字机是纯展示动画（useTypewriter.test.tsx 专项覆盖）；这里直显，只断言最终文本。
vi.mock('@/components/travel/useTypewriter', () => ({
  useTypewriter: (text: string) => text,
}))

import TravelV2TripConversation from './TravelV2TripConversation'

;(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true

// 虚构两日行程：第 1 天上午湖畔、下午博物馆，第 2 天上午公园。
const tripId = '00000000-0000-4000-8000-000000000741'
const conversationId = `travel-v2-trip-${tripId}`
const museumItemId = `${tripId}-museum`
const operationKey = 'operation-key-failures-0001'
const galleryRequest = '把第一天的临澜博物馆换成临澜美术馆'
// 故意不从 v1 开始：断言一律按「当前 Revision + 1」推导，不绑定样本版本号。
const baseRevision = 7

// 与后端契约一致的失败回执：持久化不可用是 503，行程没有保存。
const persistenceUnavailable = () => new ApiError(
  '行程没有保存，请稍后重试', 503, { code: 'TRAVEL_V2_PERSISTENCE_UNAVAILABLE' }, 'TRAVEL_V2_PERSISTENCE_UNAVAILABLE',
)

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

const draftContract = {
  pending_id: 'pending-gallery-0001', status: 'pending_confirmation' as const,
  base_revision: baseRevision, expires_at: '2026-12-19T10:00:00Z',
  change_summary: '第一天下午改为临澜美术馆',
  diff: { changes: [
    { item_id: museumItemId, item_title: '临澜博物馆', field: 'title', before: '临澜博物馆', after: '临澜美术馆' },
  ] },
}

const conflictContract = {
  pending_id: 'pending-0001', trip_id: tripId, base_revision: baseRevision,
  affected_item_ids: [museumItemId], conflict_codes: ['TIME_OVERLAP'],
  allowed_resolutions: [{ resolution_id: 'use_next_available_time', label: '移至 15:00', proposed_start_time: '15:00' }],
  expires_at: '2026-12-19T10:00:00Z', status: 'pending',
}

const conflictMessages = [{
  conflict_code: 'TIME_OVERLAP', message: '临澜博物馆与下一项安排时间重叠。',
  affected_item_ids: [museumItemId], allowed_resolutions: conflictContract.allowed_resolutions,
}]

/**
 * 合成接口：只复刻前端依赖的后端契约形状——确认 / 取消可以失败，权威状态按 operation_key 可查，
 * 只有服务端真的写入后状态才变成成功。本替身不作为后端行为的证据。
 */
function createSyntheticServer(kind: 'draft' | 'resolution' = 'draft') {
  const server = {
    kind,
    trip: makeTrip(baseRevision),
    draftState: 'pending' as 'pending' | 'consumed' | 'cancelled' | 'expired',
    resolutionState: 'pending' as 'pending' | 'committed' | 'cancelled',
    confirmRequests: 0,
    cancelRequests: 0,
    resolveRequests: 0,
    cancelPendingRequests: 0,
    formalCommits: 0,
    statusReads: 0,
    // 依次对应每一次权威状态读取：true 表示这次读取的回执丢失。
    statusReadOutcomes: [] as boolean[],
    // 设定后权威状态读取固定返回它：模拟操作已被服务端判为失效 / 被拒绝。
    statusOverride: undefined as TravelAIEditResponseV2 | undefined,
    // 确认已在服务端提交，但回执在途中丢失；用一次清一次。
    loseNextConfirmResponse: false,
    // 下一次确认 / 取消 / 冲突处理请求抛出的异常；用一次清一次。
    nextConfirmFailure: undefined as unknown,
    nextCancelFailure: undefined as unknown,
    nextResolveFailure: undefined as unknown,
    nextCancelPendingFailure: undefined as unknown,
  }
  const draftResponse = (): TravelAIEditResponseV2 => {
    if (server.draftState === 'consumed') {
      server.trip = makeTrip(baseRevision + 1)
      return {
        status: 'succeeded', saved: true, trip_id: tripId, operation_key: operationKey,
        base_revision: baseRevision, new_revision: baseRevision + 1,
      } as TravelAIEditResponseV2
    }
    if (server.draftState === 'cancelled') {
      return {
        status: 'cancelled', saved: false, trip_id: tripId, operation_key: operationKey,
        base_revision: baseRevision, pending_id: draftContract.pending_id,
        pending_confirmation: { ...draftContract, status: 'cancelled' },
      } as TravelAIEditResponseV2
    }
    if (server.draftState === 'expired') {
      return {
        status: 'expired', saved: false, trip_id: tripId, operation_key: operationKey,
        base_revision: baseRevision, pending_id: draftContract.pending_id,
        pending_confirmation: { ...draftContract, status: 'expired' },
      } as TravelAIEditResponseV2
    }
    return {
      status: 'pending_confirmation', saved: false, trip_id: tripId,
      operation_key: operationKey, base_revision: baseRevision,
      pending_id: draftContract.pending_id, pending_confirmation: draftContract,
    } as TravelAIEditResponseV2
  }
  const resolutionResponse = (): TravelAIEditResponseV2 => server.resolutionState === 'committed'
    ? {
      status: 'succeeded', saved: true, trip_id: tripId, operation_key: operationKey,
      base_revision: baseRevision, new_revision: baseRevision + 1,
    } as TravelAIEditResponseV2
    : server.resolutionState === 'cancelled'
      ? {
        status: 'cancelled', saved: false, trip_id: tripId, operation_key: operationKey,
        base_revision: baseRevision, pending_id: conflictContract.pending_id,
        pending_resolution: { ...conflictContract, status: 'cancelled' },
      } as TravelAIEditResponseV2
      : {
      status: 'pending_resolution', saved: false, trip_id: tripId,
      operation_key: operationKey, base_revision: baseRevision,
      pending_id: conflictContract.pending_id, pending_resolution: conflictContract,
      conflicts: conflictMessages,
    } as TravelAIEditResponseV2
  const authoritative = (): TravelAIEditResponseV2 => server.kind === 'resolution'
    ? resolutionResponse()
    : draftResponse()
  mocks.applyEdit.mockImplementation(async () => authoritative())
  mocks.getStatus.mockImplementation(async () => {
    server.statusReads += 1
    if (server.statusReadOutcomes.shift()) throw new TypeError('Failed to fetch')
    return server.statusOverride ?? authoritative()
  })
  mocks.getPending.mockImplementation(async () => resolutionResponse())
  mocks.confirmDraft.mockImplementation(async () => {
    server.confirmRequests += 1
    if (server.nextConfirmFailure) {
      const failure = server.nextConfirmFailure
      server.nextConfirmFailure = undefined
      throw failure
    }
    server.formalCommits += 1
    server.draftState = 'consumed'
    server.trip = makeTrip(baseRevision + 1)
    if (server.loseNextConfirmResponse) {
      server.loseNextConfirmResponse = false
      throw new TypeError('Failed to fetch')
    }
    return {
      status: 'succeeded', saved: true, trip_id: tripId, operation_key: operationKey,
      base_revision: baseRevision, new_revision: baseRevision + 1, pending_id: draftContract.pending_id,
    } as TravelAIEditResponseV2
  })
  mocks.cancelDraft.mockImplementation(async () => {
    server.cancelRequests += 1
    if (server.nextCancelFailure) {
      const failure = server.nextCancelFailure
      server.nextCancelFailure = undefined
      throw failure
    }
    server.draftState = 'cancelled'
    return {
      status: 'cancelled', saved: false, trip_id: tripId, operation_key: operationKey,
      base_revision: baseRevision, pending_id: draftContract.pending_id,
    } as TravelAIEditResponseV2
  })
  mocks.resolvePending.mockImplementation(async () => {
    server.resolveRequests += 1
    if (server.nextResolveFailure) {
      const failure = server.nextResolveFailure
      server.nextResolveFailure = undefined
      throw failure
    }
    server.formalCommits += 1
    server.resolutionState = 'committed'
    return resolutionResponse()
  })
  mocks.cancelPending.mockImplementation(async () => {
    server.cancelPendingRequests += 1
    if (server.nextCancelPendingFailure) {
      const failure = server.nextCancelPendingFailure
      server.nextCancelPendingFailure = undefined
      throw failure
    }
    server.resolutionState = 'cancelled'
    return {
      status: 'cancelled', saved: false, trip_id: tripId, operation_key: operationKey,
      pending_id: conflictContract.pending_id,
      pending_resolution: { ...conflictContract, status: 'cancelled' },
    } as TravelAIEditResponseV2
  })
  mocks.fetchTrip.mockImplementation(async () => structuredClone(server.trip))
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

/** 每个标签页各自持有会话状态，相当于各自独立的 sessionStorage。 */
function Tab({ initialMessages, onTripSaved, trip }: {
  initialMessages: TravelConversationMessage[]
  onTripSaved: (revision: number) => Promise<void> | void
  trip?: TravelTripV2
}) {
  const [messages, setMessages] = useState(initialMessages)
  return <TravelV2TripConversation
    trip={trip ?? makeTrip(baseRevision)} conversationId={conversationId}
    conversation={{ messages, setMessages, syncError: '' }}
    onTripSaved={onTripSaved} />
}

/** 重渲染同一个标签页并换一份正式行程（会话状态保留），相当于页面其它入口刷新了行程。 */
function mountTab(messages: TravelConversationMessage[] = []) {
  const container = document.createElement('div')
  const root = createRoot(container)
  mounted.push({ root, container })
  const onTripSaved = vi.fn()
  const render = (trip: TravelTripV2) => act(() => root.render(createElement(Tab, { initialMessages: messages, onTripSaved, trip })))
  render(makeTrip(baseRevision))
  return { container, onTripSaved, setTrip: render }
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

async function click(element: HTMLElement) {
  await act(async () => { element.click() })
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

/** 挂载一份已恢复的待确认草案，等权威状态核对完成。 */
async function mountPendingDraft(server: ReturnType<typeof createSyntheticServer>) {
  const tab = mountTab(restoredDraftMessages())
  await waitFor(() => button(tab.container, '应用这项修改')?.disabled === false)
  expect(server.statusReads).toBe(1)
  return tab
}

describe('确认 / 取消 / 冲突处理失败后的收口', () => {
  beforeEach(() => {
    for (const mock of Object.values(mocks)) mock.mockReset()
  })

  afterEach(() => {
    for (const tab of mounted.splice(0)) act(() => tab.root.unmount())
    vi.clearAllMocks()
  })

  it('应用遇到 503：先核对原操作，说明没有成功并给出下一步，草案保留可再次应用', async () => {
    const server = createSyntheticServer()
    const tab = await mountPendingDraft(server)
    server.nextConfirmFailure = persistenceUnavailable()

    await click(button(tab.container, '应用这项修改')!)
    await waitFor(() => button(tab.container, '应用这项修改')?.disabled === false)

    // 先核对原操作：权威状态仍是待确认，所以如实说明这次没有生效，不自动重发。
    expect(server.statusReads).toBe(2)
    expect(server.confirmRequests).toBe(1)
    expect(server.formalCommits).toBe(0)
    const card = tab.container.querySelector('[aria-label="AI 修改草案"]')!
    expect(card).not.toBeNull()
    expect(card.querySelector('[role="alert"]')?.textContent).toContain('这次「应用这项修改」没有成功')
    // 失败原因取后端回执里的文案，并明确告诉用户草案仍然有效、下一步可以怎么做。
    expect(card.querySelector('[role="alert"]')?.textContent).toContain('行程没有保存，请稍后重试')
    expect(card.querySelector('[role="alert"]')?.textContent).toContain('仍然有效')
    expect(card.textContent).toContain('建议改为：临澜美术馆')
    expect(button(tab.container, '取消草案')?.disabled).toBe(false)
    expect(tab.container.textContent).not.toContain('已确认保存')
    expect(tab.onTripSaved).not.toHaveBeenCalled()

    // 用户明确再点一次才重新提交；成功仍然只认权威状态。
    await click(button(tab.container, '应用这项修改')!)
    await waitFor(() => tab.container.textContent.includes(`服务端操作账本已确认保存到 v${baseRevision + 1}`))

    expect(server.confirmRequests).toBe(2)
    expect(server.formalCommits).toBe(1)
    expect(tab.onTripSaved).toHaveBeenCalledOnce()
    expect(tab.container.querySelector('[aria-label="AI 修改草案"]')).toBeNull()
  })

  it('应用回执丢失且权威状态也读不到：结果待核实，保留草案但不提供应用或取消，只能继续查询', async () => {
    const server = createSyntheticServer()
    const tab = await mountPendingDraft(server)
    server.nextConfirmFailure = new TypeError('Failed to fetch')
    server.statusReadOutcomes.push(true)

    await click(button(tab.container, '应用这项修改')!)
    await waitFor(() => button(tab.container, '继续查询原操作') !== undefined)

    // 回执与权威状态都没有确认：不报成功也不报失败，草案内容留在页面上供核对。
    expect(server.confirmRequests).toBe(1)
    expect(tab.container.textContent).toContain('结果待核实')
    expect(tab.container.textContent).toContain('不会自动重发')
    const card = tab.container.querySelector('[aria-label="AI 修改草案"]')!
    expect(card).not.toBeNull()
    expect(card.textContent).toContain('建议改为：临澜美术馆')
    // 结果核实前没有任何会再次提交的入口。
    expect(button(tab.container, '应用这项修改')).toBeUndefined()
    expect(button(tab.container, '取消草案')).toBeUndefined()
    expect(tab.onTripSaved).not.toHaveBeenCalled()

    // 继续查询只读原操作：查到仍是待确认，就告诉用户上次没有生效，草案恢复可用。
    await click(button(tab.container, '继续查询原操作')!)
    await waitFor(() => button(tab.container, '应用这项修改')?.disabled === false)

    expect(server.confirmRequests).toBe(1)
    const notice = tab.container.querySelector('[aria-label="AI 修改草案"] [role="alert"]')?.textContent
    expect(notice).toContain('上次「应用这项修改」没有生效')
    expect(notice).toContain('仍然有效')
    expect(tab.onTripSaved).not.toHaveBeenCalled()
  })

  it('取消遇到 503：说明草案仍然有效并给出下一步，保留取消入口', async () => {
    const server = createSyntheticServer()
    const tab = await mountPendingDraft(server)
    server.nextCancelFailure = persistenceUnavailable()

    await click(button(tab.container, '取消草案')!)
    await waitFor(() => button(tab.container, '取消草案')?.disabled === false)

    expect(server.cancelRequests).toBe(1)
    expect(server.statusReads).toBe(2)
    const card = tab.container.querySelector('[aria-label="AI 修改草案"]')!
    expect(card).not.toBeNull()
    const notice = card.querySelector('[role="alert"]')?.textContent
    expect(notice).toContain('这次「取消草案」没有成功')
    expect(notice).toContain('还没有取消')
    expect(button(tab.container, '应用这项修改')?.disabled).toBe(false)
    expect(tab.onTripSaved).not.toHaveBeenCalled()
  })

  it('冲突处理确认遇到 503：冲突项保留，说明没有成功并给出下一步', async () => {
    const server = createSyntheticServer('resolution')
    const tab = mountTab()
    await submit(tab.container, galleryRequest)
    await waitFor(() => button(tab.container, '确认：移至 15:00')?.disabled === false)
    server.nextResolveFailure = persistenceUnavailable()

    await click(button(tab.container, '确认：移至 15:00')!)
    await waitFor(() => button(tab.container, '确认：移至 15:00')?.disabled === false)

    expect(server.resolveRequests).toBe(1)
    expect(server.formalCommits).toBe(0)
    expect(tab.container.textContent).toContain('临澜博物馆与下一项安排时间重叠')
    const notice = tab.container.querySelector('[role="alert"]')?.textContent
    expect(notice).toContain('这次「确认解决选项」没有成功')
    expect(notice).toContain('冲突仍待解决')
    expect(button(tab.container, '取消修改')?.disabled).toBe(false)
    expect(tab.onTripSaved).not.toHaveBeenCalled()
  })

  it('冲突处理回执丢失且权威状态也读不到：结果待核实，冲突项保留但不能再次提交', async () => {
    const server = createSyntheticServer('resolution')
    const tab = mountTab()
    await submit(tab.container, galleryRequest)
    await waitFor(() => button(tab.container, '确认：移至 15:00')?.disabled === false)
    server.nextResolveFailure = new TypeError('Failed to fetch')
    server.statusReadOutcomes.push(true)

    await click(button(tab.container, '确认：移至 15:00')!)
    await waitFor(() => button(tab.container, '继续查询原操作') !== undefined)

    expect(server.resolveRequests).toBe(1)
    expect(tab.container.textContent).toContain('结果待核实')
    // 冲突内容仍可核对，但在结果核实前没有确认或取消的入口。
    expect(tab.container.textContent).toContain('临澜博物馆与下一项安排时间重叠')
    expect(button(tab.container, '确认：移至 15:00')).toBeUndefined()
    expect(button(tab.container, '取消修改')).toBeUndefined()
    expect(tab.onTripSaved).not.toHaveBeenCalled()
  })

  it('明确失效按后端契约说明：确认时草案已过期（410），不再提供应用', async () => {
    const server = createSyntheticServer()
    const tab = await mountPendingDraft(server)
    server.nextConfirmFailure = new ApiError('AI 草案已过期', 410, null, 'AI_EDIT_DRAFT_EXPIRED')
    server.draftState = 'expired'

    await click(button(tab.container, '应用这项修改')!)
    await waitFor(() => tab.container.textContent.includes('AI 草案已过期'))

    expect(tab.container.textContent).toContain('正式行程没有变化')
    expect(tab.container.textContent).toContain('请基于当前正式版本重新提出修改')
    expect(tab.container.querySelector('[aria-label="AI 修改草案"]')).toBeNull()
    expect(button(tab.container, '应用这项修改')).toBeUndefined()
    expect(tab.container.querySelector('textarea')?.disabled).toBe(false)
    expect(server.formalCommits).toBe(0)
    expect(tab.onTripSaved).not.toHaveBeenCalled()
  })

  it.each([
    {
      name: '确认被服务端重新校验拒绝（422）',
      kind: 'draft' as const, action: '应用这项修改',
      failure: new ApiError('操作失败，请稍后重试', 422, null, 'AI_EDIT_VALIDATION_REJECTED'),
      status: {
        status: 'failed', saved: false, trip_id: tripId, operation_key: operationKey, base_revision: baseRevision,
        code: 'AI_EDIT_VALIDATION_REJECTED',
        conflicts: [{
          conflict_code: 'BUDGET_EXCEEDED', message: '当前行程估算费用已超过预算上限，请复核安排。',
          affected_item_ids: [museumItemId], allowed_resolutions: [],
        }],
        pending_confirmation: { ...draftContract, status: 'blocked' },
      },
      expected: ['这份草案已失效', '当前行程估算费用已超过预算上限', '临澜博物馆', '请基于当前正式版本重新提出修改'],
      gone: ['应用这项修改', '取消草案'],
    },
    {
      name: '确认时草案已被另一个标签页取消（409）',
      kind: 'draft' as const, action: '应用这项修改',
      failure: new ApiError('操作失败，请稍后重试', 409, null, undefined),
      status: {
        status: 'cancelled', saved: false, trip_id: tripId, operation_key: operationKey, base_revision: baseRevision,
        pending_id: draftContract.pending_id, pending_confirmation: { ...draftContract, status: 'cancelled' },
      },
      expected: ['AI 草案已取消', '正式行程没有变化', '需要时可基于当前版本重新提出修改'],
      gone: ['应用这项修改', '取消草案'],
    },
    {
      name: '冲突处理时待解决操作已过期（410）',
      kind: 'resolution' as const, action: '确认：移至 15:00',
      failure: new ApiError('待确认操作已过期。', 410, null, 'PENDING_EXPIRED'),
      status: {
        status: 'expired', saved: false, trip_id: tripId, operation_key: operationKey, base_revision: baseRevision,
        pending_id: conflictContract.pending_id, pending_resolution: { ...conflictContract, status: 'expired' },
      },
      expected: ['待解决操作已过期', '正式行程没有改变', '请基于当前正式版本重新提出修改'],
      gone: ['确认：移至 15:00', '取消修改'],
    },
    {
      name: '冲突处理被服务端重新校验拒绝（422）',
      kind: 'resolution' as const, action: '确认：移至 15:00',
      failure: new ApiError('解决方案重新校验未通过，行程没有保存。', 422, null, 'AI_EDIT_VALIDATION_REJECTED'),
      status: {
        status: 'failed', saved: false, trip_id: tripId, operation_key: operationKey, base_revision: baseRevision,
        code: 'AI_EDIT_VALIDATION_REJECTED', conflicts: conflictMessages,
        pending_resolution: { ...conflictContract, status: 'blocked' },
      },
      expected: ['服务端重新校验未通过，行程没有保存', '临澜博物馆与下一项安排时间重叠', '请基于当前正式版本重新提出修改'],
      gone: ['确认：移至 15:00', '取消修改'],
    },
  ])('明确拒绝 / 失效按后端契约说明：$name', async ({ kind, action, failure, status, expected, gone }) => {
    const server = createSyntheticServer(kind)
    const tab = kind === 'resolution' ? mountTab() : await mountPendingDraft(server)
    if (kind === 'resolution') {
      await submit(tab.container, galleryRequest)
      await waitFor(() => button(tab.container, action)?.disabled === false)
    }
    // 回执按契约明确拒绝；随后的一次权威状态读取给出同一结论和具体原因。
    server.statusOverride = status as TravelAIEditResponseV2
    if (kind === 'resolution') server.nextResolveFailure = failure
    else server.nextConfirmFailure = failure

    await click(button(tab.container, action)!)
    await waitFor(() => tab.container.querySelector('textarea')?.disabled === false)

    expect(server.formalCommits).toBe(0)
    expect(tab.onTripSaved).not.toHaveBeenCalled()
    // 明确拒绝不是「结果待核实」：直接说明原因和下一步，条目不再可操作。
    expect(tab.container.textContent).not.toContain('结果待核实')
    for (const text of expected) expect(tab.container.textContent).toContain(text)
    for (const text of gone) expect(button(tab.container, text)).toBeUndefined()
    expect(tab.container.querySelector('[aria-label="AI 修改草案"]')).toBeNull()
  })

  it('冲突项的取消遇到 503：冲突仍待解决并说明下一步，保留取消入口', async () => {
    const server = createSyntheticServer('resolution')
    const tab = mountTab()
    await submit(tab.container, galleryRequest)
    await waitFor(() => button(tab.container, '取消修改')?.disabled === false)
    server.nextCancelPendingFailure = persistenceUnavailable()

    await click(button(tab.container, '取消修改')!)
    await waitFor(() => button(tab.container, '取消修改')?.disabled === false)

    expect(server.cancelPendingRequests).toBe(1)
    expect(server.formalCommits).toBe(0)
    expect(tab.container.textContent).toContain('临澜博物馆与下一项安排时间重叠')
    const notice = tab.container.querySelector('[role="alert"]')?.textContent
    expect(notice).toContain('这次「取消修改」没有成功')
    expect(notice).toContain('还没有取消')
    expect(button(tab.container, '确认：移至 15:00')?.disabled).toBe(false)
    expect(tab.onTripSaved).not.toHaveBeenCalled()
  })

  it('应用遇到 503 且权威状态也读不到：结果待核实，带出服务端给的原因，不下成功或失败的结论', async () => {
    const server = createSyntheticServer()
    const tab = await mountPendingDraft(server)
    server.nextConfirmFailure = persistenceUnavailable()
    server.statusReadOutcomes.push(true)

    await click(button(tab.container, '应用这项修改')!)
    await waitFor(() => button(tab.container, '继续查询原操作') !== undefined)

    expect(tab.container.textContent).toContain('结果待核实')
    expect(tab.container.textContent).toContain('服务端没有接受这次「应用这项修改」（行程没有保存，请稍后重试）')
    expect(tab.container.textContent).toContain('不会自动重发')
    // 没有权威结论前不说「没有成功」，也不提供会再次提交的入口。
    expect(tab.container.querySelector('[aria-label="AI 修改草案"]')).not.toBeNull()
    expect(tab.container.querySelector('[aria-label="AI 修改草案"] [role="alert"]')).toBeNull()
    expect(button(tab.container, '应用这项修改')).toBeUndefined()
    expect(button(tab.container, '取消草案')).toBeUndefined()
    expect(server.confirmRequests).toBe(1)
    expect(tab.onTripSaved).not.toHaveBeenCalled()
  })

  it('回执待核实期间正式版本前进：不凭版本把草案判成过期，仍以权威状态收口', async () => {
    const server = createSyntheticServer()
    const tab = mountTab(restoredDraftMessages())
    await waitFor(() => button(tab.container, '应用这项修改')?.disabled === false)
    // 这次确认其实已在服务端提交，只是回执丢失、随后的状态读取也失败。
    server.loseNextConfirmResponse = true
    server.statusReadOutcomes.push(true)
    await click(button(tab.container, '应用这项修改')!)
    await waitFor(() => button(tab.container, '继续查询原操作') !== undefined)

    // 页面上的正式行程前进到新版本（例如用户手动刷新了页面），而助手还没核实这次确认的结果。
    tab.setTrip(makeTrip(baseRevision + 1))
    expect(tab.container.textContent).not.toContain('草案已过期')
    expect(tab.container.querySelector('[aria-label="AI 修改草案"]')).not.toBeNull()

    await click(button(tab.container, '继续查询原操作')!)
    await waitFor(() => tab.container.textContent.includes(`服务端操作账本已确认保存到 v${baseRevision + 1}`))

    expect(tab.container.textContent).not.toContain('草案已过期')
    expect(server.confirmRequests).toBe(1)
    expect(server.formalCommits).toBe(1)
    expect(tab.onTripSaved).toHaveBeenCalledOnce()
    expect(tab.onTripSaved).toHaveBeenCalledWith(baseRevision + 1)
  })
})
