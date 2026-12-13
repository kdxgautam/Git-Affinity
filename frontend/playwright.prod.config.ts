import { defineConfig, devices } from "@playwright/test";

/** Real-browser checks against the deployed production site (no webServer, no mocking). */
export default defineConfig({
  testDir: "e2e-prod",
  fullyParallel: false,
  workers: 1,
  retries: 1,
  timeout: 120_000,
  reporter: "list",
  use: {
    baseURL: "https://gitaffinity.kdxgautam.tech",
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
});
