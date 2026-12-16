import { expect, test, type Route } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { buildGraphAdjacency, traceGraphImpact } from "../app/graph-impact";
import type { BranchInventory, GraphSnapshot, Project } from "../lib/workspace";

const api = "http://127.0.0.1:8042/api/v1/projects";
const evidence = resolve(process.cwd(), "../.graphsync/evidence/graph");
const main = "refs/heads/main";
const feature = "refs/heads/feature/warehouse";

function git(cwd: string, ...args: string[]) {
  return execFileSync("git", [
    "-c", "user.name=GraphSync Graph Test", "-c", "user.email=test@example.invalid", ...args,
  ], { cwd, stdio: "pipe", encoding: "utf8" }).trim();
}

test("indexes real branch snapshots and opens their structural evidence", async ({ page, request }) => {
  test.setTimeout(60_000);
  const repo = await mkdtemp(join(tmpdir(), "graphsync-structure-repo-"));
  const headers = { Authorization: `Bearer ${process.env.GRAPHSYNC_TEST_TOKEN}` };
  try {
    git(repo, "init", "--initial-branch=main");
    const source = join(repo, "stock.py");
    await writeFile(source, [
      "def integration_stock():", "    return 1", "", "def inventory_summary():",
      "    return integration_stock() + external_quote()", "",
    ].join("\n"));
    git(repo, "add", "--", "stock.py");
    git(repo, "commit", "-m", "Index integration stock");
    git(repo, "switch", "-c", "feature/warehouse");
    await writeFile(source, [
      "def warehouse_stock():", "    return 2", "", "def warehouse_summary():",
      "    return warehouse_stock()", "",
    ].join("\n"));
    git(repo, "add", "--", "stock.py");
    git(repo, "commit", "-m", "Index warehouse stock");
    git(repo, "switch", "main");

    const registration = await request.post(api, {
      headers, data: { repo_root: repo, integration_ref: main, goal: "Inspect stock definitions by revision." },
    });
    expect(registration.status(), await registration.text()).toBe(201);
    const project: Project = await registration.json();
    const inventory = await request.get(`${api}/${project.id}/branches`, { headers });
    expect(inventory.status()).toBe(200);
    const branches: BranchInventory = await inventory.json();
    const integration = branches.snapshots.find((entry) => entry.ref === main)!;
    const warehouse = branches.snapshots.find((entry) => entry.ref === feature)!;
    const unauthorized = await request.get(`${api}/${project.id}/knowledge/graph?${new URLSearchParams({
      snapshot: integration.id, ref: main, commit: integration.commit_sha,
    })}`);
    expect(unauthorized.status()).toBe(401);

    await page.goto(`/projects/${project.id}/board`);
    await page.getByRole("link", { name: "Knowledge graph" }).click();
    await expect(page.getByRole("heading", { level: 1, name: "Knowledge graph" })).toBeVisible();
    await expect(page.getByRole("heading", { name: "This revision is not indexed" })).toBeVisible();
    await page.getByRole("button", { name: "Index revision", exact: true }).click();

    const nodeList = page.getByRole("list", { name: "Graph nodes" });
    const sourceEvidence = page.getByRole("complementary", { name: "Source evidence" });
    const overview = page.getByRole("region", { name: "Project overview" });
    await expect(overview.getByRole("combobox", { name: "Explore a source file" })).toContainText("stock.py");
    await overview.getByRole("button", { name: /inventory_summary/ }).click();
    await overview.getByRole("button", { name: "Inspect source", exact: true }).click();
    await expect(sourceEvidence).toBeFocused();
    await expect(sourceEvidence).toContainText("inventory_summary");
    const integrationStock = nodeList.getByRole("button", { name: /integration_stock/ });
    const warehouseStock = nodeList.getByRole("button", { name: /warehouse_stock/ });
    const map = page.getByRole("region", { name: "Repository map" });
    const impact = page.getByRole("region", { name: "Impact analysis" });
    await expect(map).toContainText("connections shown");
    await expect(map.getByRole("list", { name: "Connection styles" })).toContainText("Heuristic");
    expect(await map.locator(".kg-map-group").first().evaluate(group =>
      group.getBoundingClientRect().width)).toBeGreaterThan(50);
    await map.getByRole("button", { name: "Zoom in" }).click();
    await expect(map.getByRole("button", { name: "Reset graph zoom" })).toHaveText("125%");
    await map.getByRole("button", { name: "Reset graph zoom" }).click();
    await map.getByRole("button", { name: /integration_stock/ }).click();
    await expect(sourceEvidence).toContainText("integration_stock");
    await expect(map.getByRole("button", { name: /integration_stock/ })).toHaveAttribute("data-emphasis", "selected");
    await expect(map.getByRole("button", { name: /inventory_summary/ })).toHaveAttribute("data-emphasis", "neighbor");
    await map.getByRole("button", { name: "Neighbors" }).click();
    await expect(map.getByRole("button", { name: "Neighbors" })).toHaveAttribute("aria-pressed", "true");
    await expect(impact.getByRole("button", { name: /inventory_summary/ })).toBeVisible();
    await impact.getByRole("combobox", { name: "Depth" }).selectOption("1");
    await expect(impact.getByRole("button", { name: /inventory_summary/ })).toContainText("1 step");
    await impact.getByRole("button", { name: /inventory_summary/ }).click();
    await expect(sourceEvidence).toContainText("Line 5");
    await map.getByRole("button", { name: "Neighbors" }).click();
    await expect(integrationStock).toBeVisible();
    await expect(warehouseStock).toHaveCount(0);
    await page.getByRole("searchbox", { name: "Find a node" }).fill("integration_stock");
    await expect(nodeList.getByRole("button")).toHaveCount(1);
    await page.getByRole("combobox", { name: "Node type" }).focus();
    await page.keyboard.press("Tab");
    await expect(integrationStock).toBeFocused();
    await expect(integrationStock).toHaveCSS("outline-style", "solid");
    await page.keyboard.press("Enter");
    await expect(sourceEvidence).toContainText("stock.py");
    await expect(sourceEvidence).toContainText("Lines 1–2");
    await expect(sourceEvidence).toContainText(integration.commit_sha.slice(0, 12));
    await page.screenshot({ path: resolve(evidence, "graph-focus.png"), fullPage: true });

    await sourceEvidence.getByRole("button", { name: "Show source" }).click();
    await expect(sourceEvidence.getByLabel("Source excerpt")).toContainText("return 1");
    await sourceEvidence.getByRole("button", { name: "Draft replacement" }).click();
    await sourceEvidence.getByRole("textbox", { name: "Replacement" }).fill("def integration_stock(:\n    return 3");
    await sourceEvidence.getByRole("button", { name: "Preview edit" }).click();
    await expect(sourceEvidence.getByRole("status")).toContainText("Syntax failed");
    await sourceEvidence.getByRole("textbox", { name: "Replacement" }).fill("def integration_stock():\n    return 3");
    await sourceEvidence.getByRole("button", { name: "Preview edit" }).click();
    await expect(sourceEvidence.getByRole("status")).toContainText("Syntax passed");
    await expect(sourceEvidence.getByLabel("Proposed diff")).toContainText("+    return 3");
    expect(git(repo, "status", "--porcelain")).toBe("");

    await sourceEvidence.getByRole("button", { name: "Start shadow graph" }).click();
    await expect(sourceEvidence.getByText("Shadow graph · generation 1")).toBeVisible();
    await sourceEvidence.getByRole("textbox", { name: "Replacement" }).fill("def integration_stock_v2():\n    return 4");
    await sourceEvidence.getByRole("button", { name: "Update shadow graph" }).click();
    await expect(sourceEvidence.getByText("Shadow graph · generation 2")).toBeVisible();
    await expect(sourceEvidence.getByText("definition · integration_stock_v2")).toBeVisible();
    await sourceEvidence.getByRole("button", { name: "Preview edit" }).click();
    const commit = sourceEvidence.getByRole("button", { name: "Commit to new branch" });
    await expect(commit).toBeDisabled();
    await sourceEvidence.getByRole("checkbox", { name: /I approve this diff/ }).check();
    await commit.click();
    await expect(sourceEvidence.getByText(/Edit branch ready/)).toBeVisible();
    const editRef = git(repo, "for-each-ref", "--format=%(refname)", "refs/heads/factory/edits/");
    expect(editRef).toMatch(/^refs\/heads\/factory\/edits\//);
    expect(git(repo, "show", `${editRef}:stock.py`)).toContain("def integration_stock_v2():");
    expect(git(repo, "rev-parse", main)).toBe(integration.commit_sha);
    expect(git(repo, "status", "--porcelain")).toBe("");

    await page.getByText("Search by concept", { exact: true }).click();
    await page.getByRole("searchbox", { name: "Search code" }).fill("integration stock");
    await page.getByRole("button", { name: "Search", exact: true }).click();
    const searchResults = page.getByRole("list", { name: "Code search results" });
    await expect(searchResults.getByRole("button", { name: /integration_stock/ })).toBeVisible();
    await expect(page.getByText(/Local ranking/)).toBeVisible();
    await page.getByText("Search by concept", { exact: true }).click();

    await page.getByRole("searchbox", { name: "Find a node" }).clear();
    await nodeList.getByRole("button", { name: /inventory_summary/ }).click();
    await page.getByRole("region", { name: "Outgoing relationships" }).getByRole("button", { name: /external_quote/ }).click();
    await expect(sourceEvidence).toContainText("Unresolved");
    await expect(sourceEvidence).toContainText("Line 5");
    await expect(sourceEvidence).toContainText("UTF-8 offsets");
    await page.screenshot({ path: resolve(evidence, "graph-light.png"), fullPage: true });

    await page.getByRole("combobox", { name: "Branch snapshot" }).selectOption(warehouse.id);
    await expect(page.getByRole("heading", { name: "This revision is not indexed" })).toBeVisible();
    await expect(integrationStock).toHaveCount(0);
    await page.getByRole("button", { name: "Index revision", exact: true }).click();
    await expect(warehouseStock).toBeVisible();
    await expect(integrationStock).toHaveCount(0);
    await warehouseStock.click();
    await expect(sourceEvidence).toContainText(warehouse.commit_sha.slice(0, 12));
    await page.getByRole("button", { name: "Switch to dark theme" }).click();
    await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
    await page.screenshot({ path: resolve(evidence, "graph-dark.png"), fullPage: true });

    await page.setViewportSize({ width: 390, height: 844 });
    await expect(page.getByRole("combobox", { name: "Branch snapshot" })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
    await page.screenshot({ path: resolve(evidence, "graph-mobile.png"), fullPage: true });
    await page.setViewportSize({ width: 1440, height: 900 });

    const deny = async (route: Route) => {
      const url = new URL(route.request().url());
      url.searchParams.set("snapshot", randomUUID());
      const response = await route.fetch({ url: url.toString() });
      expect(response.status()).toBe(409);
      await route.fulfill({ response });
    };
    await page.route("**/api/workspace/projects/*/knowledge/graph?*", deny);
    await page.getByRole("button", { name: "Refresh graph" }).click();
    await expect(page.getByRole("alert").filter({ hasText: "Graph unavailable" })).toContainText(/snapshot/i);
    await expect(warehouseStock).toHaveCount(0);
    await page.screenshot({ path: resolve(evidence, "graph-denied.png"), fullPage: true });
    await page.unroute("**/api/workspace/projects/*/knowledge/graph?*", deny);
    await page.getByRole("button", { name: "Refresh graph" }).click();
    await expect(warehouseStock).toBeVisible();
  } finally {
    await page.close();
    await rm(repo, { recursive: true, force: true });
  }
});

test("captures the repository map for GraphSync itself", async ({ page, request }) => {
  test.skip(process.env.GRAPHSYNC_CAPTURE_GRAPH !== "1", "Opt-in visual evidence on the local GraphSync checkout");
  test.setTimeout(90_000);
  const root = resolve(process.cwd(), "..");
  const registration = await request.post(api, {
    headers: { Authorization: `Bearer ${process.env.GRAPHSYNC_TEST_TOKEN}` },
    data: { repo_root: root, integration_ref: main, goal: "Inspect GraphSync’s own repository map." },
  });
  expect(registration.status(), await registration.text()).toBe(201);
  const project: Project = await registration.json();
  await page.setViewportSize({ width: 1460, height: 1100 });
  await page.goto(`/projects/${project.id}/graph`);
  const indexed = page.waitForResponse(response => response.url().endsWith("/knowledge/graph/index") && response.ok());
  await page.getByRole("button", { name: "Index revision", exact: true }).click();
  const graph = await (await indexed).json() as GraphSnapshot;
  const map = page.getByRole("region", { name: "Repository map" });
  await expect(map).toBeVisible({ timeout: 60_000 });
  await expect(map.getByRole("button", { pressed: true }).first()).toBeVisible();
  const expand = map.getByRole("button", { name: /^Expand / }).first();
  await expand.focus();
  await page.keyboard.press("Enter");
  const collapse = map.getByRole("button", { name: /^Collapse / }).first();
  await expect(collapse).toHaveAttribute("aria-expanded", "true");
  await collapse.click();
  await map.getByRole("heading", { name: "Repository map" }).click();
  await map.screenshot({ path: resolve(evidence, "repository-diagram-light.png") });
  await page.screenshot({ path: resolve(evidence, "graphsync-repository-map-light.png") });
  await page.getByRole("button", { name: "Switch to dark theme" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await page.screenshot({ path: resolve(evidence, "graphsync-repository-map-dark.png") });

  await map.screenshot({ path: resolve(evidence, "repository-diagram-dark.png") });
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(map.locator(".kg-map-group").first()).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await map.screenshot({ path: resolve(evidence, "repository-diagram-mobile.png") });

  const start = performance.now();
  const adjacency = buildGraphAdjacency(graph);
  const adjacencyMs = performance.now() - start;
  for (const node of graph.nodes) traceGraphImpact(adjacency, node.id, "incoming", 3);
  const samples = Array.from({ length: 4_000 }, (_, index) => {
    const node = graph.nodes[index % graph.nodes.length];
    const before = performance.now();
    traceGraphImpact(adjacency, node.id, index % 2 ? "incoming" : "outgoing", 3);
    return performance.now() - before;
  }).sort((a, b) => a - b);
  await writeFile(resolve(evidence, "graphsync-impact-timing.json"), JSON.stringify({
    commit: graph.scope.commit_sha, nodes: graph.nodes.length, relationships: graph.edges.length,
    adjacencyMs, queries: samples.length, p95Ms: samples[Math.floor(samples.length * .95)],
    scope: "Warm in-memory depth-three traversal in Node.js, excluding retrieval and rendering",
  }, null, 2));
});
