import { expect, test, type Page, type Route } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { mkdtemp, mkdir, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";

// This spec renders the owned client components in an isolated browser harness.
// It intercepts every workspace endpoint, so it needs no shared page, route or
// playwright.config change. The lead can still wire a `living` mode for the live app.

const origin = "https://graphsync.test";
const project = "33333333-3333-3333-3333-333333333333";
const mainId = "11111111-1111-1111-1111-111111111111";
const featureId = "22222222-2222-2222-2222-222222222222";
const mainSha = "a".repeat(40);
const featureSha = "b".repeat(40);
const evidenceDir = resolve(process.cwd(), "../.graphsync/evidence/living");

function api(path: string) {
  return `${origin}/api/workspace/projects/${project}/${path}`;
}

async function bundle(entry: string, work: string) {
  const loader = join(work, "ts-loader.cjs");
  const css = join(work, "css-loader.cjs");
  await writeFile(loader, [
    'module.exports = function(source) {',
    `  const ts = require(${JSON.stringify(resolve("node_modules/typescript/lib/typescript.js"))});`,
    "  return ts.transpileModule(source, { compilerOptions: {",
    "    jsx: ts.JsxEmit.ReactJSX, module: ts.ModuleKind.CommonJS,",
    "    target: ts.ScriptTarget.ES2020, esModuleInterop: true, skipLibCheck: true,",
    "  } }).outputText;",
    "};",
  ].join("\n"));
  await writeFile(css, 'module.exports = function() { return "module.exports = {};"; };');
  const webpackModule = require(resolve("node_modules/next/dist/compiled/webpack/webpack.js"));
  const webpack = webpackModule.webpack ?? webpackModule;
  return new Promise<{ bundle: string; error?: string }>((done) => {
    webpack({
      mode: "development",
      target: "web",
      devtool: false,
      entry,
      output: { path: work, filename: "harness.bundle.js" },
      resolve: {
        extensions: [".tsx", ".ts", ".js"],
        modules: [resolve("node_modules"), "node_modules"],
        alias: { "@": resolve(".") },
      },
      module: { rules: [
        { test: /\.tsx?$/, use: [loader] },
        { test: /\.css$/, use: [css] },
      ] },
      plugins: [new webpack.DefinePlugin({ "process.env.NODE_ENV": JSON.stringify("development") })],
    }, (error: Error | null, stats: { hasErrors: () => boolean; toJson: () => { errors: unknown[] } }) => {
      if (error) return done({ bundle: "", error: error.message });
      if (stats.hasErrors()) return done({ bundle: "", error: JSON.stringify(stats.toJson().errors) });
      readFile(join(work, "harness.bundle.js"), "utf8").then((bundle) => done({ bundle }));
    });
  });
}

function architecture(ref: string, commit: string, title: string, path: string) {
  const scope = { ref, commit_sha: commit };
  const evidence = {
    id: `evidence-${ref.endsWith("main") ? "main" : "feature"}`,
    label: "Source", path, lines: "Lines 12–48", source_hash: "d".repeat(64),
    status: "observed", predicate: "defines",
  };
  return {
    ref, commit_sha: commit, overlay_hash: null, generation: 0,
    state: "ready",
    system: {
      id: `system-${ref}`, level: "system", title: "Inventory service",
      summary: "Coordinates stock, authentication and warehouse imports.",
      flow: ["Web UI", "API", title], status: "observed", stale: false, disputed: false,
      evidence: [evidence], dependencies: [], ...scope,
    },
    features: [{
      id: `feature-${ref}`, level: "feature", title,
      summary: `${title} verifies credentials before issuing a session token.`,
      flow: ["lookup", "validate", "issue token"], status: "reviewed",
      stale: false, disputed: false, evidence: [evidence], dependencies: ["path:" + path], ...scope,
    }],
    code: [{
      id: `code-${ref}`, level: "code", title: `Code: ${path}`,
      summary: `Observed definition in ${path}.`, flow: [], status: "observed",
      stale: false, disputed: false, evidence: [evidence], dependencies: [], ...scope,
    }],
    unresolved: ["external_quote"],
    coverage: `1 feature and 1 code unit grounded in 4 facts at ${ref}.`,
    generated_at: "2026-11-30T00:00:00Z",
  };
}

async function serve(page: Page, work: string) {
  const built = await bundle(join(work, "entry.tsx"), work);
  expect(built.error, built.error).toBeUndefined();
  const tokens = await readFile(resolve("app/tokens.css"), "utf8");
  const styles = await readFile(resolve("app/living.css"), "utf8");
  const document = `<!doctype html><html lang="en" data-theme="light"><head><meta charset="utf-8">
    <title>Living architecture harness</title><style>${tokens}\n${styles}\n
    body{margin:0;font-family:var(--font-sans);background:var(--canvas);color:var(--text)}
    </style></head><body><div id="root"></div><script src="/harness.bundle.js"></script></body></html>`;
  let context = {
    subscription: { session_id: "test-session", ref: `refs/heads/main`, delivered_version: 0,
      acked_version: 0, latest_version: 2, state: "pending" },
    manifest: { version: 2, records: [{ id: "feature-main", title: "Sign-in" }] },
    delta: { from_version: 1, to_version: 2, added: ["feature-main"], changed: [],
      removed: [], state: "pending" },
    pending: true, delivered: false, acked: false,
    note: "Version 2 is pending. It has not been delivered to this session.",
  };

  await page.route(`${origin}/**`, async (route: Route) => {
    const url = new URL(route.request().url());
    const method = route.request().method();
    if (url.pathname === "/harness.bundle.js") {
      return route.fulfill({ contentType: "application/javascript", body: built.bundle });
    }
    if (url.pathname === "/favicon.ico") return route.fulfill({ status: 204, body: "" });
    if (url.pathname !== "/living") {
      const params = url.searchParams;
      const ref = params.get("ref") ?? `refs/heads/main`;
      const commit = params.get("commit") ?? mainSha;
      if (url.pathname.includes("/living/architecture")) {
        const main = ref === `refs/heads/main`;
        return route.fulfill({ json: architecture(
          ref, commit, main ? "Sign-in" : "Warehouse import",
          main ? "src/auth.py" : "src/warehouse.py",
        ) });
      }
      if (url.pathname.includes("/living/history")) {
        const main = ref === `refs/heads/main`;
        return route.fulfill({ json: { ref, entries: main ? [
          { commit: mainSha, title: "Sign-in", status: "reviewed", version: 2 },
          { commit: "c".repeat(40), title: "Sign-in", status: "observed", version: 1 },
        ] : [
          { commit: featureSha, title: "Warehouse import", status: "reviewed", version: 2 },
        ] } });
      }
      if (url.pathname.includes("/living/compare")) {
        return route.fulfill({ json: {
          source_ref: ref, source_commit: commit, target_ref: `refs/heads/feature`,
          target_commit: featureSha, added: ["feature-feature"], changed: [], removed: [],
          proposal_only: ["feature-feature"], compared: true,
          note: "The target scope is shown separately; it is not evidence on the source branch.",
        } });
      }
      if (url.pathname.includes("/living/retrieve")) {
        const body = route.request().postDataJSON() as { question?: string };
        const grounded = (body.question ?? "").includes("Sign-in");
        return route.fulfill({ json: {
          answer: grounded
            ? "Sign-in verifies credentials before issuing a session token [E1]."
            : "The available evidence did not establish an answer.",
          unresolved: !grounded,
          abstention_reason: grounded ? null : "The answer model abstained at this revision.",
          sources: grounded ? ["evidence-main"] : [],
          coverage: "1 compact record from facts at refs/heads/main.",
        } });
      }
      if (url.pathname.includes("/context/state")) return route.fulfill({ json: context });
      if (url.pathname.includes("/context/deliver")) {
        context = { ...context, pending: false, delivered: true,
          subscription: { ...context.subscription, delivered_version: 2, state: "delivered" },
          delta: { ...context.delta!, state: "delivered" },
          note: "Version 2 was delivered to this session but has not been acknowledged." };
        return route.fulfill({ json: context });
      }
      if (url.pathname.includes("/context/ack")) {
        context = { ...context, acked: true,
          subscription: { ...context.subscription, acked_version: 2, state: "acked" },
          delta: { ...context.delta!, state: "acked" },
          note: "Version 2 was delivered and acknowledged." };
        return route.fulfill({ json: context });
      }
      if (url.pathname.includes("/sql/views")) {
        return route.fulfill({ json: [
          { name: "facts", description: "Effective facts at one revision.",
            filters: ["ref", "commit", "subject"], max_rows: 200 },
          { name: "units", description: "System, Feature and Code units.",
            filters: ["ref", "commit"], max_rows: 200 },
        ] });
      }
      if (url.pathname.includes("/sql/query")) {
        const body = route.request().postDataJSON() as { statement?: string };
        if (body.statement) {
          return route.fulfill({ status: 403, json: {
            code: "sql_statement_denied",
            message: "Raw SQL statements are not accepted. Choose an allowlisted view.",
            details: null, retryable: false,
          } });
        }
        return route.fulfill({ json: {
          view: "facts", columns: ["ref", "subject_id", "status"],
          rows: [[`refs/heads/${ref.includes("feature") ? "feature" : "main"}`, "login", "observed"]],
          row_count: 1, truncated: false, elapsed_ms: 2, limits: "rows<=200",
        } });
      }
      return route.fulfill({ status: 404, json: { code: "not_found", message: "Unmocked endpoint" } });
    }
    return route.fulfill({ contentType: "text/html", body: document });
  });
  await page.goto(`${origin}/living`);
}

test.beforeEach(async ({ page }) => {
  const work = await mkdtemp(join(tmpdir(), "graphsync-living-harness-"));
  await writeFile(join(work, "entry.tsx"), `
import React, { useState } from "react";
import { createRoot } from "react-dom/client";
import { Living } from ${JSON.stringify(resolve("app/living.tsx"))};
import { SqlPanel } from ${JSON.stringify(resolve("app/sql.tsx"))};

const base = {
  id: "${mainId}", project_id: "${project}", ref: "refs/heads/main",
  commit_sha: "${mainSha}", worktree_id: null, overlay_hash: null,
  overlay_generation: null, graph_revision: 2, state: "ready",
};
const snapshots = [
  { id: "${mainId}", ref: "refs/heads/main", commit_sha: "${mainSha}" },
  { id: "${featureId}", ref: "refs/heads/feature", commit_sha: "${featureSha}" },
];
function Harness() {
  const [view, setView] = useState("living");
  return <div>
    <button aria-label="Open living architecture" onClick={() => setView("living")}>Architecture</button>
    <button aria-label="Open read-only SQL" onClick={() => setView("sql")}>SQL</button>
    <button aria-label="Toggle theme" onClick={() => {
      const root = document.documentElement;
      root.dataset.theme = root.dataset.theme === "dark" ? "light" : "dark";
    }}>Theme</button>
    {view === "living"
      ? <Living snapshot={base} snapshots={snapshots} session="test-session" />
      : <SqlPanel snapshot={base} />}
  </div>;
}
createRoot(document.getElementById("root")!).render(<Harness />);
`);
  await serve(page, work);
  await rm(work, { recursive: true, force: true });
});

test("drills System, Feature and Code evidence and keeps branches isolated", async ({ page }) => {
  test.setTimeout(120_000);
  await mkdir(evidenceDir, { recursive: true });
  const view = page.getByRole("region", { name: "Living architecture" });
  const inspector = page.getByRole("complementary", { name: "Evidence inspector" });
  await expect(view).toBeVisible();
  await expect(view.getByRole("tab", { name: /System/ })).toHaveAttribute("aria-selected", "true");
  await expect(view.locator(".lv-story-card").getByText(
    "Coordinates stock, authentication and warehouse imports.")).toBeVisible();

  await view.getByRole("tab", { name: /Feature/ }).click();
  const signIn = view.getByRole("button", { name: /Sign-in/ });
  await expect(signIn).toBeVisible();
  await signIn.click();
  await expect(inspector.getByRole("button", { name: /src\/auth.py/ })).toBeVisible();
  await inspector.getByRole("button", { name: /src\/auth.py/ }).click();
  await expect(inspector).toContainText("Lines 12–48");
  await inspector.getByRole("button", { name: "Ask about it" }).click();
  await expect(inspector.locator(".lv-answer")).toContainText("Sign-in verifies credentials");
  await expect(inspector).toContainText("evidence-main");

  await view.getByRole("tab", { name: /Code/ }).click();
  await expect(view.getByRole("button", { name: /Code: src\/auth.py/ })).toBeVisible();

  await view.getByRole("button", { name: "History" }).click();
  await expect(view.getByRole("region", { name: "Revision timeline" })).toContainText("reviewed");
  await view.getByRole("button", { name: "Compare branch" }).click();
  await view.getByRole("textbox", { name: "Target commit" }).fill(featureSha);
  await view.getByRole("button", { name: "Compare", exact: true }).click();
  await expect(view.getByRole("region", { name: "Branch comparison" })).toContainText("not evidence on the source branch");

  await view.getByRole("combobox", { name: "Branch snapshot" }).selectOption(featureId);
  await expect(view.getByRole("button", { name: /Sign-in/ })).toHaveCount(0);
  await view.getByRole("tab", { name: /Feature/ }).click();
  await expect(view.getByRole("button", { name: /Warehouse import/ })).toBeVisible();
  await expect(view.locator(".lv-scope")).toContainText(featureSha.slice(0, 12));
  const history = view.getByRole("region", { name: "Revision timeline" });
  await expect(history).toContainText("Warehouse import");
  await expect(history).not.toContainText("Sign-in");
  await expect(view.getByText(/Unresolved references/)).toBeVisible();

  await view.getByRole("combobox", { name: "Branch snapshot" }).focus();
  await page.keyboard.press("Tab");
  await expect(view.getByRole("button", { name: "History" })).toBeFocused();
  await expect(view.getByRole("button", { name: "History" })).toHaveCSS("outline-style", "solid");

  await page.screenshot({ path: join(evidenceDir, "living-light.png"), fullPage: true });
  await page.getByRole("button", { name: "Toggle theme" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await page.screenshot({ path: join(evidenceDir, "living-dark.png"), fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: join(evidenceDir, "living-mobile.png"), fullPage: true });
});

test("denies raw SQL mutations through the read-only panel", async ({ page }) => {
  test.setTimeout(120_000);
  await mkdir(evidenceDir, { recursive: true });
  const panel = page.getByRole("region", { name: "Read-only SQL" });
  await page.getByRole("button", { name: "Open read-only SQL" }).click();
  await expect(panel.getByRole("combobox", { name: "Materialized view" })).toBeVisible();
  await panel.getByRole("button", { name: "Run query" }).click();
  await expect(panel.getByRole("table")).toContainText("login");

  await panel.getByText("Advanced statement (denial check)").click();
  await panel.getByRole("textbox", { name: "Raw statement" }).fill("DROP TABLE graph_facts");
  await panel.getByRole("button", { name: "Run query" }).click();
  await expect(panel.getByRole("alert")).toContainText("Denied (sql_statement_denied)");
  await page.screenshot({ path: join(evidenceDir, "sql-denied.png"), fullPage: true });
});

test("reports pending, delivered and acknowledged context honestly", async ({ page }) => {
  test.setTimeout(120_000);
  await mkdir(evidenceDir, { recursive: true });
  const context = page.getByRole("region", { name: "Context manifest" });
  const deliver = context.getByRole("button", { name: "Deliver next turn" });
  const ack = context.getByRole("button", { name: "Acknowledge" });
  await expect(context.getByRole("status")).toContainText("pending");
  await expect(context).toContainText("Version 2 is pending. It has not been delivered to this session.");
  await expect(ack).toBeDisabled();
  await deliver.click();
  await expect(context.getByRole("status")).toContainText("delivered");
  await expect(context).toContainText("not been acknowledged");
  await ack.click();
  await expect(context.getByRole("status")).toContainText("acked");
  await expect(context).toContainText("delivered and acknowledged");
  await page.screenshot({ path: join(evidenceDir, "context-ack.png"), fullPage: true });
});
