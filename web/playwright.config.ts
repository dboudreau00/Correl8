import { defineConfig } from '@playwright/test'
delete process.env.NO_COLOR
const port = Number(process.env.PORT || 4173)
export default defineConfig({
  testDir: 'tests',
  workers: 1,
  reporter: 'list',
  timeout: 25000,
  expect: { timeout: 6000 },
  use: {
    baseURL: `http://localhost:${port}`,
    viewport: { width: 1440, height: 960 },
    screenshot: 'only-on-failure',
  },
  webServer: process.env.CORREL8_LIVE
    ? undefined
    : { command: `npx vite preview --port ${port} --strictPort`, url: `http://localhost:${port}`, reuseExistingServer: false },
})
