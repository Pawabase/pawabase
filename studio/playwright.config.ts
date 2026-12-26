import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "tests", outputDir: "node_modules/.playwright", fullyParallel: true, reporter: "list",
  use: { baseURL: "http://127.0.0.1:4401/studio/" },
  webServer: { command: "npm run dev:mock", url: "http://127.0.0.1:4401/studio/", reuseExistingServer: true },
});
