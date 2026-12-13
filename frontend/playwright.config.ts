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
const operators = process.env.GRAPHSYNC_TEST_LIVE === "operators";
const knowledge = process.env.GRAPHSYNC_TEST_LIVE === "knowledge";
const verification = process.env.GRAPHSYNC_TEST_LIVE === "verification";
const branches = process.env.GRAPHSYNC_TEST_LIVE === "branches";
const workforce = process.env.GRAPHSYNC_TEST_LIVE === "workforce";
const managed = process.env.GRAPHSYNC_TEST_LIVE === "managed";
const live = managed || verification || branches || workforce || knowledge || operators || process.env.GRAPHSYNC_TEST_LIVE === "1" || events || plans || graph || github || skills;
const token = process.env.GRAPHSYNC_TEST_TOKEN ??= randomUUID();
const apiEnvironment = {
  GRAPHSYNC_API_TOKEN: token,
  GRAPHSYNC_DB_PATH: join(tmpdir(), `graphsync-playwright-${randomUUID()}.sqlite3`),
};

export default defineConfig({
  testDir: "./tests",
  metadata: { testDatabase: apiEnvironment.GRAPHSYNC_DB_PATH },
  testMatch: managed ? "**/managed.spec.ts" : verification ? "**/verification.spec.ts" : branches ? "**/branches.spec.ts" : workforce ? "**/workforce.spec.ts" : knowledge ? "**/knowledge.spec.ts" : operators ? "**/operators.spec.ts" : github ? "**/github-import.spec.ts" : plans ? "**/plans.spec.ts" :
    graph ? "**/graph.spec.ts" : skills ? "**/skills.spec.ts" : events ? "**/event-stream.spec.ts" :
    live ? "**/live-board.spec.ts" : "**/workspace.spec.ts",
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
