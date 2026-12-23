// @ts-nocheck
import { defineConfig } from '@playwright/test'

// 不设置默认目标，不启动 webServer。globalSetup 在 Chromium 启动前拒绝不完整/非隔离配置。
export default defineConfig({
  testDir: './e2e',
  testMatch: ['cs-closeout-acceptance.spec.ts'],
  globalSetup: './e2e/cs-acceptance-global-setup.ts',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 30_000,
  reporter: 'list',
  outputDir: 'test-results/cs-e2e-acceptance',
  use: {
    browserName: 'chromium',
    screenshot: 'off',
    video: 'off',
    trace: 'off',
    serviceWorkers: 'block',
    acceptDownloads: false,
  },
})
