import { defineConfig } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { join, resolve } from "node:path";
import { tmpdir } from "node:os";

const apiPort = 8042;
const origin = "http://127.0.0.1:3042";
const python = process.env.GRAPHSYNC_TEST_PYTHON;
const backend = python ? `"${python}" -B -m uvicorn` : "uv run --offline --locked uvicorn";
const events = process.env.GRAPHSYNC_TEST_LIVE === "events";
const plans = process.env.GRAPHSYNC_TEST_LIVE === "plans";
const graph = process.env.GRAPHSYNC_TEST_LIVE === "graph";
const github = process.env.GRAPHSYNC_TEST_LIVE === "github";
const skills = process.env.GRAPHSYNC_TEST_LIVE === "skills";
const studio = process.env.GRAPHSYNC_TEST_LIVE === "studio";
const chat = process.env.GRAPHSYNC_TEST_LIVE === "chat";
const capabilities = process.env.GRAPHSYNC_TEST_LIVE === "capabilities";
const living = process.env.GRAPHSYNC_TEST_LIVE === "living";
const e2e = process.env.GRAPHSYNC_TEST_LIVE === "e2e";
const security = process.env.GRAPHSYNC_TEST_LIVE === "security";
const live = process.env.GRAPHSYNC_TEST_LIVE === "1" || events || plans || graph || github || skills || studio || chat || capabilities || living || e2e || security;
const token = process.env.GRAPHSYNC_TEST_TOKEN ??= randomUUID();
const apiEnvironment = {
  GRAPHSYNC_API_TOKEN: token,
  GRAPHSYNC_DB_PATH: join(tmpdir(), `graphsync-playwright-${randomUUID()}.sqlite3`),
  ...(studio ? { GRAPHSYNC_SKILL_ROOTS: join(tmpdir(), "graphsync-studio-skills") } : {}),
};

export default defineConfig({
  testDir: "./tests",
  testMatch: github ? "**/github-import.spec.ts" : plans ? "**/plans.spec.ts" :
    graph ? "**/graph.spec.ts" : skills ? "**/skills.spec.ts" : studio ? "**/studio.spec.ts" : chat ? "**/chat.spec.ts" :
    capabilities ? "**/capabilities.spec.ts" : living ? "**/living.spec.ts" :
    e2e ? "**/e2e.spec.ts" : security ? "**/security.spec.ts" :
    events ? "**/event-stream.spec.ts" : live ? "**/live-board.spec.ts" : "**/workspace.spec.ts",
  workers: 1,
  use: { baseURL: origin, viewport: { width: 1440, height: 900 }, colorScheme: "light" },
  webServer: [
    {
      command: `${backend} app.main:app --host 127.0.0.1 --port ${apiPort}`,
      cwd: resolve(process.cwd(), "../backend"),
      url: `http://127.0.0.1:${apiPort}/api/v1/health`,
      env: apiEnvironment,
    },
    {
      command: "npm run dev -- --port 3042",
      url: `${origin}/projects`,
      env: {
        GRAPHSYNC_API_PORT: String(apiPort),
        GRAPHSYNC_API_TOKEN: token,
        GRAPHSYNC_FIXTURES: live ? "0" : "1",
        NEXT_TELEMETRY_DISABLED: "1",
      },
    },
  ],
});
