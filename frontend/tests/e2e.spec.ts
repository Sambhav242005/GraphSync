import { expect, test, type Route } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { execFileSync } from "node:child_process";
import { mkdir, mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { basename, dirname, join, resolve } from "node:path";
import type { BranchInventory, Project } from "../lib/workspace";

// Requires lead to add the `e2e` mode to playwright.config.ts (see docs/COMPARISON.md).
// This spec uses the real local Next.js proxy and backend; it does not stub responses.
const apiPort = process.env.GRAPHSYNC_TEST_API_PORT ?? "8042";
const origin = process.env.GRAPHSYNC_TEST_ORIGIN ?? "http://127.0.0.1:3042";
const upstream = `http://127.0.0.1:${apiPort}/api/v1/projects`;
const evidence = resolve(process.cwd(), "../.graphsync/evidence/e2e");
const main = "refs/heads/main";
const feature = "refs/heads/feature/compare";

function git(cwd: string, ...args: string[]) {
  return execFileSync("git", [
    "-c", "user.name=GraphSync E2E Test", "-c", "user.email=test@example.invalid",
    "-c", "core.autocrlf=false", ...args,
  ], { cwd, stdio: "pipe", encoding: "utf8" }).trim();
}

test("walks a real local project through the workspace with scoped denials", async ({ page, request }) => {
  test.setTimeout(180_000);
  await mkdir(evidence, { recursive: true });
  const repo = await mkdtemp(join(tmpdir(), "graphsync-e2e-repo-"));
  const headers = { Origin: origin };
  try {
    git(repo, "init", "--initial-branch=main");
    await writeFile(join(repo, "stock.py"), [
      "def integration_stock():", "    return 1", "", "def inventory_summary():",
      "    return integration_stock()", "",
    ].join("\n"), "utf8");
    git(repo, "add", "--all");
    git(repo, "commit", "-m", "Add stock helpers");
    git(repo, "branch", feature.replace("refs/heads/", ""));
    git(repo, "switch", feature.replace("refs/heads/", ""));
    await writeFile(join(repo, "feature_stock.py"), "def branch_stock():\n    return 2\n", "utf8");
    git(repo, "add", "--all");
    git(repo, "commit", "-m", "Add branch stock");
    git(repo, "switch", "main");
    // A real dirty worktree gives the Changes page a provisional revision to show.
    await writeFile(join(repo, "stock.py"), "def integration_stock():\n    return 3\n", "utf8");

    // 1. Register through the browser (the authenticated same-origin workspace proxy).
    await page.goto("/");
    await expect(page.getByRole("heading", { level: 1, name: "Projects" })).toBeVisible();
    await expect(page.getByText("Fixture mode", { exact: true })).toHaveCount(0);
    await page.getByText("Register project", { exact: true }).click();
    await page.getByLabel("Repository path").fill(repo);
    await page.getByRole("textbox", { name: "Project goal" }).fill("Walk real local evidence.");
    const registered = page.waitForResponse(response =>
      response.url().endsWith("/api/workspace/projects") && response.request().method() === "POST");
    await page.getByRole("button", { name: "Register repository" }).click();
    const created = await registered;
    expect(created.status(), await created.text()).toBe(201);
    const project: Project = await created.json();

    // 2. Seed an approved run through the same proxy with two branch-scoped tasks.
    const leadId = randomUUID();
    const otherId = randomUUID();
    const planned = await request.post(`${origin}/api/workspace/projects/${project.id}/plans`, {
      headers, data: {
        requirements: "Inspect two branches from one approved plan.",
        tasks: [
          { id: leadId, title: "Review inventory on main", acceptance: ["Record stock."], target_ref: main },
          { id: otherId, title: "Verify branch stock", acceptance: ["Record branch stock."], target_ref: feature },
        ],
      },
    });
    expect(planned.status(), await planned.text()).toBe(201);
    const plan = await planned.json();
    const approved = await request.post(
      `${origin}/api/workspace/projects/${project.id}/plans/${plan.id}/approve`,
      { headers, data: { expected_version: plan.version } },
    );
    expect(approved.status(), await approved.text()).toBe(200);
    const run = await request.post(`${origin}/api/workspace/projects/${project.id}/runs`, {
      headers: { ...headers, "Idempotency-Key": randomUUID() },
      data: { plan_id: plan.id, expected_version: (await approved.json()).version },
    });
    expect(run.status(), await run.text()).toBe(201);

    // 3. Board and branch filters.
    await page.goto(`/projects/${project.id}/board`);
    await expect(page.getByRole("heading", { level: 1, name: "Task board" })).toBeVisible();
    const mainCard = page.getByRole("button", { name: /Review inventory on main/ });
    const featureCard = page.getByRole("button", { name: /Verify branch stock/ });
    await expect(mainCard).toBeVisible();
    await expect(featureCard).toHaveCount(0);
    const inventoryResponse = await request.get(
      `${origin}/api/workspace/projects/${project.id}/branches`, { headers },
    );
    expect(inventoryResponse.status()).toBe(200);
    const inventory: BranchInventory = await inventoryResponse.json();
    const featureSnapshot = inventory.snapshots.find(snapshot => snapshot.ref === feature)!;
    const mainSnapshot = inventory.snapshots.find(snapshot => snapshot.ref === main)!;
    const branchFilter = page.getByRole("combobox", { name: "Branch snapshot" });
    await branchFilter.selectOption(featureSnapshot.id);
    await expect(featureCard).toBeVisible();
    await expect(mainCard).toHaveCount(0);
    await page.getByRole("combobox", { name: "Status" }).selectOption("ready");
    await expect(featureCard).toBeVisible();
    await page.getByRole("combobox", { name: "Status" }).selectOption("");
    await featureCard.click();
    await expect(page.getByRole("region", { name: "Task details" })).toContainText("Record branch stock.");
    await page.screenshot({ path: resolve(evidence, "board-light.png"), fullPage: true });

    // 4. Changes: a committed revision and a real worktree overlay.
    await page.getByRole("link", { name: "Changes", exact: true }).click();
    await expect(page.getByRole("heading", { level: 1, name: "Changes" })).toBeVisible();
    const history = page.getByRole("region", { name: "Branch history" });
    await expect(history.getByRole("button", { name: /Add branch stock/ })).toBeVisible();
    await page.screenshot({ path: resolve(evidence, "changes-light.png"), fullPage: true });
    const timeline = await request.get(
      `${origin}/api/workspace/projects/${project.id}/changes?ref=${encodeURIComponent(main)}`, { headers },
    );
    expect(timeline.status(), await timeline.text()).toBe(200);
    expect((await timeline.json()).overlay).not.toBeNull();

    // 5. Living architecture: structural graph at the selected snapshot, plus the
    //    semantic projection shell. No semantic model build is requested here.
    await page.getByRole("link", { name: "Knowledge graph" }).click();
    await expect(page.getByRole("heading", { level: 1, name: "Knowledge graph" })).toBeVisible();
    await page.getByRole("button", { name: "Index revision", exact: true }).click();
    const nodeList = page.getByRole("list", { name: "Graph nodes" });
    await expect(nodeList.getByRole("button", { name: /integration_stock/ })).toBeVisible();
    await nodeList.getByRole("button", { name: /integration_stock/ }).click();
    await expect(page.getByRole("complementary", { name: "Source evidence" })).toContainText("integration_stock");
    await page.screenshot({ path: resolve(evidence, "architecture-light.png"), fullPage: true });

    // Deliberate, test-only interception of a local read to prove scope denial is visible.
    const denySnapshot = async (route: Route) => {
      const url = new URL(route.request().url());
      url.searchParams.set("snapshot", randomUUID());
      const response = await route.fetch({ url: url.toString() });
      expect(response.status()).toBe(409);
      await route.fulfill({ response });
    };
    await page.route("**/api/workspace/projects/*/knowledge/graph?*", denySnapshot);
    await page.getByRole("button", { name: "Refresh graph" }).click();
    await expect(page.getByRole("alert").filter({ hasText: "Graph unavailable" })).toContainText(/snapshot/i);
    await page.screenshot({ path: resolve(evidence, "architecture-denied.png"), fullPage: true });
    await page.unroute("**/api/workspace/projects/*/knowledge/graph?*", denySnapshot);
    await page.getByRole("button", { name: "Refresh graph" }).click();
    await expect(nodeList.getByRole("button", { name: /integration_stock/ })).toBeVisible();

    await page.getByRole("link", { name: "Knowledge map" }).click();
    await expect(page.getByRole("heading", { level: 1, name: "Knowledge map" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Build semantic map" })).toBeVisible();
    await page.screenshot({ path: resolve(evidence, "architecture-map-light.png"), fullPage: true });

    // 6. Chat settings available today: Ask Knowledge and local model provider health.
    //    No question is submitted and no model is invoked in this offline walkthrough.
    await page.getByRole("link", { name: "Ask Knowledge" }).click();
    await expect(page.getByRole("heading", { level: 1, name: "Ask Knowledge" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Ask Knowledge" })).toBeDisabled();
    await page.getByRole("textbox").fill("What changed in this revision?");
    await expect(page.getByRole("button", { name: "Ask Knowledge" })).toBeEnabled();
    await page.screenshot({ path: resolve(evidence, "chat-settings-light.png"), fullPage: true });
    await page.getByRole("link", { name: "Local models" }).click();
    await expect(page.getByRole("heading", { level: 2, name: "Ollama providers" })).toBeVisible();
    await expect(page.locator(".model-grid")).toBeVisible();
    await page.screenshot({ path: resolve(evidence, "chat-models-light.png"), fullPage: true });

    // 7. Capabilities available today: committed project skills and advisory provider choice.
    //    T39's full grant inspector is not implemented and is not claimed here.
    await page.getByRole("link", { name: "Project skills" }).click();
    await expect(page.getByRole("heading", { level: 1, name: "Project skills" })).toBeVisible();
    await expect(page.getByRole("combobox", { name: "Decision provider" })).toBeVisible();
    await page.getByRole("combobox", { name: "Decision provider" }).selectOption("rules");
    await expect(page.getByText("Advisory ranking")).toBeVisible();
    await page.screenshot({ path: resolve(evidence, "capabilities-light.png"), fullPage: true });

    // 8. Permission and scope denial through the authenticated proxy and upstream API.
    const unauthenticated = await request.get(upstream);
    expect(unauthenticated.status()).toBe(401);
    const crossOrigin = await request.post(
      `${origin}/api/workspace/projects/${project.id}/tasks/${leadId}/actions`,
      { headers: { Origin: "https://example.invalid" }, data: {} },
    );
    expect(crossOrigin.status()).toBe(403);
    expect((await crossOrigin.json()).code).toBe("workspace_origin_denied");
    const wrongScope = await request.get(`${origin}/api/workspace/projects/${project.id}/knowledge/graph?${
      new URLSearchParams({ snapshot: randomUUID(), ref: main, commit: mainSnapshot.commit_sha })
    }`, { headers });
    expect(wrongScope.status()).toBe(409);
    expect((await wrongScope.json()).code).toBe("snapshot_changed");

    // 9. Visual states: dark theme, keyboard focus and narrow layout.
    await page.goto(`/projects/${project.id}/board`);
    await branchFilter.selectOption(featureSnapshot.id);
    await branchFilter.focus();
    await page.keyboard.press("Tab");
    await expect(page.locator(":focus")).toHaveCSS("outline-style", "solid");
    await page.screenshot({ path: resolve(evidence, "board-focus.png"), fullPage: true });
    await page.getByRole("button", { name: "Switch to dark theme" }).click();
    await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
    await page.screenshot({ path: resolve(evidence, "board-dark.png"), fullPage: true });
    await page.setViewportSize({ width: 390, height: 844 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
    await page.screenshot({ path: resolve(evidence, "board-mobile.png"), fullPage: true });
  } finally {
    const target = resolve(repo);
    if (dirname(target) === resolve(tmpdir()) && basename(target).startsWith("graphsync-e2e-repo-")) {
      await rm(target, { recursive: true, force: true });
    }
  }
});
