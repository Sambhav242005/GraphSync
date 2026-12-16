import { expect, test, type APIRequestContext } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { execFileSync } from "node:child_process";
import { mkdir, mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import type { BranchInventory, Project, Task } from "../lib/workspace";

const upstream = "http://127.0.0.1:8042/api/v1/projects";
const origin = "http://127.0.0.1:3042";
const evidence = resolve(process.cwd(), "../.graphsync/evidence/t15");
let integration = "refs/heads/main";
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
  test.setTimeout(850_000);
  // Keep the old task version visible until the conflict response refreshes it.
  await page.route("**/api/workspace/projects/*/events?*", (route) => route.abort("connectionreset"));
  const repo = await mkdtemp(join(tmpdir(), "graphsync-board-repo-"));
  const token = process.env.GRAPHSYNC_TEST_TOKEN!;
  try {
    git(repo, "init", "--initial-branch=main");
    await writeFile(join(repo, "package.json"), JSON.stringify({
      name: "math-board", version: "1.0.0", dependencies: { "is-number": "7.0.0" },
      scripts: { build: "node --check math.js", test: "node --test" },
    }));
    await writeFile(join(repo, "math.js"), "function add(a,b){return a-b;}\nmodule.exports = add;\n");
    await writeFile(join(repo, "math.test.cjs"), "require('node:assert')(require('is-number')(7)); require('node:assert').equal(require('./math.js')(2,5),7);\n");
    await mkdir(join(repo, "skills", "arithmetic"), { recursive: true });
    await writeFile(join(repo, "skills", "arithmetic", "SKILL.md"),
      "---\nname: arithmetic\ndescription: Work with sums\n---\nFor addition work include the identifier CopperFinch in the explanation.");
    git(repo, "add", ".");
    git(repo, "commit", "--allow-empty", "-m", "Initial board test revision");
    git(repo, "branch", "feature/retry");

    await page.goto("/");
    await expect(page.getByRole("heading", { name: "No projects" })).toBeVisible();
    await expect(page.getByText("Fixture mode", { exact: true })).toHaveCount(0);
    await page.getByText("Register project", { exact: true }).click();
    await page.getByLabel("Repository path").fill(repo);
    await page.getByRole("checkbox", { name: "Create a dedicated local integration branch" }).check();
    await page.getByRole("textbox", { name: "Project goal" }).fill("Check inventory reliably.");
    const registered = page.waitForResponse((response) =>
      response.url().endsWith("/api/workspace/projects") && response.request().method() === "POST");
    await page.getByRole("button", { name: "Register repository" }).click();
    const created = await registered;
    expect(created.status()).toBe(201);
    const project: Project = await created.json();
    integration = project.integration_ref;
    expect(integration).toMatch(/^refs\/heads\/factory\/integration\//);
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
    await expect(harness).toHaveValue("codex");
    await expect(harness.locator("option[value=opencode]")).toHaveCount(0);
    const invalid = await request.post(url, {
      headers: { Origin: origin }, data: { ...scope, action: "set_harness", harness: "shell" },
    });
    expect(invalid.status()).toBe(422);
    const denied = await request.post(url, {
      headers: { Origin: "https://example.invalid" }, data: { ...scope, action: "set_harness", harness: "codex" },
    });
    expect(denied.status()).toBe(403);
    await harness.selectOption("ollama");
    await expect(featureCard).toContainText("Ollama");
    await selection.selectOption({ index: 0 });
    await integrationCard.click();
    await expect(harness).toHaveValue("codex");
    await expect(inspector).toContainText("signed-in Codex account");
    await expect(integrationCard).toContainText("Codex");
    await page.reload();
    await expect(integrationCard).toContainText("Codex");
    await selection.selectOption({ index: 1 });
    await expect(featureCard).toContainText("Ollama");
    await featureCard.click();
    await expect(harness).toHaveValue("ollama");
    const queue = page.getByRole("region", { name: "Codex worker queue" });
    const workerEndpoint = '/api/workspace/projects/' + project.id + '/workers';
    expect((await request.post(workerEndpoint, { headers: { Origin: "https://example.invalid" },
      data: { action: "schedule" } })).status()).toBe(403);
    await queue.getByRole("button", { name: /View queue/ }).click();
    await expect(queue).toContainText("No pending");
    await queue.getByLabel("Include all project branches").check();
    const schedule = queue.getByRole("button", { name: "Schedule 1 task" });
    await expect(schedule).toBeVisible();
    await expect(queue).toContainText("Review inventory on main");
    await expect(queue).not.toContainText("Verify retry on feature");
    await schedule.focus();
    await expect(schedule).toBeFocused();
    await page.screenshot({ path: resolve(evidence, "queue-light.png"), fullPage: true });
    page.once("dialog", dialog => dialog.dismiss());
    await schedule.click();
    await expect(schedule).toBeEnabled();
    await page.getByRole("button", { name: "Switch to dark theme" }).click();
    await page.setViewportSize({ width: 390, height: 844 });
    await queue.scrollIntoViewIfNeeded();
    expect(await queue.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
    await page.screenshot({ path: resolve(evidence, "queue-dark.png") });
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.getByRole("button", { name: "Switch to light theme" }).click();
    await queue.getByRole("button", { name: /Hide queue/ }).click();
    await page.route("**/api/workspace/projects/*/workers", route => route.fulfill({
      status: 409, json: { message: "Queue snapshot changed." },
    }));
    await queue.getByRole("button", { name: /View queue/ }).click();
    await expect(queue.getByRole("alert")).toContainText("Queue snapshot changed");
    await page.screenshot({ path: resolve(evidence, "queue-error.png"), fullPage: true });
    await page.unroute("**/api/workspace/projects/*/workers");
    await queue.getByText("Reload queue").click();
    await expect(schedule).toBeVisible();
    await queue.getByRole("button", { name: /Hide queue/ }).click();
    const endpoint = url.replace("/actions", "/harness");
    expect((await request.post(endpoint, { headers: { Origin: "https://example.invalid" },
      data: { ...scope, action: "run", harness: "opencode" } })).status()).toBe(403);
    expect((await request.post(endpoint, { headers: { Origin: origin },
      data: { ...scope, action: "run", harness: "opencode" } })).status()).toBe(409);
    await expect(inspector).toContainText("Single-file review");
    await harness.selectOption("codex");
    await expect(featureCard).toContainText("Codex");
    await expect(inspector.getByRole("button", { name:"Run Codex on repository" })).toBeVisible();
    await harness.focus();
    await expect(harness).toBeFocused();
    await page.screenshot({ path: resolve(evidence, "board-light.png"), fullPage: true });
    await page.getByText("Chat with Codex").click();
    const panel = page.getByRole("region", { name: "Board chat" });
    await expect(panel.getByLabel("Message Codex")).toBeFocused();
    await page.screenshot({ path: resolve(evidence, "chat-light.png") });
    const chatPath = `/api/workspace/projects/${project.id}/chat`;
    expect((await request.post(chatPath, { headers: { Origin: "https://example.invalid" },
      data: { ...scope, messages: [] } })).status()).toBe(403);
    const unsafe = await request.post(chatPath, { headers: { Origin: origin }, data: {
      snapshot_id: id, ref, commit_sha, messages: [{ role: "user", text: "password=hidden" }],
    } });
    expect(unsafe.status()).toBe(409);
    await page.route("**/api/workspace/projects/*/chat", route => route.fulfill({
      json: { message: "Confirm pause.", action: "pause", task_id: task.id, version: task.version,
        title: task.title, acceptance: [], skills: [],
        routing: { phase: "chat", mode: "fallback", model: null, reason: "provider_error", route: "board_action",
          duration_ms: 30, context_count: 1, tools: [], skill_source: 'none', provider_tokens: null } },
    }));
    await panel.getByLabel("Message Codex").fill("Pause this task");
    await panel.getByText("Send", { exact: true }).click();
    await expect(panel.getByText("Confirm pause.")).toBeVisible();
    await panel.getByText(/System 1 · local fallback/).click();
    await expect(panel).toContainText("Used local rules · model unavailable");
    await expect(featureCard).toContainText("ready");
    await panel.getByText("Pause task", { exact: true }).click();
    await expect(panel.getByRole("alert")).toContainText(/version changed/i);
    await expect(featureCard).toContainText("ready");
    await page.screenshot({ path: resolve(evidence, "chat-conflict.png") });
    await page.unroute("**/api/workspace/projects/*/chat");
    await page.route("**/api/workspace/projects/*/chat", route => route.fulfill({
      status: 409, json: { message: "Codex session disconnected" },
    }));
    const input = panel.getByLabel("Message Codex");
    await input.fill("Check this task");
    await input.press("Enter");
    await expect(panel.getByRole("alert")).toBeVisible();
    await expect(input).toHaveValue("Check this task");
    await expect(input).toBeFocused();
    await page.unroute("**/api/workspace/projects/*/chat");
    await panel.getByLabel("Close board chat").click();
    await page.reload();
    await selection.selectOption({ index: 0 });
    await page.getByText("Chat with Codex").click();
    await expect(panel).not.toContainText("Confirm pause.");
    await panel.getByLabel("Close board chat").click();
    await selection.selectOption({ index: 1 });
    await page.getByText("Chat with Codex").click();
    await expect(panel).toContainText("Confirm pause.");
    await expect(panel).not.toContainText("Check this task");
    await expect(panel.getByRole("button", { name: "Pause task" })).toHaveCount(0);
    await panel.getByRole("button", {name: "New chat"}).click();
    await expect(panel).not.toContainText("Confirm pause.");
    await panel.getByLabel("Close board chat").click();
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
      await queue.getByRole("button", { name: /View queue/ }).click();
      page.once("dialog", dialog => dialog.accept());
      await schedule.click();
      await expect(queue).toContainText("Schedule saved");
      await queue.getByRole("button", { name: /Hide queue/ }).click();
      const stop = inspector.getByText("Stop Codex run");
      await expect(stop).toBeVisible({ timeout: 15000 });
      await stop.focus();
      await page.screenshot({ path: resolve(evidence, "worker-stop.png"), fullPage: true });
      page.once("dialog", dialog => dialog.accept());
      await stop.click();
      await expect(integrationCard).toContainText("canceled", { timeout: 30000 });
      await expect(inspector).toContainText("Stopped by operator");
      const api = `${upstream}/${project.id}/skills`;
      const headers = { Authorization: `Bearer ${token}` };
      const inventory = await request.get(api, { headers, params: {
        snapshot: main.id, ref: main.ref, commit: main.commit_sha,
      } });
      const skill = (await inventory.json()).entries[0];
      const enable = await request.post(api + "/selection", { headers, data: {
        snapshot_id: main.id, ref: main.ref, commit_sha: main.commit_sha, path: skill.path,
        expected_content_hash: skill.content_hash, expected_version: skill.selection_version, enabled: true,
      } });
      expect(enable.status()).toBe(200);
      await page.getByText("Chat with Codex").click();
      const chat = page.getByRole("region", { name: "Board chat" });
      await chat.getByLabel("Ask about code").check();
      await chat.getByLabel("Message Codex").fill("How does add in math.js calculate the result?");
      await chat.getByRole("button", { name: "Send" }).click();
      const citation = chat.getByText(/math\.js · lines/).first();
      await expect(citation).toBeVisible({ timeout: 90000 });
      await citation.click();
      await expect(chat.locator("pre").first()).toContainText("return a-b;");
      await expect(chat).toContainText(main.commit_sha.slice(0, 10));
      await page.screenshot({ path: resolve(evidence, "source-dark.png") });
      await page.getByRole("button", { name: "Switch to light theme" }).click();
      await page.setViewportSize({ width: 390, height: 844 });
      await expect(chat.getByLabel("Message Codex")).toBeEnabled();
      expect(await chat.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
      await page.screenshot({ path: resolve(evidence, "source-light.png") });
      await page.setViewportSize({ width: 1440, height: 1000 });
      await page.getByRole("button", { name: "Switch to dark theme" }).click();
      await chat.getByLabel("Ask about code").uncheck();
      await chat.getByLabel("Message Codex").fill("Create a new task titled Fix addition. The add function must return the sum of both numbers. Include this required acceptance criterion verbatim: Before making edits ask the operator for a clarification about the desired regression test inputs and wait for the answer.");
      await chat.getByText("Send", { exact: true }).click();
      await expect(chat.getByText("Approve and create task")).toBeVisible({ timeout: 70000 });
      await expect(chat).toContainText("skills/arithmetic/SKILL.md");
      await expect(chat).toContainText(/System 1 · gpt-/);
      // Assert delivery separately in test_project_skills. Natural-language compliance varies.
      await page.screenshot({ path: resolve(evidence, "chat-dark.png") });
      await page.setViewportSize({ width: 390, height: 844 });
      await page.screenshot({ path: resolve(evidence, "chat-mobile.png") });
      await expect(chat.getByLabel("Message Codex")).toBeFocused();
      await expect(chat.getByText("Create and run", { exact: true })).toBeVisible();
      expect(await chat.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
      await page.setViewportSize({ width: 1440, height: 1000 });
      await chat.getByText("Create and run", { exact: true }).click();
      await expect(chat).toContainText("Codex started", { timeout: 15000 });
      await chat.getByLabel("Close board chat").click();
      await expect(inspector).toContainText("Fix addition");
      await expect(inspector).not.toContainText("Planned paths");
      const clarification = inspector.getByPlaceholder("Describe the intended behavior…");
      await expect(clarification).toBeVisible({ timeout: 200000 });
      await page.reload();
      await page.getByRole("button", { name: /Fix addition.*paused/ }).click();
      const proceed = inspector.getByRole("button", { name: "Answer and continue" });
      await expect(proceed).toBeDisabled();
      await expect(clarification).toHaveAccessibleName("Clarification");
      await clarification.focus();
      await expect(clarification).toBeFocused();
      await clarification.evaluate(el => el.scrollIntoView({block:"center"}));
      await page.screenshot({ path: resolve(evidence, "question-dark.png") });
      await page.evaluate(() => window.scrollTo(0, 0));
      await page.getByRole("button", { name: "Switch to light theme" }).click({timeout: 8000});
      await page.setViewportSize({ width: 390, height: 844 });
      await clarification.fill("Use inputs 3 and 5, and test a negative value as well.", {timeout: 8000});
      await clarification.evaluate(el => el.scrollIntoView({block:"center"}));
      await page.screenshot({ path: resolve(evidence, "question-light.png") });
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
      await proceed.click({timeout: 8000});
      await expect(clarification).toHaveCount(0);
      await page.setViewportSize({ width: 1440, height: 1000 });
      await page.getByRole("button", { name: "Switch to dark theme" }).click();
      await expect(inspector.getByText("Review checked changes").or(inspector.getByText("Retry task"))).toBeVisible({ timeout: 720000 });
      await expect(inspector.getByText("Review checked changes")).toBeEnabled();
      await page.reload();
      await page.getByRole("button", { name: /Fix addition.*paused/ }).click();
      await inspector.getByText("Review checked changes").click();
      await expect(inspector.getByLabel("Proposed changes")).toContainText("add", { timeout: 15000 });
      await expect(inspector).toContainText("skills/arithmetic/SKILL.md");
      await expect(inspector).toContainText("npm run build");
      await expect(inspector).toContainText("npm test");
      await expect(inspector).toContainText("Automatic repairs");
      await expect(inspector).toContainText(/Implementation · gpt-/);
      await inspector.getByText(/System 1 · gpt-/).first().click({ timeout: 10000 });
      await expect(inspector.getByText(/Files prioritized/).first()).toBeVisible();
      await expect(inspector).toContainText(/Codex session · [1-9] turn/);
      await page.screenshot({ path: resolve(evidence, "board-review.png"), fullPage: true });
      await inspector.getByText("Commit to new branch").click();
      await expect(inspector).toContainText("Integration pending.", { timeout: 20000 });
      await expect(inspector).toContainText("Branch tests passed.");
      await page.reload();
      await page.getByRole("button", { name: /Fix addition.*completed/ }).click();
      await expect(inspector).toContainText("Branch tests passed.");
      await inspector.getByText("Review local merge").click();
      await expect(inspector.getByLabel("Changes to integrate")).toContainText("add", { timeout: 20000 });
      const approveMerge = inspector.getByText("Approve local merge");
      await approveMerge.focus();
      await expect(approveMerge).toBeFocused();
      await page.screenshot({ path: resolve(evidence, "merge-dark.png"), fullPage: true });
      await page.getByRole("button", { name: "Switch to light theme" }).click();
      await page.screenshot({ path: resolve(evidence, "merge-light.png"), fullPage: true });
      await page.setViewportSize({ width: 390, height: 844 });
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
      await page.setViewportSize({ width: 1440, height: 1000 });
      await approveMerge.click();
      await expect(page.getByRole("button", { name: /Fix addition.*merged/ })).toBeVisible({ timeout: 20000 });
      await page.reload();
      await page.getByRole("button", { name: /Fix addition.*merged/ }).click();
      await expect(inspector).toContainText("Merged locally");
      expect(execFileSync("git", ["rev-parse", integration], { cwd: repo, encoding: "utf8" }).trim()).not.toBe(main.commit_sha);
      expect(execFileSync("git", ["rev-parse", "HEAD"], { cwd: repo, encoding: "utf8" }).trim()).toBe(main.commit_sha);
    }
  } finally {
    await page.close();
    await rm(repo, { recursive: true, force: true, maxRetries: 6, retryDelay: 250 });
  }
});

test("the board opens branch changes for the selected task and keeps the revision on mobile", async ({ page, request }) => {
  test.setTimeout(90_000);
  const root = await mkdtemp(join(tmpdir(), "graphsync-navigation-"));
  const repo = join(root, "inventory-service");
  const headers = { Authorization: "Bearer " + process.env.GRAPHSYNC_TEST_TOKEN };
  try {
    await mkdir(repo);
    await mkdir(evidence, { recursive: true });
    git(repo, "init", "--initial-branch=main");
    await writeFile(join(repo, "stock.py"), "def available(stock, reserved):\n    return stock - reserved\n");
    git(repo, "add", ".");
    git(repo, "commit", "-m", "Calculate available inventory");
    git(repo, "branch", "feature/stock-alerts");
    const ref = "refs/heads/feature/stock-alerts";
    const registration = await request.post(upstream, {
      headers, data: { repo_root: repo, integration_ref: "refs/heads/main", goal: "Improve restock alerts" },
    });
    expect(registration.status()).toBe(201);
    const project: Project = await registration.json();
    const base = upstream + "/" + project.id;
    const tasks = [
      ["Prevent duplicate alerts", "Send at most one notification when a restock event is retried."],
      ["Handle reserved stock", "Exclude reserved units from the available count."],
      ["Test reorder thresholds", "Cover zero stock and the exact threshold."],
    ].map(([title, criterion]) => ({ id: randomUUID(), title, acceptance: [criterion], target_ref: ref }));
    const draft = await request.post(base + "/plans", {
      headers, data: { requirements: "Make stock alerts reliable.", tasks },
    });
    expect(draft.status(), await draft.text()).toBe(201);
    const plan = await draft.json();
    const approval = await request.post(base + "/plans/" + plan.id + "/approve", {
      headers, data: { expected_version: plan.version },
    });
    expect(approval.status()).toBe(200);
    const run = await request.post(base + "/runs", {
      headers: { ...headers, "Idempotency-Key": randomUUID() },
      data: { plan_id: plan.id, expected_version: (await approval.json()).version },
    });
    expect(run.status(), await run.text()).toBe(201);
    await page.goto("/projects/" + project.id + "/board?branch=" + encodeURIComponent(ref));
    await expect(page.getByText("Live updates connected", { exact: false })).toBeVisible();
    const branch = page.getByLabel("Branch snapshot");
    const selected = await branch.inputValue();
    await page.getByRole("button", { name: /Prevent duplicate alerts/ }).click();
    const inspector = page.getByRole("region", { name: "Task details" });
    const link = inspector.getByRole("link", { name: "Open branch changes" });
    const details = inspector.locator("dl").first();
    const box = (await details.boundingBox())!;
    expect((await link.boundingBox())!.y).toBeGreaterThan(box.y + box.height);
    await page.evaluate(() => window.scrollTo(0, 0));
    await page.screenshot({ path: resolve(evidence, "board-connected.png"), fullPage: true });
    await link.click();
    await expect(page.getByRole("region", { name: "Branch history" })).toBeVisible();
    expect(new URL(page.url()).searchParams.get("task")).toBe(tasks[0].id);
    await expect(branch).toHaveValue(selected);
    await page.setViewportSize({ width: 390, height: 844 });
    await page.getByLabel("Workspace view").selectOption("board");
    await expect(branch).toHaveValue(selected);
    await expect(page.getByRole("button", { name: /Prevent duplicate alerts/ })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  } finally {
    await page.close();
    await rm(root, { recursive: true, force: true });
  }
});
