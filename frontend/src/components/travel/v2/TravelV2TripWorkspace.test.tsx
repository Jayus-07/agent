import { act, createElement, useRef, useState } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '@/api/client'
import type { TravelTripV2 } from '@/api/travelV2'

const mocks = vi.hoisted(() => ({
  fetchTrip: vi.fn(),
  fetchTripConversation: vi.fn(),
  fetchRevisions: vi.fn(),
  applyEdit: vi.fn(),
  restoreTrip: vi.fn(),
  selectionWrite: vi.fn(),
  searchFood: vi.fn(),
  addMeal: vi.fn(),
  toastShow: vi.fn(),
  editDialogProps: [] as Array<Record<string, any>>,
  merchantFixture: {
    selection_id: 'm-1', merchant_id: 'mch-1', name: '烤匠麻辣烤鱼', address: '成都市锦江区',
    rating: 4.5, open_status: '营业中', lat: 30.65, lng: 104.06,
    avg_cost_cny: 85, source: 'amap', queried_at: '2026-11-04T00:00:00Z',
  },
  searchPanelProps: [] as Array<Record<string, any>>,
  tripRequests: [] as Array<Record<string, any>>,
  revisionRequests: [] as Array<Record<string, any>>,
  conversationMessages: [] as Array<Record<string, any>>,
  conversationRequests: [] as Array<{ conversationId: string; enabled: boolean }>,
  setConversationMessages: vi.fn(),
}))

vi.mock('@/api/travelV2', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/travelV2')>()),
  fetchTravelTripV2: mocks.fetchTrip,
  fetchTravelTripConversationV2: mocks.fetchTripConversation,
  fetchTravelTripRevisionsV2: mocks.fetchRevisions,
  applyTravelTripEditV2: mocks.applyEdit,
  restoreTravelTripV2: mocks.restoreTrip,
  searchTravelFoodV2: mocks.searchFood,
  addTravelMealV2: mocks.addMeal,
}))

// SAVED 反馈 toast 化（ux3）：捕获 show 调用断言成功反馈，不再依赖常驻横幅文本。
vi.mock('@/components/shared/Toast', () => ({
  useToast: () => ({
    show: mocks.toastShow,
    success: (message: string) => mocks.toastShow(message, 'success'),
    error: (message: string) => mocks.toastShow(message, 'error'),
    warning: (message: string) => mocks.toastShow(message, 'warning'),
    info: (message: string) => mocks.toastShow(message, 'info'),
  }),
}))

vi.mock('./TravelSearchPanel', () => ({
  default: (props: Record<string, any>) => {
    const intentRef = useRef<{ tripId: string; signature: string; key: string; input: { expected_revision: number; selection_id: string } } | null>(null)
    const [unknown, setUnknown] = useState(false)
    if (!intentRef.current && props.trip) {
      intentRef.current = {
        tripId: props.trip.trip_id,
        signature: `${props.trip.trip_id}:selection:v${props.trip.revision}`,
        key: `${props.trip.trip_id}-stable-selection-key`,
        input: { expected_revision: props.trip.revision, selection_id: `${props.trip.trip_id}-merchant` },
      }
    }
    mocks.searchPanelProps.push(props)
    const sendSelection = async () => {
      const intent = intentRef.current
      if (!intent || props.onTripWriteTransition?.({ kind: 'selection', ...intent, status: 'VALIDATING' }) === false) return
      props.onTripWriteTransition?.({ kind: 'selection', ...intent, status: 'SAVING' })
      try {
        const result = await mocks.selectionWrite(intent.tripId, intent.input, intent.key)
        props.onTripWriteTransition?.({ kind: 'selection', ...intent, status: 'SAVED' })
        props.onTripSaved?.({ ...props.trip, revision: result.revision, document: result.document }, '选入已保存。')
        setUnknown(false)
      } catch {
        props.onTripWriteTransition?.({ kind: 'selection', ...intent, status: 'UNKNOWN' })
        setUnknown(true)
      }
    }
    return createElement('div', { 'data-testid': `search-panel-${props.trip?.trip_id}` }, [
      createElement('span', { key: 'label' }, `搜索面板 ${props.trip?.trip_id}`),
      createElement('button', { key: 'select', type: 'button', disabled: props.writeLocked && !unknown, onClick: () => void sendSelection() }, '模拟选入操作'),
      unknown && createElement('button', { key: 'retry', type: 'button', onClick: () => void sendSelection() }, '使用同一请求安全重试'),
    ])
  },
}))

vi.mock('@/components/travel/useTravelConversation', () => ({
  useTravelConversation: (conversationId: string, options?: { enabled?: boolean }) => {
    const enabled = options?.enabled !== false
    mocks.conversationRequests.push({ conversationId, enabled })
    return {
      messages: enabled ? mocks.conversationMessages : [],
      setMessages: mocks.setConversationMessages,
      syncError: '',
    }
  },
}))

vi.mock('./TravelV2Map', () => ({
  default: ({ selectedLocation, selectedItemId, onSelectItem }: {
    selectedLocation: { name: string } | null
    selectedItemId: string
    onSelectItem: (id: string) => void
  }) => createElement('div', null, [
    createElement('div', {
      key: 'selection',
      'data-testid': 'map-selection',
      'data-selected-item-id': selectedItemId,
    }, selectedLocation?.name ?? ''),
    createElement('button', { key: 'saved', type: 'button', onClick: () => onSelectItem('trip-a-item') }, '定位已保存行程地点'),
  ]),
}))

vi.mock('./TravelV2EditDialog', () => ({
  default: ({ panel, trip, item, onEdit, onSwitchMeal, onClose, writeStatus, writeMessage, onRetry, onRefreshConflict }: {
    panel: Record<string, any>
    trip: TravelTripV2
    item: unknown
    onEdit: (operation: unknown, summary: string) => Promise<boolean>
    onSwitchMeal?: (merchant: unknown, placeholder: unknown) => Promise<boolean>
    onClose: () => void
    writeStatus?: string | null
    writeMessage?: string
    onRetry?: () => Promise<boolean>
    onRefreshConflict?: () => Promise<boolean>
  }) => {
    mocks.editDialogProps.push({ panel, trip, item, onSwitchMeal })
    return createElement('div', { 'data-testid': 'edit-dialog' }, [
      createElement('span', { key: 'trip' }, `编辑 ${trip.trip_id}`),
      writeStatus && createElement('p', { key: 'status', role: writeStatus === 'UNKNOWN' || writeStatus === 'CONFLICT' ? 'alert' : 'status' }, `${writeStatus} ${writeMessage}`),
      createElement('button', {
        key: 'submit',
        type: 'button',
        onClick: () => void onEdit({ op: 'update_item', item_id: `${trip.trip_id}-item` }, `${trip.trip_id} 修改已保存`),
      }, `提交 ${trip.trip_id} 编辑`),
      createElement('button', {
        key: 'switch-meal',
        type: 'button',
        onClick: () => void onSwitchMeal?.(mocks.merchantFixture, item),
      }, '模拟换餐厅'),
      createElement('button', { key: 'close', type: 'button', onClick: onClose }, '关闭编辑面板'),
      writeStatus === 'UNKNOWN' && createElement('button', { key: 'retry', type: 'button', onClick: () => void onRetry?.() }, '使用同一请求安全重试'),
      writeStatus === 'CONFLICT' && createElement('button', { key: 'refresh', type: 'button', onClick: () => void onRefreshConflict?.() }, '刷新最新版本并重新编辑'),
    ])
  },
}))

vi.mock('./TravelV2Frame', () => ({ TravelBottomNav: () => null }))
vi.mock('next/navigation', () => ({ useRouter: () => ({ push: vi.fn() }) }))

import TravelV2TripWorkspace from './TravelV2TripWorkspace'

;(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true

interface Deferred<T> {
  promise: Promise<T>
  resolve(value: T): void
  reject(reason: unknown): void
}

function deferred<T>(): Deferred<T> {
  let resolve!: (value: T) => void
  let reject!: (reason: unknown) => void
  const promise = new Promise<T>((accept, decline) => { resolve = accept; reject = decline })
  return { promise, resolve, reject }
}

function makeTrip(id: string, title: string, revision = 1): TravelTripV2 {
  return {
    trip_id: id,
    title,
    status: 'active',
    revision,
    source_template_id: null,
    source_template_version: null,
    created_at: '2026-10-01T00:00:00Z',
    updated_at: '2026-10-02T00:00:00Z',
    document: {
      schema_version: 2,
      brief: {
        origin: '福州', destination: title, timezone: 'Asia/Shanghai', start_date: '2026-10-20', day_count: 1,
        travelers: { adults: 2, children: 0 }, budget: { amount: 3000, currency: 'CNY' },
        pace: 'balanced', interests: [], requirements: [],
      },
      selections: [],
      days: [{
        day_id: `${id}-day`, date: '2026-10-20', title: `${title} 第一天`, legs: [],
        items: [{
          item_id: `${id}-item`, kind: 'place', title: `${title} 景点`, start_time: '09:00', duration_min: 90,
          fixed_start: false, must_visit: false, locked: false, note: '',
          place: { place_id: `${id}-place`, name: `${title} 景点`, lat: 30.2, lng: 120.1, address: `${title} 地址`, facts: { verification: 'verified' } },
        }],
      }],
      arrangements: { lodgings: [], intercity_trains: [] },
      totals: { currency: 'CNY', estimated_cost: null, transit_min: 0, distance_m: null },
      health: { status: 'ok', issues: [] },
    },
  } as unknown as TravelTripV2
}

async function settle() {
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)) })
}

const mounted: Array<{ root: Root; container: HTMLDivElement }> = []

function mount(tripId: string) {
  const container = document.createElement('div')
  const root = createRoot(container)
  mounted.push({ root, container })
  act(() => root.render(createElement(TravelV2TripWorkspace, { tripId })))
  return {
    container,
    goTo(nextTripId: string) {
      act(() => root.render(createElement(TravelV2TripWorkspace, { tripId: nextTripId })))
    },
  }
}

function tripRequest(index: number) {
  return mocks.tripRequests[index] as { tripId: string; signal?: AbortSignal; deferred: Deferred<TravelTripV2> }
}

async function load(request: ReturnType<typeof tripRequest>, trip: TravelTripV2) {
  request.deferred.resolve(trip)
  await settle()
}

function latestSearchProps(tripId: string) {
  return [...mocks.searchPanelProps].reverse().find((props) => props.trip?.trip_id === tripId)!
}

async function click(container: HTMLElement, predicate: (button: HTMLButtonElement) => boolean) {
  const button = [...container.querySelectorAll('button')].find(predicate)
  if (!button) throw new Error('没有找到预期按钮')
  await act(async () => button.dispatchEvent(new MouseEvent('click', { bubbles: true })))
}

async function clickWorkspaceTab(container: HTMLElement, label: string) {
  const nav = container.querySelector('nav[aria-label="行程与查询"]')
  if (!nav) throw new Error('没有找到工作台主 Tab')
  await click(container, (button) => nav.contains(button) && button.textContent?.trim() === label)
}

beforeEach(() => {
  mocks.searchPanelProps.length = 0
  mocks.editDialogProps.length = 0
  mocks.tripRequests.length = 0
  mocks.revisionRequests.length = 0
  mocks.conversationRequests.length = 0
  mocks.fetchTrip.mockReset().mockImplementation((tripId: string, options?: { signal?: AbortSignal }) => {
    const pending = deferred<TravelTripV2>()
    mocks.tripRequests.push({ tripId, signal: options?.signal, deferred: pending })
    return pending.promise
  })
  mocks.fetchTripConversation.mockReset().mockImplementation(async (tripId: string) => ({
    trip_id: tripId, conversation_id: null, linked: false, server_now: '2026-10-17T12:00:00.000Z',
  }))
  mocks.fetchRevisions.mockReset().mockImplementation(async (tripId: string, options?: { signal?: AbortSignal }) => {
    mocks.revisionRequests.push({ tripId, signal: options?.signal })
    return { trip_id: tripId, revisions: [] }
  })
  mocks.applyEdit.mockReset()
  mocks.restoreTrip.mockReset()
  mocks.selectionWrite.mockReset()
  mocks.toastShow.mockReset()
})

afterEach(() => {
  for (const { root, container } of mounted.splice(0)) {
    act(() => root.unmount())
    container.remove()
  }
  vi.clearAllMocks()
})

describe('V2 工作台 Trip 状态隔离', () => {
  it('窄屏对话入口定位同页唯一助手，保留草稿与服务端会话', async () => {
    mocks.fetchTripConversation.mockResolvedValueOnce({
      trip_id: 'trip-mobile', conversation_id: 'travel-mobile-original', linked: true,
    })
    const page = mount('trip-mobile')
    await load(tripRequest(0), makeTrip('trip-mobile', '移动端行程'))
    const link = [...page.container.querySelectorAll('a')]
      .find((entry) => entry.textContent?.trim() === '对话')
    expect(link?.getAttribute('href')).toBe('#travel-trip-conversation')
    const panel = page.container.querySelector('#travel-trip-conversation')
    expect(panel).not.toBeNull()
    expect(panel?.querySelectorAll('[aria-label="旅行对话"]')).toHaveLength(1)
    expect(page.container.querySelectorAll('[aria-label="旅行对话"]')).toHaveLength(1)
    // P5-A 回归：jsdom 不计算布局，这里锁定高度约束链的布局契约——对话宿主
    // 必须是 flex 列容器，否则组件根的 flex-1/overflow-hidden 失效，消息增多后
    // 输入框会被内容撑出助手面板的 overflow-hidden 裁切区。
    const conversationHost = page.container.querySelector('[aria-label="旅行对话"]')?.parentElement
    expect(conversationHost?.className).toContain('flex')
    expect(conversationHost?.className).toContain('flex-col')
    expect(conversationHost?.className).toContain('min-h-0')
    expect(conversationHost?.className).toContain('flex-1')
    const input = panel!.querySelector('textarea')!
    act(() => {
      const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!
      setter.call(input, '保留这条未发送的草稿')
      input.dispatchEvent(new Event('input', { bubbles: true }))
    })
    await act(async () => { link!.click() })
    expect(panel!.querySelector('textarea')).toBe(input)
    expect(input.value).toBe('保留这条未发送的草稿')
    expect(mocks.fetchTripConversation).toHaveBeenCalledTimes(1)
    expect(mocks.conversationRequests.every((entry) =>
      !entry.enabled || entry.conversationId === 'travel-mobile-original')).toBe(true)
  })

  it('服务端没有 Trip 会话关联时保留行程查看但不加载 URL 对话', async () => {
    const candidate = 'travel-workspace-unlinked-candidate'
    window.history.replaceState({}, '', `/travel/itineraries/trip-unlinked?conversation_id=${candidate}`)
    const page = mount('trip-unlinked')
    await load(tripRequest(0), makeTrip('trip-unlinked', '未绑定行程'))

    expect(page.container.textContent).toContain('未绑定行程')
    expect(page.container.textContent).toContain('没有可验证的服务端原始会话关联')
    expect(mocks.conversationRequests.every((entry) => !entry.enabled)).toBe(true)
    expect(new URL(window.location.href).searchParams.get('conversation_id')).toBe(candidate)
  })

  it('工作台只在 Trip 权限确认后使用服务端原始会话，不接受 URL 会话覆盖', async () => {
    const candidate = 'travel-workspace-url-candidate'
    const originalConversation = 'travel-workspace-original'
    window.history.replaceState({}, '', `/travel/itineraries/trip-linked?conversation_id=${candidate}`)
    mocks.fetchTripConversation.mockResolvedValueOnce({
      trip_id: 'trip-linked', conversation_id: originalConversation, linked: true,
    })
    const page = mount('trip-linked')
    await load(tripRequest(0), makeTrip('trip-linked', '关联行程'))

    expect(mocks.fetchTripConversation).toHaveBeenCalledWith('trip-linked', expect.objectContaining({ signal: expect.any(AbortSignal) }))
    expect(mocks.conversationRequests.some((entry) =>
      entry.conversationId === candidate && entry.enabled)).toBe(false)
    expect(mocks.conversationRequests).toContainEqual({
      conversationId: originalConversation, enabled: true,
    })
    expect(page.container.textContent).toContain('服务端关联不一致')
  })

  it('大写 UUID 工作台路由按服务端规范 Trip ID 校验关联', async () => {
    const tripId = '00000000-0000-4000-8000-000000000073'
    const routeTripId = tripId.toUpperCase()
    const originalConversation = 'travel-workspace-case-normalized'
    window.history.replaceState({}, '', `/travel/itineraries/${routeTripId}`)
    mocks.fetchTripConversation.mockResolvedValueOnce({
      trip_id: tripId, conversation_id: originalConversation, linked: true,
      server_now: '2026-10-17T12:00:00.000Z',
    })
    const page = mount(routeTripId)
    await load(tripRequest(0), makeTrip(tripId, '大小写行程'))

    expect(page.container.textContent).toContain('大小写行程')
    expect(mocks.conversationRequests).toContainEqual({ conversationId: originalConversation, enabled: true })
    expect(new URL(window.location.href).searchParams.get('conversation_id')).toBe(originalConversation)
  })

  it('会话关联读取失败时仍可查看和编辑正式行程，但停用对话', async () => {
    mocks.fetchTripConversation.mockRejectedValueOnce(new TypeError('Failed to fetch'))
    const page = mount('trip-association-unavailable')
    await load(tripRequest(0), makeTrip('trip-association-unavailable', '关联服务暂不可用'))

    expect(page.container.textContent).toContain('关联服务暂不可用')
    expect(page.container.textContent).toContain('行程仍可查看和编辑')
    expect([...page.container.querySelectorAll('button')].some((button) =>
      button.textContent?.includes('编辑行程'))).toBe(true)
    expect(mocks.conversationRequests.every((entry) => !entry.enabled)).toBe(true)
  })

  it('A → B 时立即隐藏 A，B 的 GET 完成后只展示 B', async () => {
    const page = mount('trip-a')
    await load(tripRequest(0), makeTrip('trip-a', '行程 A'))
    expect(page.container.textContent).toContain('行程 A')

    page.goTo('trip-b')
    expect(page.container.textContent).toContain('正在读取 V2 行程')
    expect(page.container.textContent).not.toContain('行程 A')
    await load(tripRequest(1), makeTrip('trip-b', '行程 B'))

    expect(page.container.textContent).toContain('行程 B')
    expect(page.container.textContent).not.toContain('行程 A')
    expect(tripRequest(0).signal?.aborted).toBe(true)
  })

  it.each([
    ['404', Object.assign(new Error('没有找到行程'), { status: 404 })],
    ['网络失败', new TypeError('Failed to fetch')],
  ])('A → B，B 返回%s 时不显示或允许编辑 A', async (_label, failure) => {
    const page = mount('trip-a')
    await load(tripRequest(0), makeTrip('trip-a', '行程 A'))
    page.goTo('trip-b')
    const request = tripRequest(1)
    request.deferred.reject(failure)
    await settle()

    expect(page.container.textContent).toContain(failure instanceof Error ? failure.message : '')
    expect(page.container.textContent).not.toContain('行程 A')
    expect([...page.container.querySelectorAll('button')].some((button) => button.textContent?.includes('编辑行程'))).toBe(false)
  })

  it('A 的 GET 晚于 B 返回时，不能覆盖当前 B', async () => {
    const page = mount('trip-a')
    const requestA = tripRequest(0)
    page.goTo('trip-b')
    const requestB = tripRequest(1)
    await load(requestB, makeTrip('trip-b', '行程 B'))
    await load(requestA, makeTrip('trip-a', '迟到的行程 A'))

    expect(page.container.textContent).toContain('行程 B')
    expect(page.container.textContent).not.toContain('迟到的行程 A')
    expect(requestA.signal?.aborted).toBe(true)
  })

  it('A 的 Revision 请求迟到时，不能给 B 增加撤销入口', async () => {
    mocks.fetchRevisions.mockImplementation((tripId: string, options?: { signal?: AbortSignal }) => {
      const pending = deferred<{ trip_id: string; revisions: Array<Record<string, unknown>> }>()
      mocks.revisionRequests.push({ tripId, signal: options?.signal, deferred: pending })
      return pending.promise
    })
    const page = mount('trip-a')
    const requestA = tripRequest(0)
    await load(requestA, makeTrip('trip-a', '行程 A', 2))
    const revisionA = mocks.revisionRequests[0] as { signal?: AbortSignal; deferred: Deferred<{ trip_id: string; revisions: Array<Record<string, unknown>> }> }

    page.goTo('trip-b')
    await load(tripRequest(1), makeTrip('trip-b', '行程 B'))
    const revisionB = mocks.revisionRequests[1] as { deferred: Deferred<{ trip_id: string; revisions: Array<Record<string, unknown>> }> }
    revisionB.deferred.resolve({ trip_id: 'trip-b', revisions: [] })
    await settle()
    revisionA.deferred.resolve({ trip_id: 'trip-a', revisions: [{ revision: 2, parent_revision: 1, change_type: 'manual_edit' }] })
    await settle()

    expect(revisionA.signal?.aborted).toBe(true)
    expect(page.container.textContent).toContain('行程 B')
    expect([...page.container.querySelectorAll('button')].some((button) => button.textContent?.trim() === '撤销')).toBe(false)
  })

  it('A 的编辑成功回执迟到时，不覆盖 B，也不在 B 显示保存/取消成功', async () => {
    const page = mount('trip-a')
    const tripA = makeTrip('trip-a', '行程 A')
    await load(tripRequest(0), tripA)
    const edit = deferred<{ saved: true; trip_id: string; revision: number; document: TravelTripV2['document']; status: 'active' }>()
    mocks.applyEdit.mockReturnValue(edit.promise)

    await click(page.container, (button) => button.textContent?.includes('编辑行程') ?? false)
    await click(page.container, (button) => button.textContent === '提交 trip-a 编辑')
    page.goTo('trip-b')
    await load(tripRequest(1), makeTrip('trip-b', '行程 B'))
    edit.resolve({ saved: true, trip_id: 'trip-a', revision: 2, document: tripA.document, status: 'active' })
    await settle()

    expect(page.container.textContent).toContain('行程 B')
    expect(page.container.textContent).not.toContain('行程 A')
    expect(page.container.textContent).not.toContain('trip-a 修改已保存')
    expect(page.container.textContent).not.toContain('取消成功')
  })

  it('A 的 Restore 成功回执迟到时，不覆盖 B 或展示 A 的撤销提示', async () => {
    mocks.fetchRevisions.mockImplementation(async (tripId: string) => ({
      trip_id: tripId,
      revisions: tripId === 'trip-a' ? [{ revision: 2, parent_revision: 1, change_type: 'manual_edit' }] : [],
    }))
    const page = mount('trip-a')
    const tripA = makeTrip('trip-a', '行程 A', 2)
    await load(tripRequest(0), tripA)
    const restore = deferred<{ saved: true; revision: number; document: TravelTripV2['document'] }>()
    mocks.restoreTrip.mockReturnValue(restore.promise)

    await click(page.container, (button) => button.textContent?.trim() === '撤销')
    page.goTo('trip-b')
    await load(tripRequest(1), makeTrip('trip-b', '行程 B'))
    restore.resolve({ saved: true, revision: 3, document: tripA.document })
    await settle()

    expect(page.container.textContent).toContain('行程 B')
    expect(page.container.textContent).not.toContain('行程 A')
    expect(page.container.textContent).not.toContain('已撤销上一次保存')
    expect(page.container.textContent).not.toContain('取消成功')
  })

  it('编辑结果未知时保留正式 Revision，安全重试复用同键和相同 payload', async () => {
    const page = mount('trip-a')
    const tripA = makeTrip('trip-a', '行程 A')
    await load(tripRequest(0), tripA)
    mocks.applyEdit
      .mockRejectedValueOnce(new TypeError('Failed to fetch'))
      .mockResolvedValueOnce({ saved: true, trip_id: 'trip-a', revision: 2, document: tripA.document, status: 'active' })

    await click(page.container, (button) => button.textContent?.includes('编辑行程') ?? false)
    await click(page.container, (button) => button.textContent === '提交 trip-a 编辑')
    await settle()

    expect(page.container.textContent).toContain('UNKNOWN')
    expect(page.container.textContent).toContain('v1')
    expect(page.container.textContent).not.toContain('已保存到 v2')
    const firstRequest = mocks.applyEdit.mock.calls[0]
    await click(page.container, (button) => button.textContent === '使用同一请求安全重试')
    await settle()

    expect(mocks.applyEdit).toHaveBeenCalledTimes(2)
    expect(mocks.applyEdit.mock.calls[1]).toEqual(firstRequest)
    expect(page.container.textContent).toContain('v2')
    // 成功反馈走 toast（ux3）：不再断言常驻横幅文本，改为断言 toast 调用
    expect(mocks.toastShow).toHaveBeenCalledWith(expect.stringContaining('已保存到 v2。'), 'success', 4500)
  })

  it('成功刷新冲突后退出冲突状态并显示重新编辑提示', async () => {
    const page = mount('trip-a')
    await load(tripRequest(0), makeTrip('trip-a', '行程 A'))
    mocks.applyEdit.mockRejectedValueOnce(new ApiError('Revision changed', 409, undefined, 'VERSION_CONFLICT'))

    await click(page.container, (button) => button.textContent?.includes('编辑行程') ?? false)
    await click(page.container, (button) => button.textContent === '提交 trip-a 编辑')
    await settle()
    expect(page.container.textContent).toContain('CONFLICT')

    await click(page.container, (button) => button.textContent === '刷新最新版本并重新编辑')
    await load(tripRequest(1), makeTrip('trip-a', '行程 A 最新', 2))

    expect(page.container.textContent).toContain('已载入服务器最新 Revision v2；原修改未自动重放，请重新编辑。')
    expect(page.container.textContent).not.toContain('版本冲突')
    expect([...page.container.querySelectorAll('button')].some((button) => button.textContent === '刷新最新版本并重新编辑')).toBe(false)
    expect([...page.container.querySelectorAll('[role="status"]')]
      .some((status) => status.textContent?.includes('原修改未自动重放'))).toBe(true)
  })

  it('选入结果 UNKNOWN 时锁定工作台 Tab，并只允许同一选入请求重试', async () => {
    const page = mount('trip-a')
    const tripA = makeTrip('trip-a', '行程 A')
    await load(tripRequest(0), tripA)
    mocks.selectionWrite
      .mockRejectedValueOnce(new TypeError('Failed to fetch'))
      .mockResolvedValueOnce({ revision: 2, document: tripA.document })
    const searchNav = page.container.querySelector('nav[aria-label="行程与查询"]')!
    await click(page.container, (button) => searchNav.contains(button) && button.textContent?.trim() === '美食')
    await click(page.container, (button) => button.textContent === '模拟选入操作')
    await settle()

    expect(page.container.textContent).toContain('当前查询 Tab 和其他正式写入已锁定')
    expect([...searchNav.querySelectorAll('button')].every((button) => button.disabled)).toBe(true)
    const hotelTab = [...searchNav.querySelectorAll('button')].find((button) => button.textContent?.trim() === '酒店')!
    await click(page.container, (button) => button === hotelTab)
    expect(hotelTab.getAttribute('aria-pressed')).toBe('false')
    const originalRequest = mocks.selectionWrite.mock.calls[0]
    await click(page.container, (button) => button.textContent === '使用同一请求安全重试')
    await settle()

    expect(mocks.selectionWrite).toHaveBeenCalledTimes(2)
    expect(mocks.selectionWrite.mock.calls[1]).toEqual(originalRequest)
    expect([...searchNav.querySelectorAll('button')].every((button) => !button.disabled)).toBe(true)
    const mobileUndo = page.container.querySelector<HTMLButtonElement>('button[aria-label="撤销最近一次正式变更"]')
    expect(mobileUndo).not.toBeNull()
    expect(mobileUndo?.disabled).toBe(false)
    await click(page.container, (button) => searchNav.contains(button) && button.textContent?.trim() === '酒店')
    expect([...searchNav.querySelectorAll('button')].find((button) => button.textContent?.trim() === '酒店')?.getAttribute('aria-pressed')).toBe('true')
    expect(mocks.applyEdit).not.toHaveBeenCalled()
    expect(mocks.restoreTrip).not.toHaveBeenCalled()
  })

  it('选入处于 SAVING 时锁定工作台 Tab 并保留当前候选', async () => {
    const page = mount('trip-a')
    const tripA = makeTrip('trip-a', '行程 A')
    const write = deferred<{ revision: number; document: TravelTripV2['document'] }>()
    mocks.selectionWrite.mockReturnValue(write.promise)
    await load(tripRequest(0), tripA)
    const searchNav = page.container.querySelector('nav[aria-label="行程与查询"]')!
    await clickWorkspaceTab(page.container, '美食')
    act(() => latestSearchProps('trip-a').onLocationSelect?.({ name: '保存中的候选', lat: 30.3, lng: 120.2 }))

    await click(page.container, (button) => button.textContent === '模拟选入操作')
    expect(page.container.textContent).toContain('本行程正在选入')
    expect([...searchNav.querySelectorAll('button')].every((button) => button.disabled)).toBe(true)
    expect([...searchNav.querySelectorAll('button')].find((button) => button.textContent?.trim() === '美食')?.getAttribute('aria-pressed')).toBe('true')
    expect(page.container.querySelector('[data-testid="map-selection"]')?.textContent).toBe('保存中的候选')

    write.resolve({ revision: 2, document: tripA.document })
    await settle()
    expect([...searchNav.querySelectorAll('button')].every((button) => !button.disabled)).toBe(true)
  })

  it('UNKNOWN 编辑期间禁止开始 Restore', async () => {
    const tripA = makeTrip('trip-a', '行程 A', 2)
    mocks.fetchRevisions.mockResolvedValue({
      trip_id: 'trip-a',
      revisions: [
        { trip_id: 'trip-a', revision: 2, parent_revision: 1, snapshot: tripA.document, change_type: 'manual_edit', change_summary: '编辑 v2', actor_id: 'user-a', created_at: '2026-10-10T10:00:00Z' },
        { trip_id: 'trip-a', revision: 1, parent_revision: null, snapshot: tripA.document, change_type: 'create', change_summary: '创建行程', actor_id: 'user-a', created_at: '2026-10-09T10:00:00Z' },
      ],
    })
    mocks.applyEdit.mockRejectedValue(new TypeError('Failed to fetch'))
    const page = mount('trip-a')
    await load(tripRequest(0), tripA)
    await click(page.container, (button) => button.textContent?.includes('编辑行程') ?? false)
    await click(page.container, (button) => button.textContent === '提交 trip-a 编辑')
    await settle()
    expect(page.container.textContent).toContain('UNKNOWN')
    await click(page.container, (button) => button.textContent === '关闭编辑面板')
    await click(page.container, (button) => button.getAttribute('aria-label') === '查看版本历史')
    await settle()

    const restoreButton = [...page.container.querySelectorAll('li')]
      .find((item) => item.textContent?.includes('版本 v1'))?.querySelector('button')
    expect(restoreButton?.disabled).toBe(true)
    expect(page.container.textContent).toContain('编辑请求结果待确认')
    expect(mocks.restoreTrip).not.toHaveBeenCalled()
  })

  it('v3 → v1 Restore UNKNOWN 后不接受 v2，也不允许编辑；重复确认不会重发', async () => {
    const tripA = makeTrip('trip-a', '行程 A', 3)
    mocks.fetchRevisions.mockResolvedValue({
      trip_id: 'trip-a',
      revisions: [
        { trip_id: 'trip-a', revision: 3, parent_revision: 2, snapshot: tripA.document, change_type: 'manual_edit', change_summary: '当前 v3', actor_id: 'user-a', created_at: '2026-10-11T10:00:00Z' },
        { trip_id: 'trip-a', revision: 2, parent_revision: 1, snapshot: tripA.document, change_type: 'manual_edit', change_summary: '中间 v2', actor_id: 'user-a', created_at: '2026-10-10T10:00:00Z' },
        { trip_id: 'trip-a', revision: 1, parent_revision: null, snapshot: tripA.document, change_type: 'create', change_summary: '初始 v1', actor_id: 'user-a', created_at: '2026-10-09T10:00:00Z' },
      ],
    })
    mocks.restoreTrip.mockRejectedValue(new TypeError('Failed to fetch'))
    const page = mount('trip-a')
    await load(tripRequest(0), tripA)
    await click(page.container, (button) => button.getAttribute('aria-label') === '查看版本历史')
    await settle()
    await click(page.container, (button) => button.textContent === '恢复此版本' && button.closest('li')?.textContent?.includes('版本 v1') === true)
    await click(page.container, (button) => button.textContent === '确认恢复 v1')
    await settle()

    expect(mocks.restoreTrip).toHaveBeenCalledOnce()
    expect(mocks.restoreTrip.mock.calls[0][1]).toEqual({ expected_revision: 3, target_revision: 1 })
    expect(page.container.textContent).toContain('确认将内容恢复到 v1')
    const v2Restore = [...page.container.querySelectorAll('li')]
      .find((item) => item.textContent?.includes('版本 v2'))?.querySelector('button')
    expect(v2Restore?.disabled).toBe(true)
    if (v2Restore) await act(async () => { v2Restore.dispatchEvent(new MouseEvent('click', { bubbles: true })) })
    expect(mocks.restoreTrip).toHaveBeenCalledOnce()
    expect([...page.container.querySelectorAll('button')].find((button) => button.textContent?.includes('编辑行程'))?.disabled).toBe(true)
    expect([...page.container.querySelectorAll('button')].find((button) => button.textContent === '确认恢复 v1')?.disabled).toBe(true)

    const repeat = deferred<{ saved: true; trip_id: string; revision: number; document: TravelTripV2['document'] }>()
    mocks.restoreTrip.mockReset().mockReturnValue(repeat.promise)
    const page2 = mount('trip-b')
    await load(tripRequest(1), makeTrip('trip-b', '行程 B', 3))
    mocks.fetchRevisions.mockResolvedValue({
      trip_id: 'trip-b',
      revisions: [
        { trip_id: 'trip-b', revision: 3, parent_revision: 2, snapshot: tripA.document, change_type: 'manual_edit', change_summary: '当前 v3', actor_id: 'user-a', created_at: '2026-10-11T10:00:00Z' },
        { trip_id: 'trip-b', revision: 1, parent_revision: null, snapshot: tripA.document, change_type: 'create', change_summary: '初始 v1', actor_id: 'user-a', created_at: '2026-10-09T10:00:00Z' },
      ],
    })
    await click(page2.container, (button) => button.getAttribute('aria-label') === '查看版本历史')
    await settle()
    await click(page2.container, (button) => button.textContent === '恢复此版本')
    const confirm = [...page2.container.querySelectorAll('button')].find((button) => button.textContent === '确认恢复 v1')!
    await act(async () => {
      confirm.dispatchEvent(new MouseEvent('click', { bubbles: true }))
      confirm.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    expect(mocks.restoreTrip).toHaveBeenCalledOnce()
    repeat.resolve({ saved: true, trip_id: 'trip-b', revision: 4, document: tripA.document })
    await settle()
  })

  it('409 保持原 Revision，显式刷新后不自动重放冲突编辑', async () => {
    const page = mount('trip-a')
    const tripA = makeTrip('trip-a', '行程 A')
    await load(tripRequest(0), tripA)
    mocks.applyEdit.mockRejectedValue(new ApiError('行程版本已变化', 409, null, 'VERSION_CONFLICT'))

    await click(page.container, (button) => button.textContent?.includes('编辑行程') ?? false)
    await click(page.container, (button) => button.textContent === '提交 trip-a 编辑')
    await settle()

    expect(page.container.textContent).toContain('CONFLICT')
    expect(page.container.textContent).toContain('v1')
    await click(page.container, (button) => button.textContent === '刷新最新版本并重新编辑')
    await settle()
    const latestRequest = tripRequest(1)
    await load(latestRequest, makeTrip('trip-a', '服务器最新行程', 2))

    expect(page.container.textContent).toContain('服务器最新行程')
    expect(page.container.textContent).not.toContain('编辑 trip-a')
    expect(mocks.applyEdit).toHaveBeenCalledOnce()
  })

  it('422 服务端校验失败保持正式 Revision 不变，也不显示已保存', async () => {
    const page = mount('trip-a')
    await load(tripRequest(0), makeTrip('trip-a', '行程 A'))
    mocks.applyEdit.mockRejectedValue(new ApiError('行程时间冲突', 422))

    await click(page.container, (button) => button.textContent?.includes('编辑行程') ?? false)
    await click(page.container, (button) => button.textContent === '提交 trip-a 编辑')
    await settle()

    expect(page.container.textContent).toContain('INVALID')
    expect(page.container.textContent).toContain('v1')
    expect(page.container.textContent).toContain('服务端校验未通过')
    expect(page.container.textContent).not.toContain('已保存到 v2')
    expect([...page.container.querySelectorAll('button')].some((button) => button.textContent === '使用同一请求安全重试')).toBe(false)
  })

  it('历史面板展示版本摘要，恢复前确认并请求服务端追加 Revision', async () => {
    const page = mount('trip-a')
    const tripA = makeTrip('trip-a', '行程 A', 2)
    mocks.fetchRevisions.mockImplementation(async (tripId: string) => ({
      trip_id: tripId,
      revisions: [
        { trip_id: tripId, revision: 2, parent_revision: 1, snapshot: tripA.document, change_type: 'manual_edit', change_summary: '延长西湖停留', actor_id: 'user-a', created_at: '2026-10-10T10:00:00Z' },
        { trip_id: tripId, revision: 1, parent_revision: null, snapshot: tripA.document, change_type: 'create', change_summary: '创建行程', actor_id: 'user-a', created_at: '2026-10-09T10:00:00Z' },
      ],
    }))
    mocks.restoreTrip.mockResolvedValue({ saved: true, trip_id: 'trip-a', revision: 3, document: tripA.document })
    await load(tripRequest(0), tripA)

    await click(page.container, (button) => button.getAttribute('aria-label') === '查看版本历史')
    await settle()
    expect(page.container.querySelector('[role="dialog"]')?.textContent).toContain('延长西湖停留')
    await click(page.container, (button) => button.textContent === '恢复此版本')
    expect(page.container.textContent).toContain('确认将内容恢复到 v1')
    await click(page.container, (button) => button.textContent === '确认恢复 v1')
    await settle()

    expect(mocks.restoreTrip).toHaveBeenCalledOnce()
    expect(mocks.restoreTrip.mock.calls[0][1]).toEqual({ expected_revision: 2, target_revision: 1 })
    expect(mocks.restoreTrip.mock.calls[0][2]).toMatch(/^[0-9a-f-]{36}$/i)
    expect(page.container.textContent).toContain('v3')
    expect(page.container.textContent).toContain('新增 v3')
  })

  it('恢复新增 Revision 后刷新显示 v3 为当前版本且不保留旧撤销入口', async () => {
    const trip = makeTrip('trip-a', '行程 A', 2)
    let restored = false
    mocks.fetchRevisions.mockImplementation(async (tripId: string) => ({
      trip_id: tripId,
      revisions: restored
        ? [
          { trip_id: tripId, revision: 3, parent_revision: 2, snapshot: trip.document, change_type: 'restore_revision', change_summary: '恢复到 v1 的内容', actor_id: 'user-a', created_at: '2026-10-11T10:00:00Z' },
          { trip_id: tripId, revision: 2, parent_revision: 1, snapshot: trip.document, change_type: 'manual_edit', change_summary: '当前 v2', actor_id: 'user-a', created_at: '2026-10-10T10:00:00Z' },
          { trip_id: tripId, revision: 1, parent_revision: null, snapshot: trip.document, change_type: 'create', change_summary: '初始 v1', actor_id: 'user-a', created_at: '2026-10-09T10:00:00Z' },
        ]
        : [
          { trip_id: tripId, revision: 2, parent_revision: 1, snapshot: trip.document, change_type: 'manual_edit', change_summary: '当前 v2', actor_id: 'user-a', created_at: '2026-10-10T10:00:00Z' },
          { trip_id: tripId, revision: 1, parent_revision: null, snapshot: trip.document, change_type: 'create', change_summary: '初始 v1', actor_id: 'user-a', created_at: '2026-10-09T10:00:00Z' },
        ],
    }))
    mocks.restoreTrip.mockImplementation(async () => {
      restored = true
      return { saved: true, trip_id: 'trip-a', revision: 3, document: trip.document }
    })
    const page = mount('trip-a')
    await load(tripRequest(0), trip)
    await click(page.container, (button) => button.getAttribute('aria-label') === '查看版本历史')
    await settle()
    await click(page.container, (button) =>
      button.textContent === '恢复此版本' && button.closest('li')?.textContent?.includes('版本 v1') === true)
    await click(page.container, (button) => button.textContent === '确认恢复 v1')
    await settle()

    expect(page.container.textContent).toContain('已恢复到 v1 的内容，并新增 v3。')
    expect(mocks.toastShow).toHaveBeenCalledWith(
      '已恢复到 v1 的内容，并新增 v3。', 'success', 4500,
    )
    expect(page.container.textContent).toContain('v3')

    const refreshed = mount('trip-a')
    const currentTrip = makeTrip('trip-a', '行程 A', 3)
    await load(tripRequest(1), currentTrip)
    expect(refreshed.container.querySelector('button[aria-label="撤销最近一次正式变更"]')).toBeNull()
    await click(refreshed.container, (button) => button.getAttribute('aria-label') === '查看版本历史')
    await settle()

    const currentEntry = [...refreshed.container.querySelectorAll('[role="dialog"] li')]
      .find((entry) => entry.textContent?.includes('版本 v3'))
    expect(currentEntry?.textContent).toContain('当前')
    expect(currentEntry?.textContent).toContain('恢复到 v1 的内容')
    expect(currentEntry?.querySelector('button')?.textContent).not.toContain('恢复此版本')
  })

  it('恢复请求链接自动定位指定历史，但仍须确认后调用 Restore API', async () => {
    const originalUrl = window.location.href
    window.history.replaceState({}, '', '/travel/itineraries/trip-a?restore_revision=1')
    const page = mount('trip-a')
    const tripA = makeTrip('trip-a', '行程 A', 2)
    mocks.fetchRevisions.mockImplementation(async (tripId: string) => ({
      trip_id: tripId,
      revisions: [
        { trip_id: tripId, revision: 2, parent_revision: 1, snapshot: tripA.document, change_type: 'manual_edit', change_summary: '当前版本', actor_id: 'user-a', created_at: '2026-10-10T10:00:00Z' },
        { trip_id: tripId, revision: 1, parent_revision: null, snapshot: tripA.document, change_type: 'create', change_summary: '目标版本', actor_id: 'user-a', created_at: '2026-10-09T10:00:00Z' },
      ],
    }))
    mocks.restoreTrip.mockResolvedValue({ saved: true, trip_id: 'trip-a', revision: 3, document: tripA.document })

    await load(tripRequest(0), tripA)
    await settle()

    expect(page.container.querySelector('[role="dialog"]')?.textContent).toContain('确认将内容恢复到 v1')
    expect(mocks.restoreTrip).not.toHaveBeenCalled()
    await click(page.container, (button) => button.textContent === '确认恢复 v1')
    await settle()

    expect(mocks.restoreTrip).toHaveBeenCalledOnce()
    expect(mocks.restoreTrip.mock.calls[0][1]).toEqual({ expected_revision: 2, target_revision: 1 })
    window.history.replaceState({}, '', new URL(originalUrl).pathname + new URL(originalUrl).search)
  })

  it('A 的查询、地图选择和工具进度迟到时，不污染 B', async () => {
    const page = mount('trip-a')
    await load(tripRequest(0), makeTrip('trip-a', '行程 A'))
    await click(page.container, (button) => button.textContent?.trim() === '美食')
    const oldSearchProps = latestSearchProps('trip-a')
    act(() => {
      oldSearchProps.onLocationSelect?.({ name: 'A 的查询地点', lat: 30, lng: 120 })
      oldSearchProps.onSearchEvent?.({ queryId: 'query-a', kind: 'food', status: 'success', source: 'amap', message: 'A 的查询完成' })
    })
    expect(page.container.textContent).toContain('A 的查询地点')
    expect(page.container.textContent).toContain('A 的查询完成')

    page.goTo('trip-b')
    await load(tripRequest(1), makeTrip('trip-b', '行程 B'))
    act(() => {
      oldSearchProps.onLocationSelect?.({ name: '迟到的 A 查询地点', lat: 31, lng: 121 })
      oldSearchProps.onSearchEvent?.({ queryId: 'query-a-late', kind: 'food', status: 'success', source: 'amap', message: '迟到的 A 工具进度' })
      oldSearchProps.onTripSaved?.({ ...makeTrip('trip-a', '行程 A', 2) }, 'A 选入已保存。')
    })

    expect(page.container.querySelector('[data-testid="map-selection"]')?.textContent).toBe('')
    expect(page.container.textContent).toContain('行程 B')
    expect(page.container.textContent).not.toContain('A 选入已保存')
    expect(page.container.textContent).not.toContain('A 的查询完成')
    expect(page.container.textContent).not.toContain('迟到的 A')
  })

  it('选择临时查询候选时取消正式行程选择，回到地图行程点时恢复同步', async () => {
    const page = mount('trip-a')
    await load(tripRequest(0), makeTrip('trip-a', '行程 A'))
    const map = page.container.querySelector<HTMLDivElement>('[data-testid="map-selection"]')!
    expect(map.getAttribute('data-selected-item-id')).toBe('trip-a-item')

    await click(page.container, (button) => button.textContent?.trim() === '美食')
    const searchProps = latestSearchProps('trip-a')
    act(() => searchProps.onLocationSelect?.({ name: '临时餐饮候选', lat: 30.2, lng: 120.1, verification: 'estimated' }))

    expect(map.textContent).toContain('临时餐饮候选')
    expect(map.getAttribute('data-selected-item-id')).toBe('')
    expect(page.container.textContent).toContain('临时餐饮候选')

    await click(page.container, (button) => button.textContent === '定位已保存行程地点')
    expect(map.textContent).not.toContain('临时餐饮候选')
    expect(map.getAttribute('data-selected-item-id')).toBe('trip-a-item')
  })

  it('选择候选后切换到行程或其他查询 Tab 时清除候选并恢复正式地点选择', async () => {
    const page = mount('trip-a')
    await load(tripRequest(0), makeTrip('trip-a', '行程 A'))
    const map = page.container.querySelector<HTMLDivElement>('[data-testid="map-selection"]')!

    await clickWorkspaceTab(page.container, '美食')
    act(() => latestSearchProps('trip-a').onLocationSelect?.({ name: '美食临时候选', lat: 30.3, lng: 120.2 }))
    expect(map.textContent).toBe('美食临时候选')
    expect(map.getAttribute('data-selected-item-id')).toBe('')

    await clickWorkspaceTab(page.container, '行程')
    expect(map.textContent).toBe('')
    expect(map.getAttribute('data-selected-item-id')).toBe('trip-a-item')

    await clickWorkspaceTab(page.container, '美食')
    act(() => latestSearchProps('trip-a').onLocationSelect?.({ name: '第二个临时候选', lat: 30.4, lng: 120.3 }))
    expect(map.textContent).toBe('第二个临时候选')
    await clickWorkspaceTab(page.container, '酒店')

    expect(map.textContent).toBe('')
    expect(map.getAttribute('data-selected-item-id')).toBe('trip-a-item')
  })

  it('同一 queryId 的终态替换查询中状态，且不覆盖其他记录或已终止记录', async () => {
    const page = mount('trip-a')
    await load(tripRequest(0), makeTrip('trip-a', '行程 A'))
    await click(page.container, (button) => button.textContent?.trim() === '美食')
    const searchProps = latestSearchProps('trip-a')

    act(() => {
      searchProps.onSearchEvent?.({ queryId: 'query-one', kind: 'food', status: 'querying', source: 'amap', message: '查询一中' })
      searchProps.onSearchEvent?.({ queryId: 'query-two', kind: 'hotel', status: 'querying', source: 'amap', message: '查询二中' })
      searchProps.onSearchEvent?.({ queryId: 'query-one', kind: 'food', status: 'success', source: 'amap', message: '查询一成功' })
      searchProps.onSearchEvent?.({ queryId: 'query-two', kind: 'hotel', status: 'cancelled', source: 'amap', message: '查询二取消' })
      searchProps.onSearchEvent?.({ queryId: 'query-two', kind: 'hotel', status: 'success', source: 'amap', message: '迟到的查询二成功' })
    })

    const activity = page.container.querySelector('ol[aria-label="旅游查询运行记录"]')!
    const rows = [...activity.querySelectorAll('li')]
    expect(rows).toHaveLength(2)
    expect(rows.find((row) => row.textContent?.includes('查询一成功'))?.textContent).toContain('查询成功')
    expect(rows.find((row) => row.textContent?.includes('查询二取消'))?.textContent).toContain('已取消')
    expect(activity.textContent).not.toContain('查询中')
    expect(activity.textContent).not.toContain('迟到的查询二成功')
  })

  it('A → B → A 快速切换时，最终只显示最后一次 A 的读取状态', async () => {
    const page = mount('trip-a')
    const requestA1 = tripRequest(0)
    page.goTo('trip-b')
    const requestB = tripRequest(1)
    page.goTo('trip-a')
    const requestA2 = tripRequest(2)

    await load(requestA2, makeTrip('trip-a', '最后一次 A'))
    await load(requestB, makeTrip('trip-b', '迟到的 B'))
    await load(requestA1, makeTrip('trip-a', '最早的 A'))

    expect(page.container.textContent).toContain('最后一次 A')
    expect(page.container.textContent).not.toContain('迟到的 B')
    expect(page.container.textContent).not.toContain('最早的 A')
    expect(requestA1.signal?.aborted).toBe(true)
    expect(requestB.signal?.aborted).toBe(true)
  })
})

describe('V2 工作台餐食候选与介绍行（workbench-ux）', () => {
  function makeTripWithMealAndFacts(): TravelTripV2 {
    const base = makeTrip('trip-meal', '成都')
    const day = base.document.days[0]
    day.items = [
      {
        item_id: 'meal-1', kind: 'activity', activity_type: 'meal', title: '午餐',
        start_time: '12:00', duration_min: 60, fixed_start: false,
        place: null, must_visit: false, locked: false, note: '就近用餐',
      },
      {
        item_id: 'place-1', kind: 'place', title: '成都武侯祠博物馆',
        start_time: '09:00', duration_min: 120, fixed_start: false,
        place: {
          place_id: 'poi-1', name: '成都武侯祠博物馆', lat: 30.64, lng: 104.05,
          address: '成都市武侯区武侯祠大街', facts: {
            rating: 4.8, ticket_price_cny: 0, verification: 'verified', source: 'amap',
          },
        },
        must_visit: false, locked: false, note: '',
      },
    ] as typeof day.items
    return base
  }

  it('餐食占位「换家餐厅」：顺序双写 selections/meals + remove_item，占位移除且反馈明确', async () => {
    const trip = makeTripWithMealAndFacts()
    const page = mount('trip-meal')
    await load(tripRequest(0), trip)

    // 第一步回执：餐厅加入（v2，占位仍在）；第二步回执：占位移除（v3）
    const documentWithMerchant = JSON.parse(JSON.stringify(trip.document))
    documentWithMerchant.days[0].items.push({
      item_id: 'meal-added', kind: 'activity', activity_type: 'meal', title: '烤匠麻辣烤鱼',
      start_time: '12:00', duration_min: 60, fixed_start: false, place: null,
      must_visit: false, locked: false, note: '午餐',
    })
    const documentWithoutPlaceholder = JSON.parse(JSON.stringify(documentWithMerchant))
    documentWithoutPlaceholder.days[0].items = documentWithoutPlaceholder.days[0].items.filter(
      (item: { item_id: string }) => item.item_id !== 'meal-1',
    )
    mocks.addMeal.mockResolvedValue({ saved: true, trip_id: 'trip-meal', revision: 2, document: documentWithMerchant })
    mocks.applyEdit.mockResolvedValue({ saved: true, trip_id: 'trip-meal', revision: 3, document: documentWithoutPlaceholder })

    // 选中餐食卡 → 三点打开编辑弹窗（直达「换家餐厅」候选视图）→ 触发「换家餐厅」
    await click(page.container, (button) => button.textContent?.includes('午餐') ?? false)
    await click(page.container, (button) => button.getAttribute('aria-label') === '打开「午餐」的编辑与候选')
    const dialogProps = [...mocks.editDialogProps].reverse().find((props) => (props.item as { item_id?: string } | null)?.item_id === 'meal-1')
    expect(dialogProps).toBeTruthy()
    expect(dialogProps!.panel).toMatchObject({ kind: 'item', itemId: 'meal-1', view: 'meal' })
    expect(typeof dialogProps!.onSwitchMeal).toBe('function')

    await click(page.container, (button) => button.textContent === '模拟换餐厅')
    await settle()

    // 顺序双写断言：先加入（selections/meals，amap 商户快照）再移除占位
    expect(mocks.addMeal).toHaveBeenCalledOnce()
    const [tripId, addInput] = mocks.addMeal.mock.calls[0]
    expect(tripId).toBe('trip-meal')
    expect(addInput.day_id).toBe('trip-meal-day')
    expect(addInput.meal_period).toBe('lunch')
    expect(addInput.merchant.merchant_id).toBe('mch-1')
    expect(mocks.applyEdit).toHaveBeenCalledOnce()
    expect(mocks.applyEdit.mock.calls[0][1].operation).toEqual({ op: 'remove_item', item_id: 'meal-1' })
    // SAVED 反馈走 toast（ux3）：断言 toast 调用与文案，常驻横幅不再出现
    expect(mocks.toastShow).toHaveBeenCalledWith('已将「烤匠麻辣烤鱼」加入午餐，并移除占位「午餐」（v3）。', 'success', 4500)
    expect(page.container.textContent).not.toContain('已将「烤匠麻辣烤鱼」加入午餐，并移除占位「午餐」')
  })

  it('锁定餐食的 ⋯ 保留编辑菜单，且替换回调不会开始第一步写入', async () => {
    const trip = makeTripWithMealAndFacts()
    const lockedMeal = trip.document.days[0].items.find((item) => item.item_id === 'meal-1')!
    lockedMeal.locked = true
    const page = mount('trip-meal')
    await load(tripRequest(0), trip)

    await click(page.container, (button) => button.getAttribute('aria-label') === '打开「午餐」的编辑与候选')
    const dialogProps = [...mocks.editDialogProps].reverse().find((props) => (props.item as { item_id?: string } | null)?.item_id === 'meal-1')!
    expect(dialogProps.panel).toEqual({ kind: 'item', itemId: 'meal-1' })

    let switched = true
    const staleUnlockedMeal = { ...lockedMeal, locked: false }
    await act(async () => { switched = await dialogProps.onSwitchMeal(mocks.merchantFixture, staleUnlockedMeal) })
    expect(switched).toBe(false)
    expect(mocks.addMeal).not.toHaveBeenCalled()
    expect(mocks.applyEdit).not.toHaveBeenCalled()
  })

  it('换餐厅第一步回执 UNKNOWN 时不继续删占位，也不冒充成功', async () => {
    const trip = makeTripWithMealAndFacts()
    const page = mount('trip-meal')
    await load(tripRequest(0), trip)
    mocks.addMeal.mockResolvedValue({ saved: false, trip_id: 'trip-meal', revision: 1, document: trip.document })

    await click(page.container, (button) => button.textContent?.includes('午餐') ?? false)
    await click(page.container, (button) => button.getAttribute('aria-label') === '打开「午餐」的编辑与候选')
    await click(page.container, (button) => button.textContent === '模拟换餐厅')
    await settle()

    expect(mocks.addMeal).toHaveBeenCalledOnce()
    expect(mocks.applyEdit).not.toHaveBeenCalled()
    expect(page.container.textContent).not.toContain('已将「烤匠麻辣烤鱼」加入午餐')
  })

  it('行程卡 hover 介绍行只用真实 facts（评分/免费门票/核验）+ 备注，无事实则不渲染', async () => {
    const trip = makeTripWithMealAndFacts()
    const page = mount('trip-meal')
    await load(tripRequest(0), trip)

    const cards = [...page.container.querySelectorAll('button.group')]
    const placeCard = cards.find((card) => card.textContent?.includes('成都武侯祠博物馆'))!
    expect(placeCard.textContent).toContain('评分 4.8 · 门票免费 · 坐标已核验')

    const mealCard = cards.find((card) => card.textContent?.includes('午餐') && card.textContent?.includes('就近用餐'))!
    expect(mealCard.textContent).toContain('就近用餐')
  })

  it('行程卡 ⋯ 直达候选视图（ux3）：景点卡打开编辑弹窗直接落在「替换地点」', async () => {
    const trip = makeTripWithMealAndFacts()
    const page = mount('trip-meal')
    await load(tripRequest(0), trip)

    await click(page.container, (button) => button.getAttribute('aria-label') === '打开「成都武侯祠博物馆」的编辑与候选')
    const placeProps = [...mocks.editDialogProps].reverse().find((props) => (props.item as { item_id?: string } | null)?.item_id === 'place-1')
    expect(placeProps).toBeTruthy()
    expect(placeProps!.panel).toMatchObject({ kind: 'item', itemId: 'place-1', view: 'search' })
  })

  it('锁定地点的 ⋯ 不直达可提交的替换候选视图', async () => {
    const trip = makeTripWithMealAndFacts()
    trip.document.days[0].items.find((item) => item.item_id === 'place-1')!.locked = true
    const page = mount('trip-meal')
    await load(tripRequest(0), trip)

    await click(page.container, (button) => button.getAttribute('aria-label') === '打开「成都武侯祠博物馆」的编辑与候选')
    const placeProps = [...mocks.editDialogProps].reverse().find((props) => (props.item as { item_id?: string } | null)?.item_id === 'place-1')!
    expect(placeProps.panel).toEqual({ kind: 'item', itemId: 'place-1' })
  })

  it('介绍行选中即展开（ux3）：选中卡介绍常驻显示，未选中卡保持 hover 渐现', async () => {
    const trip = makeTripWithMealAndFacts()
    const page = mount('trip-meal')
    await load(tripRequest(0), trip)

    // 默认选中第一项（午餐占位）：介绍行「就近用餐」为选中展开态
    const introSpan = (card: Element) =>
      [...card.querySelectorAll('span')].find((span) => span.className.includes('leading-4'))
    const cards = [...page.container.querySelectorAll('button.group')]
    const mealCard = cards.find((card) => card.textContent?.includes('午餐') && card.textContent?.includes('就近用餐'))!
    expect(introSpan(mealCard)!.className.startsWith('block')).toBe(true)

    // 未选中的景点卡：介绍行仍为 hover 渐现
    const placeCard = cards.find((card) => card.textContent?.includes('成都武侯祠博物馆'))!
    expect(introSpan(placeCard)!.className.startsWith('hidden')).toBe(true)

    // 点击景点卡选中后介绍行展开
    await click(page.container, (button) => button.textContent?.includes('成都武侯祠博物馆') ?? false)
    expect(introSpan(placeCard)!.className.startsWith('block')).toBe(true)
    expect(introSpan(mealCard)!.className.startsWith('hidden')).toBe(true)
  })
})

describe('时区提示 toast 化（ux3）', () => {
  function makeTripWithTzIssue(): TravelTripV2 {
    const base = makeTrip('trip-tz', '东京')
    base.document.health = {
      status: 'needs_attention',
      issues: [{ code: 'timezone_assumed', severity: 'warning', message: '目的地时区按默认值假定，未经确认。' }],
    }
    return base
  }

  it('进入行程时区未确认 → toast 提示一次 + 头部小徽标，无常驻横幅', async () => {
    window.localStorage.removeItem('travel-tz-toast-shown:trip-tz')
    const page = mount('trip-tz')
    await load(tripRequest(0), makeTripWithTzIssue())

    expect(mocks.toastShow).toHaveBeenCalledTimes(1)
    expect(mocks.toastShow.mock.calls[0][0]).toContain('目的地时区尚未确认')
    expect(mocks.toastShow.mock.calls[0][1]).toBe('warning')
    expect(page.container.textContent).toContain('时区未确认')
    expect(page.container.textContent).not.toContain('行程当地时间可能不准确')

    const tabletHeader = [...page.container.querySelectorAll('header')].find((header) => header.className.includes('sticky') && header.className.includes('xl:hidden'))!
    const tabletBadge = [...tabletHeader.querySelectorAll('button')].find((button) => button.getAttribute('aria-label') === '查看目的地时区提示')
    expect(tabletBadge?.className).toContain('min-[821px]:inline-flex')
    await click(page.container, (button) => button.getAttribute('aria-label') === '查看目的地时区提示')
    expect(mocks.toastShow).toHaveBeenCalledTimes(2)
    expect(mocks.toastShow).toHaveBeenLastCalledWith(expect.stringContaining('目的地时区尚未确认'), 'warning', 6000)
  })

  it('同行程已提示过（localStorage 记忆）不再重复 toast，徽标保留', async () => {
    window.localStorage.setItem('travel-tz-toast-shown:trip-tz', '1')
    const page = mount('trip-tz')
    await load(tripRequest(0), makeTripWithTzIssue())

    expect(mocks.toastShow).not.toHaveBeenCalled()
    expect(page.container.textContent).toContain('时区未确认')
    window.localStorage.removeItem('travel-tz-toast-shown:trip-tz')
  })
})
