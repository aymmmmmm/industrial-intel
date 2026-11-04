import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "./tests",
  timeout: 120000,
  workers: 1,
  retries: 0,
  outputDir: "../artifacts/browser",
  reporter: [["list"]],
  use: {
    baseURL: "http://127.0.0.1:8769",
    viewport: { width: 1440, height: 1000 },
    screenshot: "only-on-failure",
  },
});
