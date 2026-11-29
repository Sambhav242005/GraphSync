import { expect, test } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { mkdir, mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { basename, dirname, join, resolve } from "node:path";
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
