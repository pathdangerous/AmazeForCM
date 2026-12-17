import { defineConfig } from "@playwright/test";
import story, { servers } from "./playwright.config";

// Phase 7.42, T5: Bhupen's security master as one story in three tests (operator, exception manager, consumer), on the story's
// servers with REQUIRE_FOUR_EYES=false (one operator holds every role). Each test has its own page, so each records its own video.
// On Replit the browser is Nix's (REPLIT_PLAYWRIGHT_CHROMIUM_EXECUTABLE), which comes without Playwright's ffmpeg: no video there.
//   cd e2e; npx playwright test -c playwright.bbg.config.ts
const replitChromium = process.env.REPLIT_PLAYWRIGHT_CHROMIUM_EXECUTABLE;

export default defineConfig({
  ...story,
  testMatch: "bbg_story.spec.ts",
  timeout: 900_000,
  use: {
    ...story.use,
    actionTimeout: 30_000, // fail fast on a wrong selector
    video: replitChromium ? "off" : "on",
    ...(replitChromium ? { launchOptions: { executablePath: replitChromium } } : {}),
  },
  webServer: servers(false, { TRUST_RELEASE_THRESHOLD: "80" }), // 7.42b: the product default (90) is unchanged
});
