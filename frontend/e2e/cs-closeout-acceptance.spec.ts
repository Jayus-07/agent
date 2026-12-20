// 仅连接清单指定的隔离非生产环境；只读检查已有的合成会话。
// 不创建会话、发消息、认领坐席、修改工单或主动触发 reaper。
// @ts-nocheck
import { test, expect } from '@playwright/test'
import { installReadOnlyNetworkFence } from './cs-browser-network-guard'
import { loadAcceptanceProfile, WAIT_TIME_QUESTION } from './cs-acceptance-profile'

const CUSTOMER_TICKET_LIST_PATH = '/api/cs/tickets'
let profile

test.beforeAll(() => {
  profile = loadAcceptanceProfile()
})

function appForRole(role) {
  if (role === 'customer') {
    return {
      baseUrl: profile.target.customerBaseUrl,
      origin: profile.target.customerAllowedOrigin,
    }
  }
  return {
    baseUrl: profile.target.agentBaseUrl,
    origin: profile.target.agentAllowedOrigin,
  }
}

async function openRoleContext(browser, role, viewport) {
  const roleConfig = profile.roles[role]
  const app = appForRole(role)
  const context = await browser.newContext({
    storageState: roleConfig.session.storageState,
    viewport,
    isMobile: viewport.width <= 430,
    hasTouch: viewport.width <= 430,
    serviceWorkers: 'block',
    acceptDownloads: false,
  })
  await context.addInitScript(({ origin, values }) => {
    if (window.location.origin !== origin) return
    for (const [key, value] of Object.entries(values)) {
      window.sessionStorage.setItem(key, value)
    }
  }, {
    origin: app.origin,
    values: roleConfig.session.sessionStorage,
  })
  const agentWebSocketOrigin = role === 'agent'
    && profile.target.agentWebSocket?.enabled === true
    ? profile.target.agentWebSocket.origin
    : undefined
  const networkFence = await installReadOnlyNetworkFence(context, app.origin, {
    agentWebSocketOrigin,
  })
  return { context, page: await context.newPage(), networkFence }
}

function targetPage(role, pathname) {
  return new URL(pathname, appForRole(role).baseUrl).toString()
}

async function openCustomerConversation(page, summary) {
  await page.getByRole('button', { name: '打开个人中心' }).click()
  await page.getByRole('dialog', { name: '个人中心' })
    .getByRole('button', { name: summary, exact: true })
    .click()
}

function isCustomerTicketListResponse(response) {
  const responseUrl = new URL(response.url())
  return responseUrl.origin === profile.target.customerAllowedOrigin
    && responseUrl.pathname === CUSTOMER_TICKET_LIST_PATH
    && response.request().method() === 'GET'
}

async function openConversationAndReadCustomerTickets(page, summary) {
  const ticketListResponsePromise = page.waitForResponse(isCustomerTicketListResponse)
  await openCustomerConversation(page, summary)
  const ticketListResponse = await ticketListResponsePromise
  if (!ticketListResponse.ok()) throw new Error('客户工单列表读取失败')
  return ticketListResponse.json()
}

function relatedHandoffTickets(ticketPage, conversationId) {
  return (ticketPage.items ?? []).filter(
    (ticket) => ticket.type === 'handoff' && ticket.conversation_id === conversationId,
  )
}

function ticketIdFromTimeoutNotice(bodyText) {
  const noticeStart = bodyText.indexOf('很抱歉，人工坐席暂时都无法接入。')
  if (noticeStart < 0) return null
  const notice = bodyText.slice(noticeStart)
  if (
    !notice.includes('已为您整理工单')
    || !notice.includes('客服将在 24 小时内回访')
  ) return null
  const match = notice.match(/工单号：[ \t]*([A-Z0-9][A-Z0-9-]{3,79})/i)
  return match?.[1] ?? null
}

async function waitForTimeoutTicketId(page) {
  const deadline = Date.now() + profile.reaperWaitMs
  while (Date.now() < deadline) {
    const bodyText = await page.locator('body').innerText()
    const ticketId = ticketIdFromTimeoutNotice(bodyText)
    if (ticketId) return ticketId

    await page.waitForTimeout(Math.min(5000, Math.max(0, deadline - Date.now())))
    await page.reload({ waitUntil: 'domcontentloaded' })
    await openCustomerConversation(page, profile.data.timeout.summary)
  }
  throw new Error('隔离测试会话在规定等待时间内没有出现超时工单通知')
}

async function expectCustomerTicket(page, ticketId) {
  const listToggle = page.getByRole('button', { name: /我的工单/ })
  await expect(listToggle).toBeVisible()
  if ((await listToggle.getAttribute('aria-expanded')) !== 'true') await listToggle.click()
  await expect(page.getByText(ticketId, { exact: false }).first()).toBeVisible()
}

test('真实知识命中：桌面与窄屏可读，且不露出检索元数据', async ({ browser }) => {
  for (const viewport of [
    { name: '桌面', width: 1440, height: 1000 },
    { name: '390px 窄屏', width: 390, height: 844 },
  ]) {
    const rolePage = await openRoleContext(browser, 'customer', viewport)
    try {
      await rolePage.page.goto(targetPage('customer', '/customer-service'), { waitUntil: 'domcontentloaded' })
      await openCustomerConversation(rolePage.page, profile.data.knowledge.summary)

      await expect(rolePage.page.getByText(WAIT_TIME_QUESTION, { exact: true })).toBeVisible()
      const answer = rolePage.page.locator('.cs-answer-markdown').last()
      await expect(answer).toBeVisible()
      await expect(answer.locator('ol li').first()).toBeVisible()
      await expect(answer.getByText(profile.data.knowledge.expectedSourceLabel)).toBeVisible()

      const answerText = await answer.innerText()
      expect(answerText).not.toMatch(/\*\*|\[E\d+\]|\[已过滤\]|相关度|相似度|score|relevance/i)
      expect(answerText).not.toMatch(/(?:^|\s)(?:[A-Za-z]:[\\/]|\\\\|(?:internal|private|rag)\/)/i)
      expect(answerText).not.toMatch(/\b[0-9a-f]{10,64}\b/i)
      const horizontalOverflow = await rolePage.page.evaluate(
        () => document.documentElement.scrollWidth > document.documentElement.clientWidth,
      )
      expect(horizontalOverflow).toBe(false)
      rolePage.networkFence.assertClear()
    } finally {
      await rolePage.context.close()
    }
  }
})

test('同一转人工工单号贯通超时通知、客户刷新、坐席会话与主管工单列表', async ({ browser }) => {
  test.setTimeout(profile.reaperWaitMs + 120_000)
  const customer = await openRoleContext(browser, 'customer', { width: 1280, height: 900 })
  const agent = await openRoleContext(browser, 'agent', { width: 1440, height: 1000 })
  const supervisor = await openRoleContext(browser, 'supervisor', { width: 1440, height: 1000 })

  try {
    await customer.page.goto(targetPage('customer', '/customer-service'), { waitUntil: 'domcontentloaded' })
    const initialTicketPage = await openConversationAndReadCustomerTickets(
      customer.page,
      profile.data.timeout.summary,
    )
    const initialHandoffTickets = relatedHandoffTickets(
      initialTicketPage,
      profile.data.timeout.conversationId,
    )
    if (initialHandoffTickets.length > 1) {
      throw new Error('超时测试会话在开始前已关联多张人工工单')
    }
    const initialTicketId = initialHandoffTickets[0]?.ticket_id ?? null
    const initialBody = await customer.page.locator('body').innerText()
    if (ticketIdFromTimeoutNotice(initialBody)) {
      throw new Error('超时测试会话必须从尚未收到超时通知的等待状态开始')
    }
    await expect(customer.page.getByText('等待人工客服接入…', { exact: true })).toBeVisible()
    customer.networkFence.assertClear()

    // 只等隔离环境里原有的调度器；测试不调用扫描接口或发送任何业务写请求。
    const notificationTicketId = await waitForTimeoutTicketId(customer.page)
    if (initialTicketId && initialTicketId !== notificationTicketId) {
      throw new Error('超时通知更换了转人工阶段已登记的工单号')
    }

    // 刷新会话后再读一次客户真实列表；允许开始时没有镜像工单，超时后必须补出且仅一张。
    await customer.page.reload({ waitUntil: 'domcontentloaded' })
    const refreshedTicketPage = await openConversationAndReadCustomerTickets(
      customer.page,
      profile.data.timeout.summary,
    )
    const refreshedTickets = relatedHandoffTickets(
      refreshedTicketPage,
      profile.data.timeout.conversationId,
    )
    if (
      refreshedTickets.length !== 1
      || refreshedTickets[0].ticket_id !== notificationTicketId
      || !refreshedTickets[0].title.includes(profile.data.timeout.expectedTimeoutTicketTitleMarker)
    ) {
      throw new Error('客户刷新后未看到与该会话唯一关联的同一张超时工单')
    }
    const refreshedBody = await customer.page.locator('body').innerText()
    expect(refreshedBody).toContain(`工单号：${notificationTicketId}`)
    await expectCustomerTicket(customer.page, notificationTicketId)
    customer.networkFence.assertClear()

    // 坐席用独立账号只读查看同一个合成会话，不认领或改变其状态。
    await agent.page.goto(targetPage('agent', '/cs/conversations'), { waitUntil: 'domcontentloaded' })
    const search = agent.page.getByPlaceholder('搜索会话号 / 关键词')
    await search.fill(profile.data.timeout.conversationId)
    const conversationRow = agent.page.getByRole('button', {
      name: profile.data.timeout.summary,
      exact: false,
    })
    await expect(conversationRow).toBeVisible()
    const agentDetailResponsePromise = agent.page.waitForResponse((response) => {
      const responseUrl = new URL(response.url())
      return responseUrl.origin === profile.target.agentAllowedOrigin
        && responseUrl.pathname === `/api/cs/conversations/${profile.data.timeout.conversationId}`
        && response.request().method() === 'GET'
    })
    await conversationRow.click()
    const agentConversation = await (await agentDetailResponsePromise).json()
    if (agentConversation.conversation_id !== profile.data.timeout.conversationId) {
      throw new Error('坐席端显示的不是本次超时测试会话')
    }

    // 主管通过独立账号只读列表，逐项核对客户通知中的同一 ticket_id 与 conversation_id。
    const ticketListResponsePromise = supervisor.page.waitForResponse((response) => {
      const responseUrl = new URL(response.url())
      return responseUrl.origin === profile.target.agentAllowedOrigin
        && responseUrl.pathname === '/api/cs/tickets/admin/list'
        && response.request().method() === 'GET'
    })
    await supervisor.page.goto(targetPage('supervisor', '/cs/tickets'), { waitUntil: 'domcontentloaded' })
    await expect(supervisor.page.getByRole('heading', { name: '工单管理' })).toBeVisible()
    const ticketResponse = await ticketListResponsePromise
    const ticketPayload = await ticketResponse.json()
    const ticket = (ticketPayload.items ?? []).find(
      (item) => item.ticket_id === notificationTicketId,
    )
    if (
      !ticket
      || ticket.conversation_id !== profile.data.timeout.conversationId
      || ticket.type !== 'handoff'
      || !ticket.title.includes(profile.data.timeout.expectedTimeoutTicketTitleMarker)
    ) {
      throw new Error('主管列表没有返回与客户通知相同的关联超时工单')
    }
    const rowLabel = ticket.title || ticket.ticket_id
    const visibleTicketRow = supervisor.page.getByRole('button').filter({ hasText: rowLabel })
    await expect(visibleTicketRow.first()).toBeVisible()
    await visibleTicketRow.first().click()
    await expect(supervisor.page.getByText(`会话 ${ticket.conversation_id.slice(0, 12)}…`)).toBeVisible()

    customer.networkFence.assertClear()
    agent.networkFence.assertClear()
    supervisor.networkFence.assertClear()
  } finally {
    await Promise.all([
      customer.context.close(),
      agent.context.close(),
      supervisor.context.close(),
    ])
  }
})
