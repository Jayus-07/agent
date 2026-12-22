import { act, createElement } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { TravelTripV2 } from '@/api/travelV2'

const mocks = vi.hoisted(() => ({
  fetchTrip: vi.fn(),
  fetchTripConversation: vi.fn(),
  fetchRevisions: vi.fn(),
  toastShow: vi.fn(),
}))

vi.mock('@/api/travelV2', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/travelV2')>()),
  fetchTravelTripV2: mocks.fetchTrip,
  fetchTravelTripConversationV2: mocks.fetchTripConversation,
  fetchTravelTripRevisionsV2: mocks.fetchRevisions,
}))

vi.mock('@/components/travel/useTravelConversation', () => ({
  useTravelConversation: () => ({ messages: [], setMessages: vi.fn(), syncError: '' }),
}))

vi.mock('@/components/shared/Toast', () => ({
  useToast: () => ({ show: mocks.toastShow }),
}))

vi.mock('./TravelSearchPanel', () => ({ default: () => null }))
vi.mock('./TravelV2Map', () => ({ default: () => null }))
vi.mock('./TravelV2EditDialog', () => ({ default: () => null }))
vi.mock('next/navigation', () => ({ useRouter: () => ({ push: vi.fn() }) }))
// 不 mock TravelV2Frame 与 MobileAssistantDrawer：底导、开门事件与抽屉都用真实实现。

import TravelV2TripWorkspace from './TravelV2TripWorkspace'

;(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true

// 虚构一日行程；本文件只关心导航与抽屉，不涉及行程内容。
const tripId = '00000000-0000-4000-8000-000000000851'

function makeTrip(): TravelTripV2 {
  return {
    trip_id: tripId, title: '临澜一日', status: 'active', revision: 4,
    source_template_id: null, source_template_version: null,
    created_at: '2026-12-06T00:00:00Z', updated_at: '2026-12-06T00:00:00Z',
    document: {
      schema_version: 2,
      brief: {
        origin: '云洲', destination: '临澜', timezone: 'Asia/Shanghai', start_date: '2026-12-19', day_count: 1,
        travelers: { adults: 2, children: 0 }, budget: { amount: 1000, currency: 'CNY' },
        pace: 'balanced', interests: [], requirements: [],
      },
      selections: [],
      days: [{
        day_id: `${tripId}-day`, date: '2026-12-19', title: '湖畔', legs: [],
        items: [{
          item_id: `${tripId}-lake`, kind: 'place', title: '镜泊湖畔', start_time: '09:00', duration_min: 120,
          fixed_start: false, must_visit: false, locked: false, note: '',
          place: { place_id: `${tripId}-lake`, name: '镜泊湖畔', lat: 30.01, lng: 120.01, address: '临澜市虚构区湖畔路', facts: { verification: 'estimated' } },
        }],
      }],
      arrangements: { lodgings: [], intercity_trains: [] },
      totals: { currency: 'CNY', estimated_cost: null, transit_min: 0, distance_m: null },
      health: { status: 'ok', issues: [] },
    } as unknown as TravelTripV2['document'],
  }
}

const mounted: Array<{ root: Root; container: HTMLDivElement }> = []

async function mountPage() {
  mocks.fetchTrip.mockImplementation(async () => makeTrip())
  mocks.fetchRevisions.mockImplementation(async () => ({ trip_id: tripId, revisions: [] }))
  mocks.fetchTripConversation.mockImplementation(async (id: string) => ({
    trip_id: id, conversation_id: 'conv-linlan-drawer-0001', linked: true, server_now: '2026-12-08T00:00:00Z',
  }))
  const container = document.createElement('div')
  document.body.appendChild(container)
  const root = createRoot(container)
  mounted.push({ root, container })
  await act(async () => { root.render(createElement(TravelV2TripWorkspace, { tripId })) })
  for (let attempt = 0; attempt < 100 && !container.querySelector('textarea'); attempt += 1) {
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 10)) })
  }
  expect(container.querySelector('textarea')).not.toBeNull()
  return { root, container }
}

/** 手机底导的「我的」：只派发开门信号，自己不渲染抽屉。 */
function meButton(container: HTMLElement): HTMLButtonElement {
  const button = container.querySelector<HTMLButtonElement>('nav[aria-label="手机导航"] button[aria-label="打开个人侧栏"]')
  expect(button).not.toBeNull()
  return button!
}

/** 侧栏面板：关闭时也留在文档里，只是没有 dialog 角色且对辅助技术隐藏。 */
function drawerPanel(): HTMLElement | null {
  return document.body.querySelector<HTMLElement>('aside[aria-label="个人导航"]')
}

function closeButton(): HTMLButtonElement | null {
  return drawerPanel()?.querySelector<HTMLButtonElement>('button[aria-label="关闭个人侧栏"]') ?? null
}

/** 铺满屏幕的遮罩按钮：与面板内的关闭按钮同名，靠「不在面板内」区分。 */
function overlayButton(): HTMLButtonElement | null {
  return [...document.body.querySelectorAll<HTMLButtonElement>('button[aria-label="关闭个人侧栏"]')]
    .find((item) => !drawerPanel()?.contains(item)) ?? null
}

/** 键盘或触摸激活「我的」按钮：浏览器会先聚焦按钮再派发点击。 */
async function openFromBottomNav(container: HTMLElement) {
  const me = meButton(container)
  await act(async () => { me.focus() })
  expect(document.activeElement).toBe(me)
  await act(async () => { me.click() })
  return me
}

function expectDrawerOpen(): HTMLElement {
  const dialogs = document.body.querySelectorAll('[role="dialog"][aria-label="个人导航"]')
  expect(dialogs).toHaveLength(1)
  expect(dialogs[0].getAttribute('aria-modal')).toBe('true')
  expect(dialogs[0].getAttribute('aria-hidden')).toBe('false')
  expect(document.body.style.overflow).toBe('hidden')
  return dialogs[0] as HTMLElement
}

function expectDrawerClosed(me: HTMLElement) {
  const panel = drawerPanel()
  expect(panel).not.toBeNull()
  expect(panel!.getAttribute('role')).toBeNull()
  expect(panel!.getAttribute('aria-modal')).toBeNull()
  expect(panel!.getAttribute('aria-hidden')).toBe('true')
  expect(document.body.style.overflow).toBe('')
  expect(document.activeElement).toBe(me)
}

describe('V2 工作台窄屏底导「我的」与个人侧栏', () => {
  beforeEach(() => {
    for (const mock of Object.values(mocks)) mock.mockReset()
    window.sessionStorage.clear()
    window.localStorage.clear()
    document.body.style.overflow = ''
  })

  afterEach(() => {
    for (const page of mounted.splice(0)) {
      act(() => page.root.unmount())
      page.container.remove()
    }
    vi.clearAllMocks()
    window.sessionStorage.clear()
    window.localStorage.clear()
    document.body.style.overflow = ''
  })

  it('打开的是旅游个人侧栏：导航与其它旅游页一致，页面不重复顶栏或头像按钮', async () => {
    const page = await mountPage()

    // 工作台用自己的吸顶头和底导；没有旅游顶栏，也不该多出第二个「打开个人侧栏」按钮。
    expect(page.container.querySelector('nav[aria-label="旅游导航"]')).toBeNull()
    expect(page.container.querySelector('nav[aria-label="手机导航"]')).not.toBeNull()
    expect(document.body.querySelectorAll('button[aria-label="打开个人侧栏"]')).toHaveLength(1)
    // 页面里挂着旅游个人侧栏；关闭态：面板没有 dialog 角色，对辅助技术隐藏。
    expect(drawerPanel()).not.toBeNull()
    expect(drawerPanel()!.getAttribute('role')).toBeNull()
    expect(drawerPanel()!.getAttribute('aria-hidden')).toBe('true')

    await openFromBottomNav(page.container)

    const dialog = expectDrawerOpen()
    expect([...dialog.querySelectorAll('a')].map((link) => link.getAttribute('href'))).toEqual([
      '/travel', '/travel/templates', '/travel/itineraries', '/settings',
    ])
    expect(dialog.textContent).toContain('我的行程')
    expect(dialog.textContent).toContain('账号设置')
    // 不是助手页的默认导航。
    expect(dialog.textContent).not.toContain('返回门户')
    expect(dialog.textContent).not.toContain('记忆')
  })

  it('关闭按钮与遮罩都能关闭：滚动锁恢复，焦点回到「我的」', async () => {
    const page = await mountPage()
    const me = await openFromBottomNav(page.container)

    // 打开后焦点进入侧栏，落在关闭按钮上。
    expect(document.activeElement).toBe(closeButton())

    await act(async () => { closeButton()!.click() })
    expectDrawerClosed(me)

    await openFromBottomNav(page.container)
    expectDrawerOpen()
    await act(async () => { overlayButton()!.click() })
    expectDrawerClosed(me)
  })

  it('键盘：焦点进入侧栏并可到达导航，Escape 关闭后焦点还给「我的」；关闭态链接退出 Tab 序', async () => {
    const page = await mountPage()
    const me = await openFromBottomNav(page.container)

    const dialog = expectDrawerOpen()
    const links = [...dialog.querySelectorAll<HTMLAnchorElement>('a')]
    expect(links.length).toBeGreaterThan(0)
    expect(links.every((link) => link.tabIndex === 0)).toBe(true)

    await act(async () => { window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' })) })
    expectDrawerClosed(me)
    // 关闭后侧栏里的链接不再可聚焦，dialog / aria-modal 角色随之撤下。
    const closedLinks = [...drawerPanel()!.querySelectorAll<HTMLAnchorElement>('a')]
    expect(closedLinks.every((link) => link.tabIndex === -1)).toBe(true)
    expect(document.body.querySelectorAll('[role="dialog"][aria-label="个人导航"]')).toHaveLength(0)
  })
})
