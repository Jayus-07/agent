import { describe, expect, it } from 'vitest'
import {
  AGENT_WS_PATH,
  AGENT_WS_TICKET_PATH,
  installReadOnlyNetworkFence,
} from './cs-browser-network-guard'

const agentOrigin = 'https://agent.cs-e2e.invalid'
const agentWebSocketOrigin = 'wss://agent.cs-e2e.invalid'
const syntheticTicket = 'synthetic-ticket-marker-never-log'

type FakeRequest = {
  method(): string
  url(): string
  postDataBuffer(): Uint8Array | null
}

type FakeRoute = {
  request(): FakeRequest
  abort(): Promise<void>
  continue(): Promise<void>
}

type FakeSocket = {
  url(): string
  close(): void
  connectToServer(): void
}

class FakeNetworkContext {
  private routeHandler?: (route: FakeRoute) => Promise<unknown>
  private webSocketHandler?: (socket: FakeSocket) => void

  async route(_matcher: string, handler: (route: FakeRoute) => Promise<unknown>) {
    this.routeHandler = handler
  }

  async routeWebSocket(_matcher: string, handler: (socket: FakeSocket) => void) {
    this.webSocketHandler = handler
  }

  async request(url: string, method: string, postData: string | null = null): Promise<'aborted' | 'continued'> {
    let result: 'aborted' | 'continued' = 'aborted'
    if (!this.routeHandler) throw new Error('测试夹具未安装 HTTP 护栏')
    await this.routeHandler({
      request: () => ({
        method: () => method,
        url: () => url,
        postDataBuffer: () => postData === null ? null : new TextEncoder().encode(postData),
      }),
      abort: async () => { result = 'aborted' },
      continue: async () => { result = 'continued' },
    })
    return result
  }

  webSocket(url: string): { closed: boolean; connected: boolean } {
    let closed = false
    let connected = false
    if (!this.webSocketHandler) throw new Error('测试夹具未安装 WebSocket 护栏')
    this.webSocketHandler({
      url: () => url,
      close: () => { closed = true },
      connectToServer: () => { connected = true },
    })
    return { closed, connected }
  }
}

function exactWebSocketUrl(ticket = syntheticTicket): string {
  return `${agentWebSocketOrigin}${AGENT_WS_PATH}?ticket=${encodeURIComponent(ticket)}`
}

describe('客服只读验收的坐席 WebSocket 护栏（纯合成夹具）', () => {
  it('默认拒绝票据写请求和所有 WebSocket，错误信息不包含票据', async () => {
    const context = new FakeNetworkContext()
    const fence = await installReadOnlyNetworkFence(context, agentOrigin)
    const ticketWrite = await context.request(
      `${agentOrigin}${AGENT_WS_TICKET_PATH}`,
      'POST',
    )
    const socket = context.webSocket(exactWebSocketUrl())

    expect(ticketWrite).toBe('aborted')
    expect(socket.closed).toBe(true)
    expect(socket.connected).toBe(false)
    try {
      fence.assertClear()
      throw new Error('预期默认关闭护栏记录拒绝')
    } catch (error) {
      expect((error as Error).message).toContain('浏览器验收触发了被禁止的写请求')
      expect((error as Error).message).not.toContain(syntheticTicket)
    }
  })

  it('显式启用时仅放行无请求体的精确坐席票据请求和固定 WSS 路径', async () => {
    const context = new FakeNetworkContext()
    const fence = await installReadOnlyNetworkFence(context, agentOrigin, {
      agentWebSocketOrigin,
    })
    const ticketWrite = await context.request(
      `${agentOrigin}${AGENT_WS_TICKET_PATH}`,
      'POST',
    )
    const socket = context.webSocket(exactWebSocketUrl())

    expect(ticketWrite).toBe('continued')
    expect(socket.closed).toBe(false)
    expect(socket.connected).toBe(true)
    fence.assertClear()
  })

  it('拒绝跳转目标、其他来源及所有路径或查询变形', async () => {
    const context = new FakeNetworkContext()
    const fence = await installReadOnlyNetworkFence(context, agentOrigin, {
      agentWebSocketOrigin,
    })
    const rejectedUrls = [
      `wss://redirect.cs-e2e.invalid${AGENT_WS_PATH}?ticket=${syntheticTicket}`,
      `wss://outside.cs-e2e.invalid${AGENT_WS_PATH}?ticket=${syntheticTicket}`,
      `ws://agent.cs-e2e.invalid${AGENT_WS_PATH}?ticket=${syntheticTicket}`,
      `${agentWebSocketOrigin}${AGENT_WS_PATH}/?ticket=${syntheticTicket}`,
      `${agentWebSocketOrigin}/ws/cs/%61gent?ticket=${syntheticTicket}`,
      `${agentWebSocketOrigin}/ws/cs%2Fagent?ticket=${syntheticTicket}`,
      `${agentWebSocketOrigin}${AGENT_WS_PATH}?ticket=${syntheticTicket}&next=1`,
      `${agentWebSocketOrigin}${AGENT_WS_PATH}?ticket=${syntheticTicket}&ticket=second`,
      `${agentWebSocketOrigin}${AGENT_WS_PATH}?ticket=`,
      `${agentWebSocketOrigin}${AGENT_WS_PATH}?ticket=${syntheticTicket}#next`,
      `wss://user@agent.cs-e2e.invalid${AGENT_WS_PATH}?ticket=${syntheticTicket}`,
      `wss://agent.cs-e2e.invalid:443${AGENT_WS_PATH}?ticket=${syntheticTicket}`,
    ]

    for (const url of rejectedUrls) {
      const socket = context.webSocket(url)
      expect(socket.closed).toBe(true)
      expect(socket.connected).toBe(false)
    }

    try {
      fence.assertClear()
      throw new Error('预期 URL 变形被护栏拒绝')
    } catch (error) {
      expect((error as Error).message).toContain('浏览器验收触发了被禁止的写请求')
      expect((error as Error).message).not.toContain(syntheticTicket)
    }
  })

  it('显式启用也拒绝票据端点变形、有请求体或超过短时重连上限', async () => {
    const context = new FakeNetworkContext()
    const fence = await installReadOnlyNetworkFence(context, agentOrigin, {
      agentWebSocketOrigin,
    })
    const results: Array<'aborted' | 'continued'> = await Promise.all([
      context.request(`${agentOrigin}${AGENT_WS_TICKET_PATH}?next=1`, 'POST'),
      context.request(`${agentOrigin}${AGENT_WS_TICKET_PATH}/`, 'POST'),
      context.request(`${agentOrigin}${AGENT_WS_TICKET_PATH}`, 'POST', '{}'),
      context.request(`${agentOrigin}/api/cs/other`, 'POST'),
    ])
    for (let count = 0; count < 5; count += 1) {
      results.push(await context.request(`${agentOrigin}${AGENT_WS_TICKET_PATH}`, 'POST'))
    }
    results.push(await context.request(`${agentOrigin}${AGENT_WS_TICKET_PATH}`, 'POST'))

    expect(results.slice(0, 4)).toEqual(['aborted', 'aborted', 'aborted', 'aborted'])
    expect(results.slice(4, 9)).toEqual(Array(5).fill('continued'))
    expect(results[9]).toBe('aborted')
    expect(() => fence.assertClear()).toThrow('浏览器验收触发了被禁止的写请求')
  })
})
