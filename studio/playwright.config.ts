import { defineConfig, devices } from "@playwright/test";

// The production build, as a web server serves it; STUDIO_URL tests one that runs already, such as
// the container.
const url = process.env.STUDIO_URL;

export default defineConfig({
  testDir: "e2e",
  fullyParallel: true,
  workers: 2,
  forbidOnly: Boolean(process.env.CI),
  reporter: "list",
  use: { baseURL: url ?? "http://127.0.0.1:4173/", trace: "retain-on-failure" },
  projects: [
    {
      name: "chromium",
      use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 } },
    },
  ],
  webServer: url
    ? undefined
    : { command: "npm run preview", url: "http://127.0.0.1:4173/", reuseExistingServer: false },
});
