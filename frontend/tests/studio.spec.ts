import { expect, test } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { mkdir, mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { basename, dirname, join, resolve } from "node:path";
import type { KnowledgeMap } from "../app/studio-data";
import type { BranchInventory, Project } from "../lib/workspace";

const api = "http://127.0.0.1:8042/api/v1/projects";
const origin = "http://127.0.0.1:3042";
const evidence = resolve(process.cwd(), "../.graphsync/evidence/studio");
const main = "refs/heads/main";
const skillRoot = join(tmpdir(), "graphsync-studio-skills");
const source = [
  "def helper():",
  "    return 42",
  "",
  "def login():",
  "    return helper()",
  "",
].join("\n");

function git(cwd: string, ...args: string[]) {
  return execFileSync("git", [
    "-c", "user.name=GraphSync Studio Test", "-c", "user.email=test@example.invalid", ...args,
  ], { cwd, stdio: "pipe", encoding: "utf8" }).trim();
}

test("reviews branch changes, semantic history, answers and local models from live evidence", async ({ page, request }) => {
  test.setTimeout(300_000);
  await mkdir(evidence, { recursive: true });
  const repo = await mkdtemp(join(tmpdir(), "graphsync-studio-repo-"));
  const skillFolder = join(skillRoot, "local-studio-skill");
  const headers = { Authorization: `Bearer ${process.env.GRAPHSYNC_TEST_TOKEN}` };
  try {
    git(repo, "init", "--initial-branch=main");
    await writeFile(join(repo, "auth.py"), source, "utf8");
    git(repo, "add", "--all");
    git(repo, "commit", "-m", "Add authentication");
    await writeFile(join(repo, "auth.py"), source + "def extra():\n    return 7\n", "utf8");
    git(repo, "add", "--all");
    git(repo, "commit", "-m", "Add extra helper");
    git(repo, "branch", "feature/review");
    await writeFile(join(repo, "auth.py"), source + "def draft():\n    return 1\n", "utf8");

    await mkdir(skillFolder, { recursive: true });
    await writeFile(join(skillFolder, "SKILL.md"), [
      "---", "name: local studio skill", "description: Review local evidence", "version: 1.0", "---",
      "Local skill body is available in this workspace.",
    ].join("\n"), "utf8");

    const registered = await request.post(api, {
      headers, data: { repo_root: repo, integration_ref: main, goal: "Review local knowledge evidence." },
    });
    expect(registered.status(), await registered.text()).toBe(201);
    const project: Project = await registered.json();

    const denied = await request.get(`${api}/${project.id}/changes?ref=${encodeURIComponent(main)}`);
    expect(denied.status()).toBe(401);
    const crossOrigin = await request.post(
      `${origin}/api/workspace/projects/${project.id}/knowledge/map/refresh`,
      { headers: { Origin: "https://example.invalid" }, data: { ref: main, commit: "0".repeat(40) } },
    );
    expect(crossOrigin.status()).toBe(403);

    await page.goto(`/projects/${project.id}/changes`);
    await expect(page.getByRole("heading", { level: 1, name: "Changes" })).toBeVisible();
    const timeline = page.getByRole("region", { name: "Branch history" });
    await expect(timeline.getByRole("button", { name: /Add extra helper/ })).toBeVisible();
    await expect(timeline.getByRole("button", { name: /Working tree/ })).toBeVisible();
    await timeline.getByRole("button", { name: /Working tree/ }).click();
    const inspector = page.getByRole("region", { name: "Change inspector" });
    await expect(inspector).toContainText("Provisional worktree");
    await expect(inspector).toContainText("+def draft():");
    await expect(inspector).toContainText("No recorded model operation");
    await page.screenshot({ path: resolve(evidence, "changes-light.png"), fullPage: true });

    const ask = page.getByRole("region", { name: "Ask about this revision" });
    await ask.getByRole("textbox").fill("What changed in the worktree?");
    await ask.getByRole("button", { name: "Ask Knowledge" }).click();
    const answer = page.locator(".answer-panel").first();
    await expect(answer).toBeVisible({ timeout: 180_000 });
    await expect(answer.locator(".run-trace")).toContainText("ok");
    await expect(answer.locator(".answer-text")).not.toBeEmpty();
    await page.screenshot({ path: resolve(evidence, "ask-answer.png"), fullPage: true });

    await inspector.getByRole("link", { name: /Explore this revision in Knowledge map/ }).click();
    await expect(page.getByRole("heading", { level: 1, name: "Knowledge map" })).toBeVisible();
    const build = page.getByRole("button", { name: "Build semantic map" });
    await expect(build).toBeVisible();
    await build.click();
    const map = page.getByRole("region", { name: "Knowledge map" });
    await expect(map.locator(".map-state")).not.toHaveText("pending", { timeout: 180_000 });
    await expect(map.getByRole("tab", { name: /Code/ })).toBeVisible();
    const codeTab = map.getByRole("tab", { name: /Code/ });
    await codeTab.click();
    await expect(map.locator(".map-row").first()).toBeVisible();
    const firstItem = map.locator(".map-row").first();
    await firstItem.click();
    const evidencePanel = page.getByRole("region", { name: "Selected map evidence" });
    await expect(evidencePanel).toBeVisible();
    await evidencePanel.getByRole("button", { name: "Mark reviewed" }).click();
    await expect(evidencePanel.locator(".map-status").first()).toHaveText("reviewed");
    await evidencePanel.getByText(/Review history/).click();
    await expect(evidencePanel.locator(".map-history li").first()).toBeVisible();
    await page.screenshot({ path: resolve(evidence, "map-reviewed.png"), fullPage: true });

    await evidencePanel.getByRole("textbox", { name: "Description" }).focus();
    await page.keyboard.press("Tab");
    await expect(page.locator(":focus")).toHaveCSS("outline-style", "solid");
    await page.screenshot({ path: resolve(evidence, "map-focus.png"), fullPage: true });
    await page.getByRole("button", { name: "Switch to dark theme" }).click();
    await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
    await page.screenshot({ path: resolve(evidence, "map-dark.png"), fullPage: true });
    await page.setViewportSize({ width: 390, height: 844 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
    await page.screenshot({ path: resolve(evidence, "map-mobile.png"), fullPage: true });
    await page.setViewportSize({ width: 1440, height: 900 });

    await page.getByRole("link", { name: "Local models" }).click();
    await expect(page.getByRole("heading", { level: 2, name: "Ollama providers" })).toBeVisible();
    const cards = page.locator(".model-card");
    await expect(cards).toHaveCount(3);
    await expect(cards.first()).toContainText("ready");
    await page.screenshot({ path: resolve(evidence, "models-dark.png"), fullPage: true });
    await page.getByRole("button", { name: "Switch to light theme" }).click();

    await page.getByRole("link", { name: "Project skills" }).click();
    await expect(page.getByRole("heading", { level: 3, name: "External sources" })).toBeVisible();
    await page.getByText("Add a source").click();
    await page.getByRole("combobox", { name: "Source type" }).selectOption("folder");
    await page.getByRole("textbox", { name: "Absolute folder path" }).fill(skillFolder);
    await page.getByRole("button", { name: "Add source" }).click();
    const sourceRow = page.locator(".skills-source-row").filter({ hasText: "Local folder" });
    await expect(sourceRow).toBeVisible();
    await expect(sourceRow).toContainText("Available");
    const discovered = page.getByRole("list", { name: "Discovered project skills" });
    await expect(discovered).toContainText("local studio skill");
    await discovered.getByRole("button", { name: "Review", exact: true }).click();
    await expect(page.getByLabel("Redacted skill excerpt")).toContainText("Local skill body");
    await expect(discovered).toContainText("Disabled");
    await discovered.getByRole("button", { name: "Close excerpt" }).click();
    await discovered.getByRole("button", { name: "Enable local studio skill" }).click();
    await expect(discovered.getByRole("listitem").filter({ hasText: "local studio skill" })).toContainText("Enabled");

    await page.getByRole("textbox", { name: "Task purpose" }).fill("review local evidence");
    await page.getByRole("button", { name: "Rank enabled skills" }).click();
    const ranking = page.getByRole("status").filter({ hasText: "ollama" });
    await expect(ranking).toBeVisible({ timeout: 120_000 });
    await expect(ranking).toContainText("d1-omni:latest");
    await expect(ranking).toContainText(/used|fallback|abstained/);
    await page.screenshot({ path: resolve(evidence, "skills-source.png"), fullPage: true });

    const inventory: BranchInventory = await (await request.get(`${api}/${project.id}/branches`, { headers })).json();
    const snapshot = inventory.snapshots.find((entry) => entry.ref === main)!;
    const mapRead = await request.get(`${api}/${project.id}/knowledge/map?${new URLSearchParams({
      ref: main, commit: snapshot.commit_sha,
    })}`, { headers });
    expect(mapRead.status()).toBe(200);
    expect((await mapRead.json()).items.length).toBeGreaterThan(0);
  } finally {
    const target = resolve(repo);
    if (dirname(target) === resolve(tmpdir()) && basename(target).startsWith("graphsync-studio-repo-")) {
      await rm(target, { recursive: true, force: true });
    }
  }
});

test("generates and reopens a feature map with the local extraction model", async ({ page, request }) => {
  test.skip(process.env.GRAPHSYNC_CAPTURE_FEATURES !== "1", "Opt in to real model inference on a local repository");
  test.setTimeout(360_000);
  const repo = resolve(process.env.GRAPHSYNC_FEATURE_REPO || "..");
  const ref = git(repo, "symbolic-ref", "HEAD");
  const capture = join(evidence, basename(repo));
  await mkdir(capture, { recursive: true });
  const registered = await request.post(api, {
    headers: { Authorization: `Bearer ${process.env.GRAPHSYNC_TEST_TOKEN}` },
    data: { repo_root: repo, integration_ref: ref, goal: "Review model-proposed project features." },
  });
  expect(registered.status(), await registered.text()).toBe(201);
  const project: Project = await registered.json();
  await page.goto(`/projects/${project.id}/graph`);
  await page.getByRole("link", { name: "Open feature map" }).click();
  const panel = page.getByRole("region", { name: "Feature map", exact: true });
  const generate = panel.getByRole("button", { name: "Generate feature map" });
  await expect(generate).toBeEnabled();
  const generated = page.waitForResponse(response => response.url().endsWith("/knowledge/map/refresh"), { timeout: 300_000 });
  await generate.click();
  const response = await generated;
  expect(response.status(), await response.text()).toBe(200);
  const map: KnowledgeMap = await response.json();
  expect(map.ref).toBe(ref);
  expect(map.commit).toBe(git(repo, "rev-parse", ref));
  const proposals = (map.items ?? []).filter(item => item.kind === "feature" && item.model);
  expect(proposals.length, map.error ?? "local extractor produced no anchored features").toBeGreaterThan(0);
  const tree = new Set(git(repo, "ls-tree", "-r", "--name-only", map.commit).split("\n"));
  const items = map.items ?? [];
  for (const feature of proposals) {
    expect(tree.has(feature.path), feature.path).toBe(true);
    const edge = items.find(item => item.source === feature.id && item.relation === "implemented_by");
    const symbol = items.find(item => item.kind === "code" && item.id === edge?.target);
    expect(symbol?.path).toBe(feature.path);
    expect(symbol?.start_line).toBe(feature.start_line);
    expect(symbol?.content_hash).toBe(feature.content_hash);
  }
  await writeFile(join(capture, "generation.json"), JSON.stringify({
    ref, commit: map.commit, state: map.state, features: proposals.map(({ name, path, start_line, model }) => ({ name, path, start_line, model })),
  }, null, 2));
  const list = panel.getByRole("list", { name: "Extracted features" });
  await expect(list.getByRole("button")).toHaveCount(proposals.length);
  const index = Math.min(1, proposals.length - 1);
  const button = list.getByRole("button").nth(index);
  await button.focus();
  await page.keyboard.press("Enter");
  await expect(button).toHaveAttribute("aria-pressed", "true");
  await expect(button).toHaveCSS("outline-style", "solid");
  const detail = panel.getByRole("article", { name: "Feature implementation" });
  await expect(detail).toContainText(proposals[index].name);
  await expect(detail).toContainText(proposals[index].model!.split("@")[0]);
  await expect(detail).toContainText(proposals[index].path);
  await expect(detail.getByText("Implemented by", { exact: true })).toBeVisible();
  await expect(detail.getByLabel("Source excerpt").first()).toBeVisible();
  await panel.screenshot({ path: resolve(capture, "feature-map-light.png") });
  await page.reload();
  await expect(list.getByRole("button")).toHaveCount(proposals.length);
  await page.getByRole("button", { name: "Switch to dark theme" }).click();
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await panel.screenshot({ path: resolve(capture, "feature-map-dark-mobile.png") });
  const branch = page.getByRole("combobox", { name: "Branch snapshot" });
  if (await branch.locator("option").count() > 1) {
    await branch.selectOption({ index: 1 });
    await expect(generate).toBeEnabled();
    await expect(list).toHaveCount(0);
  }
  await page.route("**/api/workspace/projects/*/knowledge/map?*", route => route.fulfill({
    status: 403, contentType: "application/json",
    body: JSON.stringify({ code: "permission_denied", message: "Access denied for this map" }),
  }));
  await page.reload();
  await expect(panel.getByRole("alert")).toHaveText("Access denied for this map");
  await expect(list).toHaveCount(0);
  await panel.screenshot({ path: resolve(capture, "feature-map-denied.png") });
  await page.unroute("**/api/workspace/projects/*/knowledge/map?*");
  await panel.getByRole("button", { name: "Retry loading" }).click();
  await expect(panel.getByRole("alert")).toHaveCount(0);
});
