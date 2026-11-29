import { expect, test } from "@playwright/test";
import { resolve } from "node:path";

const evidence = resolve(process.cwd(), "../.graphsync/evidence/t02");

test("opens the fixture board, inspects a task by keyboard and changes scope", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Task board" })).toBeVisible();
  await expect(page.getByText("Fixture mode", { exact: true })).toBeVisible();
  await expect(page.getByText("API connected", { exact: true })).toBeVisible();
  await expect(page.getByText("6 tasks", { exact: true })).toBeVisible();
  await expect(page.getByText("Integration", { exact: true })).toBeVisible();
  await page.keyboard.press("Tab");
  await expect(page.getByRole("link", { name: "Skip to content" })).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("main")).toBeFocused();
  const task = page.getByRole("button", { name: /Implement low-stock alerts/ });
  await task.focus();
  await expect(task).toBeFocused();
  await expect(task).toHaveCSS("outline-style", "solid");
  await page.keyboard.press("Enter");
  await expect(page.getByRole("region", { name: "Task details" })).toContainText("Send one alert");
  await page.screenshot({ path: resolve(evidence, "board-light.png"), fullPage: true });
  await page.getByRole("button", { name: "Switch to dark theme" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await page.screenshot({ path: resolve(evidence, "board-dark.png"), fullPage: true });
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");

  const snapshot = page.getByLabel("Branch snapshot");
  const integration = await snapshot.inputValue();
  const feature = await snapshot.locator("option").nth(1).getAttribute("value");
  expect(feature).not.toBeNull();
  await snapshot.selectOption(feature!);
  await expect(task).toHaveCount(0);
  await expect(page.getByRole("region", { name: "Task details" })).toHaveCount(0);
  await expect(page.getByText("Dirty overlay", { exact: true })).toBeVisible();
  await expect(page.getByText("Branch-local", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: /Add alert retry handling/ })).toBeVisible();

  const requestStarted = page.waitForRequest((request) => request.url().includes(`snapshot=${integration}`));
  await page.route(`**/board?snapshot=${integration}**`, async (route) => {
    await new Promise((finish) => setTimeout(finish, 250));
    await route.continue().catch(() => {});
  });
  await snapshot.selectOption(integration);
  await requestStarted;
  await snapshot.selectOption(feature!);
  await expect(page.getByRole("button", { name: /Add alert retry handling/ })).toBeVisible();
  await expect(task).toHaveCount(0);

  await page.getByRole("combobox", { name: "Project", exact: true }).selectOption({ label: "Storefront" });
  await expect(page.getByRole("button", { name: /Define shipping estimates/ })).toBeVisible();
  await expect(page.getByRole("button", { name: /Add alert retry handling/ })).toHaveCount(0);
  await page.getByRole("navigation").getByRole("link", { name: "Projects" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Projects" })).toBeVisible();
  await expect(page.getByRole("link", { name: /Inventory Service/ })).toBeVisible();
});

test("renders a real scope denial, retries, and contains mobile overflow", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByText("6 tasks", { exact: true })).toBeVisible();
  const snapshot = page.getByLabel("Branch snapshot");
  const denied = async (route: import("@playwright/test").Route) => {
    const url = new URL(route.request().url());
    url.searchParams.set("commit", "0".repeat(40));
    const response = await route.fetch({ url: url.toString() });
    expect(response.status()).toBe(403);
    await route.fulfill({ response });
  };
  await page.route("**/api/fixtures/projects/**/board?*", denied);
  await snapshot.selectOption({ index: 1 });
  await expect(page.getByRole("alert").filter({ hasText: "Board unavailable" }))
    .toContainText("This snapshot is unavailable for the selected project");
  await expect(page.getByRole("button", { name: /Implement low-stock alerts/ })).toHaveCount(0);
  await page.screenshot({ path: resolve(evidence, "board-denied.png"), fullPage: true });

  await page.unroute("**/api/fixtures/projects/**/board?*", denied);
  await page.getByRole("button", { name: "Retry board" }).click();
  await expect(page.getByRole("button", { name: /Add alert retry handling/ })).toBeVisible();
  await snapshot.selectOption({ index: 0 });
  await expect(page.getByText("6 tasks", { exact: true })).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(snapshot).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  const board = page.getByRole("region", { name: "Task stages" });
  expect(await board.evaluate((node) => node.scrollWidth)).toBeGreaterThan(
    await board.evaluate((node) => node.clientWidth),
  );
  await page.screenshot({ path: resolve(evidence, "board-mobile.png"), fullPage: true });
});
