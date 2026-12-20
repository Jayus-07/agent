import { existsSync, readFileSync, realpathSync } from 'node:fs'
import path from 'node:path'

export const WAIT_TIME_QUESTION = '客服接待的等待时间有明确的固定承诺吗？'

export const REQUIRED_SERVICES = [
  'customerFrontend',
  'agentFrontend',
  'backend',
  'dispatcher',
  'reaper',
  'gateway',
] as const

// npm scripts 从 frontend/ 启动，向上一层是仓库根目录。
export const ACCEPTANCE_REPO_ROOT = path.resolve(process.cwd(), '..')

export type AcceptanceRole = 'customer' | 'agent' | 'supervisor'
export type ServiceName = typeof REQUIRED_SERVICES[number]

export interface RoleSessionFile {
  origin: string
  storageState: {
    cookies: Array<{ domain: string } & Record<string, unknown>>
    origins: Array<{ origin: string; localStorage: Array<{ name: string; value: string }> }>
  }
  sessionStorage: Record<string, string>
}

export interface RoleAcceptanceProfile {
  alias: string
  tenantId: string
  session: RoleSessionFile
}

export type AgentWebSocketTarget =
  | { enabled: false }
  | { enabled: true; origin: string }

export interface CustomerAcceptanceProfile {
  schemaVersion: 2
  target: {
    classification: 'isolated-test'
    production: false
    customerBaseUrl: string
    customerAllowedOrigin: string
    agentBaseUrl: string
    agentAllowedOrigin: string
    agentWebSocket?: AgentWebSocketTarget
    productionHostnames: string[]
    dedicatedDatabase: true
    dedicatedRedisNamespace: true
    dedicatedRuntimeNamespace: true
    dedicatedQueueNamespace: true
    isolationEvidenceFile: string
    paidModelCallsDisabled: true
    modelCallsDisabled: true
    realRefundsDisabled: true
    externalCallbacksDisabled: true
  }
  tenant: {
    id: string
    alias: string
    createdThroughNormalFlow: true
    noSeedData: true
  }
  runId: string
  roles: Record<AcceptanceRole, RoleAcceptanceProfile>
  revisions: {
    expected: Record<ServiceName, string>
    actual: Record<ServiceName, string>
    evidenceReference: string
  }
  data: {
    knowledge: {
      conversationId: string
      summary: string
      expectedSourceLabel: string
    }
    timeout: {
      conversationId: string
      summary: string
      expectedTimeoutTicketTitleMarker: string
    }
    preparedThroughNormalFlow: true
  }
  reaperWaitMs: number
}

type ProfileFileSystem = {
  resolveExisting(pathname: string): string | null
  readText(pathname: string): string | null
}

const realFileSystem: ProfileFileSystem = {
  resolveExisting(pathname) {
    try {
      return existsSync(pathname) ? realpathSync(pathname) : null
    } catch {
      return null
    }
  },
  readText(pathname) {
    try {
      return readFileSync(pathname, 'utf8')
    } catch {
      return null
    }
  },
}

function refuse(reason: string): never {
  throw new Error(`客服浏览器验收已拒绝运行：${reason}`)
}

function isInside(root: string, candidate: string): boolean {
  const relative = path.relative(path.resolve(root), path.resolve(candidate))
  return relative === ''
    || (!relative.startsWith(`..${path.sep}`) && relative !== '..' && !path.isAbsolute(relative))
}

function externalFile(
  value: unknown,
  repoRoot: string,
  filesystem: ProfileFileSystem,
  label: string,
): string {
  if (typeof value !== 'string' || !path.isAbsolute(value)) {
    return refuse(`${label}必须是仓库外的绝对路径`)
  }
  const resolved = filesystem.resolveExisting(path.resolve(value))
  if (!resolved || isInside(repoRoot, resolved)) {
    return refuse(`${label}不存在或位于仓库内`)
  }
  return resolved
}

function record(value: unknown): Record<string, unknown> | null {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown>
    : null
}

function text(value: unknown): value is string {
  return typeof value === 'string' && value.trim().length > 0
}

function validateUrl(value: unknown, allowCredentials = false): URL {
  if (!text(value)) return refuse('目标地址缺失')
  let parsed: URL
  try {
    parsed = new URL(value)
  } catch {
    return refuse('目标地址格式无效')
  }
  if (
    !['http:', 'https:'].includes(parsed.protocol)
    || parsed.username
    || parsed.password
    || (!allowCredentials && parsed.origin === 'null')
  ) return refuse('目标地址不安全')
  return parsed
}

function validateRoleSession(
  value: unknown,
  origin: string,
  host: string,
  tenantId: string,
  expectedRole: AcceptanceRole,
): RoleSessionFile {
  const session = record(value)
  const state = record(session?.storageState)
  const sessionStorage = record(session?.sessionStorage)
  if (session?.origin !== origin || !state || !sessionStorage) {
    return refuse('角色登录态与验收目标不匹配')
  }
  if (!Array.isArray(state.cookies) || !Array.isArray(state.origins)) {
    return refuse('角色登录态格式无效')
  }

  for (const cookieValue of state.cookies) {
    const cookie = record(cookieValue)
    if (!text(cookie?.domain) || cookie.domain.replace(/^\./, '').toLowerCase() !== host) {
      return refuse('角色登录态包含目标域以外的 Cookie')
    }
  }
  for (const originValue of state.origins) {
    const localOrigin = record(originValue)
    if (localOrigin?.origin !== origin || !Array.isArray(localOrigin.localStorage)) {
      return refuse('角色登录态包含目标域以外的本地存储')
    }
  }

  const allowedSessionKeys = new Set(['agent.access_token', 'agent.user_info'])
  if (Object.keys(sessionStorage).some((key) => !allowedSessionKeys.has(key))) {
    return refuse('角色登录态包含非登录会话数据')
  }
  const accessToken = sessionStorage['agent.access_token']
  let userInfo: Record<string, unknown> | null = null
  try {
    userInfo = record(JSON.parse(String(sessionStorage['agent.user_info'] ?? '')))
  } catch {
    return refuse('角色登录信息格式无效')
  }
  const platformRole = String(userInfo?.platformRole ?? '').toLowerCase()
  const csRole = String(userInfo?.csRole ?? '').toLowerCase()
  const roles = Array.isArray(userInfo?.roles)
    ? userInfo.roles.map((role) => String(role).toLowerCase())
    : []
  if (
    !text(accessToken)
    || accessToken.length < 20
    || accessToken === 'cs-e2e-token'
    || !text(sessionStorage['agent.user_info'])
    || String(userInfo?.tenantId ?? '') !== tenantId
  ) return refuse('角色登录态不是正常登录后生成的状态')
  if (
    (expectedRole === 'customer'
      && (csRole !== ''
        || ['agent', 'supervisor', 'admin', 'super_admin'].includes(platformRole)
        || roles.some((role) => ['agent', 'supervisor', 'admin', 'super_admin'].includes(role))))
    || (expectedRole === 'agent' && csRole !== 'agent')
    || (expectedRole === 'supervisor' && csRole !== 'supervisor')
  ) return refuse('登录态中的客服角色与客户、坐席或主管配置不符')

  return {
    origin,
    storageState: state as RoleSessionFile['storageState'],
    sessionStorage: sessionStorage as Record<string, string>,
  }
}

export function getLocalMockBaseURL(
  env: Record<string, string | undefined> = process.env,
): URL {
  const target = env.CS_E2E_BASE_URL
  const allowlistedOrigin = env.CS_E2E_LOCAL_ORIGIN
  if (!text(target) || !text(allowlistedOrigin)) {
    return refuse('本机假接口场景必须显式设置地址和本机来源白名单')
  }
  const parsed = validateUrl(target)
  const localHosts = new Set(['localhost', '127.0.0.1', '[::1]'])
  if (
    !localHosts.has(parsed.hostname.toLowerCase())
    || parsed.origin !== allowlistedOrigin
    || parsed.pathname !== '/'
    || parsed.search
    || parsed.hash
  ) {
    return refuse('本机假接口场景只允许显式白名单中的回环地址')
  }
  return parsed
}

export function validateAcceptanceProfile(
  raw: unknown,
  profilePath: string,
  repoRoot = ACCEPTANCE_REPO_ROOT,
  filesystem: ProfileFileSystem = realFileSystem,
): CustomerAcceptanceProfile {
  externalFile(profilePath, repoRoot, filesystem, '验收清单')
  const profile = record(raw)
  const target = record(profile?.target)
  const tenant = record(profile?.tenant)
  const roles = record(profile?.roles)
  const revisions = record(profile?.revisions)
  const expectedRevisions = record(revisions?.expected)
  const data = record(profile?.data)
  const knowledge = record(data?.knowledge)
  const timeout = record(data?.timeout)

  if (profile?.schemaVersion !== 2) return refuse('验收清单版本无效')
  if (
    target?.classification !== 'isolated-test'
    || target.production !== false
    || target.dedicatedDatabase !== true
    || target.dedicatedRedisNamespace !== true
    || target.dedicatedRuntimeNamespace !== true
    || target.dedicatedQueueNamespace !== true
    || !text(target.isolationEvidenceFile)
    || target.paidModelCallsDisabled !== true
    || target.modelCallsDisabled !== true
    || target.realRefundsDisabled !== true
    || target.externalCallbacksDisabled !== true
  ) return refuse('缺少隔离非生产环境、专用资源及副作用关闭证明')

  const appTargets = {
    customer: {
      url: validateUrl(target.customerBaseUrl),
      allowedOrigin: target.customerAllowedOrigin,
    },
    agent: {
      url: validateUrl(target.agentBaseUrl),
      allowedOrigin: target.agentAllowedOrigin,
    },
  }
  if (!Array.isArray(target.productionHostnames) || target.productionHostnames.length === 0) {
    return refuse('目标地址缺少精确来源白名单或生产域名黑名单')
  }
  if (target.productionHostnames.some((value) =>
    !text(value) || !/^(?:[a-z0-9-]+\.)*[a-z0-9-]+$/i.test(value.replace(/^\./, ''))
  )) return refuse('生产域名黑名单格式无效')
  const productionHosts = target.productionHostnames
    .filter(text)
    .map((value) => value.toLowerCase().replace(/^\./, ''))
  for (const app of Object.values(appTargets)) {
    const host = app.url.hostname.toLowerCase()
    if (
      app.url.pathname !== '/'
      || app.url.search
      || app.url.hash
      || app.allowedOrigin !== app.url.origin
    ) return refuse('目标地址缺少精确来源白名单或生产域名黑名单')
    if (productionHosts.some((productionHost) =>
      host === productionHost || host.endsWith(`.${productionHost}`)
    )) return refuse('目标地址与生产域名重合')
    if (app.url.protocol !== 'https:' && !['localhost', '127.0.0.1', '[::1]'].includes(host)) {
      return refuse('远程验收目标必须使用 HTTPS')
    }
  }

  let agentWebSocket: AgentWebSocketTarget | undefined
  if (target.agentWebSocket !== undefined) {
    const socketTarget = record(target.agentWebSocket)
    if (!socketTarget || Object.keys(socketTarget).some((key) => !['enabled', 'origin'].includes(key))) {
      return refuse('坐席实时连接验收配置无效')
    }
    if (socketTarget.enabled === false && socketTarget.origin === undefined) {
      agentWebSocket = { enabled: false }
    } else if (socketTarget.enabled === true && text(socketTarget.origin)) {
      let socketUrl: URL
      try {
        socketUrl = new URL(socketTarget.origin)
      } catch {
        return refuse('坐席实时连接验收来源格式无效')
      }
      const agentUrl = appTargets.agent.url
      const socketHost = socketUrl.hostname.toLowerCase()
      if (
        agentUrl.protocol !== 'https:'
        || socketUrl.protocol !== 'wss:'
        || socketTarget.origin !== socketUrl.origin
        || socketUrl.pathname !== '/'
        || socketUrl.search
        || socketUrl.hash
        || socketUrl.username
        || socketUrl.password
        || socketUrl.host !== agentUrl.host
        || productionHosts.some((productionHost) =>
          socketHost === productionHost || socketHost.endsWith(`.${productionHost}`)
        )
      ) return refuse('坐席实时连接必须使用与坐席前端同一已核验主机和端口的非生产 WSS 来源')
      agentWebSocket = { enabled: true, origin: socketUrl.origin }
    } else {
      return refuse('坐席实时连接验收配置无效')
    }
  }

  if (
    !text(tenant?.id)
    || !/^cs-e2e-[a-z0-9-]{4,32}$/i.test(String(tenant.alias ?? ''))
    || !/^cs-e2e-[a-z0-9-]{4,24}$/i.test(String(profile?.runId ?? ''))
    || tenant.createdThroughNormalFlow !== true
    || tenant.noSeedData !== true
  ) return refuse('缺少专用测试租户、唯一运行批次或无 seed 正常建数证明')
  const runId = String(profile?.runId)

  const isolationEvidencePath = externalFile(
    target.isolationEvidenceFile,
    repoRoot,
    filesystem,
    '隔离环境证明',
  )
  let isolationEvidence: Record<string, unknown> | null = null
  try {
    isolationEvidence = record(JSON.parse(String(filesystem.readText(isolationEvidencePath) ?? '')))
  } catch {
    return refuse('隔离环境证明格式无效')
  }
  const namespaceFields = [
    'databaseNamespace',
    'redisNamespace',
    'runtimeNamespace',
    'queueNamespace',
  ] as const
  const namespaces = namespaceFields.map((field) => isolationEvidence?.[field])
  if (
    isolationEvidence?.schemaVersion !== 2
    || isolationEvidence.runId !== runId
    || isolationEvidence.classification !== 'isolated-test'
    || isolationEvidence.production !== false
    || isolationEvidence.tenantId !== tenant.id
    || isolationEvidence.customerOrigin !== appTargets.customer.url.origin
    || isolationEvidence.agentOrigin !== appTargets.agent.url.origin
    || (agentWebSocket?.enabled === true
      && isolationEvidence.agentWebSocketOrigin !== agentWebSocket.origin)
    || isolationEvidence.noSeedData !== true
    || isolationEvidence.paidModelCallsDisabled !== true
    || isolationEvidence.modelCallsDisabled !== true
    || isolationEvidence.realRefundsDisabled !== true
    || isolationEvidence.externalCallbacksDisabled !== true
    || namespaces.some((namespace) =>
      !text(namespace) || !namespace.toLowerCase().startsWith(`${runId}-`)
    )
    || new Set(namespaces).size !== namespaceFields.length
  ) return refuse('隔离证明未覆盖本次运行的独立数据库、Redis、运行资源、队列及副作用关闭')

  const loadedRoles = {} as Record<AcceptanceRole, RoleAcceptanceProfile>
  const roleAliases: string[] = []
  const roleTokens: string[] = []
  const roleStatePaths: string[] = []
  for (const role of ['customer', 'agent', 'supervisor'] as const) {
    const roleValue = record(roles?.[role])
    if (
      !roleValue
      || !text(roleValue.alias)
      || roleValue.tenantId !== tenant.id
    ) return refuse('客户、坐席、主管必须是同一专用租户下的独立账号')
    const statePath = externalFile(roleValue.stateFile, repoRoot, filesystem, `${role}登录态`)
    if (roleStatePaths.includes(statePath)) return refuse('三种角色必须使用不同登录态文件')
    roleStatePaths.push(statePath)
    const rawStateText = filesystem.readText(statePath)
    if (!rawStateText) return refuse('角色登录态文件无法读取')
    let rawState: unknown
    try {
      rawState = JSON.parse(rawStateText)
    } catch {
      return refuse('角色登录态文件格式无效')
    }
    const app = role === 'customer' ? appTargets.customer : appTargets.agent
    const state = validateRoleSession(
      rawState,
      app.url.origin,
      app.url.hostname.toLowerCase(),
      String(tenant.id),
      role,
    )
    roleAliases.push(roleValue.alias)
    roleTokens.push(state.sessionStorage['agent.access_token'])
    loadedRoles[role] = { alias: roleValue.alias, tenantId: String(tenant.id), session: state }
  }
  if (new Set(roleAliases).size !== 3 || new Set(roleTokens).size !== 3) {
    return refuse('三种角色必须是不同账号和不同登录态')
  }

  if (
    !text(knowledge?.conversationId)
    || !text(knowledge?.summary)
    || !knowledge.summary.includes(runId)
    || knowledge.summary.length > 24
    || !text(knowledge.expectedSourceLabel)
    || !text(timeout?.conversationId)
    || !text(timeout?.summary)
    || !timeout.summary.includes(runId)
    || timeout.summary.length > 24
    || !text(timeout.expectedTimeoutTicketTitleMarker)
    || !timeout.expectedTimeoutTicketTitleMarker.includes(runId)
    || knowledge.conversationId === timeout.conversationId
    || data?.preparedThroughNormalFlow !== true
  ) return refuse('缺少带运行批次标记的专用会话或投诉工单数据')
  const revisionEvidencePath = externalFile(
    revisions?.evidenceFile,
    repoRoot,
    filesystem,
    '服务版本证明',
  )
  let revisionEvidence: Record<string, unknown> | null = null
  try {
    revisionEvidence = record(JSON.parse(String(filesystem.readText(revisionEvidencePath) ?? '')))
  } catch {
    return refuse('服务版本证明格式无效')
  }
  const actualRevisions = record(revisionEvidence?.revisions)
  if (
    revisionEvidence?.schemaVersion !== 1
    || revisionEvidence.runId !== runId
    || revisionEvidence.customerOrigin !== appTargets.customer.url.origin
    || revisionEvidence.agentOrigin !== appTargets.agent.url.origin
    || (agentWebSocket?.enabled === true
      && revisionEvidence.agentWebSocketOrigin !== agentWebSocket.origin)
    || !text(revisionEvidence.capturedAt)
    || !Number.isFinite(Date.parse(String(revisionEvidence.capturedAt)))
    || !text(revisionEvidence.source)
    || !expectedRevisions
    || !actualRevisions
  ) {
    return refuse('缺少各服务实际版本及发布证据')
  }
  const expectedReleaseRevisions = REQUIRED_SERVICES.map((service) => expectedRevisions[service])
  const expectedReleaseRevision = expectedReleaseRevisions[0]
  if (
    typeof expectedReleaseRevision !== 'string'
    || !/^[a-f0-9]{7,64}$/i.test(expectedReleaseRevision)
    || expectedReleaseRevisions.some((revision) => revision !== expectedReleaseRevision)
  ) return refuse('客服六项服务必须声明同一个候选版本')
  for (const service of REQUIRED_SERVICES) {
    const expected = expectedRevisions[service]
    const actual = actualRevisions[service]
    if (
      typeof expected !== 'string'
      || typeof actual !== 'string'
      || !/^[a-f0-9]{7,64}$/i.test(expected)
      || actual.toLowerCase() !== expected.toLowerCase()
    ) return refuse('服务版本不一致，客服端、坐席端、后端、派单器、reaper 和网关必须与发布证据匹配')
  }
  if (!Number.isInteger(profile?.reaperWaitMs) || Number(profile.reaperWaitMs) < 1000 || Number(profile.reaperWaitMs) > 900000) {
    return refuse('超时回收等待上限必须由测试资料明确设置')
  }

  return {
    schemaVersion: 2,
    target: {
      ...target as CustomerAcceptanceProfile['target'],
      ...(agentWebSocket ? { agentWebSocket } : {}),
    },
    tenant: tenant as CustomerAcceptanceProfile['tenant'],
    runId,
    roles: loadedRoles,
    revisions: {
      expected: expectedRevisions as Record<ServiceName, string>,
      actual: actualRevisions as Record<ServiceName, string>,
      evidenceReference: revisionEvidencePath,
    },
    data: data as CustomerAcceptanceProfile['data'],
    reaperWaitMs: Number(profile.reaperWaitMs),
  }
}

export function loadAcceptanceProfile(
  env: Record<string, string | undefined> = process.env,
  repoRoot = ACCEPTANCE_REPO_ROOT,
  filesystem: ProfileFileSystem = realFileSystem,
): CustomerAcceptanceProfile {
  const configuredPath = env.CS_E2E_ACCEPTANCE_PROFILE
  if (!text(configuredPath)) return refuse('未指定仓库外的独立验收清单')
  const resolvedPath = externalFile(configuredPath, repoRoot, filesystem, '验收清单')
  const profileText = filesystem.readText(resolvedPath)
  if (!profileText) return refuse('独立验收清单无法读取')
  let raw: unknown
  try {
    raw = JSON.parse(profileText)
  } catch {
    return refuse('独立验收清单格式无效')
  }
  return validateAcceptanceProfile(raw, resolvedPath, repoRoot, filesystem)
}
