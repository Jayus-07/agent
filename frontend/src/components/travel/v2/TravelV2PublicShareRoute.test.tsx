import { act, createElement, useEffect } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '@/api/client'

const routeMocks = vi.hoisted(() => ({
  pathname: '/',
  getAccessToken: vi.fn<() => string | null>(() => null),
  tryRefreshOnce: vi.fn<() => Promise<boolean>>(async () => false),
  fetchPublicShare: vi.fn(),
}))

vi.mock('next/navigation', () => ({
  usePathname: () => routeMocks.pathname,
}))
vi.mock('@/lib/auth', () => ({
  getAccessToken: routeMocks.getAccessToken,
  tryRefreshOnce: routeMocks.tryRefreshOnce,
}))
vi.mock('@/api/travelV2', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/travelV2')>()),
  fetchPublicTravelTripShareV2: routeMocks.fetchPublicShare,
}))

import AuthGate from '@/components/AuthGate'
import TravelV2PublicShare from './TravelV2PublicShare'

;(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const SHARE_ID = 'a6d9b2a1-19f0-47e2-8b3d-4c57dd97da12'
const SHARE_TOKEN = 'one-time-share-token'
const publicShare = {
  share_id: SHARE_ID,
  owner_id: 'private-owner-marker',
  private_note: 'private-note-marker',
  revision: 2,
  expires_at: '2026-12-01T12:00:00Z',
  title: '杭州慢游',
  brief: { destination: '杭州', timezone: 'Asia/Shanghai', start_date: '2026-11-01', day_count: 1 },
  days: [{
    date: '2026-11-01',
    title: '西湖慢行',
    items: [{
      kind: 'place' as const,
      activity_type: null,
      title: '西湖',
      start_time: '09:00',
      duration_min: 90,
      place: { name: '西湖', address: '杭州市西湖区', lat: 30.2, lng: 120.1 },
    }],
    legs: [],
  }],
  arrangements: { lodgings: [], intercity_trains: [] },
}

const mounted: Array<{ root: Root; container: HTMLDivElement }> = []
const assignSpy = vi.fn()

beforeAll(() => {
  (globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true
})

beforeEach(() => {
  routeMocks.pathname = '/'
  routeMocks.getAccessToken.mockReset().mockReturnValue(null)
  routeMocks.tryRefreshOnce.mockReset().mockResolvedValue(false)
  routeMocks.fetchPublicShare.mockReset().mockResolvedValue(publicShare)
  assignSpy.mockReset()
  vi.spyOn(window.location, 'assign').mockImplementation(assignSpy)
})

afterEach(() => {
  vi.restoreAllMocks()
  while (mounted.length) {
    const { root, container } = mounted.pop()!
    act(() => root.unmount())
    container.remove()
  }
  window.history.replaceState(window.history.state, '', '/')
})

function mount(pathname: string, page: 'share' | 'private' = 'share', token?: string) {
  routeMocks.pathname = pathname
  const hash = token ? `#token=${encodeURIComponent(token)}` : ''
  window.history.replaceState(window.history.state, '', `${pathname}${hash}`)
  const container = document.createElement('div')
  document.body.appendChild(container)
  const root = createRoot(container)
  const content = page === 'share'
    ? createElement(TravelV2PublicShare, { shareId: SHARE_ID })
    : createElement('div', { id: 'private-trip' }, '私人行程内容')
  act(() => root.render(createElement(AuthGate, null, content)))
  mounted.push({ root, container })
  return container
}

async function settle() {
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)) })
}

describe('公开分享真实路由边界（AuthGate + 分享页组件）', () => {
  it('有效分享令牌可在未登录时抵达公开页，只显示分享快照', async () => {
    const container = mount(`/travel/share/${SHARE_ID}`, 'share', SHARE_TOKEN)
    await settle()

    expect(routeMocks.tryRefreshOnce).not.toHaveBeenCalled()
    expect(routeMocks.getAccessToken).not.toHaveBeenCalled()
    expect(assignSpy).not.toHaveBeenCalled()
    expect(routeMocks.fetchPublicShare).toHaveBeenCalledWith(SHARE_ID, SHARE_TOKEN)
    expect(container.textContent).toContain('杭州慢游')
    expect(container.textContent).toContain('西湖')
    expect(container.textContent).not.toContain('private-owner-marker')
    expect(container.textContent).not.toContain('private-note-marker')
    expect(window.location.hash).toBe('')
  })

  it('缺少令牌时仍可到达通用拒绝页，但不请求 API 或泄露行程', async () => {
    const container = mount(`/travel/share/${SHARE_ID}`)
    await settle()

    expect(routeMocks.tryRefreshOnce).not.toHaveBeenCalled()
    expect(assignSpy).not.toHaveBeenCalled()
    expect(routeMocks.fetchPublicShare).not.toHaveBeenCalled()
    expect(container.textContent).toContain('无效、已撤销或已过期')
    expect(container.textContent).not.toContain('杭州慢游')
    expect(container.textContent).not.toContain('西湖')
  })

  it('服务端拒绝错误或失效令牌时不泄露固定快照', async () => {
    routeMocks.fetchPublicShare.mockRejectedValue(new ApiError('share unavailable', 404))
    const container = mount(`/travel/share/${SHARE_ID}`, 'share', 'wrong-token')
    await settle()

    expect(routeMocks.tryRefreshOnce).not.toHaveBeenCalled()
    expect(assignSpy).not.toHaveBeenCalled()
    expect(routeMocks.fetchPublicShare).toHaveBeenCalledWith(SHARE_ID, 'wrong-token')
    expect(container.textContent).toContain('无效、已撤销或已过期')
    expect(container.textContent).not.toContain('杭州慢游')
    expect(container.textContent).not.toContain('西湖')
  })

  it('同一守卫从公开分享客户端导航到私有行程时先完成登录检查', async () => {
    let finishRefresh!: (ok: boolean) => void
    const refreshPending = new Promise<boolean>((resolve) => { finishRefresh = resolve })
    routeMocks.tryRefreshOnce.mockReturnValue(refreshPending)
    const privateRender = vi.fn()
    const privateLoad = vi.fn()
    function PrivateTripLoader() {
      privateRender()
      useEffect(() => { privateLoad() }, [])
      return createElement('div', { id: 'private-trip' }, '私人行程内容')
    }

    const pathname = `/travel/share/${SHARE_ID}`
    const container = mount(pathname, 'share', SHARE_TOKEN)
    const { root } = mounted[mounted.length - 1]
    await settle()
    expect(container.textContent).toContain('杭州慢游')

    const privatePath = `/travel/itineraries/${SHARE_ID}`
    routeMocks.pathname = privatePath
    window.history.replaceState(window.history.state, '', privatePath)
    act(() => root.render(createElement(AuthGate, null, createElement(PrivateTripLoader))))

    expect(routeMocks.tryRefreshOnce).toHaveBeenCalledTimes(1)
    expect(container.querySelector('#private-trip')).toBeNull()
    expect(privateRender).not.toHaveBeenCalled()
    expect(privateLoad).not.toHaveBeenCalled()

    await act(async () => { finishRefresh(false); await refreshPending })
    await settle()
    expect(container.querySelector('#private-trip')).toBeNull()
    expect(privateRender).not.toHaveBeenCalled()
    expect(privateLoad).not.toHaveBeenCalled()
    expect(assignSpy).toHaveBeenCalledWith('/')
  })

  it('同一守卫从公开分享导航到私有行程时接受当前有效登录会话', async () => {
    const pathname = `/travel/share/${SHARE_ID}`
    const container = mount(pathname, 'share', SHARE_TOKEN)
    const { root } = mounted[mounted.length - 1]
    await settle()

    const privateLoad = vi.fn()
    function PrivateTripLoader() {
      useEffect(() => { privateLoad() }, [])
      return createElement('div', { id: 'private-trip' }, '私人行程内容')
    }

    routeMocks.getAccessToken.mockReturnValue('current-session-token')
    const privatePath = `/travel/itineraries/${SHARE_ID}`
    routeMocks.pathname = privatePath
    window.history.replaceState(window.history.state, '', privatePath)
    act(() => root.render(createElement(AuthGate, null, createElement(PrivateTripLoader))))

    expect(container.querySelector('#private-trip')).not.toBeNull()
    expect(privateLoad).toHaveBeenCalledTimes(1)
    expect(routeMocks.tryRefreshOnce).not.toHaveBeenCalled()
    expect(assignSpy).not.toHaveBeenCalled()
  })

  it.each([
    '/travel/share',
    `/travel/itineraries/${SHARE_ID}`,
    `/travel/share/${SHARE_ID}/nested`,
  ])('%s 仍需要登录，不能被分享页例外放行', async (pathname) => {
    const container = mount(pathname, 'private')
    await settle()

    expect(container.querySelector('#private-trip')).toBeNull()
    expect(routeMocks.tryRefreshOnce).toHaveBeenCalledTimes(1)
    expect(assignSpy).toHaveBeenCalledWith('/')
    expect(routeMocks.fetchPublicShare).not.toHaveBeenCalled()
  })
})
