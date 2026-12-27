import { randomBytes } from "node:crypto";

import { defineConfig } from "@playwright/test";

/**
 * The real thing on this machine: the production build of this app, the FastAPI backend with its MCP server, local
 * Postgres (twiggy_web_test) and a scripted language model. `npm run e2e:live` builds and starts all of it.
 */
const app = "http://localhost:3200";
const api = "http://127.0.0.1:8020";
const secret = randomBytes(32).toString("hex"); // the web server signs its visitors' addresses with it
const phone = { viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true, deviceScaleFactor: 2 };

export default defineConfig({
  testDir: "tests/live",
  timeout: 45_000,
  workers: 3, // an 8 GB laptop
  fullyParallel: true,
  use: {
    baseURL: app,
    actionTimeout: 10_000,
    reducedMotion: "reduce",
    screenshot: "only-on-failure",
    launchOptions: { args: ["--in-process-gpu"] },
  },
  projects: [
    { name: "desktop", testIgnore: /(solo|limits|session)\.spec\.ts/, use: { viewport: { width: 1440, height: 900 } } },
    { name: "phone", testMatch: /(journey|cart|consent|consistency|calm|past|tracking|voice|right-now)\.spec\.ts/, use: phone },
    // These change the model or the clock of the whole backend, so nothing else may run beside them.
    { name: "solo", testMatch: "solo.spec.ts", dependencies: ["desktop", "phone"], workers: 1, fullyParallel: false, use: { viewport: { width: 1440, height: 900 } } },
    // Its own app behind https, because the session cookie is another one there.
    { name: "session", testMatch: "session.spec.ts", dependencies: ["solo"], workers: 1, fullyParallel: false },
    // Starts its own backend and app, with the normal limits and stand-ins for the hosts in front of them.
    { name: "limits", testMatch: "limits.spec.ts", dependencies: ["solo"], workers: 1, fullyParallel: false },
  ],
  webServer: [
    {
      command: "cd ../backend && uv run python -m scripts.web_stack --db twiggy_web_test --port 8020 --sim-speed 6 --auth-limit 1000 --chat-limit 200",
      url: `${api}/ready`,
      env: { WEB_PROXY_SECRET: secret },
      timeout: 120_000,
      reuseExistingServer: true,
    },
    {
      command: "npm run build && npm start -- --port 3200 --hostname localhost",
      url: `${app}/login`,
      env: { TWIGGY_API_URL: api, TWIGGY_APP_ORIGIN: app, TWIGGY_CLIENT_IP_HEADER: "x-forwarded-for", TWIGGY_PROXY_SECRET: secret },
      timeout: 180_000,
      reuseExistingServer: true,
    },
  ],
});
