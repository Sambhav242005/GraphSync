import { expect, test, type APIRequestContext } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import type { BranchInventory, Project, Snapshot, Task } from "../lib/workspace";

const api = "http://127.0.0.1:8042/api/v1/projects";
const evidence = resolve(process.cwd(), "../.graphsync/evidence/t16");
const main = "refs/heads/main";
const feature = "refs/heads/feature/alerts";

function git(cwd: string, ...args: string[]) {
  return execFileSync("git", ["-c", "user.name=GraphSync Test", "-c", "user.email=test@example.invalid", ...args], {
    cwd, encoding: "utf8",
  }).trim();
}

async function post<T>(request: APIRequestContext, path: string, data: object, status: number, key?: string): Promise<T> {
  const response = await request.post(path, {
    data,
    headers: {
      Authorization: `Bearer ${process.env.GRAPHSYNC_TEST_TOKEN}`,
      ...(key ? { "Idempotency-Key": key } : {}),
    },
  });
  expect(response.status(), await response.text()).toBe(status);
  return response.json();
}

async function seed(request: APIRequestContext, repo: string) {
  const project = await post<Project>(request, api, {
    repo_root: repo, integration_ref: main, goal: "Observe changes to inventory alerts.",
  }, 201);
  const path = `${api}/${project.id}`;
  const plan = await post<{ id: string; version: number }>(request, `${path}/plans`, {
    requirements: "Keep integration and feature work separate.",
    tasks: [
      { id: randomUUID(), title: "Check stock on integration", acceptance: ["Record the stock count."], target_ref: main },
      { id: randomUUID(), title: "Check alerts on feature", acceptance: ["Deduplicate alerts."], target_ref: feature },
    ],
  }, 201);
  const approved = await post<{ version: number }>(
    request, `${path}/plans/${plan.id}/approve`, { expected_version: plan.version }, 200,
  );
  const { tasks } = await post<{ tasks: Task[] }>(request, `${path}/runs`, {
    plan_id: plan.id, expected_version: approved.version,
  }, 201, randomUUID());
  const response = await request.get(`${path}/branches`, {
    headers: { Authorization: `Bearer ${process.env.GRAPHSYNC_TEST_TOKEN}` },
  });
  expect(response.status()).toBe(200);
  const branches: BranchInventory = await response.json();
  return { project, path, tasks, snapshots: branches.snapshots };
}

async function pause(request: APIRequestContext, path: string, task: Task, snapshot: Snapshot) {
  await post<Task>(request, `${path}/tasks/${task.id}/actions`, {
    action: "pause",
    expected_version: task.version,
    snapshot_id: snapshot.id,
    ref: snapshot.ref,
    commit_sha: snapshot.commit_sha,
  }, 200);
}

async function firstFrame(url: string): Promise<string> {
  const response = await fetch(url, { signal: AbortSignal.timeout(5_000) });
  expect(response.status).toBe(200);
  expect(response.headers.get("content-type")).toContain("text/event-stream");
  const reader = response.body!.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  try {
    while (!buffer.includes("\n\n")) {
      const chunk = await reader.read();
      if (chunk.done) throw new Error("The event stream closed before its first frame.");
      buffer += decoder.decode(chunk.value, { stream: true });
    }
    return buffer.slice(0, buffer.indexOf("\n\n") + 2);
  } finally {
    await reader.cancel();
  }
}

test("scopes live updates, resumes with the browser cursor, and refetches on reset", async ({ page, request }) => {
  test.setTimeout(60_000);
  const repo = await mkdtemp(join(tmpdir(), "graphsync-events-repo-"));
  let resume = () => {};
  const reconnectGate = new Promise<void>((release) => { resume = release; });
  try {
    git(repo, "init", "--initial-branch=main");
    git(repo, "commit", "--allow-empty", "-m", "Initial stream revision");
    git(repo, "branch", "feature/alerts");
    const { project, path, tasks, snapshots } = await seed(request, repo);
    const mainTask = tasks.find((task) => task.target_ref === main)!;
    const featureTask = tasks.find((task) => task.target_ref === feature)!;
    const mainSnapshot = snapshots.find((snapshot) => snapshot.ref === main)!;
    const featureSnapshot = snapshots.find((snapshot) => snapshot.ref === feature)!;

    const unauthorized = await request.get(`${path}/events?${new URLSearchParams({
      snapshot: mainSnapshot.id, ref: main, commit: mainSnapshot.commit_sha,
    })}`);
    expect(unauthorized.status()).toBe(401);
    const client = await page.context().newCDPSession(page);
    await client.send("Network.enable");
    const eventKinds: string[] = [];
    client.on("Network.eventSourceMessageReceived", ({ eventName }) => eventKinds.push(eventName));
    let taskReads = 0;
    page.on("request", (entry) => {
      const url = new URL(entry.url());
      if (url.pathname.endsWith("/tasks") && url.searchParams.get("snapshot") === mainSnapshot.id) taskReads++;
    });

    let attempts = 0;
    let firstCursor = "";
    await page.route("**/api/workspace/projects/*/events?*", async (route) => {
      attempts++;
      if (attempts === 1) {
        const frame = await firstFrame(route.request().url());
        firstCursor = /^id: (.+)$/m.exec(frame)?.[1] ?? "";
        expect(frame).toContain("event: snapshot");
        expect(firstCursor).toBeTruthy();
        await route.fulfill({ contentType: "text/event-stream", body: frame });
        return;
      }
      if (attempts === 2) {
        await reconnectGate;
      }
      await route.continue();
    });

    await page.goto(`/projects/${project.id}/board`);
    const mainCard = page.getByRole("button", { name: /Check stock on integration/ });
    const featureCard = page.getByRole("button", { name: /Check alerts on feature/ });
    const stale = page.getByText("Live updates disconnected. Showing the last received tasks.");
    const connected = page.getByText("Live updates connected.", { exact: true });
    await expect(mainCard).toContainText("ready");
    await expect(featureCard).toHaveCount(0);
    await expect(stale).toBeVisible();
    await page.screenshot({ path: resolve(evidence, "board-stale.png"), fullPage: true });
    await expect.poll(() => attempts, { timeout: 10_000 }).toBe(2);
    await pause(request, path, mainTask, mainSnapshot);
    await expect(mainCard).toContainText("ready");
    resume();
    await expect(mainCard).toContainText("paused", { timeout: 10_000 });
    await expect(connected).toBeVisible();
    expect(eventKinds).toContain("change");
    expect(eventKinds.filter((kind) => kind === "snapshot")).toHaveLength(1);
    expect(taskReads).toBeGreaterThan(0);
    await page.screenshot({ path: resolve(evidence, "board-live.png"), fullPage: true });

    const before = taskReads;
    const cursors = eventKinds.filter((kind) => kind === "cursor").length;
    await pause(request, path, featureTask, featureSnapshot);
    await expect.poll(() => eventKinds.filter((kind) => kind === "cursor").length).toBeGreaterThan(cursors);
    await expect(featureCard).toHaveCount(0);
    expect(taskReads).toBe(before);

    const branch = page.getByRole("combobox", { name: "Branch snapshot" });
    await branch.selectOption(featureSnapshot.id);
    await expect(featureCard).toContainText("paused");
    await expect(mainCard).toHaveCount(0);
    await page.getByRole("region", { name: "Task stages" }).focus();
    await page.keyboard.press("Tab");
    await expect(featureCard).toBeFocused();
    await expect(featureCard).toHaveCSS("outline-style", "solid");
    await page.keyboard.press("Enter");
    await expect(page.getByRole("region", { name: "Task details" })).toBeVisible();
    await page.getByRole("button", { name: "Switch to dark theme" }).click();
    await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
    await page.screenshot({ path: resolve(evidence, "board-dark.png"), fullPage: true });

    git(repo, "commit", "--allow-empty", "-m", "Advance the live snapshot");
    const head = git(repo, "rev-parse", "HEAD");
    git(repo, "branch", "-f", "feature/alerts", head);
    await expect.poll(() => eventKinds.includes("reset")).toBe(true);
    await expect(page.getByLabel("Snapshot details")).toContainText(head.slice(0, 7));
    await expect(page.getByLabel("Snapshot details")).toContainText("Branch-local");
    await expect(featureCard).toContainText("paused");
    await expect(page.getByRole("region", { name: "Task details" })).toHaveCount(0);
    await expect(mainCard).toHaveCount(0);
    await expect(connected).toBeVisible();
    await page.setViewportSize({ width: 390, height: 844 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
    await page.screenshot({ path: resolve(evidence, "board-reset-mobile.png"), fullPage: true });
  } finally {
    resume();
    await page.close();
    await rm(repo, { recursive: true, force: true });
  }
});
