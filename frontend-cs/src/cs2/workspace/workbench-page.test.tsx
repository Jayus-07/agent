// cs-workstation-v2 P1：坐席工作台交互（队列/认领/消息渲染/发送/关闭 + WS 断连降级提示）。
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import type { IdempotencyOperationStatus } from './api'

const api = vi.hoisted(() => {
  // mock 消息 DTO：显式标注（含 M2 attachments），避免 mockResolvedValueOnce
  // 按 vi.fn 初始实现的窄字面量推断报多余属性（CI TS2353）
  type WorkbenchMsgDTO = {
    message_id: string
    sender_type: string
    content: string
    content_type: string
    attachments?: Array<Record<string, unknown>> | null
    created_at: string
  }
  return {
  getHandoffQueue: vi.fn(async (_states?: string, mine?: boolean) => {
    // 按参数分流：mine=true → 本人 human_active 队列（默认空，不影响
    // 既有用例）；无参 → 可认领队列（waiting_human）。
    if (mine) return { items: [], total: 0 }
    return {
      items: [
        {
          conversation_id: 'conv-q1', user_id: 'user-abc12345', handoff_state: 'waiting_human',
          handoff_id: 'h1', trigger_type: 'manual', trigger_reason: null,
          updated_at: new Date(Date.now() - 84_000).toISOString(), last_message_preview: '我要退款',
        },
      ],
      total: 1,
    }
  }),
  getConversationDetail: vi.fn(async () => ({
    conversation_id: 'conv-q1', user_id: 'user-abc12345', conversation_status: 'active',
    handling_mode: 'agent', priority: 'medium', channel: 'web', summary: '退款咨询',
    context_summary: '用户咨询 DEMO-1012 退款', trace_count: 2, last_trace_id: 'tr-1',
    created_at: '2026-10-31T10:00:00Z', last_activity_at: '2026-10-31T10:05:00Z',
    messages: [],
  })),
  getHandoffMessages: vi.fn(
    async (): Promise<{
      conversation_id: string
      handoff_state: string
      last_id: number
      messages: WorkbenchMsgDTO[]
      agent_typing: boolean
      handoff_meta: null
    }> => ({
    conversation_id: 'conv-q1', handoff_state: 'waiting_human', last_id: 3,
    messages: [
      { message_id: '2', sender_type: 'user', content: '我要退款', content_type: 'text', created_at: '2026-10-31T10:01:00Z' },
      { message_id: '3', sender_type: 'assistant', content: '好的，请说明订单号', content_type: 'text', created_at: '2026-10-31T10:01:05Z' },
    ],
    agent_typing: false, handoff_meta: null,
    }),
  ),
  getConversationEvents: vi.fn(async (): Promise<{
    conversation_id: string
    after_seq: number
    events: Array<{ type: string; seq: number; payload: Record<string, unknown> }>
  }> => ({ conversation_id: 'conv-q1', after_seq: 0, events: [] })),
  claimConversation: vi.fn(async () => ({ conversation_id: 'conv-q1', handoff_state: 'human_active', agent_id: 'a1', already_claimed: false })),
  closeConversation: vi.fn(async () => ({ conversation_id: 'conv-q1', handoff_state: 'closed', closed_by: 'a1' })),
  sendAgentMessage: vi.fn(async (_cid: string, content: string, _key: string) => ({
    message_id: '9', sender_type: 'human_agent', content, created_at: '2026-10-31T10:06:00Z',
  })),
  getAgentReplyOperationStatus: vi.fn(async (): Promise<IdempotencyOperationStatus> => ({
    client_key: 'scoped-key-synthetic',
    operation: 'cs_agent_message_send',
    status: 'succeeded',
    attempt: 1,
    error_code: null,
    has_result: true,
  })),
  issueWsTicket: vi.fn(async () => ({ ticket: 't', ws_path: '/ws/cs/agent', ttl: 60 })),
  getPendingProposal: vi.fn(async () => null),
  getConversationCustomerContext: vi.fn(async () => ({
    customer: { display_name: '演示用户' }, orders: [], balance: null,
  })),
  // P3 新导出（顶栏状态/通知与 offer 接单条依赖）
  getMyStatus: vi.fn(async () => ({
    agent_id: 'a1', status: 'online', accepting: true, presence_online: true,
  })),
  updateMyStatus: vi.fn(async (status: string) => ({
    agent_id: 'a1', status, accepting: true, presence_online: true,
  })),
  listMyOffers: vi.fn(async (): Promise<Array<{
    handoff_id: string
    conversation_id: string
    user_id: string
    handoff_state: string
    assignment_version: number
    attempt_count: number
    offer_expires_at?: string
  }>> => []),
  acceptOffer: vi.fn(async () => ({ conversation_id: 'conv-q1', handoff_state: 'human_active' })),
  declineOffer: vi.fn(async () => ({ conversation_id: 'conv-q1', handoff_state: 'waiting_human' })),
  transferConversation: vi.fn(async () => ({
    conversation_id: 'conv-q1', handoff_state: 'agent_offered',
    from_agent_id: 'a1', to_agent_id: 'a2',
  })),
  // P4 新导出（快捷回复面板 / AI 助手存为话术依赖）
  listCanned: vi.fn(async () => [
    { id: 1, scope: 'personal', owner_agent_id: 'a1', title: '开场问候', content: '您好，很高兴为您服务', category: '通用', enabled: true, updated_at: null },
    { id: 2, scope: 'team', owner_agent_id: null, title: '退款时效', content: '退款 1-3 个工作日到账', category: '售后', enabled: true, updated_at: null },
    { id: 3, scope: 'personal', owner_agent_id: 'a1', title: '停用话术', content: '旧内容', category: '通用', enabled: false, updated_at: null },
  ]),
  createCanned: vi.fn(async (body: { title: string }) => ({
    id: 9, scope: 'personal', title: body.title, content: 'x', category: 'AI', enabled: true,
  })),
  updateCanned: vi.fn(async () => ({ id: 1, scope: 'personal', title: 't', content: 'c', category: '通用', enabled: true })),
  deleteCanned: vi.fn(async () => undefined),
  }
})

vi.mock('./api', () => api)
const socket = vi.hoisted(() => ({
  onEvent: undefined as ((event: {
    type: string
    seq: number | null
    eventId?: string
    payload: Record<string, unknown>
  }) => void) | undefined,
  onReconnect: undefined as (() => void) | undefined,
  connected: true,
}))
vi.mock('./useAgentSocket', () => ({
  useAgentSocket: (
    onEvent: typeof socket.onEvent,
    options?: { onReconnect?: () => void },
  ) => {
    socket.onEvent = onEvent
    socket.onReconnect = options?.onReconnect
    return { connected: socket.connected, lastSeq: 0 }
  },
}))

import WorkbenchPage from './WorkbenchPage'

beforeAll(() => {
  (globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true
})

let mounted: { container: HTMLElement; root: Root } | null = null

afterEach(() => {
  if (mounted) {
    act(() => mounted?.root.unmount())
    mounted.container.remove()
    mounted = null
  }
  socket.connected = true
  socket.onEvent = undefined
  socket.onReconnect = undefined
  api.listMyOffers.mockImplementation(async () => [])
  window.sessionStorage.clear()
  vi.useRealTimers()
  vi.clearAllMocks()
})

async function mount() {
  const container = document.createElement('div')
  document.body.appendChild(container)
  const root = createRoot(container)
  await act(async () => {
    root.render(<WorkbenchPage />)
  })
  mounted = { container, root }
  return container
}

describe('WorkbenchPage（/cs2/workspace）', () => {
  it('连接时推送即刷新队列和 offer，五秒后没有名单轮询', async () => {
    vi.useFakeTimers()
    await mount()
    api.getHandoffQueue.mockClear()
    api.listMyOffers.mockClear()

    await act(async () => {
      socket.onEvent?.({ type: 'conversation.waiting', seq: 1, payload: {} })
      socket.onEvent?.({ type: 'conversation.offered', seq: 2, payload: {} })
    })
    expect(api.getHandoffQueue).toHaveBeenCalledWith()
    expect(api.listMyOffers).toHaveBeenCalledTimes(1)

    api.getHandoffQueue.mockClear()
    api.listMyOffers.mockClear()
    await act(async () => vi.advanceTimersByTimeAsync(5_000))
    expect(api.getHandoffQueue).not.toHaveBeenCalled()
    expect(api.listMyOffers).not.toHaveBeenCalled()
  })

  it('断线时用轮询补齐队列和 offer', async () => {
    vi.useFakeTimers()
    socket.connected = false
    await mount()
    api.getHandoffQueue.mockClear()
    api.listMyOffers.mockClear()
    await act(async () => vi.advanceTimersByTimeAsync(5_000))
    expect(api.getHandoffQueue).toHaveBeenCalledWith()
    expect(api.listMyOffers).toHaveBeenCalledTimes(1)
  })

  it('C05：重连后恢复同一会话消息，并收到主管重派的定向邀请', async () => {
    vi.useFakeTimers()
    const c = await mount()
    const queueTab = Array.from(c.querySelectorAll('[role="tab"]')).find(
      (button) => button.textContent?.includes('待接入'),
    )
    await act(async () => queueTab?.dispatchEvent(new MouseEvent('click', { bubbles: true })))
    const claim = Array.from(c.querySelectorAll('button')).find(
      (button) => button.textContent === '认领',
    )
    await act(async () => claim?.click())
    await act(async () => {})
    expect(c.textContent).toContain('好的，请说明订单号')

    api.getConversationEvents.mockResolvedValueOnce({
      conversation_id: 'conv-q1',
      after_seq: 0,
      events: [{
        type: 'message.created',
        seq: 18,
        payload: {
          message: {
            message_id: '18',
            sender_type: 'user',
            content: 'CS_C05_SYNTHETIC_AFTER_RECONNECT',
            content_type: 'text',
            created_at: '2026-12-07T00:00:18.000Z',
          },
        },
      }],
    })
    let targetOfferAvailable = false
    const offer = {
      handoff_id: 'handoff-c05-synthetic',
      conversation_id: 'conv-q1',
      user_id: 'user-c05-synthetic',
      handoff_state: 'agent_offered',
      assignment_version: 7,
      attempt_count: 2,
      offer_expires_at: new Date(Date.now() + 30_000).toISOString(),
    }
    api.listMyOffers.mockImplementation(async () => targetOfferAvailable ? [offer] : [])

    socket.connected = false
    await act(async () => mounted?.root.render(<WorkbenchPage />))
    targetOfferAvailable = true
    socket.connected = true
    await act(async () => {
      mounted?.root.render(<WorkbenchPage />)
      socket.onReconnect?.()
    })
    await act(async () => {})
    expect(api.getConversationEvents).toHaveBeenCalledWith('conv-q1', 0)
    expect(c.textContent).toContain('CS_C05_SYNTHETIC_AFTER_RECONNECT')

    await act(async () => {
      socket.onEvent?.({
        type: 'conversation.reassigned',
        seq: 19,
        payload: {
          conversation_id: 'conv-q1',
          reassigned_by: 'supervisor-synthetic',
          to_agent_id: 'agent-current-synthetic',
        },
      })
      socket.onEvent?.({
        type: 'conversation.offered',
        seq: 20,
        payload: {
          conversation_id: 'conv-q1',
          handoff_id: 'handoff-c05-synthetic',
          assignment_version: 7,
        },
      })
    })
    await act(async () => {})
    expect(c.textContent).toContain('新接入邀请')
    expect(c.textContent).toContain('conv-q1')
    const accept = Array.from(c.querySelectorAll('button')).find(
      (button) => button.textContent === '接单',
    )
    expect(accept).toBeDefined()
    await act(async () => accept?.click())
    await act(async () => {})
    expect(api.acceptOffer).toHaveBeenCalledWith('handoff-c05-synthetic', 7)
    expect(api.getConversationDetail).toHaveBeenCalledWith('conv-q1')
    expect(api.getHandoffMessages).toHaveBeenCalledWith('conv-q1', 0)
    expect(c.textContent).toContain('好的，请说明订单号')
  })

  it('队列 Tab 展示待接入项与认领按钮', async () => {
    const c = await mount()
    const queueTab = Array.from(c.querySelectorAll('[role="tab"]')).find((b) => b.textContent?.includes('待接入'))
    await act(async () => {
      queueTab?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    expect(c.textContent).toContain('用户 user-abc')
    expect(c.textContent).toContain('我要退款')
    const claim = Array.from(c.querySelectorAll('button')).find((b) => b.textContent === '认领')
    expect(claim).toBeDefined()
  })

  it('没有定向邀请时，待接入队列的等待时间继续走动', async () => {
    vi.useFakeTimers()
    const c = await mount()
    const queueTab = Array.from(c.querySelectorAll('[role="tab"]')).find(
      (button) => button.textContent?.includes('待接入'),
    )
    await act(async () => queueTab?.dispatchEvent(new MouseEvent('click', { bubbles: true })))
    expect(c.textContent).toContain('等待 01:24')
    await act(async () => vi.advanceTimersByTimeAsync(1_000))
    expect(c.textContent).toContain('等待 01:25')
  })

  it('整页刷新后「我的会话」从服务端恢复（mine=true）', async () => {
    // 刷新丢失修复（2026-11-22）：refreshQueue 双拉，mine 队列来自服务端
    api.getHandoffQueue.mockImplementation(async (_states?: string, mine?: boolean) => {
      if (mine) {
        return {
          items: [
            {
              conversation_id: 'conv-m9', user_id: 'user-mine12345', handoff_state: 'human_active',
              handoff_id: 'h9', trigger_type: 'manual', trigger_reason: null,
              updated_at: new Date(Date.now() - 42_000).toISOString(), last_message_preview: '进行中咨询',
            },
          ],
          total: 1,
        }
      }
      return {
        items: [
          {
            conversation_id: 'conv-q1', user_id: 'user-abc12345', handoff_state: 'waiting_human',
            handoff_id: 'h1', trigger_type: 'manual', trigger_reason: null,
            updated_at: new Date(Date.now() - 84_000).toISOString(), last_message_preview: '我要退款',
          },
        ],
        total: 1,
      }
    })
    const c = await mount()
    // 默认 tab = mine：服务端恢复的条目可见（title 取 user_id 前 8 位）
    expect(c.textContent).toContain('用户 user-min')
    expect(c.textContent).toContain('进行中咨询')
    // 待接入 tab 仍只有可认领项，human_active 不混入
    const queueTab = Array.from(c.querySelectorAll('[role="tab"]')).find((b) => b.textContent?.includes('待接入'))
    await act(async () => {
      queueTab?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    expect(c.textContent).toContain('用户 user-abc')
    expect(c.textContent).not.toContain('用户 user-mine')
  })

  it('card+order_ref 消息渲染为订单卡（坐席端可见订单号）', async () => {
    api.getHandoffMessages.mockResolvedValueOnce({
      conversation_id: 'conv-q1', handoff_state: 'human_active', last_id: 4,
      messages: [
        {
          message_id: '4', sender_type: 'user', content_type: 'card',
          content: '【订单咨询】订单号 MO-AAA111｜蓝牙降噪耳机 Pro｜¥299.00｜已发货',
          attachments: [{ type: 'order_ref', order_no: 'MO-AAA111' }],
          created_at: '2026-10-31T10:02:00Z',
        },
      ],
      agent_typing: false, handoff_meta: null,
    })
    const c = await mount()
    const queueTab = Array.from(c.querySelectorAll('[role="tab"]')).find((b) => b.textContent?.includes('待接入'))
    await act(async () => {
      queueTab?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    const claim = Array.from(c.querySelectorAll('button')).find((b) => b.textContent === '认领')
    await act(async () => {
      claim?.click()
    })
    await act(async () => {})
    expect(c.textContent).toContain('订单 MO-AAA111')
    expect(c.textContent).toContain('订单卡')
    expect(c.textContent).toContain('【订单咨询】订单号 MO-AAA111')
  })

  it('认领后进入我的会话并加载消息流', async () => {
    const c = await mount()
    const queueTab = Array.from(c.querySelectorAll('[role="tab"]')).find((b) => b.textContent?.includes('待接入'))
    await act(async () => {
      queueTab?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    const claim = Array.from(c.querySelectorAll('button')).find((b) => b.textContent === '认领')
    await act(async () => {
      claim?.click()
    })
    await act(async () => {})
    expect(api.claimConversation).toHaveBeenCalledWith('conv-q1')
    expect(c.textContent).toContain('好的，请说明订单号')
    expect(c.textContent).toContain('退款咨询')
    expect(c.textContent).toContain('AI 阶段摘要')
    expect(c.textContent).toContain('用户咨询 DEMO-1012 退款')
  })

  it('收到与当前会话匹配的合成消息事件后展示消息，重复事件不重复显示', async () => {
    const c = await mount()
    const queueTab = Array.from(c.querySelectorAll('[role="tab"]')).find(
      (button) => button.textContent?.includes('待接入'),
    )
    await act(async () => queueTab?.dispatchEvent(new MouseEvent('click', { bubbles: true })))
    const claim = Array.from(c.querySelectorAll('button')).find((button) => button.textContent === '认领')
    await act(async () => claim?.click())
    await act(async () => {})

    const event = {
      type: 'message.created',
      seq: 17,
      eventId: 'event-synthetic-17',
      payload: {
        conversation_id: 'conv-q1',
        message: {
          message_id: '17',
          sender_type: 'user',
          content: 'CS_E2E_SYNTHETIC_MESSAGE',
          content_type: 'text',
          trace_id: null,
          created_at: '2026-12-07T00:00:17.000Z',
        },
      },
    }
    await act(async () => socket.onEvent?.(event))
    await act(async () => socket.onEvent?.(event))

    expect(c.textContent).toContain('CS_E2E_SYNTHETIC_MESSAGE')
    expect(c.textContent?.split('CS_E2E_SYNTHETIC_MESSAGE').length).toBe(2)
  })

  it('发送回复调用 agent-messages 且消息立即上屏', async () => {
    const c = await mount()
    const queueTab = Array.from(c.querySelectorAll('[role="tab"]')).find((b) => b.textContent?.includes('待接入'))
    await act(async () => {
      queueTab?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    const claim = Array.from(c.querySelectorAll('button')).find((b) => b.textContent === '认领')
    await act(async () => {
      claim?.click()
    })
    await act(async () => {})
    const textarea = c.querySelector('textarea[aria-label="回复输入框"]') as HTMLTextAreaElement
    const setValue = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!
    await act(async () => {
      setValue.call(textarea, '您好，已收到您的退款诉求')
      textarea.dispatchEvent(new Event('input', { bubbles: true }))
    })
    const send = Array.from(c.querySelectorAll('button')).find((b) => b.textContent === '发送')
    await act(async () => {
      send?.click()
    })
    expect(api.sendAgentMessage).toHaveBeenCalledWith(
      'conv-q1', '您好，已收到您的退款诉求', expect.any(String),
    )
    expect(c.textContent).toContain('坐席 · 我')
  })

  it('回复未收到响应时用同一操作键重试，成功后同文案新发送使用新键', async () => {
    api.sendAgentMessage
      .mockRejectedValueOnce(new Error('合成网络断开'))
      .mockResolvedValueOnce({
        message_id: 'reply-retried', sender_type: 'human_agent',
        content: '相同的合成回复', created_at: '2026-12-08T00:00:00.000Z',
      })
      .mockResolvedValueOnce({
        message_id: 'reply-new-send', sender_type: 'human_agent',
        content: '相同的合成回复', created_at: '2026-12-08T00:00:01.000Z',
      })

    const c = await mount()
    const queueTab = Array.from(c.querySelectorAll('[role="tab"]')).find(
      (button) => button.textContent?.includes('待接入'),
    )
    await act(async () => queueTab?.dispatchEvent(new MouseEvent('click', { bubbles: true })))
    const claim = Array.from(c.querySelectorAll('button')).find(
      (button) => button.textContent === '认领',
    )
    await act(async () => claim?.click())
    await act(async () => {})

    const textarea = c.querySelector('textarea[aria-label="回复输入框"]') as HTMLTextAreaElement
    const setValue = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!
    await act(async () => {
      setValue.call(textarea, '相同的合成回复')
      textarea.dispatchEvent(new Event('input', { bubbles: true }))
    })
    const firstSend = Array.from(c.querySelectorAll('button')).find(
      (button) => button.textContent === '发送',
    )
    await act(async () => firstSend?.click())
    await act(async () => {})

    expect(textarea.value).toBe('相同的合成回复')
    expect(c.textContent).toContain('重试发送')
    const retry = Array.from(c.querySelectorAll('button')).find(
      (button) => button.textContent === '重试发送',
    )
    await act(async () => retry?.click())
    await act(async () => {})

    const firstKey = api.sendAgentMessage.mock.calls[0]?.[2]
    const retryKey = api.sendAgentMessage.mock.calls[1]?.[2]
    expect(firstKey).toBeTruthy()
    expect(retryKey).toBe(firstKey)
    expect(c.textContent).toContain('坐席 · 我')

    await act(async () => {
      setValue.call(textarea, '相同的合成回复')
      textarea.dispatchEvent(new Event('input', { bubbles: true }))
    })
    const intentionalNewSend = Array.from(c.querySelectorAll('button')).find(
      (button) => button.textContent === '发送',
    )
    await act(async () => intentionalNewSend?.click())
    await act(async () => {})

    expect(api.sendAgentMessage).toHaveBeenCalledTimes(3)
    expect(api.sendAgentMessage.mock.calls[2]?.[2]).not.toBe(firstKey)
  })

  it('C06：状态查询暂不可用只锁住原会话，其他会话仍能正常回复', async () => {
    const recovery = await import('./reply-recovery')
    expect(recovery.savePendingReplyRecovery({
      conversationId: 'conv-q1',
      idempotencyKey: 'op-unknown-synthetic',
    })).toBe(true)
    api.getAgentReplyOperationStatus.mockRejectedValueOnce(
      new Error('合成 503：状态查询暂不可用'),
    )
    const queueImplementation = async (_states?: string, mine?: boolean) => {
      if (mine) return { items: [], total: 0 }
      const item = (conversationId: string, userId: string) => ({
        conversation_id: conversationId,
        user_id: userId,
        handoff_state: 'waiting_human',
        handoff_id: `handoff-${conversationId}`,
        trigger_type: 'manual',
        trigger_reason: null,
        updated_at: new Date().toISOString(),
        last_message_preview: '合成咨询',
      })
      return {
        items: [item('conv-q1', 'user-q1-synthetic'), item('conv-q2', 'user-q2-synthetic')],
        total: 2,
      }
    }
    api.getHandoffQueue
      .mockImplementationOnce(queueImplementation)
      .mockImplementationOnce(queueImplementation)
      .mockImplementationOnce(queueImplementation)
      .mockImplementationOnce(queueImplementation)
    const messages = {
      conversation_id: 'conv-q2',
      handoff_state: 'human_active',
      last_id: 0,
      messages: [],
      agent_typing: false,
      handoff_meta: null,
    }
    api.getHandoffMessages
      .mockResolvedValueOnce(messages)
      .mockResolvedValueOnce(messages)

    const c = await mount()
    await act(async () => {})

    const queueTab = Array.from(c.querySelectorAll<HTMLElement>('[role="tab"]')).find(
      (button) => button.textContent?.includes('待接入'),
    )
    await act(async () => queueTab?.click())
    const firstClaim = Array.from(c.querySelectorAll('button')).find(
      (button) => button.textContent === '认领',
    )
    await act(async () => firstClaim?.click())
    await act(async () => {})
    expect((c.querySelector('textarea[aria-label="回复输入框"]') as HTMLTextAreaElement).disabled)
      .toBe(true)

    const queueTabAgain = Array.from(c.querySelectorAll<HTMLElement>('[role="tab"]')).find(
      (button) => button.textContent?.includes('待接入'),
    )
    await act(async () => queueTabAgain?.click())
    const remainingClaim = Array.from(c.querySelectorAll('button')).find(
      (button) => button.textContent === '认领',
    )
    await act(async () => remainingClaim?.click())
    await act(async () => {})

    const textarea = c.querySelector('textarea[aria-label="回复输入框"]') as HTMLTextAreaElement
    expect(api.getConversationDetail).toHaveBeenCalledWith('conv-q2')
    expect(textarea.disabled).toBe(false)
    const setValue = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!
    await act(async () => {
      setValue.call(textarea, '另一会话的合成回复')
      textarea.dispatchEvent(new Event('input', { bubbles: true }))
    })
    const send = Array.from(c.querySelectorAll('button')).find(
      (button) => button.textContent === '发送',
    )
    await act(async () => send?.click())
    await act(async () => {})

    expect(api.sendAgentMessage).toHaveBeenCalledWith(
      'conv-q2', '另一会话的合成回复', expect.any(String),
    )
    expect(api.sendAgentMessage).toHaveBeenCalledTimes(1)
    expect(window.sessionStorage.getItem('cs2.pending-agent-reply-recovery.v1'))
      .toContain('conv-q1')
    expect(window.sessionStorage.getItem('cs2.pending-agent-reply-recovery.v1'))
      .toContain('op-unknown-synthetic')
  })

  it('C07：一条会话的回复请求未返回时，其他会话仍可继续处理', async () => {
    type AgentReply = {
      message_id: string
      sender_type: string
      content: string
      created_at: string
    }
    let resolveSlowReply: ((reply: AgentReply) => void) | undefined
    const queueImplementation = async (_states?: string, mine?: boolean) => {
      if (mine) return { items: [], total: 0 }
      const item = (conversationId: string, userId: string) => ({
        conversation_id: conversationId,
        user_id: userId,
        handoff_state: 'waiting_human',
        handoff_id: `handoff-${conversationId}`,
        trigger_type: 'manual',
        trigger_reason: null,
        updated_at: new Date().toISOString(),
        last_message_preview: '合成咨询',
      })
      return {
        items: [item('conv-q1', 'user-q1-synthetic'), item('conv-q2', 'user-q2-synthetic')],
        total: 2,
      }
    }
    api.getHandoffQueue
      .mockImplementationOnce(queueImplementation)
      .mockImplementationOnce(queueImplementation)
      .mockImplementationOnce(queueImplementation)
      .mockImplementationOnce(queueImplementation)
    const messages = {
      conversation_id: 'conv-q2',
      handoff_state: 'human_active',
      last_id: 0,
      messages: [],
      agent_typing: false,
      handoff_meta: null,
    }
    api.getHandoffMessages
      .mockResolvedValueOnce(messages)
      .mockResolvedValueOnce(messages)
    api.sendAgentMessage.mockImplementationOnce(
      (_conversationId: string, _content: string) => new Promise<AgentReply>((resolve) => {
        resolveSlowReply = resolve
      }),
    )
    api.sendAgentMessage.mockResolvedValueOnce({
      message_id: 'reply-q2-synthetic',
      sender_type: 'human_agent',
      content: 'q2 的合成回复',
      created_at: '2026-12-08T00:00:02.000Z',
    })

    const c = await mount()
    const queueTab = Array.from(c.querySelectorAll<HTMLElement>('[role="tab"]')).find(
      (button) => button.textContent?.includes('待接入'),
    )
    await act(async () => queueTab?.click())
    const firstClaim = Array.from(c.querySelectorAll('button')).find(
      (button) => button.textContent === '认领',
    )
    await act(async () => firstClaim?.click())
    await act(async () => {})

    let textarea = c.querySelector('textarea[aria-label="回复输入框"]') as HTMLTextAreaElement
    const setValue = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!
    await act(async () => {
      setValue.call(textarea, 'q1 的慢速合成回复')
      textarea.dispatchEvent(new Event('input', { bubbles: true }))
    })
    const firstSend = Array.from(c.querySelectorAll('button')).find(
      (button) => button.textContent === '发送',
    )
    await act(async () => firstSend?.click())
    await act(async () => {})
    expect(api.sendAgentMessage).toHaveBeenCalledTimes(1)
    expect(textarea.disabled).toBe(true)

    const queueTabAgain = Array.from(c.querySelectorAll<HTMLElement>('[role="tab"]')).find(
      (button) => button.textContent?.includes('待接入'),
    )
    await act(async () => queueTabAgain?.click())
    const remainingClaim = Array.from(c.querySelectorAll('button')).find(
      (button) => button.textContent === '认领',
    )
    await act(async () => remainingClaim?.click())
    await act(async () => {})

    textarea = c.querySelector('textarea[aria-label="回复输入框"]') as HTMLTextAreaElement
    expect(api.getConversationDetail).toHaveBeenCalledWith('conv-q2')
    expect(textarea.disabled).toBe(false)
    await act(async () => {
      setValue.call(textarea, 'q2 的合成回复')
      textarea.dispatchEvent(new Event('input', { bubbles: true }))
    })
    const secondSend = Array.from(c.querySelectorAll('button')).find(
      (button) => button.textContent === '发送',
    )
    await act(async () => secondSend?.click())
    await act(async () => {})
    expect(api.sendAgentMessage).toHaveBeenNthCalledWith(
      2, 'conv-q2', 'q2 的合成回复', expect.any(String),
    )

    await act(async () => {
      resolveSlowReply?.({
        message_id: 'reply-q1-synthetic',
        sender_type: 'human_agent',
        content: 'q1 的慢速合成回复',
        created_at: '2026-12-08T00:00:01.000Z',
      })
      await Promise.resolve()
    })
    expect(c.textContent).toContain('q2 的合成回复')
  })

  it('刷新后用持久操作标识确认已提交，并从会话历史显示回复，不再次发送', async () => {
    api.sendAgentMessage.mockRejectedValueOnce(new Error('合成响应丢失'))
    api.getAgentReplyOperationStatus.mockResolvedValueOnce({
      client_key: 'scoped-key-synthetic',
      operation: 'cs_agent_message_send',
      status: 'succeeded',
      attempt: 1,
      error_code: null,
      has_result: true,
    })

    const firstPage = await mount()
    const queueTab = Array.from(firstPage.querySelectorAll('[role="tab"]')).find(
      (button) => button.textContent?.includes('待接入'),
    )
    await act(async () => queueTab?.dispatchEvent(new MouseEvent('click', { bubbles: true })))
    const claim = Array.from(firstPage.querySelectorAll('button')).find(
      (button) => button.textContent === '认领',
    )
    await act(async () => claim?.click())
    await act(async () => {})

    const textarea = firstPage.querySelector('textarea[aria-label="回复输入框"]') as HTMLTextAreaElement
    const setValue = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!
    await act(async () => {
      setValue.call(textarea, 'CS_REFRESH_REPLY_BODY_NOT_PERSISTED')
      textarea.dispatchEvent(new Event('input', { bubbles: true }))
    })
    const send = Array.from(firstPage.querySelectorAll('button')).find(
      (button) => button.textContent === '发送',
    )
    await act(async () => send?.click())
    await act(async () => {})

    const operationKey = api.sendAgentMessage.mock.calls[0]?.[2]
    expect(operationKey).toBeTruthy()
    expect(window.sessionStorage.getItem('cs2.pending-agent-reply-recovery.v1'))
      .not.toContain('CS_REFRESH_REPLY_BODY_NOT_PERSISTED')

    act(() => mounted?.root.unmount())
    mounted?.container.remove()
    mounted = null

    const refreshedPage = await mount()
    await act(async () => {})
    expect(api.getAgentReplyOperationStatus).toHaveBeenCalledWith(
      'conv-q1', 'a1', operationKey,
    )
    expect(api.sendAgentMessage).toHaveBeenCalledTimes(1)
    expect(window.sessionStorage.getItem('cs2.pending-agent-reply-recovery.v1')).toBeNull()

    const notificationCenter = refreshedPage.querySelector(
      'button[aria-label^="通知中心"]',
    ) as HTMLButtonElement
    await act(async () => notificationCenter.click())
    const confirmedNotice = Array.from(refreshedPage.querySelectorAll('button')).find(
      (button) => button.textContent?.includes('上一条人工回复已确认提交'),
    )
    expect(confirmedNotice).toBeDefined()

    api.getHandoffMessages.mockResolvedValueOnce({
      conversation_id: 'conv-q1',
      handoff_state: 'human_active',
      last_id: 24,
      messages: [{
        message_id: '24',
        sender_type: 'human_agent',
        content: 'CS_REFRESH_COMMITTED_REPLY_VISIBLE_FROM_HISTORY',
        content_type: 'text',
        created_at: '2026-12-08T00:00:24.000Z',
      }],
      agent_typing: false,
      handoff_meta: null,
    })
    await act(async () => confirmedNotice?.click())
    await act(async () => {})
    expect(refreshedPage.textContent).toContain(
      'CS_REFRESH_COMMITTED_REPLY_VISIBLE_FROM_HISTORY',
    )
    expect(api.sendAgentMessage).toHaveBeenCalledTimes(1)
  })

  it('刷新后失败状态允许重新输入；未知状态保留门禁且只能重新查询', async () => {
    const recovery = await import('./reply-recovery')
    expect(recovery.savePendingReplyRecovery({
      conversationId: 'conv-q1',
      idempotencyKey: 'op-failed-synthetic',
    })).toBe(true)
    api.getAgentReplyOperationStatus.mockResolvedValueOnce({
      client_key: 'scoped-key-synthetic',
      operation: 'cs_agent_message_send',
      status: 'failed',
      attempt: 1,
      error_code: 'INTERNAL_ERROR',
      has_result: false,
    })

    const failedPage = await mount()
    await act(async () => {})
    expect(window.sessionStorage.getItem('cs2.pending-agent-reply-recovery.v1')).toBeNull()
    const failedBell = failedPage.querySelector('button[aria-label^="通知中心"]') as HTMLButtonElement
    await act(async () => failedBell.click())
    const failedNotice = Array.from(failedPage.querySelectorAll('button')).find(
      (button) => button.textContent?.includes('已确认未提交'),
    )
    expect(failedNotice).toBeDefined()
    await act(async () => failedNotice?.click())
    expect((failedPage.querySelector('textarea[aria-label="回复输入框"]') as HTMLTextAreaElement).disabled)
      .toBe(false)
    expect(api.sendAgentMessage).not.toHaveBeenCalled()

    act(() => mounted?.root.unmount())
    mounted?.container.remove()
    mounted = null
    window.sessionStorage.clear()
    expect(recovery.savePendingReplyRecovery({
      conversationId: 'conv-q1',
      idempotencyKey: 'op-unknown-synthetic',
    })).toBe(true)
    api.getAgentReplyOperationStatus.mockResolvedValueOnce({
      client_key: 'scoped-key-synthetic',
      operation: 'cs_agent_message_send',
      status: 'uncertain',
      attempt: 1,
      error_code: 'IDEMPOTENCY_UNCERTAIN',
      has_result: false,
    })
    api.getAgentReplyOperationStatus.mockRejectedValueOnce(new Error('synthetic 404'))

    const unknownPage = await mount()
    await act(async () => {})
    const unknownBell = unknownPage.querySelector('button[aria-label^="通知中心"]') as HTMLButtonElement
    await act(async () => unknownBell.click())
    const unknownNotice = Array.from(unknownPage.querySelectorAll('button')).find(
      (button) => button.textContent?.includes('状态仍无法确认'),
    )
    await act(async () => unknownNotice?.click())
    const recheck = Array.from(unknownPage.querySelectorAll('button')).find(
      (button) => button.textContent === '重新查询状态',
    )
    expect(recheck).toBeDefined()
    expect((unknownPage.querySelector('textarea[aria-label="回复输入框"]') as HTMLTextAreaElement).disabled)
      .toBe(true)
    const sendWhileUnknown = Array.from(unknownPage.querySelectorAll('button')).find(
      (button) => button.textContent === '发送',
    ) as HTMLButtonElement
    expect(sendWhileUnknown.disabled).toBe(true)
    await act(async () => recheck?.click())
    await act(async () => {})
    expect(api.sendAgentMessage).not.toHaveBeenCalled()
    expect(window.sessionStorage.getItem('cs2.pending-agent-reply-recovery.v1'))
      .toContain('op-unknown-synthetic')
  })

  it('关闭会话后输入区禁用', async () => {
    const c = await mount()
    const queueTab = Array.from(c.querySelectorAll('[role="tab"]')).find((b) => b.textContent?.includes('待接入'))
    await act(async () => {
      queueTab?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    const claim = Array.from(c.querySelectorAll('button')).find((b) => b.textContent === '认领')
    await act(async () => {
      claim?.click()
    })
    await act(async () => {})
    const closeBtn = Array.from(c.querySelectorAll('button')).find((b) => b.textContent === '关闭会话')
    await act(async () => {
      closeBtn?.click()
    })
    expect(api.closeConversation).toHaveBeenCalledWith('conv-q1')
    const textarea = c.querySelector('textarea[aria-label="回复输入框"]') as HTMLTextAreaElement
    expect(textarea.disabled).toBe(true)
  })

  it('P4：快捷回复面板搜索/插入，禁用话术不可点', async () => {
    const c = await mount()
    const queueTab = Array.from(c.querySelectorAll('[role="tab"]')).find((b) => b.textContent?.includes('待接入'))
    await act(async () => {
      queueTab?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    const claim = Array.from(c.querySelectorAll('button')).find((b) => b.textContent === '认领')
    await act(async () => {
      claim?.click()
    })
    await act(async () => {})
    expect(api.listCanned).not.toHaveBeenCalled()

    const cannedBtn = Array.from(c.querySelectorAll('button')).find((b) => b.textContent === '快捷回复')
    expect(cannedBtn).toBeDefined()
    await act(async () => {
      cannedBtn?.click()
    })
    await act(async () => {})
    expect(api.listCanned).toHaveBeenCalledTimes(1)
    const panel = c.querySelector('[aria-label="快捷回复面板"]')
    expect(panel).not.toBeNull()
    expect(panel?.textContent).toContain('开场问候')
    expect(panel?.textContent).toContain('退款时效')

    // 禁用行不可点击（disabled）
    const disabledBtn = Array.from(panel!.querySelectorAll('button')).find((b) => b.textContent?.includes('停用话术')) as HTMLButtonElement
    expect(disabledBtn.disabled).toBe(true)

    // 搜索过滤
    const search = panel!.querySelector('input[aria-label="搜索话术"]') as HTMLInputElement
    const setValue = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
    await act(async () => {
      setValue.call(search, '退款')
      search.dispatchEvent(new Event('input', { bubbles: true }))
    })
    expect(panel?.textContent).toContain('退款时效')
    expect(panel?.textContent).not.toContain('开场问候')

    // 点击条目插入输入框并关闭面板
    const item = Array.from(panel!.querySelectorAll('button')).find((b) => b.textContent?.includes('退款时效'))
    await act(async () => {
      item?.click()
    })
    await act(async () => {})
    const textarea = c.querySelector('textarea[aria-label="回复输入框"]') as HTMLTextAreaElement
    expect(textarea.value).toBe('退款 1-3 个工作日到账')
    expect(c.querySelector('[aria-label="快捷回复面板"]')).toBeNull()
  })

  it('P4：AI 建议按钮切到右栏 AI 助手 Tab', async () => {
    const c = await mount()
    const queueTab = Array.from(c.querySelectorAll('[role="tab"]')).find((b) => b.textContent?.includes('待接入'))
    await act(async () => {
      queueTab?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    const claim = Array.from(c.querySelectorAll('button')).find((b) => b.textContent === '认领')
    await act(async () => {
      claim?.click()
    })
    await act(async () => {})
    const aiBtn = Array.from(c.querySelectorAll('button')).find((b) => b.textContent === 'AI 建议')
    await act(async () => {
      aiBtn?.click()
    })
    expect(c.textContent).toContain('AI 实时辅助 · 监听中')
    expect(c.textContent).toContain('意图识别')
    expect(c.textContent).toContain('AI 正在分析最新消息')
  })
})
