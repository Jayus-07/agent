import path from 'node:path'
import { describe, expect, it } from 'vitest'
import {
  getLocalMockBaseURL,
  loadAcceptanceProfile,
  REQUIRED_SERVICES,
  validateAcceptanceProfile,
  type AcceptanceRole,
  type ServiceName,
} from './cs-acceptance-profile'

const repoRoot = path.resolve('C:/repo/agent')
const profilePath = path.resolve('D:/tmp/cs-e2e/profile.json')
const isolationEvidencePath = path.resolve('D:/tmp/cs-e2e/isolation.json')
const revisionEvidencePath = path.resolve('D:/tmp/cs-e2e/revisions.json')
const customerOrigin = 'https://customer.cs-e2e.invalid'
const agentOrigin = 'https://agent.cs-e2e.invalid'
const agentWebSocketOrigin = 'wss://agent.cs-e2e.invalid'
const tokenValues = {
  customer: 'synthetic-customer-token-123456789',
  agent: 'synthetic-agent-token-1234567890',
  supervisor: 'synthetic-supervisor-token-123456789',
} satisfies Record<AcceptanceRole, string>

function makeRevisionMap(revision = 'a'.repeat(40)) {
  const revisions = {} as Record<ServiceName, string>
  for (const service of REQUIRED_SERVICES) revisions[service] = revision
  return revisions
}

function makeProfile() {
  return {
    schemaVersion: 2,
    target: {
      classification: 'isolated-test',
      production: false,
      customerBaseUrl: customerOrigin,
      customerAllowedOrigin: customerOrigin,
      agentBaseUrl: agentOrigin,
      agentAllowedOrigin: agentOrigin,
      productionHostnames: ['example.invalid'],
      dedicatedDatabase: true,
      dedicatedRedisNamespace: true,
      dedicatedRuntimeNamespace: true,
      dedicatedQueueNamespace: true,
      isolationEvidenceFile: isolationEvidencePath,
      paidModelCallsDisabled: true,
      modelCallsDisabled: true,
      realRefundsDisabled: true,
      externalCallbacksDisabled: true,
    },
    tenant: {
      id: 'tenant-synthetic-1',
      alias: 'cs-e2e-tenant',
      createdThroughNormalFlow: true,
      noSeedData: true,
    },
    runId: 'cs-e2e-abc123',
    roles: {
      customer: {
        alias: 'customer-a',
        tenantId: 'tenant-synthetic-1',
        stateFile: 'D:/tmp/cs-e2e/customer-state.json',
      },
      agent: {
        alias: 'agent-a',
        tenantId: 'tenant-synthetic-1',
        stateFile: 'D:/tmp/cs-e2e/agent-state.json',
      },
      supervisor: {
        alias: 'supervisor-a',
        tenantId: 'tenant-synthetic-1',
        stateFile: 'D:/tmp/cs-e2e/supervisor-state.json',
      },
    },
    revisions: {
      expected: makeRevisionMap(),
      evidenceFile: revisionEvidencePath,
    },
    data: {
      knowledge: {
        conversationId: 'conversation-knowledge-1',
        summary: 'cs-e2e-abc123-kb',
        expectedSourceLabel: '客服服务说明',
      },
      timeout: {
        conversationId: 'conversation-timeout-1',
        summary: 'cs-e2e-abc123-timeout',
        expectedTimeoutTicketTitleMarker: 'cs-e2e-abc123',
      },
      preparedThroughNormalFlow: true,
    },
    reaperWaitMs: 60000,
  }
}

function makeSession(role: AcceptanceRole) {
  const csRole = role === 'customer' ? null : role
  const origin = role === 'customer' ? customerOrigin : agentOrigin
  return {
    origin,
    storageState: {
      cookies: [{ name: 'refresh_token_cs', value: 'synthetic-cookie', domain: new URL(origin).hostname }],
      origins: [{ origin, localStorage: [] }],
    },
    sessionStorage: {
      'agent.access_token': tokenValues[role],
      'agent.user_info': JSON.stringify({
        tenantId: 'tenant-synthetic-1',
        platformRole: 'viewer',
        roles: ['viewer'],
        csRole,
      }),
    },
  }
}

function makeIsolationEvidence(runId = 'cs-e2e-abc123') {
  return {
    schemaVersion: 2,
    runId,
    classification: 'isolated-test',
    production: false,
    tenantId: 'tenant-synthetic-1',
    customerOrigin,
    agentOrigin,
    noSeedData: true,
    databaseNamespace: `${runId}-db`,
    redisNamespace: `${runId}-redis`,
    runtimeNamespace: `${runId}-runtime`,
    queueNamespace: `${runId}-queue`,
    paidModelCallsDisabled: true,
    modelCallsDisabled: true,
    realRefundsDisabled: true,
    externalCallbacksDisabled: true,
  }
}

function makeRevisionEvidence(revisions = makeRevisionMap()) {
  return {
    schemaVersion: 1,
    runId: 'cs-e2e-abc123',
    capturedAt: '2026-12-06T08:00:00.000Z',
    source: 'synthetic read-only release probe',
    customerOrigin,
    agentOrigin,
    revisions,
  }
}

function makeFilesystem(
  profile = makeProfile(),
  options: {
    supervisorSession?: unknown
    isolationEvidence?: unknown
    revisionEvidence?: unknown
  } = {},
) {
  const contents = new Map<string, string>([
    [profilePath, JSON.stringify(profile)],
    [isolationEvidencePath, JSON.stringify(options.isolationEvidence ?? makeIsolationEvidence())],
    [revisionEvidencePath, JSON.stringify(options.revisionEvidence ?? makeRevisionEvidence())],
    [path.resolve('D:/tmp/cs-e2e/customer-state.json'), JSON.stringify(makeSession('customer'))],
    [path.resolve('D:/tmp/cs-e2e/agent-state.json'), JSON.stringify(makeSession('agent'))],
    [
      path.resolve('D:/tmp/cs-e2e/supervisor-state.json'),
      JSON.stringify(options.supervisorSession ?? makeSession('supervisor')),
    ],
  ])
  return {
    resolveExisting: (pathname: string) => contents.has(path.resolve(pathname))
      ? path.resolve(pathname)
      : null,
    readText: (pathname: string) => contents.get(path.resolve(pathname)) ?? null,
  }
}

function expectRefusal(action: () => unknown, expectedMessage: string) {
  try {
    action()
    throw new Error('预期安全检查拒绝该配置')
  } catch (error) {
    expect(error).toBeInstanceOf(Error)
    expect((error as Error).message).toContain(expectedMessage)
    for (const token of Object.values(tokenValues)) {
      expect((error as Error).message).not.toContain(token)
    }
  }
}

describe('客服浏览器验收前置检查（纯夹具）', () => {
  it('没有显式 profile 时立即拒绝，不读取文件或访问服务', () => {
    expectRefusal(
      () => loadAcceptanceProfile({}, repoRoot, makeFilesystem()),
      '未指定仓库外的独立验收清单',
    )
  })

  it('本机假接口场景没有默认目标，且拒绝远程地址和非根路径', () => {
    expectRefusal(
      () => getLocalMockBaseURL({}),
      '本机假接口场景必须显式设置地址和本机来源白名单',
    )
    expect(getLocalMockBaseURL({
      CS_E2E_BASE_URL: 'http://127.0.0.1:3310',
      CS_E2E_LOCAL_ORIGIN: 'http://127.0.0.1:3310',
    }).origin).toBe('http://127.0.0.1:3310')
    expectRefusal(
      () => getLocalMockBaseURL({
        CS_E2E_BASE_URL: 'https://staging.example.invalid',
        CS_E2E_LOCAL_ORIGIN: 'https://staging.example.invalid',
      }),
      '只允许显式白名单中的回环地址',
    )
    expectRefusal(
      () => getLocalMockBaseURL({
        CS_E2E_BASE_URL: 'http://127.0.0.1:3310/path',
        CS_E2E_LOCAL_ORIGIN: 'http://127.0.0.1:3310',
      }),
      '只允许显式白名单中的回环地址',
    )
  })

  it('拒绝生产目标、共享资源、模型调用、真实退款或外部回调未关闭的环境', () => {
    const staleProfile = makeProfile()
    staleProfile.schemaVersion = 1
    expectRefusal(
      () => validateAcceptanceProfile(staleProfile, profilePath, repoRoot, makeFilesystem()),
      '验收清单版本无效',
    )

    const productionProfile = makeProfile()
    productionProfile.target.production = true
    expectRefusal(
      () => validateAcceptanceProfile(productionProfile, profilePath, repoRoot, makeFilesystem()),
      '缺少隔离非生产环境、专用资源及副作用关闭证明',
    )

    const productionHostnameProfile = makeProfile()
    productionHostnameProfile.target.productionHostnames = ['cs-e2e.invalid']
    expectRefusal(
      () => validateAcceptanceProfile(productionHostnameProfile, profilePath, repoRoot, makeFilesystem()),
      '目标地址与生产域名重合',
    )

    const sharedRuntimeProfile = makeProfile()
    sharedRuntimeProfile.target.dedicatedQueueNamespace = false
    expectRefusal(
      () => validateAcceptanceProfile(sharedRuntimeProfile, profilePath, repoRoot, makeFilesystem()),
      '缺少隔离非生产环境、专用资源及副作用关闭证明',
    )

    const sharedRedisProfile = makeProfile()
    sharedRedisProfile.target.dedicatedRedisNamespace = false
    expectRefusal(
      () => validateAcceptanceProfile(sharedRedisProfile, profilePath, repoRoot, makeFilesystem()),
      '缺少隔离非生产环境、专用资源及副作用关闭证明',
    )

    const sharedQueueEvidence = makeIsolationEvidence()
    sharedQueueEvidence.queueNamespace = sharedQueueEvidence.runtimeNamespace
    expectRefusal(
      () => validateAcceptanceProfile(
        makeProfile(),
        profilePath,
        repoRoot,
        makeFilesystem(makeProfile(), { isolationEvidence: sharedQueueEvidence }),
      ),
      '未覆盖本次运行的独立数据库、Redis、运行资源、队列及副作用关闭',
    )

    const wrongTenantEvidence = makeIsolationEvidence()
    wrongTenantEvidence.tenantId = 'different-tenant'
    expectRefusal(
      () => validateAcceptanceProfile(
        makeProfile(),
        profilePath,
        repoRoot,
        makeFilesystem(makeProfile(), { isolationEvidence: wrongTenantEvidence }),
      ),
      '未覆盖本次运行的独立数据库、Redis、运行资源、队列及副作用关闭',
    )

    const paidModelProfile = makeProfile()
    paidModelProfile.target.paidModelCallsDisabled = false
    expectRefusal(
      () => validateAcceptanceProfile(paidModelProfile, profilePath, repoRoot, makeFilesystem()),
      '缺少隔离非生产环境、专用资源及副作用关闭证明',
    )

    for (const safetyFlag of [
      'modelCallsDisabled',
      'realRefundsDisabled',
      'externalCallbacksDisabled',
    ] as const) {
      const unsafeTarget = makeProfile()
      unsafeTarget.target[safetyFlag] = false
      expectRefusal(
        () => validateAcceptanceProfile(unsafeTarget, profilePath, repoRoot, makeFilesystem()),
        '缺少隔离非生产环境、专用资源及副作用关闭证明',
      )

      const unsafeEvidence = makeIsolationEvidence()
      unsafeEvidence[safetyFlag] = false
      expectRefusal(
        () => validateAcceptanceProfile(
          makeProfile(),
          profilePath,
          repoRoot,
          makeFilesystem(makeProfile(), { isolationEvidence: unsafeEvidence }),
        ),
        '隔离证明未覆盖本次运行的独立数据库、Redis、运行资源、队列及副作用关闭',
      )
    }

    const staleIsolationEvidence = makeIsolationEvidence()
    staleIsolationEvidence.schemaVersion = 1
    expectRefusal(
      () => validateAcceptanceProfile(
        makeProfile(),
        profilePath,
        repoRoot,
        makeFilesystem(makeProfile(), { isolationEvidence: staleIsolationEvidence }),
      ),
      '隔离证明未覆盖本次运行的独立数据库、Redis、运行资源、队列及副作用关闭',
    )

    const sharedRedisEvidence = makeIsolationEvidence()
    sharedRedisEvidence.redisNamespace = sharedRedisEvidence.runtimeNamespace
    expectRefusal(
      () => validateAcceptanceProfile(
        makeProfile(),
        profilePath,
        repoRoot,
        makeFilesystem(makeProfile(), { isolationEvidence: sharedRedisEvidence }),
      ),
      '隔离证明未覆盖本次运行的独立数据库、Redis、运行资源、队列及副作用关闭',
    )
  })

  it('需要同一租户下三个不同角色、不同应用来源的仓库外正常登录态', () => {
    const sharedTenantProfile = makeProfile()
    sharedTenantProfile.roles.agent.tenantId = 'other-tenant'
    expectRefusal(
      () => validateAcceptanceProfile(sharedTenantProfile, profilePath, repoRoot, makeFilesystem()),
      '客户、坐席、主管必须是同一专用租户下的独立账号',
    )

    const inRepoStateProfile = makeProfile()
    inRepoStateProfile.roles.customer.stateFile = path.join(repoRoot, 'session.json')
    expectRefusal(
      () => validateAcceptanceProfile(inRepoStateProfile, profilePath, repoRoot, makeFilesystem()),
      '不存在或位于仓库内',
    )

    const duplicateStateProfile = makeProfile()
    duplicateStateProfile.roles.agent.stateFile = duplicateStateProfile.roles.customer.stateFile
    expectRefusal(
      () => validateAcceptanceProfile(duplicateStateProfile, profilePath, repoRoot, makeFilesystem()),
      '三种角色必须使用不同登录态文件',
    )

    expectRefusal(
      () => validateAcceptanceProfile(
        makeProfile(),
        profilePath,
        repoRoot,
        makeFilesystem(makeProfile(), { supervisorSession: makeSession('agent') }),
      ),
      '登录态中的客服角色与客户、坐席或主管配置不符',
    )

    const wrongCustomerOriginProfile = makeProfile()
    wrongCustomerOriginProfile.roles.customer.stateFile = path.resolve('D:/tmp/cs-e2e/agent-state.json')
    expectRefusal(
      () => validateAcceptanceProfile(
        wrongCustomerOriginProfile,
        profilePath,
        repoRoot,
        makeFilesystem(),
      ),
      '角色登录态与验收目标不匹配',
    )
  })

  it('必须有带本次批次标记的会话、外置隔离证明和六项服务版本证明', () => {
    const missingDataProfile = makeProfile()
    missingDataProfile.data.timeout.conversationId = ''
    expectRefusal(
      () => validateAcceptanceProfile(missingDataProfile, profilePath, repoRoot, makeFilesystem()),
      '缺少带运行批次标记的专用会话或投诉工单数据',
    )

    const ambiguousTicketTitleProfile = makeProfile()
    ambiguousTicketTitleProfile.data.timeout.expectedTimeoutTicketTitleMarker = 'not-this-run'
    expectRefusal(
      () => validateAcceptanceProfile(ambiguousTicketTitleProfile, profilePath, repoRoot, makeFilesystem()),
      '缺少带运行批次标记的专用会话或投诉工单数据',
    )

    const mismatchedRevisionEvidence = makeRevisionEvidence()
    mismatchedRevisionEvidence.revisions.backend = 'b'.repeat(40)
    expectRefusal(
      () => validateAcceptanceProfile(
        makeProfile(),
        profilePath,
        repoRoot,
        makeFilesystem(makeProfile(), { revisionEvidence: mismatchedRevisionEvidence }),
      ),
      '服务版本不一致',
    )

    const mixedCandidateProfile = makeProfile()
    mixedCandidateProfile.revisions.expected.backend = 'b'.repeat(40)
    expectRefusal(
      () => validateAcceptanceProfile(mixedCandidateProfile, profilePath, repoRoot, makeFilesystem()),
      '客服六项服务必须声明同一个候选版本',
    )

    const missingRevisionEvidenceProfile = makeProfile()
    missingRevisionEvidenceProfile.revisions.evidenceFile = ''
    expectRefusal(
      () => validateAcceptanceProfile(
        missingRevisionEvidenceProfile,
        profilePath,
        repoRoot,
        makeFilesystem(),
      ),
      '服务版本证明必须是仓库外的绝对路径',
    )
  })

  it('有效清单只返回已验证的三个角色与六项实际版本，不把令牌写进错误信息', () => {
    const profile = validateAcceptanceProfile(makeProfile(), profilePath, repoRoot, makeFilesystem())
    expect(Object.keys(profile.roles).sort()).toEqual(['agent', 'customer', 'supervisor'])
    expect(profile.roles.customer.alias).toBe('customer-a')
    expect(profile.roles.customer.session.origin).toBe(customerOrigin)
    expect(profile.roles.supervisor.session.origin).toBe(agentOrigin)
    expect(profile.data.knowledge.summary).toContain(profile.runId)
    expect(profile.revisions.actual.backend).toBe(profile.revisions.expected.backend)
  })

  it('坐席实时连接没有显式开启时保持关闭', () => {
    const defaultProfile = validateAcceptanceProfile(makeProfile(), profilePath, repoRoot, makeFilesystem())
    expect(defaultProfile.target.agentWebSocket).toBeUndefined()

    const disabledProfile = makeProfile()
    Object.assign(disabledProfile.target, { agentWebSocket: { enabled: false } })
    const validated = validateAcceptanceProfile(disabledProfile, profilePath, repoRoot, makeFilesystem())
    expect(validated.target.agentWebSocket).toEqual({ enabled: false })
  })

  it('坐席实时连接仅接受与前端同源且被两份外部证据核验的 WSS 来源', () => {
    const enabledProfile = makeProfile()
    Object.assign(enabledProfile.target, {
      agentWebSocket: { enabled: true, origin: agentWebSocketOrigin },
    })
    const isolationEvidence = makeIsolationEvidence()
    Object.assign(isolationEvidence, { agentWebSocketOrigin })
    const revisionEvidence = makeRevisionEvidence()
    Object.assign(revisionEvidence, { agentWebSocketOrigin })

    const validated = validateAcceptanceProfile(
      enabledProfile,
      profilePath,
      repoRoot,
      makeFilesystem(enabledProfile, { isolationEvidence, revisionEvidence }),
    )
    expect(validated.target.agentWebSocket).toEqual({
      enabled: true,
      origin: agentWebSocketOrigin,
    })

    const missingIsolationOrigin = makeIsolationEvidence()
    const matchingRevisionOrigin = makeRevisionEvidence()
    Object.assign(matchingRevisionOrigin, { agentWebSocketOrigin })
    expectRefusal(
      () => validateAcceptanceProfile(
        enabledProfile,
        profilePath,
        repoRoot,
        makeFilesystem(enabledProfile, {
          isolationEvidence: missingIsolationOrigin,
          revisionEvidence: matchingRevisionOrigin,
        }),
      ),
      '隔离证明未覆盖本次运行的独立数据库、Redis、运行资源、队列及副作用关闭',
    )

    const matchingIsolationOrigin = makeIsolationEvidence()
    Object.assign(matchingIsolationOrigin, { agentWebSocketOrigin })
    const mismatchedRevisionOrigin = makeRevisionEvidence()
    Object.assign(mismatchedRevisionOrigin, { agentWebSocketOrigin: 'wss://other.cs-e2e.invalid' })
    expectRefusal(
      () => validateAcceptanceProfile(
        enabledProfile,
        profilePath,
        repoRoot,
        makeFilesystem(enabledProfile, {
          isolationEvidence: matchingIsolationOrigin,
          revisionEvidence: mismatchedRevisionOrigin,
        }),
      ),
      '缺少各服务实际版本及发布证据',
    )
  })

  it('拒绝 WSS 外部主机、非 HTTPS 配套、路径、查询和非规范来源', () => {
    for (const invalidOrigin of [
      'wss://gateway.cs-e2e.invalid',
      'https://agent.cs-e2e.invalid',
      'wss://agent.cs-e2e.invalid/ws/cs/agent',
      'wss://agent.cs-e2e.invalid?mode=acceptance',
      'wss://agent.cs-e2e.invalid:443',
    ]) {
      const invalidProfile = makeProfile()
      Object.assign(invalidProfile.target, {
        agentWebSocket: { enabled: true, origin: invalidOrigin },
      })
      expectRefusal(
        () => validateAcceptanceProfile(invalidProfile, profilePath, repoRoot, makeFilesystem()),
        '坐席实时连接必须使用与坐席前端同一已核验主机和端口的非生产 WSS 来源',
      )
    }
  })
})
