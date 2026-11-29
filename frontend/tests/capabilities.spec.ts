import { expect, test } from "@playwright/test";
import { mkdir } from "node:fs/promises";
import { resolve } from "node:path";

const evidence = resolve(process.cwd(), "../.graphsync/evidence/capabilities");
const projectId = "11111111-1111-1111-1111-111111111111";
const taskId = "22222222-2222-2222-2222-222222222222";
const clarificationId = "44444444-4444-4444-4444-444444444444";
const expires = "2026-11-30T00:05:00Z";

const catalogEntries = [
  {
    id: "read-source", kind: "native", purpose: "Read committed source inside an approved scope",
    effect_class: "read", input_schema_hash: "a".repeat(64), version: "1.0", health: "available",
    required_scopes: ["source:read"], source_hash: null,
  },
  {
    id: "mcp-symbol-lookup", kind: "mcp", purpose: "Look up symbols in one pinned snapshot",
    effect_class: "read", input_schema_hash: "b".repeat(64), version: "1.0", health: "unavailable",
    required_scopes: ["graph:read"], source_hash: null,
  },
  {
    id: `sk_${"c".repeat(20)}`, kind: "skill", purpose: "Review the pinned project skill",
    effect_class: "advisory", input_schema_hash: "c".repeat(64), version: "1.1", health: "review_required",
    required_scopes: [], source_hash: "d".repeat(64),
  },
  {
    id: "cloudflare-ranking", kind: "mcp", purpose: "Advisory ranking of eligible revisions",
    effect_class: "external", input_schema_hash: "e".repeat(64), version: "1.0", health: "unconfigured",
    required_scopes: ["model:advisory"], source_hash: null,
  },
];

const flags = {
  "read-source": { decision: "selected", reason_code: "selected", granted: true, exposed: true, used: true, used_count: 1 },
  "mcp-symbol-lookup": { decision: "denied", reason_code: "capability_unhealthy", granted: true, exposed: false, used: false, used_count: 0 },
  [`sk_${"c".repeat(20)}`]: { decision: "denied", reason_code: "advisory_only", granted: false, exposed: false, used: false, used_count: 0 },
  "cloudflare-ranking": { decision: "denied", reason_code: "capability_unhealthy", granted: false, exposed: false, used: false, used_count: 0 },
} as const;

const manifestEntries = catalogEntries.map((entry) => ({
  ...entry, ...flags[entry.id as keyof typeof flags], expires_at: expires,
}));

const scope = {
  project_id: projectId, task_id: taskId, snapshot_id: "33333333-3333-3333-3333-333333333333",
  ref: "refs/heads/main", commit_sha: "a".repeat(40), role: "operator", provider: "local",
};

const clarification = {
  id: clarificationId, task_id: taskId, kind: "tool_denied", reason_code: "policy_denied",
  route: "policy", detail: "Worker failed: capability policy denied the read request",
  status: "open", version: 1, created_at: "2026-11-30T00:00:00Z", dedup_count: 2,
  answer: null, answer_actor: null, answered_at: null,
};

test("inspects catalog, truthful exposure, denial reasons and clarification answers offline", async ({ page }) => {
  test.setTimeout(60_000);
  await mkdir(evidence, { recursive: true });
  let mode: "normal" | "error" | "empty" = "normal";
  let answered = false;

  // Nothing outside the intercepted workspace proxy is reachable from this test.
  await page.route("**/api/workspace/**", (route) => route.abort());
  await page.route(`**/api/workspace/projects/${projectId}/capabilities/**`, async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname;
    if (mode === "error") {
      await route.fulfill({
        status: 403, contentType: "application/json",
        body: JSON.stringify({ code: "access_denied", message: "Permission denied for capability audit" }),
      });
      return;
    }
    if (mode === "empty") {
      const empty = {
        scope, policy_version: 1, entries: [], granted_ids: [], exposed_ids: [], used_ids: [], reason_codes: [],
      };
      await route.fulfill({
        contentType: "application/json",
        body: JSON.stringify(path.endsWith("/manifest") ? { ...empty, selected_ids: [], denied_ids: [], content_hash: "0".repeat(64) } : empty),
      });
      return;
    }
    if (path.endsWith("/catalog")) {
      await route.fulfill({ contentType: "application/json", body: JSON.stringify({
        scope, policy_version: 1, entries: catalogEntries, granted_ids: ["read-source", "mcp-symbol-lookup"],
        exposed_ids: ["read-source"], used_ids: ["read-source"], reason_codes: ["advisory_only", "capability_unhealthy"],
      }) });
      return;
    }
    if (path.endsWith("/manifest")) {
      await route.fulfill({ contentType: "application/json", body: JSON.stringify({
        scope, policy_version: 1, entries: manifestEntries, selected_ids: ["read-source"],
        denied_ids: ["mcp-symbol-lookup", `sk_${"c".repeat(20)}`, "cloudflare-ranking"],
        exposed_ids: ["read-source"], granted_ids: ["read-source", "mcp-symbol-lookup"],
        used_ids: ["read-source"], reason_codes: ["advisory_only", "capability_unhealthy"], content_hash: "f".repeat(64),
      }) });
      return;
    }
    if (path.endsWith("/audit")) {
      await route.fulfill({ contentType: "application/json", body: JSON.stringify({
        scope, grants: [
          { id: "55555555-5555-5555-5555-555555555555", state: "active", expires_at: expires, capability_ids: ["read-source"] },
        ],
        invocations: [{
          request_id: "66666666-6666-6666-6666-666666666666",
          grant_id: "55555555-5555-5555-5555-555555555555", capability_id: "read-source",
          decision: "allowed", outcome: "completed", reason_code: "allowed", argument_count: 1, timestamp: "2026-11-30T00:01:00Z",
        }],
        used_by_capability: { "read-source": 1 },
      }) });
      return;
    }
    if (path.endsWith("/answer")) {
      route.request().postDataJSON();
      answered = true;
      await route.fulfill({ contentType: "application/json", body: JSON.stringify({
        ...clarification, status: "answered", version: 2,
        answer: "Use the approved source read scope only.", answer_actor: "operator", answered_at: "2026-11-30T00:02:00Z",
      }) });
      return;
    }
    if (path.endsWith("/clarifications")) {
      await route.fulfill({ contentType: "application/json", body: JSON.stringify({
        project_id: projectId,
        records: [answered ? {
          ...clarification, status: "answered", version: 2,
          answer: "Use the approved source read scope only.", answer_actor: "operator", answered_at: "2026-11-30T00:02:00Z",
        } : clarification],
      }) });
      return;
    }
    await route.abort();
  });

  const project = {
    id: projectId, repo_root: "fixture", integration_ref: scope.ref, goal: "Capabilities fixture", policy_version: 1,
  };
  const snapshot = { ...scope, worktree_id: null, overlay_hash: null, overlay_generation: null, graph_revision: 0, state: "ready" };
  await page.route("**/api/workspace/projects", (route) => route.fulfill({
    status: 200, contentType: "application/json", body: JSON.stringify([project]),
  }));
  await page.route(`**/api/workspace/projects/${projectId}/branches`, (route) => route.fulfill({
    status: 200, contentType: "application/json", body: JSON.stringify({
      project, branches: [{ ref: scope.ref, commit_sha: scope.commit_sha }], snapshots: [snapshot],
      human_checkout_dirty: false,
    }),
  }));

  await page.goto(`/projects/${projectId}/capabilities`);
  await expect(page.getByRole("heading", { level: 1, name: "Capabilities and grants" })).toBeVisible();
  await page.getByLabel("Task id").fill(taskId);
  await page.getByRole("button", { name: "Inspect task" }).click();

  const stats = page.getByLabel("Capability exposure summary").locator(".caps-stat");
  await expect(stats.filter({ hasText: "Catalog" })).toContainText("4");
  await expect(stats.filter({ hasText: "Granted" })).toContainText("2");
  await expect(stats.filter({ hasText: "Exposed" })).toContainText("1");
  await expect(stats.filter({ hasText: "Used" })).toContainText("1");

  const readRow = page.locator("tr[data-capability='read-source']");
  await expect(readRow).toContainText("Granted");
  await expect(readRow).toContainText("Exposed");
  await expect(readRow).toContainText("Used");
  await expect(readRow).toContainText("selected");
  await expect(readRow).toContainText("2026-11-30 00:05:00 UTC");
  await expect(page.locator("tr[data-capability='mcp-symbol-lookup']")).toContainText("capability_unhealthy");
  await expect(page.locator("tr[data-capability='mcp-symbol-lookup']")).toContainText("Unavailable");
  const skillRow = page.locator("tr[data-capability^='sk_']");
  await expect(skillRow).toContainText("Review required");
  await expect(skillRow).toContainText("advisory_only");
  await page.screenshot({ path: resolve(evidence, "capabilities-light.png"), fullPage: true });

  const inbox = page.locator("section[aria-label='Clarification inbox']");
  const open = inbox.locator("li[data-clarification]").filter({ hasText: "policy" });
  await expect(open).toContainText("capability policy denied");
  await open.getByRole("button", { name: "Answer clarification" }).click();
  await open.getByRole("textbox", { name: "Answer clarification" }).fill("Use the approved source read scope only.");
  await open.getByRole("button", { name: "Approve answer" }).click();
  await expect(inbox.locator("li[data-clarification]")).toContainText("Answered by operator");
  await expect(inbox.locator("li[data-clarification]")).toContainText("Use the approved source read scope only.");
  await page.screenshot({ path: resolve(evidence, "capabilities-answered.png"), fullPage: true });

  mode = "error";
  await page.getByRole("button", { name: "Refresh capabilities" }).click();
  const alert = page.getByRole("alert").filter({ hasText: "Capabilities unavailable" });
  await expect(alert).toBeVisible();
  await expect(alert).toContainText("Permission denied for capability audit");
  await page.screenshot({ path: resolve(evidence, "capabilities-error.png"), fullPage: true });

  mode = "empty";
  await page.getByRole("button", { name: "Refresh capabilities" }).click();
  await expect(page.getByText("No capabilities registered")).toBeVisible();
  await expect(page.getByText("No clarifications")).toBeVisible();
  await page.screenshot({ path: resolve(evidence, "capabilities-empty.png"), fullPage: true });

  mode = "normal";
  await page.getByRole("button", { name: "Refresh capabilities" }).click();
  await expect(readRow).toBeVisible();
  await page.evaluate(() => { document.documentElement.dataset.theme = "dark"; });
  await page.screenshot({ path: resolve(evidence, "capabilities-dark.png"), fullPage: true });

  await page.setViewportSize({ width: 420, height: 900 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(420);
  await page.screenshot({ path: resolve(evidence, "capabilities-narrow.png"), fullPage: true });

  await page.setViewportSize({ width: 1440, height: 900 });
  answered = false;
  await page.getByRole("button", { name: "Refresh capabilities" }).click();
  await expect(page.getByRole("button", { name: "Answer clarification" })).toBeVisible();
  const refresh = page.getByRole("button", { name: "Refresh capabilities" });
  await refresh.focus();
  await page.keyboard.press("Tab");
  await expect(page.locator(":focus")).toHaveCSS("outline-style", "solid");
  await page.screenshot({ path: resolve(evidence, "capabilities-focus.png"), fullPage: true });
});
