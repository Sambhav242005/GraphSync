import { defineConfig } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { join, resolve } from "node:path";
import { tmpdir } from "node:os";

const apiPort = 8042;
const origin = "http://127.0.0.1:3042";
const python = process.env.GRAPHSYNC_TEST_PYTHON;
const backend = python ? `"${python}" -B -m uvicorn` : "uv run --offline --locked uvicorn";
const suites = new Map<string, string[]>([
  ["1", ["live-board"]], ["events", ["event-stream"]], ["github", ["github-import"]],
  ["integration", ["operators", "knowledge", "capabilities", "branches"]],
]);
for (const name of [
  "plans", "graph", "skills", "operators", "knowledge", "verification", "branches", "workforce",
  "managed", "studio", "chat", "capabilities", "living", "e2e", "security",
]) suites.set(name, [name]);
const mode = process.env.GRAPHSYNC_TEST_LIVE ?? "0";
const live = suites.get(mode);
if (!live && mode !== "0" && mode !== "") throw new Error("Unknown GRAPHSYNC_TEST_LIVE suite");
const token = process.env.GRAPHSYNC_TEST_TOKEN ??= randomUUID();
const apiEnvironment = {
  GRAPHSYNC_API_TOKEN: token,
  GRAPHSYNC_DB_PATH: join(tmpdir(), `graphsync-playwright-${randomUUID()}.sqlite3`),
  ...(mode === "studio" ? { GRAPHSYNC_SKILL_ROOTS: join(tmpdir(), "graphsync-studio-skills") } : {}),
};

export default defineConfig({
  testDir: "./tests",
  metadata: { testDatabase: apiEnvironment.GRAPHSYNC_DB_PATH },
  testMatch: (live ?? ["workspace"]).map(name => "**/" + name + ".spec.ts"),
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
