import { expect as baseExpect, test } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { mkdir, mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import type { BranchInventory, Project } from "../lib/workspace";
import type { components } from "../lib/api.generated";

const expect = baseExpect.configure({timeout: 18000});
const api = "http://127.0.0.1:8042/api/v1/projects";
const evidence = resolve(process.cwd(), "../.graphsync/evidence/t15");

test("runs actual checks, inspects responsive captures and reports the exact failed command", async ({page,request}) => {
  test.setTimeout(300000);
  const repo = await mkdtemp(join(tmpdir(),"graphsync-verification-"));
  const git = (...args:string[]) => execFileSync("git",["-c","user.name=GraphSync Test",
    "-c","user.email=test@example.invalid",...args],{cwd:repo});
  const headers = {Authorization:"Bearer " + process.env.GRAPHSYNC_TEST_TOKEN};
  const shot = async (name:string) => {
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    await page.screenshot({path:resolve(evidence,name+".png"), fullPage:true});
  };
  try {
    await mkdir(evidence,{recursive:true});
    git("init","-b","main");
    await writeFile(join(repo,"index.html"),'<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1">' +
      '<style>*{box-sizing:border-box}body{padding:6vw;background:#f4efe7;color:#1a3d32;font:20px system-ui}' +
      'header{display:flex;justify-content:space-between;align-items:center}strong{letter-spacing:.14em}h1{font:8vw Georgia}' +
      'article{display:flex;gap:2em;padding:5vw;background:#214437;color:#fdf9ed;border-radius:20px}' +
      'span{margin-left:auto;font:2em Georgia}@media(max-width:660px){body{font-size:16px}article{display:grid}span{margin:0}}</style>' +
      '<header><strong>CLOVER</strong> Orders</header><h1>Order summary</h1><article>Stoneware planter · 2<span>PLACEHOLDER</span></article>');
    await writeFile(join(repo,"package.json"),JSON.stringify({name:"clover",version:"1.0.0",
      scripts:{build:"node build.cjs",test:"node --test"}}));
    await writeFile(join(repo,"build.cjs"),"const fs=require('fs'); fs.mkdirSync('dist');" +
      "fs.writeFileSync('dist/index.html',fs.readFileSync('index.html','utf8').replace('PLACEHOLDER','$84.00'));");
    await writeFile(join(repo,"order.test.cjs"),"const fs=require('fs');console.log('Checking built order total');" +
      "require('assert')(fs.readFileSync('dist/index.html','utf8').includes('$84.00'));");
    git("add","."); git("commit","-m","Order totals");
    git("switch","-c","broken");
    await writeFile(join(repo,"order.test.cjs"),"console.error('Total differs');console.error('password=synthetic-stub');process.exit(9);");
    git("commit","-am","Wrong total");
    git("switch","main");
    git("switch","-c","earlier");
    await writeFile(join(repo,"index.html"),"<!doctype html><h1>Previous order</h1><p>$74.00</p>");
    git("rm","order.test.cjs","package.json","build.cjs");
    git("commit","-am","Earlier static version");
    git("switch","main");
    const project: Project = await (await request.post(api,{headers,data:{integration_ref:"refs/heads/main",
      repo_root:repo,goal:"Build the receipt page"}})).json();
    const base = api + "/" + project.id;
    const inventory: BranchInventory = await (await request.get(base+"/branches",{headers})).json();
    const [head,broken,earlier] = inventory.snapshots;
    const url = "/api/workspace/projects/" + project.id;
    const input = {snapshot_id:head.id,ref:head.ref,commit_sha:head.commit_sha};
    expect((await request.post(url+"/verification",{headers:{Origin:"https://example.invalid"},data:input})).status()).toBe(403);
    await page.goto("/projects/"+project.id+"/verification");
    await expect(page.getByRole("heading",{name:"Verification",exact:true})).toBeVisible();
    await expect(page.getByText("No checks recorded at this revision.")).toBeVisible();
    const start = page.getByRole("button",{name:"Run checks and preview"});
    await start.focus(); await expect(start).toBeFocused();
    await start.click();
    await expect(start).toBeDisabled();
    const img = page.getByRole("img",{name:/Desktop preview/});
    await expect(img).toBeVisible({timeout:120000});
    await expect.poll(() => img.evaluate((node:HTMLImageElement) => node.naturalWidth)).toBe(1440);
    await expect(page.getByText("Passed",{exact:true}).first()).toBeVisible();
    await page.getByRole("button",{name:"Show log for root · npm test"}).click();
    await expect(page.getByText(/Checking built order total/)).toBeVisible();
    await shot("verification-light");
    const query = "?snapshot="+head.id+"&ref="+encodeURIComponent(head.ref)+"&commit="+head.commit_sha;
    const report: components["schemas"]["VerificationHistory"] = await (await request.get(url+"/verification"+query)).json();
    const item = report.runs[0];
    expect(item.commit_sha).toBe(head.commit_sha);
    expect((await request.get(url+"/artifacts/"+item.frames[0].id+query+"&run="+item.id)).status()).toBe(200);
    const other = "?snapshot="+broken.id+"&ref="+encodeURIComponent(broken.ref)+"&commit="+broken.commit_sha;
    expect((await request.get(url+"/artifacts/"+item.frames[0].id+other+"&run="+item.id)).status()).toBe(404);
    await page.getByRole("button",{name:"Tablet",exact:true}).click();
    await expect(page.getByRole("img",{name:/Tablet preview/})).toBeVisible();
    await page.getByRole("button",{name:"Mobile",exact:true}).click();
    await expect(page.getByRole("img",{name:/Mobile preview/})).toBeVisible();
    await page.getByRole("button",{name:"Switch to dark theme"}).click();
    await page.setViewportSize({width:390,height:844});
    await shot("verification-dark");
    await page.getByLabel("Branch snapshot").selectOption(earlier.id);
    await expect(page.getByText("No checks recorded at this revision.")).toBeVisible();
    await start.click();
    await expect(page.getByText("Captured",{exact:true}).first()).toBeVisible({timeout:120000});
    await expect(page.getByText("Passed",{exact:true})).toHaveCount(0);
    await page.getByLabel("Compare with a committed preview").selectOption(head.id);
    await expect(page.getByRole("img",{name:/preview of main/})).toBeVisible();
    await expect(page.getByRole("img",{name:/preview of earlier/})).toBeVisible();
    await expect(page.getByText(/pixels changed/)).toBeVisible();
    await expect(page.getByLabel("Changed pixels")).toBeVisible();
    await page.getByLabel("Compare with a committed preview").selectOption("");
    await expect(page.getByText(/pixels changed/)).toHaveCount(0);
    await page.getByLabel("Compare with a committed preview").selectOption(head.id);
    await expect(page.getByText(/pixels changed/)).toBeVisible();
    await shot("verification-comparison");
    await page.getByLabel("Branch snapshot").selectOption(broken.id);
    await expect(page.getByText("No checks recorded at this revision.")).toBeVisible();
    await expect(page.getByRole("img",{name:/preview/})).toHaveCount(0);
    await start.click();
    await expect(page.getByText("Failed",{exact:true}).first()).toBeVisible({timeout:90000});
    await page.getByRole("button",{name:"Show log for root · npm test"}).click();
    await expect(page.getByText(/Total differs/)).toBeVisible();
    await expect(page.getByText(/synthetic-stub/)).toHaveCount(0);
    await shot("verification-failed");
    await page.route("**/api/workspace/projects/*/artifacts/**",route => route.fulfill({status:403,
      contentType:"application/json",body:JSON.stringify({message:"Access denied for this artifact."})}));
    await page.getByLabel("Branch snapshot").selectOption(head.id);
    await expect(page.getByRole("alert").filter({hasText:"Access denied for this artifact."})).toBeVisible();
    await shot("verification-denied");
    expect(git("status","--porcelain").toString()).toBe("");
    expect(git("rev-parse","HEAD").toString().trim()).toBe(head.commit_sha);
  } finally {
    await page.close();
    await rm(repo,{recursive:true,force:true,maxRetries:12,retryDelay:150});
  }
});
