import { spawn, spawnSync } from "node:child_process";
import { randomBytes } from "node:crypto";
import { once } from "node:events";
import { resolve } from "node:path";
import { setTimeout as delay } from "node:timers/promises";

const port = Number(process.env.PORT);
const publicOrigin = process.env.GRAPHSYNC_PUBLIC_ORIGIN;
if (!Number.isInteger(port) || port < 1 || port > 65535 || !process.env.DATA_DIR ||
    !/^https:\/\/[a-z0-9][a-z0-9-]*\.embarko\.app$/.test(publicOrigin ?? "")) {
  throw new Error("Set PORT, DATA_DIR, and the GraphSync Embarko public origin.");
}
if (spawnSync("git", ["--version"], { stdio: "ignore" }).status !== 0) {
  throw new Error("The GraphSync runtime requires Git for repository imports.");
}

const apiPort = Number(process.env.GRAPHSYNC_API_PORT ?? (port === 8000 ? 8001 : 8000));
if (!Number.isInteger(apiPort) || apiPort < 1 || apiPort > 65535 || apiPort === port) {
  throw new Error("The GraphSync API needs a valid loopback port distinct from PORT.");
}
const apiOrigin = `http://127.0.0.1:${apiPort}`;
const env = {
  ...process.env,
  GRAPHSYNC_API_PORT: String(apiPort),
  GRAPHSYNC_API_TOKEN: randomBytes(32).toString("hex"),
};
const children = [];
let stopping = false;

function stop(status) {
  if (stopping) return;
  stopping = true;
  process.exitCode = status;
  for (const child of children) child.kill();
  setTimeout(() => {
    for (const child of children) {
      if (child.exitCode === null && child.signalCode === null) child.kill("SIGKILL");
    }
  }, 5000).unref();
}

function start(name, command, args, options) {
  const child = spawn(command, args, { stdio: "inherit", ...options });
  children.push(child);
  child.once("error", (error) => {
    if (!stopping) console.error(`${name} could not start: ${error.message}`);
    stop(1);
  });
  child.once("exit", (code, signal) => {
    if (!stopping) console.error(`${name} exited (${signal ?? code}).`);
    stop(1);
  });
  return child;
}

process.once("SIGINT", () => stop(0));
process.once("SIGTERM", () => stop(0));

const api = start("GraphSync API", "python", [
  "-m", "uvicorn", "main:app", "--host", "127.0.0.1", "--port", String(apiPort),
], { cwd: "backend", env: { ...env, PYTHONPATH: resolve(".graphsync-python") } });
const apiClosed = once(api, "close").catch(() => {});

async function waitForApi() {
  const deadline = Date.now() + 30_000;
  while (!stopping && Date.now() < deadline) {
    try {
      const response = await fetch(`${apiOrigin}/api/v1/projects`, {
        headers: { Authorization: `Bearer ${env.GRAPHSYNC_API_TOKEN}` },
        signal: AbortSignal.timeout(1000),
      });
      await response.body?.cancel();
      if (response.ok) return true;
    } catch {
      // The API has to bind its port before it can answer the readiness probe.
    }
    await delay(250);
  }
  return false;
}

if (await waitForApi()) {
  start("GraphSync web", process.execPath, [
    "node_modules/next/dist/bin/next", "start", "--hostname", "0.0.0.0", "--port", String(port),
  ], { env });
} else if (!stopping) {
  console.error("GraphSync API did not become ready.");
  stop(1);
}

await apiClosed;
