import { expect as baseExpect, test } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { mkdir, mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import type { BranchInventory, Project } from "../lib/workspace";

const expect = baseExpect.configure({timeout: 20000});
const api = "http://127.0.0.1:8042/api/v1/projects";
const evidence = resolve(process.cwd(), "../.graphsync/evidence/t15");

test("compares committed branches, reports a Git conflict and prepares a repair plan", async ({page,request}, testInfo) => {
  test.setTimeout(150000);
  const repo = await mkdtemp(join(tmpdir(), "graphsync-branches-"));
  const git = (...args: string[]) => execFileSync("git", ["-c", "user.name=GraphSync Test",
    "-c", "user.email=test@example.invalid", ...args], {cwd: repo});
  const shot = async (name: string) => {
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    await page.screenshot({path:resolve(evidence,name + ".png"),fullPage:true});
  };
  const headers = { Authorization:"Bearer " + process.env.GRAPHSYNC_TEST_TOKEN };
  try {
    await mkdir(evidence,{recursive:true});
    git("init","-b","main");
    const file = join(repo,"total.py");
    await writeFile(file, "def total(a, b):\n    return a - b\n");
    git("add","."); git("commit","-m","Initial calculation");
    git("switch","-c","feature");
    await writeFile(file, "def total(a, b):\n    return a + b\n");
    await writeFile(join(repo,"settings.txt"),"password=not-a-real-credential\n");
    git("add","."); git("commit","-m","Addition");
    git("switch","main");
    await writeFile(file, "def total(a, b):\n    return a * b\n");
    git("commit","-am","Multiplication");
    await writeFile(file,"# local draft\n");
    const project: Project = await (await request.post(api, {headers,data:{repo_root:repo,
      integration_ref:"refs/heads/main",goal:"Correct order totals"}})).json();
    const base = api + "/" + project.id;
    const inventory: BranchInventory = await (await request.get(base + "/branches",{headers})).json();
    const [main, feature] = inventory.snapshots;
    const scope = {ref:feature.ref,snapshot_id:feature.id,commit_sha:feature.commit_sha};
    const indexed = await request.post(base + "/knowledge/graph/index",{headers,data:scope});
    expect(indexed.status(),await indexed.text()).toBe(200);
    const python = process.env.GRAPHSYNC_TEST_PYTHON;
    const args = python ? [] : ["run","--offline","--locked","python"];
    execFileSync(python ?? "uv",[...args,"-B","-c",
      "from pathlib import Path\nfrom uuid import UUID\nimport sys\nfrom app.db import Database\n" +
      "from app.workspace.merge import MergeQueue\n" +
      "db=Database(Path(sys.argv[1]))\nqueue=MergeQueue(db,UUID(sys.argv[2]),Path(sys.argv[3]))\n" +
      "assert queue.prepare(UUID(sys.argv[4]),sys.argv[5]).state=='blocked'",
      testInfo.config.metadata.testDatabase,project.id,join(repo,".git","checks"),feature.id,main.commit_sha],
      {cwd: resolve(process.cwd(),"../backend")});
    const url = "/api/workspace/projects/" + project.id + "/workspace";
    expect((await request.post(url,{headers:{Origin:"https://example.invalid"},data:scope})).status()).toBe(403);
    await page.goto("/projects/" + project.id + "/workspace");
    await expect(page.getByRole("heading",{name:"Branches",exact:true})).toBeVisible();
    await expect(page.getByText("Git reported merge conflicts")).toBeVisible();
    await expect(page.getByText("Registered · Dirty")).toBeVisible();
    await page.getByRole("button",{name:"Inspect feature",exact:true}).click();
    await expect(page.getByLabel("Branch snapshot")).toHaveValue(feature.id);
    await page.getByLabel("Compare against").selectOption(main.id);
    await expect(page.getByText("1 ahead · 1 behind")).toBeVisible();
    await expect(page.getByText(/Both branches changed/)).toBeVisible();
    const change = page.getByRole("button",{name:"View diff for total.py"});
    await change.focus();
    await expect(change).toBeFocused();
    await change.click();
    await expect(page.getByText(/- +return a \* b/)).toBeVisible();
    await expect(page.getByText(/\+ +return a \+ b/)).toBeVisible();
    await expect(page.getByText(/local draft/)).toHaveCount(0);
    await shot("branches-light");
    await page.getByRole("button",{name:"Switch to dark theme"}).click();
    await page.setViewportSize({width:390,height:844});
    await shot("branches-dark");
    await page.getByRole("button",{name:"View diff for settings.txt"}).click();
    await expect(page.getByRole("alert").filter({hasText:/restricted/})).toBeVisible();
    await expect(page.getByText(/not-a-real/)).toHaveCount(0);
    await shot("branches-error");
    await page.getByRole("button",{name:"Draft repair"}).click();
    await page.getByLabel("Expected behavior").fill("Use addition for totals. Preserve other calculations.");
    await page.getByRole("button",{name:"Save repair draft"}).click();
    await page.getByRole("link",{name:"Review repair plan"}).click();
    await expect(page.getByText(/Use addition for totals/).first()).toBeVisible();
    const plans = await (await request.get(base + "/plans",{headers})).json();
    expect(plans[0].state).toBe("draft");
    expect(plans[0].draft.tasks[0].target_ref).toBe(main.ref);
    expect(plans[0].draft.tasks[0].harness).toBe("codex");
    expect(git("rev-parse","HEAD").toString().trim()).toBe(main.commit_sha);
    expect(git("status","--porcelain").toString()).toContain("total.py");
  } finally {
    await page.close();
    await rm(repo,{recursive:true,force:true,maxRetries:12,retryDelay:150});
  }
});
