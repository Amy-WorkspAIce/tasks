import { defineConfig, devices } from "@playwright/test";

// The phone check (AMY-118). Needs Tasks running with the built frontend and e2e/seed.mjs run:
// see .github/workflows/ci.yml. Locally, PW_CHANNEL=chrome uses your installed Chrome.
export default defineConfig({
  testDir: "e2e",
  reporter: [["list"]],
  use: {
    baseURL: process.env.AMY_URL ?? "http://127.0.0.1:8530",
    channel: process.env.PW_CHANNEL || undefined,
  },
  projects: [
    { name: "360", use: { ...devices["Galaxy S9+"], viewport: { width: 360, height: 740 } } },
    { name: "390", use: { ...devices["iPhone 13"], defaultBrowserType: "chromium" } },
    { name: "430", use: { ...devices["iPhone 14 Pro Max"], defaultBrowserType: "chromium" } },
    { name: "390-landscape", use: { ...devices["iPhone 13 landscape"], defaultBrowserType: "chromium" } },
  ],
});
