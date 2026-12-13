// Playwright is a test dependency in the build checkout. It is not required by the ZIP.
const {chromium, expect} = require("../frontend/node_modules/@playwright/test");
const {join} = require("node:path");

async function main() {
  const [port, repo] = process.argv.slice(2);
  const browser = await chromium.launch();
  const page = await browser.newPage({viewport:{width:1440, height:900}});
  const errors = [];
  page.on("pageerror", error => errors.push(error.name));
  const shot = name => page.screenshot({path: join(__dirname, "../.graphsync/evidence/t15/portable-" + name + ".png")});
  try {
    await page.goto("http://127.0.0.1:" + Number(port) + "/projects");
    await expect(page.getByRole("heading", {name:"No projects"})).toBeVisible({timeout:15000});
    await page.getByText("Register project", {exact:true}).click();
    await page.getByLabel("Repository path").fill(repo);
    await page.getByRole("checkbox", {name:"Create a dedicated local integration branch"}).check();
    await page.getByRole("textbox", {name:"Project goal"}).fill("Verify the Windows package");
    const submit = page.getByRole("button", {name:"Register repository"});
    const registration = page.waitForResponse(r =>
      r.url().endsWith("/api/workspace/projects") && r.request().method() === "POST");
    await submit.click();
    expect((await registration).status()).toBe(201);
    await expect(page.getByRole("heading", {name:"No tasks on this branch"})).toBeVisible({timeout:12000});
    await expect(page.getByText("Fixture mode", {exact:true})).toHaveCount(0);
    await expect(page.getByRole("button", {name:"Chat with Codex"})).toBeVisible();
    await shot("board");
    expect(errors).toEqual([]);
    console.log("Packaged production board loaded, interactive registration passed.");
  } finally {
    await browser.close();
  }
}
main().catch(error => { console.error(error); process.exitCode = 1; });
