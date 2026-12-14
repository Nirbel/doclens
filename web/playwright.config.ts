import { defineConfig } from "@playwright/test";
import { STATE } from "./e2e/global-setup";

// The tests run against the real API code with fake services (api/scripts/fake_server.py), so
// they need no keys. They use the Chrome already installed on the machine instead of a download.
export default defineConfig({
  testDir: "./e2e",
  workers: 1, // one fake server holds one library; parallel tests would see each other's documents
  retries: 0,
  timeout: 45_000,
  expect: { timeout: 10_000 },
  reporter: [["list"]],
  globalSetup: "./e2e/global-setup.ts",
  use: {
    storageState: STATE,
    baseURL: "http://localhost:3100",
    channel: "chrome",
    trace: "retain-on-failure",
  },
  webServer: [
    {
      command: "uv run uvicorn scripts.fake_server:app --port 8001",
      cwd: "../api",
      url: "http://localhost:8001/health",
      env: { WEB_ORIGIN: "http://localhost:3100" },
      reuseExistingServer: true,
    },
    {
      command: "pnpm dev --port 3100",
      url: "http://localhost:3100/login",
      env: { NEXT_PUBLIC_API_URL: "http://localhost:8001" },
      reuseExistingServer: true,
      timeout: 120_000,
    },
  ],
});
