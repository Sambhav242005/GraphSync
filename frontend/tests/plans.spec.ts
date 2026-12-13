import { expect, test } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { basename, dirname, join, resolve } from "node:path";

const evidence = resolve(process.cwd(), "../.graphsync/evidence/t15-plans");

test("drafts, validates, edits and approves a plan before creating live board tasks", async ({ page, request }) => {
  test.setTimeout(60_000);
  const repo = await mkdtemp(join(tmpdir(), "graphsync-plan-repo-"));
  try {
    const git = (...args: string[]) => execFileSync("git", [
      "-c", "user.name=GraphSync Test", "-c", "user.email=test@example.invalid", ...args,
    ], { cwd: repo });
    git("init", "--initial-branch=main");
    git("commit", "--allow-empty", "-m", "Plan test revision");
    const created = await request.post("http://127.0.0.1:8042/api/v1/projects", {
      headers: { Authorization: `Bearer ${process.env.GRAPHSYNC_TEST_TOKEN}` },
      data: { repo_root: repo, integration_ref: "refs/heads/main", goal: "Verify plan authoring." },
    });
    expect(created.status()).toBe(201);
    const { id } = await created.json();

    await page.goto(`/projects/${id}/board`);
    await page.getByRole("link", { name: "Plans", exact: true }).click();
    await expect(page.getByRole("heading", { name: "No plans yet" })).toBeVisible();
    const create = page.getByRole("button", { name: "New plan" });
    await create.focus();
    await page.keyboard.press("Shift+Tab");
    await page.keyboard.press("Tab");
    await expect(create).toBeFocused();
    await expect(create).toHaveCSS("outline-style", "solid");
    await page.keyboard.press("Enter");

    await page.getByLabel("Requirements").fill("Keep service changes scoped");
    const first = page.getByRole("group", { name: "Task 1", exact: true });
    await first.getByLabel("Title").fill("Review service behavior");
    await first.getByLabel("Acceptance criteria").fill("Check the reviewed branch.");
    await first.getByLabel("Planned paths").fill("app/service.py");
    await page.getByRole("button", { name: "Add task" }).click();
    const second = page.getByRole("group", { name: "Task 2", exact: true });
    await second.getByLabel("Title").fill("Record a decision");
    await second.getByLabel("Acceptance criteria").fill("Keep original evidence.");
    await first.getByLabel("Record a decision").check();
    await second.getByLabel("Review service behavior").check();
    await page.getByRole("button", { name: "Save draft" }).click();
    await expect(page.getByRole("alert").filter({ hasText: "Task dependencies contain a cycle" })).toBeVisible();
    await page.screenshot({ path: resolve(evidence, "plan-error.png"), fullPage: true });

    await first.getByLabel("Record a decision").uncheck();
    await page.getByRole("button", { name: "Save draft" }).click();
    await expect(page.getByText("Draft saved.")).toBeVisible();
    await expect(page.getByRole("button", { name: "Start run" })).toHaveCount(0);
    await page.getByRole("button", { name: "Edit draft" }).click();
    await page.getByLabel("Requirements").fill("Keep the reviewed change scoped");
    await page.screenshot({ path: resolve(evidence, "plan-light.png"), fullPage: true });
    await page.getByRole("button", { name: "Save draft" }).click();
    await expect(page.getByRole("heading", { name: "Keep the reviewed change scoped" })).toBeVisible();

    await page.getByRole("button", { name: "Switch to dark theme" }).click();
    await page.setViewportSize({ width: 390, height: 844 });
    await page.getByRole("button", { name: "Approve plan" }).click();
    await expect(page.getByText("Plan approved.")).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
    await page.screenshot({ path: resolve(evidence, "plan-dark-mobile.png"), fullPage: true });
    await page.getByRole("button", { name: "Start run" }).click();
    await expect(page.getByRole("heading", { name: "Task board" })).toBeVisible();
    await expect(page.getByRole("button", { name: /Review service behavior.*ready.*Codex$/ })).toBeVisible();
    await expect(page.getByRole("button", { name: /Record a decision.*queued.*Codex$/ })).toBeVisible();
  } finally {
    const target = resolve(repo);
    if (dirname(target) === resolve(tmpdir()) && basename(target).startsWith("graphsync-plan-repo-")) {
      await rm(target, { recursive: true, force: true });
    }
  }
});
