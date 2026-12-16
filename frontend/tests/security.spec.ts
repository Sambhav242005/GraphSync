import { expect, test, type Route } from "@playwright/test";
import { mkdir } from "node:fs/promises";
import { resolve } from "node:path";

/**
 * Independent browser-side security verification for the live workspace.
 *
 * The workspace proxy checks are real HTTP requests against the Next.js
 * server started by Playwright. UI behaviour uses intercepted workspace API
 * responses so no foreign state, provider or credential is required. Fixture
 * values below are deliberately labelled as fixtures and are never presented
 * as measured production data.
 *
 * NOTE: this file needs the `security` Playwright mode documented in
 * docs/QA_REPORT.md. It must be selected by the lead because playwright.config.ts
 * is not owned by this agent.
 */

const evidence = resolve(process.cwd(), "../.graphsync/evidence/qa");
const projectId = "77777777-7777-4777-8777-777777777777";
const snapshotId = "88888888-8888-4888-8888-888888888888";
const main = "refs/heads/main";
const commit = "a".repeat(40);
const feature = "refs/heads/feature/unmerged";
const secret = "sk-fixture-do-not-leak-4242";

const project = {
  id: projectId, repo_root: "fixture-checkout", integration_ref: main,
  goal: "Independent security fixture", policy_version: 1,
};
const snapshot = {
  id: snapshotId, project_id: projectId, ref: main, commit_sha: commit,
  worktree_id: null, overlay_hash: null, overlay_generation: null,
  graph_revision: 1, state: "ready",
};
const scope = {
  id: snapshotId, project_id: projectId,
  task_id: "99999999-9999-4999-8999-999999999999",
  snapshot_id: snapshotId, ref: main, commit_sha: commit,
  role: "operator", provider: "local",
};
const settingsView = (configured: boolean) => ({
  configured, provider: "openai-compatible", base_url: "http://127.0.0.1:11434",
  model: "qa-fixture-model", key_hint: configured ? secret.slice(-4) : null,
  updated_at: configured ? "2026-11-30T00:00:00Z" : null,
});

test("the proxy denies foreign hosts, cross-site requests and cross-origin writes", async ({ request }) => {
  const healthy = await request.get("/api/workspace/projects");
  expect(healthy.status(), await healthy.text()).toBe(200);

  const foreignHost = await request.get("/api/workspace/projects", {
    headers: { Host: "evil.example.com" },
  });
  expect(foreignHost.status()).toBe(403);
  expect((await foreignHost.json()).code).toBe("workspace_host_denied");

  const crossSite = await request.get("/api/workspace/projects", {
    headers: { "sec-fetch-site": "cross-site" },
  });
  expect(crossSite.status()).toBe(403);
  expect((await crossSite.json()).code).toBe("workspace_host_denied");

  const crossOriginWrite = await request.post("/api/workspace/projects", {
    headers: { Origin: "https://evil.example.com", "Content-Type": "application/json" },
    data: {},
  });
  expect(crossOriginWrite.status()).toBe(403);
  expect((await crossOriginWrite.json()).code).toBe("workspace_origin_denied");
});

test("board rejects cross-scope tasks, shows denials, and keeps secrets out of the DOM", async ({ page }) => {
  test.setTimeout(120_000);
  await mkdir(evidence, { recursive: true });

  type BoardMode = "normal" | "foreign" | "denied";
  type SettingsMode = "normal" | "error";
  let boardMode: BoardMode = "normal";
  let settingsMode: SettingsMode = "normal";
  let configured = false;
  let postedSettings: Record<string, unknown> | undefined;

  await page.addInitScript(() => {
    // Fixture mode is off, so a previously stored theme must not change assertions.
    localStorage.removeItem("graphsync-theme");
  });
  await page.route("**/api/workspace/**", (route) => route.abort());
  await page.route("**/api/health", (route) => route.fulfill({
    status: 200, contentType: "application/json", body: JSON.stringify({ status: "ok" }),
  }));

  await page.route("**/api/workspace/projects", (route) => route.fulfill({
    status: 200, contentType: "application/json", body: JSON.stringify([project]),
  }));
  await page.route(`**/api/workspace/projects/${projectId}/branches`, (route) => route.fulfill({
    status: 200, contentType: "application/json",
    body: JSON.stringify({
      project, branches: [{ ref: main, commit_sha: commit }], snapshots: [snapshot],
      human_checkout_dirty: false,
    }),
  }));
  await page.route(`**/api/workspace/projects/${projectId}/events?*`, (route) => route.abort());
  await page.route(`**/api/workspace/projects/${projectId}/tasks?*`, (route: Route) => {
    if (boardMode === "denied") {
      return route.fulfill({
        status: 409, contentType: "application/json",
        body: JSON.stringify({ code: "snapshot_mismatch", message: "Branch snapshot changed; reload the board." }),
      });
    }
    if (boardMode === "foreign") {
      // A task from an unmerged branch must be rejected by the scoped client.
      return route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify({
          mode: "live", scope,
          tasks: [{
            id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", project_id: projectId,
            target_ref: feature, title: "Unmerged branch task", stage: "identify",
            acceptance: [], run_id: null,
          }],
        }),
      });
    }
    return route.fulfill({
      status: 200, contentType: "application/json",
      body: JSON.stringify({ mode: "live", scope, tasks: [] }),
    });
  });

  await page.route("**/api/workspace/settings/models", (route: Route) => {
    if (route.request().method() === "POST") {
      postedSettings = route.request().postDataJSON() as Record<string, unknown>;
      configured = true;
      return route.fulfill({
        status: 200, contentType: "application/json", body: JSON.stringify(settingsView(true)),
      });
    }
    if (settingsMode === "error") {
      return route.fulfill({
        status: 403, contentType: "application/json",
        body: JSON.stringify({ code: "access_denied", message: "Permission denied for model settings" }),
      });
    }
    return route.fulfill({
      status: 200, contentType: "application/json",
      body: JSON.stringify(settingsView(configured)),
    });
  });
  await page.route("**/api/workspace/settings/models/test", (route) => route.fulfill({
    status: 200, contentType: "application/json",
    body: JSON.stringify({ ok: false, detail: "provider_unconfigured", latency_ms: 0 }),
  }));

  // --- Board: normal, then cross-branch 409, then server-side 409. ---
  await page.goto(`/projects/${projectId}/board`);
  await expect(page.getByRole("heading", { name: "No tasks on this branch" })).toBeVisible();
  await expect(page.getByText("0 tasks")).toBeVisible();

  boardMode = "foreign";
  await page.reload();
  const boardAlert = page.getByRole("alert").filter({ hasText: "Board unavailable" });
  await expect(boardAlert).toBeVisible();
  await expect(boardAlert).toContainText("outside the requested branch");
  await page.screenshot({ path: resolve(evidence, "qa-board-cross-scope-409.png"), fullPage: true });

  boardMode = "denied";
  await page.getByRole("button", { name: "Retry board" }).click();
  await expect(boardAlert).toContainText("Branch snapshot changed");
  await page.screenshot({ path: resolve(evidence, "qa-board-denied.png"), fullPage: true });

  boardMode = "normal";
  await page.getByRole("button", { name: "Retry board" }).click();
  await expect(page.getByRole("heading", { name: "No tasks on this branch" })).toBeVisible();

  // --- Settings: write-only key, no DOM/localStorage leakage, visible errors. ---
  await page.goto(`/projects/${projectId}/settings`);
  await expect(page.getByRole("heading", { name: "Hosted model" })).toBeVisible();
  await expect(page.getByText("No hosted model is configured")).toBeVisible();
  await page.getByLabel("API key").fill(secret);
  await page.getByRole("button", { name: "Save settings" }).click();
  await expect(page.getByText("Settings saved. The key is stored server-side only.")).toBeVisible();
  await expect(page.getByText(`•••• ${secret.slice(-4)}`)).toBeVisible();

  expect(Object.values(postedSettings ?? {})).toContain(secret);
  const exposed = await page.evaluate(() => ({
    dom: document.body.innerText,
    storage: Object.keys(localStorage).map((key) => `${key}=${localStorage.getItem(key)}`).join("\n") + "\n" +
      Object.keys(sessionStorage).map((key) => `${key}=${sessionStorage.getItem(key)}`).join("\n"),
  }));
  expect(exposed.dom).not.toContain(secret);
  expect(exposed.storage).not.toContain(secret);
  await expect(page.getByLabel("API key")).toHaveValue("");
  await page.screenshot({ path: resolve(evidence, "qa-settings-light.png"), fullPage: true });

  settingsMode = "error";
  await page.goto(`/projects/${projectId}/settings`);
  const settingsAlert = page.getByRole("alert").filter({ hasText: "Settings unavailable" });
  await expect(settingsAlert).toBeVisible();
  await expect(settingsAlert).toContainText("Permission denied for model settings");
  await page.screenshot({ path: resolve(evidence, "qa-settings-error.png"), fullPage: true });

  settingsMode = "normal";
  await page.getByRole("button", { name: "Retry" }).click();
  const save = page.getByRole("button", { name: "Save settings" });
  await page.getByLabel("API key").focus();
  await page.keyboard.press("Tab");
  await expect(save).toBeFocused();
  await expect(save).toHaveCSS("outline-style", "solid");
  await page.screenshot({ path: resolve(evidence, "qa-settings-focus.png"), fullPage: true });

  // --- Theme and narrow-overflow evidence. ---
  const html = page.locator("html");
  await page.getByRole("button", { name: "Switch to dark theme" }).click();
  await expect(html).toHaveAttribute("data-theme", "dark");
  await page.screenshot({ path: resolve(evidence, "qa-settings-dark.png"), fullPage: true });
  await page.getByRole("button", { name: "Switch to light theme" }).click();
  await expect(html).toHaveAttribute("data-theme", "light");

  await page.setViewportSize({ width: 420, height: 900 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(420);
  await page.screenshot({ path: resolve(evidence, "qa-settings-narrow.png"), fullPage: true });
});
