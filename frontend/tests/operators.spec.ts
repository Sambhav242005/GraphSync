import { expect as baseExpect, test } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import { mkdir, mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import type { BranchInventory, Project } from "../lib/workspace";

const expect = baseExpect.configure({timeout: 18000});
const api = "http://127.0.0.1:8042/api/v1/projects";
const origin = "http://127.0.0.1:3042";
const evidence = resolve(process.cwd(), "../.graphsync/evidence/t15");
const main = "refs/heads/main";

test("a local operator can narrow permissions, inspect the exact revision and revoke access", async ({page, request}) => {
  test.setTimeout(250000);
  page.setDefaultTimeout(12000);
  await mkdir(evidence, { recursive: true });
  const repo = await mkdtemp(join(tmpdir(), "graphsync-operator-"));
  const headers = { Authorization: `Bearer ${process.env.GRAPHSYNC_TEST_TOKEN}` };
  const git = (...args: string[]) => execFileSync("git", [
    "-c", "user.name=GraphSync Test", "-c", "user.email=test@example.invalid", ...args
  ], {cwd: repo});
  try {
    git("init", "-b", "main");
    await writeFile(join(repo,"math.js"), "module.exports = (a, b) => a - b;\n");
    await writeFile(join(repo,"math.test.cjs"), "require('node:assert/strict').equal(require('./math.js')(1,2),3);\n");
    git("add",".");
    git("commit","-m","Scope permissions");
    git("branch","feature");
    const created = await request.post(api, {headers, data:{repo_root: repo, integration_ref:main, goal:"Math tools"}});
    expect(created.status(), await created.text()).toBe(201);
    const project: Project = await created.json();
    const base = api + "/" + project.id;
    const branches: BranchInventory = await (await request.get(base + "/branches", {headers})).json();
    const snapshot = branches.snapshots.find(s => s.ref === main)!;
    const scope = {snapshot_id:snapshot.id, ref:main, commit_sha:snapshot.commit_sha};
    const access = "/api/workspace/projects/" + project.id + "/access";
    expect((await request.post(base + "/access", {data:{...scope,action:"inspect"}})).status()).toBe(401);
    expect((await request.post(access, {headers:{Origin:"https://example.invalid"},data:{...scope,action:"inspect"}})).status()).toBe(403);
    await page.goto("/projects/" + project.id + "/board");
    const execution = origin + "/api/workspace/execution/" + project.id;
    expect((await request.get(execution + "/checks")).status()).toBe(200);
    const denied = await request.get(execution + "/not-available");
    expect(denied.status()).toBe(404);
    expect((await denied.json()).code).toBe("workspace_route_unavailable");
    const feature = branches.snapshots.find(s => s.ref === "refs/heads/feature")!;
    await page.getByLabel("Branch snapshot").selectOption(feature.id);
    await page.getByRole("link", {name:"Changes", exact:true}).click();
    await expect(page.getByRole("region", {name:"Branch history"})).toBeVisible();
    await expect(page.getByLabel("Branch snapshot")).toHaveValue(feature.id);
    await page.getByLabel("Branch snapshot").selectOption(snapshot.id);
    const permissions = page.getByRole("link", {name:"Permissions"});
    await permissions.click();
    await expect(page.getByLabel("Branch snapshot")).toHaveValue(snapshot.id);
    const reads = page.getByLabel("Extra file reads");
    await expect(reads).toHaveValue("24");
    await reads.fill("10");
    const save = page.getByRole("button", {name:"Save permissions"});
    await save.focus();
    await expect(save).toBeFocused();
    page.once("dialog", d => d.dismiss());
    await save.click();
    await expect(save).toBeEnabled();
    page.once("dialog", d => d.accept());
    await save.click();
    await expect(page.getByText("Permissions saved", {exact:false})).toBeVisible();
    await page.reload();
    await expect(reads).toHaveValue("10");
    await page.getByText("Policy history").click();
    await expect(page.getByText("Version 1", {exact:true})).toBeVisible();
    await page.screenshot({path:resolve(evidence,"access-light.png"),fullPage:true});
    await page.getByRole("button", {name:"Switch to dark theme"}).click();
    await page.setViewportSize({width:390,height:844});
    await reads.focus();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    await page.screenshot({path:resolve(evidence,"access-dark.png"),fullPage:true});
    const changed = await request.post(access, {headers:{Origin:origin},data:{...scope,action:"update",expected_version:2,
      limits:{extra_reads:8,skills:true,enabled:true,minutes:40}}});
    expect(changed.status(), await changed.text()).toBe(200);
    await reads.fill("17");
    page.once("dialog", d => d.accept());
    await save.click();
    await expect(page.getByRole("main").getByRole("alert")).toContainText(/changed/i);
    await page.screenshot({path:resolve(evidence,"access-error.png"),fullPage:true});
    await page.getByRole("button",{name:"Reload permissions"}).click();
    await expect(reads).toHaveValue("8");
    await page.setViewportSize({width:1440,height:900});
    if (process.env.GRAPHSYNC_CODEX_SMOKE === "1") {
      await page.getByRole("button",{name:"Check local tools"}).click();
      await expect(page.getByText("ChatGPT signed in")).toBeVisible({timeout:30000});
      const task = randomUUID();
      const draft = await request.post(base + "/plans", {headers, data:{requirements:"Addition", tasks:[
        {id:task, title:"Confirm addition", acceptance:["Before making any edits you must ask the operator a clarification question about which regression cases to add and wait for their answer. Then fix addition."], harness:"codex",target_ref:main}]}});
      const plan = await draft.json();
      const approval = await request.post(base + "/plans/" + plan.id + "/approve", {headers, data:{expected_version:plan.version}});
      const started = await request.post(base + "/runs", {headers:{...headers,"Idempotency-Key":randomUUID()},
        data:{plan_id:plan.id,expected_version:(await approval.json()).version}});
      const [card] = (await started.json()).tasks;
      const run = await request.post(base + "/tasks/" + task + "/harness",{headers,data:{...scope,action:"repository",expected_version:card.version,harness:"codex"}});
      expect(run.status(), await run.text()).toBe(200);
      const revoke = page.getByRole("button",{name:"Revoke access"});
      await expect(revoke).toBeVisible({timeout:120000});
      await expect(page.getByText("Confirm addition")).toBeVisible();
      const branch = page.getByLabel("Branch snapshot");
      await branch.selectOption({index:1});
      await expect(page.getByText("No worker grants on this revision")).toBeVisible();
      await branch.selectOption({index:0});
      await page.getByText("Grant details").first().click();
      await expect(page.getByText("Exposed", {exact:true})).toBeVisible();
      await expect(page.locator(".grant-row dd").nth(2)).toContainText("Source excerpts", {timeout:60000});
      await expect(page.locator(".grant-row dd").nth(3)).toContainText("Source excerpts");
      await page.screenshot({path:resolve(evidence,"access-grant.png"),fullPage:true});
      page.once("dialog", d => d.accept());
      await revoke.click();
      await expect(page.getByText("Revoked",{exact:true})).toBeVisible();
      await expect(revoke).toHaveCount(0);
      await page.reload();
      await expect(page.getByText("Revoked",{exact:true})).toBeVisible();
    }
  } finally {
    await rm(repo, {recursive:true,force:true,maxRetries:3});
  }
});
