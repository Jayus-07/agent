type RequestLike = {
  method(): string
  url(): string
  postDataBuffer(): Uint8Array | null
}

type RouteLike = {
  request(): RequestLike
  abort(): Promise<unknown>
  continue(): Promise<unknown>
}

type RoutableContext = {
  route(
    matcher: string,
    handler: (route: RouteLike) => Promise<unknown>,
  ): Promise<unknown>
  routeWebSocket(
    matcher: string,
    handler: (socket: WebSocketRouteLike) => void,
  ): Promise<unknown>
}

type WebSocketRouteLike = {
  url(): string
  close(): void
  connectToServer(): void
}

export const AGENT_WS_PATH = '/ws/cs/agent'
export const AGENT_WS_TICKET_PATH = '/api/cs/conversations/agent/ws-ticket'

export interface ReadOnlyNetworkFenceOptions {
  agentWebSocketOrigin?: string
}

export interface NetworkFence {
  assertClear(): void
}

const forbiddenReadPath = /\/(?:chat|llm|rag|stream)(?:\/|$)/i
const maxAgentWebSocketTickets = 5

function validateAgentWebSocketOrigin(value: string, agentOrigin: string): string {
  let socketOrigin: URL
  let applicationOrigin: URL
  try {
    socketOrigin = new URL(value)
    applicationOrigin = new URL(agentOrigin)
  } catch {
    throw new Error('坐席实时连接验收来源配置无效')
  }

  if (
    applicationOrigin.protocol !== 'https:'
    || socketOrigin.protocol !== 'wss:'
    || value !== socketOrigin.origin
    || socketOrigin.pathname !== '/'
    || socketOrigin.search
    || socketOrigin.hash
    || socketOrigin.username
    || socketOrigin.password
    || socketOrigin.host !== applicationOrigin.host
  ) throw new Error('坐席实时连接验收来源必须与坐席前端使用同一已核验主机和端口')

  return socketOrigin.origin
}

function isExactAgentWebSocketUrl(value: string, allowedOrigin: string): boolean {
  try {
    const url = new URL(value)
    const entries = [...url.searchParams.entries()]
    if (
      url.protocol !== 'wss:'
      || url.origin !== allowedOrigin
      || url.pathname !== AGENT_WS_PATH
      || url.hash
      || url.username
      || url.password
      || entries.length !== 1
      || entries[0][0] !== 'ticket'
      || !entries[0][1]
    ) return false

    // 要求完整地址原样匹配，拒绝编码路径、额外参数、片段、端口别名及其他 URL 变形。
    return value === `${allowedOrigin}${AGENT_WS_PATH}?ticket=${encodeURIComponent(entries[0][1])}`
  } catch {
    return false
  }
}

export async function installReadOnlyNetworkFence(
  context: RoutableContext,
  allowedOrigin: string,
  options: ReadOnlyNetworkFenceOptions = {},
): Promise<NetworkFence> {
  let blockedRequests = 0
  let agentWebSocketTicketRequests = 0
  const origin = new URL(allowedOrigin).origin
  const agentWebSocketOrigin = options.agentWebSocketOrigin
    ? validateAgentWebSocketOrigin(options.agentWebSocketOrigin, origin)
    : null
  await context.route('**/*', async (route) => {
    const request = route.request()
    let requestUrl: URL
    try {
      requestUrl = new URL(request.url())
    } catch {
      blockedRequests += 1
      return route.abort()
    }

    if (
      agentWebSocketOrigin
      && request.method().toUpperCase() === 'POST'
      && request.url() === `${origin}${AGENT_WS_TICKET_PATH}`
      && !requestUrl.search
      && !requestUrl.hash
      && request.postDataBuffer() === null
      && agentWebSocketTicketRequests < maxAgentWebSocketTickets
    ) {
      agentWebSocketTicketRequests += 1
      return route.continue()
    }

    if (
      requestUrl.origin !== origin
      || !['GET', 'HEAD'].includes(request.method().toUpperCase())
      || forbiddenReadPath.test(requestUrl.pathname)
    ) {
      blockedRequests += 1
      return route.abort()
    }
    return route.continue()
  })
  await context.routeWebSocket('**/*', (socket) => {
    if (agentWebSocketOrigin && isExactAgentWebSocketUrl(socket.url(), agentWebSocketOrigin)) {
      socket.connectToServer()
      return
    }
    blockedRequests += 1
    socket.close()
  })

  return {
    assertClear() {
      if (blockedRequests > 0) {
        throw new Error('浏览器验收触发了被禁止的写请求、模型路径或跨域请求')
      }
    },
  }
}

export async function installLocalMockNetworkFence(
  context: RoutableContext,
  allowedOrigin: string,
): Promise<void> {
  const origin = new URL(allowedOrigin).origin
  await context.route('**/*', async (route) => {
    const request = route.request()
    let requestUrl: URL
    try {
      requestUrl = new URL(request.url())
    } catch {
      return route.abort()
    }

    if (
      requestUrl.origin !== origin
      || !['GET', 'HEAD'].includes(request.method().toUpperCase())
      || forbiddenReadPath.test(requestUrl.pathname)
    ) return route.abort()
    return route.continue()
  })
  await context.routeWebSocket('**/*', (socket) => socket.close())

  // 精确 API 夹具由页面级 route 提供；任何未夹具化 API 都必须失败关闭。
  await context.route('**/api/**', (route) => route.abort())
}
