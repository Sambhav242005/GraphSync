import { defineConfig } from "@playwright/test";
import { resolve } from "node:path";

const apiPort = 8042;
const origin = "http://127.0.0.1:3042";
const python = process.env.GRAPHSYNC_TEST_PYTHON;
const backend = python ? `"${python}" -B -m uvicorn` : "uv run --offline --locked uvicorn";

export default defineConfig({
  testDir: "./tests",
  workers: 1,
  use: { baseURL: origin, viewport: { width: 1440, height: 900 }, colorScheme: "light" },
  webServer: [
    {
      command: `${backend} app.main:app --host 127.0.0.1 --port ${apiPort}`,
      cwd: resolve(process.cwd(), "../backend"),
      url: `http://127.0.0.1:${apiPort}/api/v1/health`,
    },
    {
      command: "npm run dev -- --port 3042",
      url: `${origin}/projects`,
      env: {
        GRAPHSYNC_API_PORT: String(apiPort),
        GRAPHSYNC_FIXTURES: "1",
        NEXT_TELEMETRY_DISABLED: "1",
      },
    },
  ],
});
