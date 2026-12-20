import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, beforeAll, expect, it, vi } from 'vitest'
import { ApiError, request } from '@/api/client'
import TicketsAdminPage from './TicketsAdminPage'

vi.mock('@/api/client', async (importOriginal) => ({
  ...await importOriginal<typeof import('@/api/client')>(),
  request: vi.fn(),
}))

const container = document.createElement('div')
let root: ReturnType<typeof createRoot> | undefined

beforeAll(() => {
  (globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true
})

afterEach(() => {
  act(() => root?.unmount())
  container.remove()
  vi.clearAllMocks()
})

async function mount() {
  document.body.appendChild(container)
  root = createRoot(container)
  await act(async () => { root?.render(<TicketsAdminPage />) })
  return container
}

async function clickButton(label: string) {
  const button = Array.from(container.querySelectorAll('button'))
    .find((item) => item.textContent?.trim().startsWith(label))
  expect(button).toBeDefined()
  await act(async () => { button?.click() })
}

it('普通坐席直达工单页被拒时只看到权限说明，不显示筛选和工单操作', async () => {
  vi.mocked(request).mockRejectedValueOnce(new ApiError('forbidden', 403))

  await mount()

  expect(container.textContent).toContain('无权管理工单')
  expect(container.textContent).toContain('工作台或会话管理')
  expect(container.querySelector('[aria-label="状态筛选"]')).toBeNull()
  expect(container.querySelector('[aria-label="类型筛选"]')).toBeNull()
  expect(container.textContent).not.toContain('点击左侧工单')
})

it('工单流转返回 409 后刷新最新状态并隐藏过期操作按钮', async () => {
  const ticket = {
    ticket_id: 'test-ticket', type: 'handoff', status: 'open', source: 'synthetic',
    conversation_id: 'test-conversation', user_id: 'test-user', priority: 'normal',
    title: '合成工单', description: null, resolution: null,
    created_at: '2026-12-06T09:00:00Z', updated_at: '2026-12-06T09:00:00Z',
  }
  let status = 'open'
  vi.mocked(request).mockImplementation(async (path, options) => {
    if (path.startsWith('/api/cs/tickets/admin/list?')) {
      return { items: [{ ...ticket, status }] }
    }
    if (path === '/api/cs/tickets/admin/test-ticket') {
      status = 'closed'
      throw new ApiError('工单状态已变化', 409)
    }
    throw new Error(`意外请求 ${path}`)
  })

  await mount()
  await clickButton('合成工单')
  await clickButton('受理')

  expect(request).toHaveBeenCalledTimes(3)
  expect(container.textContent).toContain('工单状态已变化，正在刷新最新状态')
  expect(container.textContent).toContain('已关闭')
  expect(Array.from(container.querySelectorAll('button')).some((button) => button.textContent?.trim() === '受理')).toBe(false)
  expect(Array.from(container.querySelectorAll('button')).some((button) => button.textContent?.trim() === '关闭')).toBe(false)
})

it('加载失败不会误显示成权限不足', async () => {
  vi.mocked(request).mockRejectedValueOnce(new Error('local network unavailable'))

  await mount()

  expect(container.textContent).toContain('工单暂时加载失败')
  expect(container.textContent).not.toContain('无权管理工单')
  expect(container.querySelector('button')?.textContent).toBe('重试')
})
