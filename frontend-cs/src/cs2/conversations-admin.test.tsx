import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, beforeAll, expect, it, vi } from 'vitest'
import { ApiError, request } from '@/api/client'
import ConversationsAdminPage from './ConversationsAdminPage'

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

it('等待队列中的会话可定向重派，并显示服务端拒绝原因', async () => {
  const conversation = {
    conversation_id: 'test-conversation', user_id: 'test-user',
    summary: '派单验收', conversation_status: 'open', handling_mode: 'waiting_human',
    handoff_id: 'test-handoff', messages: [],
  }
  const reassign = vi.fn()
    .mockRejectedValueOnce(new ApiError('目标坐席已达到同时接单上限', 409))
    .mockResolvedValueOnce({ handoff_state: 'agent_offered' })
  vi.mocked(request).mockImplementation(async (path, options) => {
    if (path === '/api/cs/agents/me/status') return { cs_role: 'supervisor' }
    if (path.startsWith('/api/cs/conversations?')) return { items: [conversation] }
    if (path === '/api/cs/conversations/test-conversation') return conversation
    if (path === '/api/cs/agents') return { agents: [{
      agent_id: 'test-agent', display_name: '验收坐席', skill: 'general',
      status: 'online', accepting: true, transferable: true,
    }] }
    if (path === '/api/cs/handoffs/test-handoff/reassign') return reassign(options)
    throw new Error(`意外请求 ${path}`)
  })

  document.body.appendChild(container)
  root = createRoot(container)
  await act(async () => { root?.render(<ConversationsAdminPage />) })
  const click = async (label: string) => {
    const button = Array.from(container.querySelectorAll('button'))
      .find((item) => item.textContent?.trim().startsWith(label))
    expect(button).toBeDefined()
    await act(async () => { button?.click() })
  }
  await click('派单验收')
  await click('重派')
  const dialog = container.querySelector('[role="dialog"]')!
  const reason = dialog.querySelector('textarea')!
  const setValue = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!
  await act(async () => {
    dialog.querySelector('input')?.click()
    setValue.call(reason, '专用会话验收')
    reason.dispatchEvent(new Event('input', { bubbles: true }))
  })
  await click('发起重派')
  expect(reassign).toHaveBeenCalledWith(expect.objectContaining({
    method: 'POST',
    body: JSON.stringify({ target_agent_id: 'test-agent', reason: '专用会话验收' }),
  }))
  expect(dialog.textContent).toContain('目标坐席已达到同时接单上限')
  await click('发起重派')
  expect(container.querySelector('[role="dialog"]')).toBeNull()
  expect(container.textContent).toContain('已向指定坐席发出接单邀请')
})

it('普通坐席不能看到主管专属的重派和退回队列操作', async () => {
  const conversation = {
    conversation_id: 'test-conversation', user_id: 'test-user',
    summary: '坐席权限验收', conversation_status: 'open', handling_mode: 'human_active',
    handoff_id: 'test-handoff', messages: [],
  }
  vi.mocked(request).mockImplementation(async (path) => {
    if (path === '/api/cs/agents/me/status') return { cs_role: 'agent' }
    if (path.startsWith('/api/cs/conversations?')) return { items: [conversation] }
    if (path === '/api/cs/conversations/test-conversation') return conversation
    throw new Error(`意外请求 ${path}`)
  })

  document.body.appendChild(container)
  root = createRoot(container)
  await act(async () => { root?.render(<ConversationsAdminPage />) })
  const conversationButton = Array.from(container.querySelectorAll('button'))
    .find((item) => item.textContent?.includes('坐席权限验收'))
  await act(async () => { conversationButton?.click() })

  expect(Array.from(container.querySelectorAll('button')).map((button) => button.textContent?.trim()))
    .not.toContain('重派')
  expect(Array.from(container.querySelectorAll('button')).map((button) => button.textContent?.trim()))
    .not.toContain('退回队列')
})

it('主管会话详情显示最近 Trace 的入口和数量', async () => {
  const conversation = {
    conversation_id: 'trace-conversation', user_id: 'synthetic-user',
    summary: 'Trace 展示验收', conversation_status: 'open', handling_mode: 'human_active',
    handoff_id: 'trace-handoff', messages: [], trace_count: 3,
    last_trace_id: 'synthetic-trace-123',
  }
  vi.mocked(request).mockImplementation(async (path) => {
    if (path === '/api/cs/agents/me/status') return { cs_role: 'supervisor' }
    if (path.startsWith('/api/cs/conversations?')) return { items: [conversation] }
    if (path === '/api/cs/conversations/trace-conversation') return conversation
    throw new Error(`意外请求 ${path}`)
  })

  document.body.appendChild(container)
  root = createRoot(container)
  await act(async () => { root?.render(<ConversationsAdminPage />) })
  const row = Array.from(container.querySelectorAll('button'))
    .find((button) => button.textContent?.includes('Trace 展示验收'))
  await act(async () => { row?.click() })

  const traceLink = container.querySelector<HTMLAnchorElement>(
    'a[href="/observability/traces/synthetic-trace-123"]',
  )
  expect(traceLink?.textContent).toContain('打开最近 Trace（3 条）')
})
