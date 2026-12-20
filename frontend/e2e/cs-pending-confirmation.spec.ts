// @ts-nocheck
import { test, expect } from '@playwright/test'
import { getLocalMockBaseURL } from './cs-acceptance-profile'
import { installLocalMockNetworkFence } from './cs-browser-network-guard'

function localApiPattern(origin, pathPattern) {
  const escapedOrigin = origin.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  return new RegExp(`^${escapedOrigin}${pathPattern}$`)
}
const pending = {
  proposal_id: 'proposal-browser-1',
  version: 2,
  action_type: 'refund_request',
  masked_target: '订单尾号 ****1234',
  summary: '为订单申请退款 120 元',
  expires_at: new Date(Date.now() + 30 * 60 * 1000).toISOString(),
  refund_review_mode: 'sandbox',
  confirmable: true,
  state: 'pending',
}
const otherPending = {
  ...pending,
  proposal_id: 'proposal-browser-2',
  version: 5,
  summary: '第二个会话的退款申请',
}
const latestPending = {
  ...pending,
  version: 3,
  summary: '刷新后的退款摘要',
}

async function selectCustomerConversation(page, name) {
  let drawer = page.getByRole('dialog', { name: '个人中心' })
  if (!(await drawer.isVisible())) {
    await page.getByRole('button', { name: '打开个人中心' }).click()
    drawer = page.getByRole('dialog', { name: '个人中心' })
  }
  await drawer.getByRole('button', { name }).click()
}

async function openCustomerConversation(page, name = /^退款咨询/) {
  const baseURL = getLocalMockBaseURL()
  await page.goto(new URL('/login?redirect=%2Fcustomer-service', baseURL).toString())
  await page.getByRole('textbox', { name: '账号', exact: true }).fill('cs-e2e-browser-customer')
  await page.getByLabel('登录密码').fill('synthetic-login-password')
  await page.getByRole('button', { name: '进入智能客服', exact: true }).click()
  await expect(page).toHaveURL(/\/customer-service$/)
  await expect(page.getByRole('button', { name: '打开个人中心' })).toBeVisible()
  await selectCustomerConversation(page, name)
}
const viewports = [
  { name: '390px 手机', width: 390, height: 844 },
  { name: '中间断点', width: 768, height: 900 },
  { name: '桌面', width: 1280, height: 900 },
]
for (const viewport of viewports) {
  test.describe(`客服待确认卡 · ${viewport.name}`, () => {
    test.use({ viewport: { width: viewport.width, height: viewport.height } })

    test.beforeEach(async ({ page }) => {
      const baseURL = getLocalMockBaseURL()
      await installLocalMockNetworkFence(page.context(), baseURL.origin)
      await page.route(localApiPattern(baseURL.origin, '/api/auth/sso/providers'), (route) => route.fulfill({
        json: { code: 200, message: 'ok', data: [] },
      }))
      await page.route(localApiPattern(baseURL.origin, '/api/auth/login'), (route) => route.fulfill({
        json: {
          code: 200,
          message: 'ok',
          data: {
            token: 'synthetic-customer-session-token-only-for-local-e2e',
            expiresIn: 3600000,
            userInfo: {
              userId: 'cs-e2e-browser-customer', username: 'cs-e2e-browser-customer',
              tenantId: 'cs-e2e-synthetic-tenant', roles: ['customer'],
              platformRole: 'customer', csRole: null,
            },
          },
        },
      }))
      await page.route(localApiPattern(baseURL.origin, '/api/cs/customer-context'), (route) => route.fulfill({ json: {
        customer: { display_name: '合成测试客户', level: 'standard' }, orders: [], balance: null,
        demo_mode: true, mock_data: true, profile_unavailable: false,
      } }))
      await page.route(localApiPattern(baseURL.origin, '/api/cs/refund-requests(?:\\?.*)?'), (route) => route.fulfill({ json: { items: [], total: 0 } }))
      await page.route(localApiPattern(baseURL.origin, '/api/cs/conversations/my(?:\\?.*)?'), (route) => route.fulfill({
        json: {
          items: [
            {
              conversation_id: 'conversation-e2e-1', summary: '退款咨询',
              conversation_status: 'active', handling_mode: 'ai',
              created_at: '2026-10-08T10:00:00+08:00',
              last_activity_at: '2026-10-08T10:05:00+08:00',
              messages: [{
                message_id: 'message-e2e-1', sender_type: 'assistant',
                content: '请确认退款申请。', created_at: '2026-10-08T10:05:00+08:00',
              }],
            },
            {
              conversation_id: 'conversation-e2e-2', summary: '另一个退款咨询',
              conversation_status: 'active', handling_mode: 'ai',
              created_at: '2026-10-08T09:00:00+08:00',
              last_activity_at: '2026-10-08T09:05:00+08:00',
              messages: [{
                message_id: 'message-e2e-2', sender_type: 'assistant',
                content: '另一个待确认申请。', created_at: '2026-10-08T09:05:00+08:00',
              }],
            },
          ],
        },
      }))
      await page.route(localApiPattern(getLocalMockBaseURL().origin, '/api/cs/conversations/my/[^/]+/pending'), (route) => {
        const conversationId = new URL(route.request().url()).pathname.split('/').at(-2)
        return route.fulfill({
          json: {
            pending_action: conversationId === 'conversation-e2e-2' ? otherPending : pending,
          },
        })
      })
      await page.route(localApiPattern(baseURL.origin, '/api/cs/conversations/my/[^/]+/messages(?:\\?.*)?'), (route) => {
        const conversationId = new URL(route.request().url()).pathname.split('/').at(-2)
        return route.fulfill({
          json: {
            conversation_id: conversationId, handoff_state: 'none',
            last_id: 0, messages: [], agent_typing: false,
          },
        })
      })
      await page.route(localApiPattern(baseURL.origin, '/api/cs/tickets(?:\\?.*)?'), (route) => route.fulfill({ json: { items: [], total: 0 } }))
      await page.route(localApiPattern(getLocalMockBaseURL().origin, '/api/cs/confirm'), (route) => {
        const body = route.request().postDataJSON()
        const cancelled = body.decision === 'cancel'
        return route.fulfill({
          json: {
            status: cancelled ? 'cancelled' : 'success',
            answer: cancelled ? '退款申请已取消。' : '退款申请已提交。',
            confirmation_state: cancelled ? 'user_cancelled' : 'success',
            proposal_id: body.proposal_id, version: body.expected_version,
          },
        })
      })
    })

    test('展示安全摘要且页面没有横向溢出', async ({ page }, testInfo) => {
      await openCustomerConversation(page)
      await expect(page.getByText('确认操作', { exact: true })).toBeVisible()
      await expect(page.getByText('为订单申请退款 120 元')).toBeVisible()
      await expect(page.getByText('订单尾号 ****1234')).toBeVisible()
      await expect(page.getByText(/提交后进入沙箱人工审核，审核只更新申请记录，钱包余额不变/)).toBeVisible()
      await expect(page.getByRole('button', { name: '提交审核申请', exact: true })).toBeVisible()
      await expect(page.getByRole('button', { name: '确认退款', exact: true })).toHaveCount(0)
      await page.screenshot({ path: testInfo.outputPath('pending-card.png'), fullPage: true })
      const hasHorizontalOverflow = await page.evaluate(
        () => document.documentElement.scrollWidth > document.documentElement.clientWidth,
      )
      expect(hasHorizontalOverflow).toBe(false)
    })

    test('提交审核一次并在处理中禁用重复点击', async ({ page }) => {
      let postedBody
      let postCount = 0
      await page.route(localApiPattern(getLocalMockBaseURL().origin, '/api/cs/confirm'), async (route) => {
        postCount += 1
        postedBody = route.request().postDataJSON()
        await new Promise((resolve) => setTimeout(resolve, 350))
        await route.fulfill({
          json: {
            status: 'success', answer: '退款申请已提交，等待审核。',
            confirmation_state: 'success', proposal_id: pending.proposal_id, version: pending.version,
          },
        })
      })
      await openCustomerConversation(page)
      const submitButton = page.getByRole('button', { name: '提交审核申请', exact: true })
      await submitButton.click()
      await expect(submitButton).toBeDisabled()
      const buttonBox = await submitButton.boundingBox()
      if (!buttonBox) throw new Error('提交审核按钮位置不可用')
      await page.mouse.click(buttonBox.x + buttonBox.width / 2, buttonBox.y + buttonBox.height / 2)
      expect(postCount).toBe(1)
      await expect(page.getByText('退款申请已提交，等待审核。')).toBeVisible()
      expect(postedBody).toMatchObject({
        session_id: 'conversation-e2e-1',
        proposal_id: pending.proposal_id,
        expected_version: pending.version,
        decision: 'confirm',
      })
      expect(postedBody.client_action_id).toBeTruthy()
      expect(postCount).toBe(1)
      await expect(page.locator('body')).not.toContainText(/已退款|已到账|余额已退/)

    })

    test('切换会话并刷新后恢复各自的 Pending', async ({ page }) => {
      await openCustomerConversation(page)
      await expect(page.getByText('确认操作', { exact: true })).toBeVisible()
      await selectCustomerConversation(page, /另一个退款咨询/)
      await expect(page.getByText('第二个会话的退款申请')).toBeVisible()
      await selectCustomerConversation(page, /^退款咨询/)
      await expect(page.getByText('为订单申请退款 120 元')).toBeVisible()

      await page.reload()
      await selectCustomerConversation(page, /^退款咨询/)
      await expect(page.getByText('确认操作', { exact: true })).toBeVisible()
      await expect(page.getByText('为订单申请退款 120 元')).toBeVisible()
    })

    test('取消操作提交 cancel 并呈现服务端答复', async ({ page }) => {
      await openCustomerConversation(page)
      await page.getByRole('button', { name: '取消', exact: true }).click()
      await expect(page.getByText('退款申请已取消。')).toBeVisible()
    })

    test('409 后刷新最新状态并向用户解释', async ({ page }) => {
      await page.route(localApiPattern(getLocalMockBaseURL().origin, '/api/cs/conversations/my/[^/]+/pending'), (route) => route.fulfill({
        json: { pending_action: latestPending },
      }))
      await page.route(localApiPattern(getLocalMockBaseURL().origin, '/api/cs/confirm'), (route) => route.fulfill({
        status: 409,
        json: { detail: 'proposal version changed' },
      }))
      await openCustomerConversation(page)
      await page.getByRole('button', { name: '提交审核申请', exact: true }).click()
      await expect(page.getByText('刷新后的退款摘要')).toBeVisible()
      await expect(page.getByText(/待确认 · v3/)).toBeVisible()
      await expect(page.getByText('确认信息已更新')).toBeVisible()
    })
  })
}
