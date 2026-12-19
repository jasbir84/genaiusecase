import { defineConfig } from '@playwright/test'

// End-to-end flows (task 15.2). The backend is the real app on a local PostgreSQL with pgvector and
// fake providers (backend/tests/e2e_server.py). Identity is a local test IAP header. No cloud calls.
// Needs TEST_DATABASE_URL (disposable database). See the README section "Run the end-to-end flows".
const BACKEND_PORT = Number(process.env.E2E_BACKEND_PORT ?? 8765)
const FRONTEND_PORT = Number(process.env.E2E_FRONTEND_PORT ?? 5199)
export const ARTIFACT_DIR = process.env.E2E_ARTIFACT_DIR ?? 'e2e/.generated'

export default defineConfig({
  testDir: './e2e',
  testMatch: '**/*.e2e.ts',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [['list'], ['html', { open: 'never' }]],
  use: {
    baseURL: `http://127.0.0.1:${FRONTEND_PORT}`,
    trace: 'retain-on-failure',
    acceptDownloads: true,
  },
  webServer: [
    {
      command: 'uv run python -m tests.e2e_server',
      cwd: '../backend',
      url: `http://127.0.0.1:${BACKEND_PORT}/healthz`,
      timeout: 120_000,
      reuseExistingServer: false,
      env: {
        TEST_DATABASE_URL: process.env.TEST_DATABASE_URL ?? '',
        E2E_BACKEND_PORT: String(BACKEND_PORT),
        E2E_ARTIFACT_DIR: `${process.cwd()}/${ARTIFACT_DIR}`,
      },
    },
    {
      command: `npx vite --host 127.0.0.1 --port ${FRONTEND_PORT} --strictPort`,
      url: `http://127.0.0.1:${FRONTEND_PORT}/`,
      timeout: 60_000,
      reuseExistingServer: false,
      env: { VITE_DEV_BACKEND_URL: `http://127.0.0.1:${BACKEND_PORT}` },
    },
  ],
})
