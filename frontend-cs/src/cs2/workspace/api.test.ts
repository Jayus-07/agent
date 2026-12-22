import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { request } from '@/api/client'
import { getAgentReplyOperationStatus, sendAgentMessage } from './api'

vi.mock('@/api/client', () => ({ request: vi.fn() }))

describe('坐席回复 API', () => {
  beforeEach(() => {
    vi.mocked(request).mockReset()
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('把本次发送操作标识放进 Idempotency-Key 请求头', async () => {
    vi.mocked(request).mockResolvedValue({
      message_id: 'message-synthetic',
      sender_type: 'human_agent',
      content: '合成回复',
      created_at: '2026-12-08T00:00:00.000Z',
    } as never)

    await sendAgentMessage(
      'conversation-synthetic',
      '合成回复',
      'operation-synthetic',
    )

    expect(request).toHaveBeenCalledWith(
      '/api/cs/conversations/conversation-synthetic/agent-messages',
      {
        method: 'POST',
        headers: { 'Idempotency-Key': 'operation-synthetic' },
        body: JSON.stringify({ agent_id: '', content: '合成回复' }),
      },
    )
  })

  it('刷新恢复时按会话和坐席摘要查询，不把原始键放进 URL', async () => {
    const digest = vi.fn(async (_algorithm: string, data: BufferSource) => {
      expect(new TextDecoder().decode(data)).toBe(
        'conversation-synthetic\0agent-synthetic\0operation-synthetic',
      )
      return new Uint8Array(32).fill(0xab).buffer
    })
    vi.stubGlobal('crypto', { subtle: { digest } })
    vi.mocked(request).mockResolvedValue({
      client_key: 'ab'.repeat(32),
      operation: 'cs_agent_message_send',
      status: 'succeeded',
      attempt: 1,
      error_code: null,
      has_result: true,
    } as never)

    await getAgentReplyOperationStatus(
      'conversation-synthetic',
      'agent-synthetic',
      'operation-synthetic',
    )

    expect(request).toHaveBeenCalledWith(
      `/api/idempotency/operations/${'ab'.repeat(32)}`,
    )
    expect(request).not.toHaveBeenCalledWith(
      expect.stringContaining('operation-synthetic'),
    )
  })
})
