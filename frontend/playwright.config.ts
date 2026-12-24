import { defineConfig } from "@playwright/test";

const url = process.env.BASE_URL ?? "http://127.0.0.1:3100";

const size = (width: number, height: number) => ({
  name: `${width}x${height}`,
  use: { viewport: { width, height }, ...(width < 1000 && { hasTouch: true, isMobile: true, deviceScaleFactor: 2 }) },
});

export default defineConfig({
  testDir: "tests",
  testIgnore: "live/**",
  timeout: 30_000,
  workers: 3, // an 8 GB laptop
  use: {
    baseURL: url,
    actionTimeout: 8_000,
    reducedMotion: "reduce",
    // Screenshots hang where the browser's separate GPU process is blocked, as on our build machine.
    launchOptions: { args: ["--in-process-gpu"] },
  },
  projects: [
    size(1440, 900),
    size(1440, 789), // a 13-inch MacBook Air with the browser's own bars
    size(1920, 1080),
    size(1280, 800),
    size(1024, 768),
    size(768, 1024),
    size(390, 844),
    size(430, 932),
    size(844, 390), // the phone on its side
  ],
  webServer: process.env.BASE_URL
    ? undefined
    : { command: "npm run prototype", url, reuseExistingServer: true },
});
