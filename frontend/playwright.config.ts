// @ts-nocheck
import { defineConfig } from '@playwright/test'

// 仅跑页面/API 全部由假数据拦截的既有冒烟。无默认 baseURL，也不自动启动服务。
export default defineConfig({
  testDir: './e2e',
  testMatch: ['cs-pending-confirmation.spec.ts'],
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: 'list',
  outputDir: 'test-results/cs-e2e-mock',
  use: {
    browserName: 'chromium',
    screenshot: 'off',
    video: 'off',
    trace: 'off',
    serviceWorkers: 'block',
  },
})
