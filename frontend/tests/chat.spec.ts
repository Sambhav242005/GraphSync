import { expect, test } from "@playwright/test";
import { mkdir } from "node:fs/promises";
import { resolve } from "node:path";

// Fixture-only run: every endpoint is intercepted with page.route, no real key
// and no real provider call is made. Lead must add a `chat` mode to
// playwright.config.ts so this spec is selected by the committed config.
const evidence = resolve(process.cwd(), "../.graphsync/evidence/chat");
const projectId = "11111111-1111-1111-1111-111111111111";
const snapshotId = "22222222-2222-2222-2222-222222222222";
const ref = "refs/heads/integration";
const commit = "a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6e7f80910";
const secret = "sk-fixture-do-not-expose-4821";
const baseUrl = "https://llm.example.invalid";
type SettingsView = {
  configured: boolean; provider: string | null; base_url: string | null;
  model: string | null; key_hint: string | null; updated_at: string | null;
};
const unconfigured: SettingsView = {
  configured: false, provider: null, base_url: null, model: null, key_hint: null, updated_at: null,
};

type SettingsBody = { provider: string; base_url: string; model: string; api_key: string };
type ChatBody = {
  snapshot_id: string; ref: string; commit_sha: string;
  messages: { role: string; content: string }[]; max_rounds: number;
};

const reply = {
  answer: "Authentication verifies credentials and issues a session token.",
  tool_calls: [{
    id: "call-1", name: "lookup_symbol", arguments: { query: "authentication" },
    status: "ok", summary: "Found 3 symbols",
  }],
  scope: { id: snapshotId, project_id: projectId, ref, commit_sha: commit },
  stopped_reason: "answer",
  usage: { input_tokens: 120, output_tokens: 44, model: "gpt-4o-mini" },
};

test("configures a masked hosted model and answers with scoped tool calls", async ({ page }) => {
  test.setTimeout(120_000);
  await mkdir(evidence, { recursive: true });

  const project = {
    id: projectId, repo_root: "fixture", integration_ref: ref, goal: "Chat fixture", policy_version: 1,
  };
  const scope = {
    id: snapshotId, project_id: projectId, ref, commit_sha: commit, worktree_id: null,
    overlay_hash: null, overlay_generation: null, graph_revision: 0, state: "ready",
  };
  await page.route(/\/api\/workspace\/projects$/, async (route) => {
    await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify([project]) });
  });
  await page.route(new RegExp(`/api/workspace/projects/${projectId}/branches`), async (route) => {
    await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({
      project, branches: [{ ref, commit_sha: commit }], snapshots: [scope], human_checkout_dirty: false,
    }) });
  });

  let stored: SettingsView = { ...unconfigured };
  let probeStatus = 200;
  let probeBody: object = { ok: true, detail: "Provider reachable", latency_ms: 120 };
  let chatStatus = 200;
  let chatBody: object = reply;
  const saved: SettingsBody[] = [];
  const sent: ChatBody[] = [];

  await page.route(/api\/workspace\/settings\/models\/test$/, async (route) => {
    expect(route.request().method()).toBe("POST");
    await route.fulfill({ status: probeStatus, contentType: "application/json", body: JSON.stringify(probeBody) });
  });
  await page.route(/api\/workspace\/settings\/models$/, async (route) => {
    const method = route.request().method();
    if (method === "GET") {
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(stored) });
    } else if (method === "POST") {
      const body = JSON.parse(route.request().postData() ?? "{}") as SettingsBody;
      saved.push(body);
      stored = {
        configured: true, provider: body.provider, base_url: body.base_url, model: body.model,
        key_hint: body.api_key.slice(-4), updated_at: "2026-11-30T00:00:00Z",
      };
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(stored) });
    } else if (method === "DELETE") {
      stored = { ...unconfigured };
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(stored) });
    } else {
      await route.fulfill({ status: 405, contentType: "application/json", body: "{}" });
    }
  });
  await page.route(/api\/workspace\/chat$/, async (route) => {
    expect(route.request().method()).toBe("POST");
    sent.push(JSON.parse(route.request().postData() ?? "{}") as ChatBody);
    await route.fulfill({ status: chatStatus, contentType: "application/json", body: JSON.stringify(chatBody) });
  });
  await page.route(/\/api\/workspace\/projects\/[^/]+\/knowledge\/map/, async (route) => {
    await route.fulfill({ status: 200, contentType: "application/json",
      body: JSON.stringify({ state: "fresh", items: [{ id: "item-1" }, { id: "item-2" }] }) });
  });

  const settings = page.getByRole("region", { name: "Hosted model settings" });
  const chat = page.getByRole("region", { name: "Project chat" });

  // Unconfigured state on both project views.
  await page.goto(`/projects/${projectId}/settings`);
  await expect(settings).toBeVisible();
  await expect(settings.locator(".settings-status")).toContainText("Not configured");
  await expect(settings.locator(".settings-status")).toContainText("No key stored");
  await expect(settings).toContainText("No hosted model is configured");
  await page.screenshot({ path: resolve(evidence, "settings-unconfigured.png"), fullPage: true });

  await page.goto(`/projects/${projectId}/chat`);
  await expect(chat).toBeVisible();
  await expect(chat.locator(".chat-context")).toContainText("No hosted model configured");
  await expect(chat).toContainText("No messages yet");
  await page.screenshot({ path: resolve(evidence, "chat-unconfigured.png"), fullPage: true });

  // Save a key. It is sent once, then cleared from the DOM and browser storage.
  await page.goto(`/projects/${projectId}/settings`);
  await settings.getByLabel("Base URL").fill(baseUrl);
  await settings.getByLabel("Model id").fill("gpt-4o-mini");
  await settings.getByLabel("API key").fill(secret);
  await settings.getByRole("button", { name: "Save settings" }).click();
  await expect(settings.locator(".settings-status")).toContainText("Configured");
  await expect(settings.locator(".settings-status")).toContainText("•••• 4821");
  await expect(settings.getByLabel("API key")).toHaveValue("");
  expect(saved.at(-1)).toMatchObject({ provider: "openai-compatible", base_url: baseUrl, model: "gpt-4o-mini", api_key: secret });
  expect(await page.content()).not.toContain(secret);
  expect(await page.evaluate(() => JSON.stringify({ local: { ...localStorage }, session: { ...sessionStorage } }))).not.toContain(secret);
  await page.screenshot({ path: resolve(evidence, "settings-configured.png"), fullPage: true });

  // Health from the test button.
  expect(saved.length).toBe(1);
  await settings.getByRole("button", { name: "Test connection" }).click();
  await expect(settings.locator(".settings-health")).toHaveAttribute("data-health", "healthy");
  await expect(settings.locator(".settings-health")).toContainText("120 ms");
  await page.screenshot({ path: resolve(evidence, "settings-healthy.png"), fullPage: true });

  // Visible 401 / 403 / 503 failures.
  for (const status of [401, 403, 503]) {
    probeStatus = status;
    probeBody = { message: `Probe rejected with ${status}` };
    await settings.getByRole("button", { name: "Test connection" }).click();
    await expect(settings.getByRole("alert")).toContainText(String(status));
  }
  await page.screenshot({ path: resolve(evidence, "settings-error.png"), fullPage: true });

  // Scoped answer with a tool call.
  await page.goto(`/projects/${projectId}/chat`);
  await expect(chat.locator(".chat-context")).toContainText("Hosted model gpt-4o-mini");
  await chat.getByRole("textbox", { name: "Message" }).fill("Which symbols implement authentication?");
  await chat.getByRole("button", { name: "Send message" }).click();
  await expect(chat.locator('.chat-message[data-role="assistant"]')).toContainText("Authentication verifies credentials");
  const tool = chat.locator(".chat-tool");
  await expect(tool).toContainText("lookup_symbol");
  await expect(tool).toContainText("ok");
  await expect(tool).toContainText("Found 3 symbols");
  await expect(chat.locator(".chat-usage")).toContainText("gpt-4o-mini");
  await expect(chat.locator(".chat-usage")).toContainText("120 in / 44 out");
  await expect(chat.locator(".chat-stopped")).toContainText("Answer complete");
  expect(sent.at(-1)).toMatchObject({ snapshot_id: snapshotId, ref, commit_sha: commit, max_rounds: 3 });
  expect(sent.at(-1)?.messages.at(-1)?.content).toBe("Which symbols implement authentication?");
  await page.screenshot({ path: resolve(evidence, "chat-answer.png"), fullPage: true });

  // Denied tool call produces a visible error state.
  chatBody = {
    ...reply,
    tool_calls: [{ id: "call-2", name: "read_source", arguments: { evidence_id: "secret" },
      status: "denied", summary: "Policy denied read_source" }],
    stopped_reason: "scope_denied",
  };
  await chat.getByRole("textbox", { name: "Message" }).fill("Read the source for that symbol.");
  await chat.getByRole("button", { name: "Send message" }).click();
  await expect(chat.locator('.chat-tool[data-status="denied"]')).toContainText("Policy denied read_source");
  await expect(chat.getByRole("alert")).toContainText("Tool call blocked");
  await expect(chat.locator('.chat-stopped[data-stopped="scope_denied"]')).toContainText("Scope denied");
  await page.screenshot({ path: resolve(evidence, "chat-denied.png"), fullPage: true });

  // HTTP failure is visible rather than silently swallowed.
  chatStatus = 403;
  chatBody = { message: "Tool denied by policy" };
  await chat.getByRole("textbox", { name: "Message" }).fill("Try a denied tool again.");
  await chat.getByRole("button", { name: "Send message" }).click();
  await expect(chat.locator('p.chat-alert[role="alert"]')).toContainText("403");
  await page.screenshot({ path: resolve(evidence, "chat-error.png"), fullPage: true });

  // Clear action removes the stored key and returns to the unconfigured state.
  await page.goto(`/projects/${projectId}/settings`);
  await settings.getByRole("button", { name: "Remove settings" }).click();
  await expect(settings.locator(".settings-status")).toContainText("Not configured");
  await expect(settings.locator(".settings-status")).toContainText("No key stored");

  // Dark theme, keyboard focus and narrow viewport.
  await page.getByRole("button", { name: "Switch to dark theme" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await page.screenshot({ path: resolve(evidence, "settings-dark.png"), fullPage: true });
  await page.goto(`/projects/${projectId}/chat`);
  await page.screenshot({ path: resolve(evidence, "chat-dark.png"), fullPage: true });
  const composer = chat.getByRole("textbox", { name: "Message" });
  await composer.focus();
  await expect(composer).toBeFocused();
  await expect(composer).toHaveCSS("outline-style", "solid");
  await page.screenshot({ path: resolve(evidence, "chat-focus.png"), fullPage: true });

  await page.setViewportSize({ width: 390, height: 844 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await page.screenshot({ path: resolve(evidence, "chat-narrow.png"), fullPage: true });
  await page.goto(`/projects/${projectId}/settings`);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await page.screenshot({ path: resolve(evidence, "settings-narrow.png"), fullPage: true });
});
