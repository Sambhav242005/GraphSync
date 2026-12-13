import { expect as baseExpect, test } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import { mkdir, mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import type { BranchInventory, Project } from "../lib/workspace";

const expect = baseExpect.configure({ timeout: 22000 });
const api = "http://127.0.0.1:8042/api/v1/projects";
const evidence = resolve(process.cwd(), "../.graphsync/evidence/t15");
const main = "refs/heads/main";

test("scoped session history, clarification inbox, exact answer and return to task", async ({ page, request }) => {
  test.setTimeout(350000);
  page.setDefaultTimeout(18000);
  const repo = await mkdtemp(join(tmpdir(), "graphsync-workforce-"));
  const git = (...args: string[]) => execFileSync("git", [
    "-c", "user.name=GraphSync Test", "-c", "user.email=test@example.invalid", ...args
  ], {cwd:repo});
  const headers = { Authorization: "Bearer " + process.env.GRAPHSYNC_TEST_TOKEN };
  const shot = async (name: string) => {
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    await page.screenshot({path:resolve(evidence,name + ".png"),fullPage:true});
  };
  try {
    await mkdir(evidence, {recursive:true});
    git("init","-b","main");
    await writeFile(join(repo, "math.js"), "function add(a, b) { return a - b; }\nmodule.exports = add;\n");
    await writeFile(join(repo, "math.test.cjs"), "require('node:assert/strict').equal(require('./math.js')(1,2),3);\n");
    git("add", "."); git("commit", "-m", "Addition"); git("branch","feature");
    const project: Project = await (await request.post(api, {headers, data:{repo_root:repo, integration_ref:main,
      goal:"Repair the addition function"}})).json();
    const base = api + "/" + project.id;
    const inventory: BranchInventory = await (await request.get(base + "/branches",{headers})).json();
    const [head, feature] = inventory.snapshots;
    const scope = {snapshot_id:head.id, commit_sha:head.commit_sha, ref:head.ref};
    expect((await request.post(base + "/workforce",{data:scope})).status()).toBe(401);
    expect((await request.post(base + "/workforce",{headers,data:{...scope,ref:feature.ref}})).status()).toBe(409);
    const workforce = "/api/workspace/projects/" + project.id + "/workforce";
    expect((await request.post(workforce,{headers:{Origin:"https://example.invalid"},data:scope})).status()).toBe(403);
    await page.goto("/projects/" + project.id + "/agents");
    await expect(page.getByRole("heading", {name:"Workforce"})).toBeVisible();
    await expect(page.getByText("No Codex sessions at this revision.")).toBeVisible();
    await page.route("**/api/workspace/projects/*/workforce", r => r.fulfill({
      status:503,contentType:"application/json",body:JSON.stringify({message:"Worker activity is unavailable."})}));
    await page.getByRole("button", {name:"Refresh activity"}).click();
    await expect(page.getByRole("alert").filter({hasText:"Worker activity is unavailable."})).toBeVisible();
    await shot("workforce-error");
    await page.unroute("**/api/workspace/projects/*/workforce");
    await page.getByRole("button", {name:"Refresh activity"}).click();
    if (process.env.GRAPHSYNC_CODEX_SMOKE !== "1") return;
    const task = randomUUID();
    const draft = await request.post(base + "/plans", {headers, data:{requirements:"Addition", tasks:[
      {id:task, title:"Fix addition", acceptance:["Before making any edits you must ask the operator a clarification question about which regression cases to add and wait for their answer. Then fix addition."], harness:"codex",target_ref:main}]}});
    const plan = await draft.json();
    const approval = await request.post(base + "/plans/" + plan.id + "/approve", {headers, data:{expected_version:plan.version}});
    const started = await request.post(base + "/runs", {headers:{...headers,"Idempotency-Key":randomUUID()},
      data:{plan_id:plan.id,expected_version:(await approval.json()).version}});
    const [card] = (await started.json()).tasks;
    const run = await request.post(base + "/tasks/" + task + "/harness",{headers,data:{...scope,
      action:"repository",expected_version:card.version,harness:"codex"}});
    expect(run.status(), await run.text()).toBe(200);
    await expect(page.getByText("Needs an answer", {exact:true}).first()).toBeVisible({timeout:140000});
    await expect(page.getByText("Turn 1", {exact:true}).first()).toBeVisible();
    const branch = page.getByLabel("Branch snapshot");
    await branch.selectOption(feature.id);
    await expect(page.getByText("No Codex sessions at this revision.")).toBeVisible();
    await branch.selectOption(head.id);
    await page.getByRole("link", {name:"Decisions",exact:true}).click();
    const reply = page.getByLabel("Clarification for Fix addition");
    await reply.fill("password=not-a-real-credential");
    await page.getByRole("button",{name:"Answer and resume"}).click();
    await expect(page.getByText(/without sensitive values/)).toBeVisible();
    await reply.fill("Test 2 plus 3 equals 5, and negative 5 plus 2 equals negative 3. Add a focused regression test.");
    await reply.focus();
    await expect(reply).toBeFocused();
    await shot("inbox-light");
    await page.getByRole("button",{name:"Switch to dark theme"}).click();
    await page.setViewportSize({width:390,height:844});
    await shot("inbox-dark");
    await page.getByRole("button",{name:"Answer and resume"}).click();
    await expect(reply).toHaveCount(0);
    await page.getByLabel("Workspace view").selectOption("agents");
    await expect(page.getByText("Awaiting review", {exact:true}).first()).toBeVisible({timeout:160000});
    await expect(page.getByText("Turn 2",{exact:true}).first()).toBeVisible();
    await expect(page.getByText("Response returned", {exact:true}).first()).toBeVisible();
    await shot("workforce-dark");
    await page.setViewportSize({width:1440,height:950});
    await page.getByRole("button",{name:"Switch to light theme"}).click();
    await page.getByText("Turn 1", {exact:true}).first().click();
    await shot("workforce-light");
    await page.getByRole("link",{name:"Open task",exact:true}).first().click();
    await expect(page.getByRole("button",{name:"Review checked changes"})).toBeVisible();
    expect(git("rev-parse","HEAD").toString().trim()).toBe(head.commit_sha);
  } finally {
    await page.close();
    await rm(repo,{recursive:true,force:true,maxRetries:12,retryDelay:150});
  }
});
