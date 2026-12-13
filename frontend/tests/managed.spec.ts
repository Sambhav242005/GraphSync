import { expect as baseExpect, test } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import { mkdir, mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import type { Project } from "../lib/workspace";

const expect = baseExpect.configure({ timeout: 30000 });
const api = "http://127.0.0.1:8042/api/v1/projects";
const evidence = resolve(process.cwd(), "../.graphsync/evidence/t15");
const main = "refs/heads/main";

for (const repair of [false, true]) test(repair ? "automatic repair keeps the original task after a merge conflict" :
  "two independently reviewed Codex changes share one managed target", async ({page, request}) => {
  test.setTimeout(450000);
  page.setDefaultTimeout(30000);
  const repo = await mkdtemp(join(tmpdir(), "graphsync-parallel-"));
  const git = (...args: string[]) => execFileSync("git", [
    "-c", "user.name=GraphSync Test", "-c", "user.email=test@example.invalid", ...args,
  ], {cwd: repo, encoding:"utf8"}).trim();
  const headers = { Authorization: "Bearer " + process.env.GRAPHSYNC_TEST_TOKEN };
  const shot = async (name: string) => {
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    await page.screenshot({path: resolve(evidence, "managed-" + name + ".png")});
  };
  try {
    await mkdir(evidence, {recursive: true});
    git("init", "--initial-branch=main");
    await writeFile(join(repo, "math.js"), "module.exports = (a,b) => a+b;\n");
    await writeFile(join(repo, "math.test.cjs"), "require('node:assert/strict').equal(require('./math.js')(4, 2),6);\n");
    git("add", ".");
    git("commit", "-m", "Baseline");
    const initial = git("rev-parse", "HEAD");
    const res = await request.post(api, {headers, data: {repo_root: repo, integration_ref: main,
      goal:"Add two independent arithmetic operations", managed_integration: true}});
    expect(res.status()).toBe(201);
    const project: Project = await res.json();
    const base = api + "/" + project.id;
    const title = (name: string) => !repair ? name + " numbers" :
      name === "Multiply" ? "Enable compact mode" : "Choose blue accent";
    const file = (name: string) => repair ? "display.json" : name.toLowerCase() + ".js";
    const tasks = ["Multiply", "Subtract"].map(name => ({
      id:randomUUID(), title: title(name), harness:"codex",
      acceptance:repair ? ["Create or update display.json at repository root. Set the JSON property " +
        (name === "Multiply" ? "compact to true" : 'accent to "blue"') +
        ". Preserve all existing properties. Do not add other properties or change any other files."] :
        ["Create " + name.toLowerCase() + ".js exporting one CommonJS function to " +
        name.toLowerCase() + " two integers. Test it in " + name.toLowerCase() +
        ".test.cjs. Do not modify other files."],
    }));
    const draft = await request.post(base + "/plans", {headers, data: {requirements:"Expand arithmetic", tasks}});
    expect(draft.status()).toBe(201);
    const plan = await draft.json();
    const approved = await request.post(base + "/plans/" + plan.id + "/approve", {headers, data:{expected_version:plan.version}});
    const started = await request.post(base + "/runs", {headers:{...headers, "Idempotency-Key":randomUUID()},
      data:{plan_id:plan.id,expected_version:(await approved.json()).version}});
    expect(started.status()).toBe(201);
    await page.goto("/projects/" + project.id + "/board");
    const area = page.getByRole("region", {name:"Codex worker queue"});
    const inspector = page.getByRole("region", {name:"Task details"});
    const button = (name: string) => inspector.getByRole("button", {name,exact:true});
    const card = (name: string, status: string) => page.getByRole("button", {name: new RegExp(title(name) + ".*" + status)});
    await area.getByRole("button", {name:/View queue/}).click();
    const schedule = area.getByRole("button", {name: "Schedule 2 tasks"});
    await expect(schedule).toBeVisible();
    await schedule.focus();
    await expect(schedule).toBeFocused();
    await schedule.evaluate(el => el.scrollIntoView({block:"center"}));
    await shot("queue");
    expect((await request.post("/api/workspace/projects/" + project.id + "/workers", {
      headers:{Origin:"https://example.invalid"}, data:{action:"schedule"},
    })).status()).toBe(403);
    if (process.env.GRAPHSYNC_CODEX_SMOKE !== "1") return;
    page.once("dialog", dialog => dialog.accept());
    await schedule.click();
    await expect(area).toContainText("Schedule saved");
    await area.getByRole("button", {name:/Hide queue/}).click();
    for (const name of ["Multiply", "Subtract"]) {
      await expect(card(name, "paused").or(card(name,"failed"))).toBeVisible({timeout:200000});
      await expect(card(name, "paused")).toBeVisible();
    }
    async function approveBranch(name: string) {
      await card(name, "paused").click();
      await button("Review checked changes").click();
      await expect(inspector.getByLabel("Proposed changes")).toContainText(file(name));
      const automatic = inspector.getByRole("checkbox", {name:/Queue one Codex repair/});
      await expect(automatic).toBeChecked();
      if (repair) {
        await automatic.focus();
        await expect(automatic).toBeFocused();
        await automatic.uncheck();
        await expect(automatic).not.toBeChecked();
        await automatic.check();
      }
      await button("Commit to new branch").click();
      await expect(inspector).toContainText("Branch tests passed.");
      await button("Review local merge").click();
      await expect(inspector.getByLabel("Changes to integrate")).toContainText(file(name));
    }
    const merge = button("Approve local merge");
    await approveBranch("Multiply");
    await expect(merge).toBeDisabled();
    const held = inspector.getByText(new RegExp(title("Subtract") + ".*still uses this commit"));
    await held.evaluate(el => el.scrollIntoView({block:"center"}));
    await shot(repair ? "repair-hold" : "hold-light");
    await page.getByRole("button", {name:"Switch to dark theme"}).click();
    await page.setViewportSize({width:390,height:844});
    await held.evaluate(el => el.scrollIntoView({block:"center"}));
    await shot(repair ? "repair-hold-dark" : "hold-dark");
    await page.setViewportSize({width:1440,height:900});
    await approveBranch("Subtract");
    await expect(merge).toBeEnabled();
    await merge.click();
    await expect(card("Subtract", "merged")).toBeVisible();
    const next = git("rev-parse",project.integration_ref);
    expect(next).not.toBe(initial);
    await page.reload();
    await card("Multiply","completed").click();
    if (repair) {
      const option = inspector.getByRole("checkbox", {name:/Queue one Codex repair/});
      await expect(option).toBeChecked();
      await page.setViewportSize({width:390,height:844});
      await option.focus();
      await option.evaluate(el => el.scrollIntoView({block:"center"}));
      await shot("repair-choice");
      const scheduled = page.waitForResponse(r => r.url().endsWith("/harness") &&
        r.request().postDataJSON()?.action === "candidate");
      await button("Review local merge").click();
      const response = await scheduled;
      expect(response.status()).toBe(200);
      const result = await response.json();
      expect(result.task.id).toBe(tasks[0].id);
      expect(result.repair_notice).toContain("repair scheduled");
      await expect(card("Multiply","paused")).toBeVisible({timeout:180000});
      await page.getByRole("button", {name:"Switch to light theme"}).click();
      await page.setViewportSize({width:1440,height:900});
      await approveBranch("Multiply");
      await expect(inspector.getByLabel("Changes to integrate")).toContainText("compact");
    } else {
      await button("Review local merge").click();
      await expect(inspector.getByLabel("Changes to integrate")).toContainText("multiply.js");
      await expect(inspector.getByLabel("Changes to integrate")).not.toContainText("subtract.js");
    }
    await expect(inspector).toContainText(next.slice(0,10));
    await merge.focus();
    await expect(merge).toBeFocused();
    await merge.evaluate(el => el.scrollIntoView({block:"center"}));
    await shot(repair ? "repaired" : "recheck");
    await merge.click();
    for (const name of ["Multiply","Subtract"]) {
      await expect(card(name,"merged")).toBeVisible();
      if (!repair) expect(git("show", project.integration_ref + ":" + file(name))).toContain("exports");
    }
    if (repair) expect(JSON.parse(git("show", project.integration_ref + ":display.json"))).toEqual({accent:"blue",compact:true});
    await shot(repair ? "repair-merged" : "merged");
    expect(git("rev-parse","HEAD")).toBe(initial);
    expect(git("status","--porcelain")).toBe("");
  } finally {
    await rm(repo,{force:true,recursive:true,maxRetries:4});
  }
});
