const { defineConfig, devices } = require("@playwright/test");
const { existsSync } = require("node:fs");
const python = existsSync(".venv/bin/python") ? ".venv/bin/python" : "python3";
const external = process.env.BLOG_TEST_BASE_URL;
const baseURL = external || "http://127.0.0.1:8787";

module.exports = defineConfig({
  testDir: "./tests/browser",
  fullyParallel: false,
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  timeout: 60000,
  use: {
    baseURL,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [
    {
      name: "desktop",
      use: {
        ...devices["Desktop Chrome"],
        viewport: { width: 1280, height: 600 },
      },
    },
    {
      name: "mobile",
      use: { ...devices["iPhone 13"], defaultBrowserType: "chromium" },
    },
  ],
  webServer: external
    ? undefined
    : {
        command: `${python} tests/preview_server.py`,
        url: "http://127.0.0.1:8787/health",
        reuseExistingServer: !process.env.CI,
        timeout: 120000,
      },
});
