import { defineConfig } from "@playwright/test";

// CHROMIUM_PATH lets you point at an existing Chromium (e.g. offline machines); otherwise run `npx playwright install chromium` once.
const exe = process.env.CHROMIUM_PATH;
export default defineConfig({
  testDir: "./e2e",
  workers: 1,                                   // tests share one database
  retries: process.env.CI ? 1 : 0,
  timeout: 30_000,
  reporter: [["list"]],
  use: {
    baseURL: "http://127.0.0.1:4173",
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    launchOptions: exe ? { executablePath: exe, args: ["--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage"] } : {},
  },
  webServer: [
    { command: "python e2e/smtp-sink.py", port: 8025, reuseExistingServer: !process.env.CI },
    { command: "python e2e/fake-pdl.py", port: 8026, reuseExistingServer: !process.env.CI },
    { command: "sh e2e/start-backend.sh", url: "http://127.0.0.1:8000/api/ready", timeout: 90_000, reuseExistingServer: !process.env.CI },
    { command: "npm run build && npx vite preview --host 127.0.0.1 --port 4173 --strictPort", url: "http://127.0.0.1:4173", timeout: 120_000, reuseExistingServer: !process.env.CI },
  ],
});
