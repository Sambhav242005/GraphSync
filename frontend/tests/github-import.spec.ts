import { expect, test } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import type { components } from "../lib/api.generated";

const api = "http://127.0.0.1:8042/api/v1/projects";
const origin = "http://127.0.0.1:3042";
const cloneRoute = "/api/workspace/projects/clone";
const evidence = resolve(process.cwd(), "../.graphsync/evidence/github-import");
type CloneInput = components["schemas"]["ProjectClone"];

test("validates GitHub imports, displays a clone failure and opens the imported project board", async ({ page, request }) => {
  test.setTimeout(60_000);
  const repo = await mkdtemp(join(tmpdir(), "graphsync-import-board-"));
  let releaseFailure = () => {};
  const failAfterInspection = new Promise<void>((release) => { releaseFailure = release; });
  try {
    execFileSync("git", ["init", "--initial-branch=main"], { cwd: repo });
    execFileSync("git", [
      "-c", "user.name=GraphSync Test", "-c", "user.email=test@example.invalid",
      "commit", "--allow-empty", "-m", "Local result used for offline navigation test",
    ], { cwd: repo });
    const registered = await request.post(api, {
      headers: { Authorization: `Bearer ${process.env.GRAPHSYNC_TEST_TOKEN}` },
      data: { repo_root: repo, goal: "Inspect the imported app.", integration_ref: "refs/heads/main" },
    });
    expect(registered.status(), await registered.text()).toBe(201);
    const project: components["schemas"]["Project"] = await registered.json();

    const forbidden: CloneInput = { managed_integration: false, github_url: "https://example.invalid/owner/repo", goal: "Inspect the app." };
    const unauthenticated = await request.post(`${api}/clone`, { data: forbidden });
    expect(unauthenticated.status()).toBe(401);
    const crossOrigin = await request.post(cloneRoute, {
      headers: { Origin: "https://example.invalid" }, data: forbidden,
    });
    expect(crossOrigin.status()).toBe(403);
    const hostRejected = await request.post(cloneRoute, { headers: { Origin: origin }, data: forbidden });
    expect(hostRejected.status()).toBe(422);
    expect((await hostRejected.json()).code).toBe("invalid_github_url");
    expect((await request.get(cloneRoute)).status()).toBe(404);

    const sent: CloneInput[] = [];
    await page.route(`**${cloneRoute}`, async (route) => {
      const input: CloneInput = route.request().postDataJSON();
      sent.push(input);
      if (sent.length === 1) {
        await failAfterInspection;
        await route.fulfill({
          status: 502,
          json: { code: "github_clone_failed", message: "The GitHub repository could not be cloned.", retryable: true },
        });
      } else {
        // The clone response is stubbed offline. The returned project and board use actual backend reads.
        await route.fulfill({ status: 201, json: project });
      }
    });
    await page.goto("/projects");
    await expect(page.getByText("Register project", { exact: true })).toBeVisible();
    const importPanel = page.locator("details").filter({
      has: page.getByText("Import from GitHub", { exact: true }),
    });
    const summary = importPanel.getByText("Import from GitHub", { exact: true });
    await summary.click();
    await summary.focus();
    await page.keyboard.press("Tab");
    const github = importPanel.getByRole("textbox", { name: "GitHub repository" });
    await expect(github).toBeFocused();
    await expect(github).toHaveCSS("outline-style", "solid");
    await page.screenshot({ path: resolve(evidence, "import-light-focus.png"), fullPage: true });

    const branch = importPanel.getByRole("textbox", { name: "Integration ref" });
    await expect(branch).toHaveValue("");
    await importPanel.getByRole("textbox", { name: "Project goal" }).fill("Inspect the imported app.");
    const importButton = importPanel.getByRole("button", { name: "Import repository" });
    const alert = importPanel.getByRole("alert");
    await github.fill(forbidden.github_url);
    await importButton.click();
    await expect(alert).toContainText("public https://github.com repository URL");
    expect(sent).toHaveLength(0);

    await github.fill("octocat/Hello-World");
    await importButton.click();
    await expect(importPanel.getByRole("status")).toContainText("Cloning repository");
    await expect(importButton).toBeDisabled();
    releaseFailure();
    await expect(alert).toContainText("The GitHub repository could not be cloned.");
    expect(sent[0]).toEqual({
      managed_integration: false, github_url: "https://github.com/octocat/Hello-World", goal: "Inspect the imported app.", integration_ref: null,
    });

    await page.getByRole("button", { name: "Switch to dark theme" }).click();
    await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
    await page.screenshot({ path: resolve(evidence, "import-dark-error.png"), fullPage: true });
    await page.setViewportSize({ width: 390, height: 844 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
    await page.screenshot({ path: resolve(evidence, "import-mobile.png"), fullPage: true });

    const publicUrl = "https://GitHub.com/octocat/Hello-World.git/";
    await github.fill(publicUrl);
    await branch.fill("refs/heads/main");
    await importButton.click();
    await expect(page).toHaveURL(`/projects/${project.id}/board`);
    await expect(page.getByRole("heading", { level: 1, name: "Task board" })).toBeVisible();
    await expect(page.getByRole("link", { name: "Knowledge graph" })).toBeVisible();
    expect(sent[1]).toEqual({
      managed_integration: false, github_url: publicUrl, goal: "Inspect the imported app.", integration_ref: "refs/heads/main",
    });
  } finally {
    releaseFailure();
    await page.close();
    await rm(repo, { recursive: true, force: true });
  }
});
