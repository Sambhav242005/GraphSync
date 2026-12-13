import { expect, test, type APIRequestContext } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { execFileSync } from "node:child_process";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import type { BranchInventory, Project, Task } from "../lib/workspace";

const upstream = "http://127.0.0.1:8042/api/v1/projects";
const origin = "http://127.0.0.1:3042";
const evidence = resolve(process.cwd(), "../.graphsync/evidence/t15");
const integration = "refs/heads/main";
const feature = "refs/heads/feature/retry";

function git(cwd: string, ...args: string[]) {
  execFileSync("git", ["-c", "user.name=GraphSync Test", "-c", "user.email=test@example.invalid", ...args], { cwd });
}

async function seedRun(request: APIRequestContext, projectId: string, token: string) {
  const headers = { Authorization: `Bearer ${token}` };
  const draft = await request.post(`${upstream}/${projectId}/plans`, {
    headers,
    data: {
      requirements: "Track retry work separately from the integration branch.",
      tasks: [
        { id: randomUUID(), title: "Review inventory on main", acceptance: ["Fix the add function to return a plus b."], planned_paths: ["math.js", "math.test.cjs"], target_ref: integration },
        { id: randomUUID(), title: "Verify retry on feature", acceptance: ["A retry keeps one alert."], planned_paths: ["math.js", "math.test.cjs"], target_ref: feature },
      ],
    },
  });
  expect(draft.status(), await draft.text()).toBe(201);
  const { id, version } = await draft.json();
  const approval = await request.post(`${upstream}/${projectId}/plans/${id}/approve`, {
    headers, data: { expected_version: version },
  });
  expect(approval.status(), await approval.text()).toBe(200);
  const run = await request.post(`${upstream}/${projectId}/runs`, {
    headers: { ...headers, "Idempotency-Key": randomUUID() },
    data: { plan_id: id, expected_version: (await approval.json()).version },
  });
  expect(run.status(), await run.text()).toBe(201);
  const { tasks }: { tasks: Task[] } = await run.json();
  return tasks.find((task) => task.target_ref === feature)!;
}

test("loads a real project board and enforces revision, state, and action version", async ({ page, request }) => {
  test.setTimeout(250_000);
  // Keep the old task version visible until the conflict response refreshes it.
  await page.route("**/api/workspace/projects/*/events?*", (route) => route.abort("connectionreset"));
  const repo = await mkdtemp(join(tmpdir(), "graphsync-board-repo-"));
  const token = process.env.GRAPHSYNC_TEST_TOKEN!;
  try {
    git(repo, "init", "--initial-branch=main");
    await writeFile(join(repo, "math.js"), "function add(a,b){return a-b;}\nmodule.exports = add;\n");
    await writeFile(join(repo, "math.test.cjs"), "require('node:assert').equal(require('./math.js')(2,5),7);\n");
    git(repo, "add", ".");
    git(repo, "commit", "--allow-empty", "-m", "Initial board test revision");
    git(repo, "branch", "feature/retry");

    await page.goto("/");
    await expect(page.getByRole("heading", { name: "No projects" })).toBeVisible();
    await expect(page.getByText("Fixture mode", { exact: true })).toHaveCount(0);
    await page.getByText("Register project", { exact: true }).click();
    await page.getByLabel("Repository path").fill(repo);
    await page.getByRole("textbox", { name: "Project goal" }).fill("Check inventory reliably.");
    const registered = page.waitForResponse((response) =>
      response.url().endsWith("/api/workspace/projects") && response.request().method() === "POST");
    await page.getByRole("button", { name: "Register repository" }).click();
    const created = await registered;
    expect(created.status()).toBe(201);
    const project: Project = await created.json();
    await expect(page.getByRole("heading", { name: "No tasks on this branch" })).toBeVisible();
    const task = await seedRun(request, project.id, token);
    await page.getByRole("button", { name: "Refresh branches" }).click();

    const integrationCard = page.getByRole("button", { name: /Review inventory on main/ });
    const featureCard = page.getByRole("button", { name: /Verify retry on feature/ });
    await expect(integrationCard).toBeVisible();
    await expect(featureCard).toHaveCount(0);
    const selection = page.getByRole("combobox", { name: "Branch snapshot" });
    await selection.selectOption({ index: 1 });
    await expect(featureCard).toBeVisible();
    await expect(integrationCard).toHaveCount(0);

    const statusFilter = page.getByRole("combobox", { name: "Status" });
    await statusFilter.selectOption("failed");
    await expect(page.getByRole("heading", { name: "No matching tasks" })).toBeVisible();
    await statusFilter.selectOption("ready");
    await page.getByRole("region", { name: "Task stages" }).focus();
    await page.keyboard.press("Tab");
    await expect(featureCard).toBeFocused();
    await expect(featureCard).toHaveCSS("outline-style", "solid");
    await page.keyboard.press("Enter");
    const inspector = page.getByRole("region", { name: "Task details" });
    await expect(inspector).toContainText("A retry keeps one alert.");
    await page.screenshot({ path: resolve(evidence, "board-focus.png"), fullPage: true });
    const pause = inspector.getByRole("button", { name: "Pause task" });
    await expect(pause).toBeVisible();
    await statusFilter.selectOption("");

    const inventory = await request.get(`${upstream}/${project.id}/branches`, {
      headers: { Authorization: `Bearer ${token}` },
    });
    expect(inventory.status()).toBe(200);
    const branches: BranchInventory = await inventory.json();
    const { id, ref, commit_sha } = branches.snapshots.find((snapshot) => snapshot.ref === feature)!;
    const scope = { snapshot_id: id, ref, commit_sha, expected_version: task.version };
    const url = `/api/workspace/projects/${project.id}/tasks/${task.id}/actions`;

    const unauthenticated = await request.get(upstream);
    expect(unauthenticated.status()).toBe(401);
    const crossOrigin = await request.post(url, {
      headers: { Origin: "https://example.invalid" }, data: { ...scope, action: "pause" },
    });
    expect(crossOrigin.status()).toBe(403);
    const wrongScope = await request.post(url, {
      headers: { Origin: origin }, data: { ...scope, snapshot_id: randomUUID(), action: "pause" },
    });
    expect(wrongScope.status()).toBe(409);
    expect((await wrongScope.json()).code).toBe("snapshot_changed");
    const main = branches.snapshots.find((snapshot) => snapshot.ref === integration)!;
    const otherBranch = await request.post(url, {
      headers: { Origin: origin },
      data: { ...scope, snapshot_id: main.id, ref: main.ref, commit_sha: main.commit_sha, action: "pause" },
    });
    expect(otherBranch.status()).toBe(409);
    expect((await otherBranch.json()).code).toBe("scope_mismatch");
    const invalidMove = await request.post(url, {
      headers: { Origin: origin }, data: { ...scope, action: "resume" },
    });
    expect(invalidMove.status()).toBe(409);
    expect((await invalidMove.json()).code).toBe("invalid_transition");

    const update = await request.post(url, {
      headers: { Origin: origin }, data: { ...scope, action: "reassign", owner_id: randomUUID() },
    });
    expect(update.status(), await update.text()).toBe(200);
    const changed: Task = await update.json();
    await pause.click();
    await expect(inspector.getByRole("alert")).toContainText(/version changed/i);
    await expect(inspector).toContainText(changed.owner_id!);
    await page.screenshot({ path: resolve(evidence, "board-conflict.png"), fullPage: true });

    await pause.click();
    await expect(featureCard).toContainText("paused");
    await expect(inspector.getByRole("button", { name: "Resume task" })).toBeVisible();
    await inspector.getByRole("button", { name: "Resume task" }).click();
    await expect(featureCard).toContainText("ready");
    await expect(inspector).toContainText("Integration");
    const harness = inspector.getByRole("combobox", { name: "Harness" });
    await expect(harness).toHaveValue("ollama");
    const invalid = await request.post(url, {
      headers: { Origin: origin }, data: { ...scope, action: "set_harness", harness: "shell" },
    });
    expect(invalid.status()).toBe(422);
    const denied = await request.post(url, {
      headers: { Origin: "https://example.invalid" }, data: { ...scope, action: "set_harness", harness: "codex" },
    });
    expect(denied.status()).toBe(403);
    await harness.selectOption("opencode");
    await expect(featureCard).toContainText("OpenCode");
    await selection.selectOption({ index: 0 });
    await integrationCard.click();
    await expect(harness).toHaveValue("ollama");
    await harness.selectOption("codex");
    await expect(integrationCard).toContainText("Codex");
    await page.reload();
    await expect(integrationCard).toContainText("Codex");
    await selection.selectOption({ index: 1 });
    await expect(featureCard).toContainText("OpenCode");
    await featureCard.click();
    await expect(harness).toHaveValue("opencode");
    const endpoint = url.replace("/actions", "/harness");
    expect((await request.post(endpoint, { headers: { Origin: "https://example.invalid" },
      data: { ...scope, action: "run", harness: "opencode" } })).status()).toBe(403);
    expect((await request.post(endpoint, { headers: { Origin: origin },
      data: { ...scope, action: "run", harness: "opencode" } })).status()).toBe(409);
    await inspector.getByRole("button", { name: "Prepare OpenCode run" }).click();
    await expect(inspector.getByText("Run OpenCode", { exact: true })).toBeVisible({ timeout: 20000 });
    await expect(inspector).toContainText("math.test.cjs");
    await harness.focus();
    await expect(harness).toBeFocused();
    await page.screenshot({ path: resolve(evidence, "board-light.png"), fullPage: true });
    await page.getByRole("button", { name: "Switch to dark theme" }).click();
    await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
    await page.screenshot({ path: resolve(evidence, "board-dark.png"), fullPage: true });
    await page.setViewportSize({ width: 390, height: 844 });
    await expect(selection).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
    await page.screenshot({ path: resolve(evidence, "board-mobile.png"), fullPage: true });
    if (process.env.GRAPHSYNC_CODEX_SMOKE === "1") {
      await page.setViewportSize({ width: 1440, height: 1000 });
      await page.unroute("**/api/workspace/projects/*/events?*");
      await selection.selectOption({ index: 0 });
      await page.reload();
      await integrationCard.click();
      await inspector.getByText("Prepare Codex run").click();
      await inspector.getByText("Run Codex", { exact: true }).click({ timeout: 20000 });
      await expect(inspector.getByText("Review checked changes")).toBeEnabled({ timeout: 185000 });
      await page.reload();
      await integrationCard.click();
      await inspector.getByText("Review checked changes").click();
      await expect(inspector.getByLabel("Proposed changes")).toContainText("add", { timeout: 15000 });
      await page.screenshot({ path: resolve(evidence, "board-review.png"), fullPage: true });
      await inspector.getByText("Commit to new branch").click();
      await expect(inspector).toContainText("Integration pending.", { timeout: 20000 });
      expect(execFileSync("git", ["rev-parse", "HEAD"], { cwd: repo, encoding: "utf8" }).trim()).toBe(main.commit_sha);
    }
  } finally {
    await page.close();
    await rm(repo, { recursive: true, force: true, maxRetries: 6, retryDelay: 250 });
  }
});
