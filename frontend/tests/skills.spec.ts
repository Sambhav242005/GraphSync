import { expect, test } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { mkdir, mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { basename, dirname, join, resolve } from "node:path";
import type { BranchInventory, Project } from "../lib/workspace";
import type { SkillListView } from "../lib/skills";

const api = "http://127.0.0.1:8042/api/v1/projects";
const evidence = resolve(process.cwd(), "../.graphsync/evidence/skills");
const main = "refs/heads/main";
const secret = "ghp_" + "q".repeat(30);

function git(cwd: string, ...args: string[]) {
  return execFileSync("git", [
    "-c", "user.name=GraphSync Skills Test", "-c", "user.email=test@example.invalid", ...args,
  ], { cwd, stdio: "pipe", encoding: "utf8" }).trim();
}

test("reviews committed skills with versioned selection and local advisory fallback", async ({ page, request }) => {
  test.setTimeout(60_000);
  const repo = await mkdtemp(join(tmpdir(), "graphsync-skills-repo-"));
  const headers = { Authorization: `Bearer ${process.env.GRAPHSYNC_TEST_TOKEN}` };
  try {
    git(repo, "init", "--initial-branch=main");
    const alpha = join(repo, ".claude", "skills", "alpha");
    const beta = join(repo, "skills", "beta");
    await mkdir(alpha, { recursive: true });
    await mkdir(beta, { recursive: true });
    await writeFile(join(alpha, "SKILL.md"), [
      "---", "name: alpha skill", "description: Inspect alpha", "version: 1.0", "---",
      "Alpha body is present in the checkout.",
      `Never expose ${secret} to a model.`,
    ].join("\n"));
    await writeFile(join(beta, "SKILL.md"), [
      "---", "name: beta skill", "description: Inspect beta", "version: 2.0", "---",
      "Beta body stays in the checkout.",
    ].join("\n"));
    git(repo, "add", "--all");
    git(repo, "commit", "-m", "Add project skills");

    const registration = await request.post(api, {
      headers, data: { repo_root: repo, integration_ref: main, goal: "Review project skills." },
    });
    expect(registration.status(), await registration.text()).toBe(201);
    const project: Project = await registration.json();
    const scopeUrl = (snapshot: { id: string; ref: string; commit_sha: string }) =>
      new URLSearchParams({ snapshot: snapshot.id, ref: snapshot.ref, commit: snapshot.commit_sha });
    const inventory = await request.get(`${api}/${project.id}/branches`, { headers });
    expect(inventory.status()).toBe(200);
    const branches: BranchInventory = await inventory.json();
    const snapshot = branches.snapshots.find((entry) => entry.ref === main)!;
    const query = scopeUrl(snapshot);
    const denied = await request.get(`${api}/${project.id}/skills?${query}`);
    expect(denied.status()).toBe(401);

    await page.goto(`/projects/${project.id}/board`);
    await page.getByRole("link", { name: "Project skills" }).click();
    await expect(page.getByRole("heading", { level: 1, name: "Project skills" })).toBeVisible();
    const list = page.getByRole("list", { name: "Discovered project skills" });
    await expect(list.getByRole("listitem")).toHaveCount(2);
    const row = list.getByRole("listitem").filter({ hasText: "alpha skill" });
    await expect(row).toContainText("Disabled");
    await page.screenshot({ path: resolve(evidence, "skills-light.png"), fullPage: true });

    await row.getByRole("button", { name: "Enable alpha skill" }).click();
    await expect(row).toContainText("Enabled");
    await row.getByRole("button", { name: "Review" }).click();
    const excerpt = page.getByLabel("Redacted skill excerpt");
    await expect(excerpt).toContainText("Alpha body");
    await expect(excerpt).not.toContainText(secret);
    await expect(page.getByText("Credentials masked")).toBeVisible();

    await page.getByRole("textbox", { name: "Task purpose" }).fill("review alpha skill");
    await page.getByRole("combobox", { name: "Decision provider" }).selectOption("rules");
    await page.getByRole("button", { name: "Rank enabled skills" }).click();
    const result = page.getByRole("status").filter({ hasText: "local-fallback" });
    await expect(result).toBeVisible();
    await expect(result).toContainText("not_requested");

    const before: SkillListView = await (await request.get(`${api}/${project.id}/skills?${query}`, { headers })).json();
    const alphaEntry = before.entries.find((entry) => entry.name === "alpha skill")!;
    expect(alphaEntry.enabled).toBe(true);
    await writeFile(join(alpha, "SKILL.md"), [
      "---", "name: alpha skill", "description: Inspect alpha", "version: 1.1", "---",
      "Revised body.",
    ].join("\n"));
    git(repo, "add", "--all");
    git(repo, "commit", "-m", "Revise alpha");
    const staleScope = await request.get(`${api}/${project.id}/skills?${query}`, { headers });
    expect(staleScope.status()).toBe(409);
    expect((await staleScope.json()).code).toBe("snapshot_changed");
    const refreshed: BranchInventory = await (await request.get(`${api}/${project.id}/branches`, { headers })).json();
    const current = refreshed.snapshots.find((entry) => entry.ref === main)!;
    const stale = await request.post(`${api}/${project.id}/skills/selection`, {
      headers, data: {
        snapshot_id: current.id, ref: current.ref, commit_sha: current.commit_sha,
        path: alphaEntry.path, expected_version: 1, expected_content_hash: alphaEntry.content_hash,
        enabled: true,
      },
    });
    expect(stale.status()).toBe(409);
    const after: SkillListView = await (await request.get(`${api}/${project.id}/skills?${scopeUrl(current)}`, { headers })).json();
    const pinned = after.entries.find((entry) => entry.name === "alpha skill")!;
    expect(pinned.review_required).toBe(true);
    expect(pinned.enabled).toBe(false);
    expect(pinned.selection_version).toBe(1);

    await page.getByRole("button", { name: "Refresh skills" }).click();
    await expect(page.getByRole("alert").filter({ hasText: "Skills unavailable" })).toBeVisible();
    await page.screenshot({ path: resolve(evidence, "skills-error.png"), fullPage: true });
    await page.getByRole("button", { name: "Refresh branches" }).click();
    await expect(row).toContainText("Review required");
    await row.getByRole("button", { name: "Review" }).click();
    await expect(excerpt).toContainText("Revised body");
    await page.getByRole("button", { name: "Confirm current revision" }).click();
    await expect(row).toContainText("Enabled");

    await page.getByRole("button", { name: "Switch to dark theme" }).click();
    await page.screenshot({ path: resolve(evidence, "skills-dark.png"), fullPage: true });
    await page.setViewportSize({ width: 420, height: 900 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(420);
    await page.screenshot({ path: resolve(evidence, "skills-narrow.png"), fullPage: true });
    await page.getByRole("button", { name: "Refresh skills" }).focus();
    await page.keyboard.press("Tab");
    await expect(page.locator(":focus")).toHaveCSS("outline-style", "solid");
    await page.screenshot({ path: resolve(evidence, "skills-focus.png"), fullPage: true });
  } finally {
    const target = resolve(repo);
    if (dirname(target) === resolve(tmpdir()) && basename(target).startsWith("graphsync-skills-repo-")) {
      await rm(target, { recursive: true, force: true });
    }
  }
});
