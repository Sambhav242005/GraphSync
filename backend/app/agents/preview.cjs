// Run only inside the disposable, network-isolated project container.
"use strict";
const fs = require("node:fs");
const http = require("node:http");
const path = require("node:path");
const {spawn} = require("node:child_process");
const {chromium} = require("playwright-core");

const [dir, kind] = JSON.parse(process.argv[2]);
const devices = JSON.parse(process.argv[3]);
const root = path.resolve("/work", dir);
const host = "127.0.0.1";
const types = {".html":"text/html", ".css":"text/css", ".js":"text/javascript", ".mjs":"text/javascript",
  ".svg":"image/svg+xml", ".png":"image/png", ".jpg":"image/jpeg", ".jpeg":"image/jpeg", ".webp":"image/webp",
  ".gif":"image/gif", ".ico":"image/x-icon", ".json":"application/json", ".woff":"font/woff",
  ".woff2":"font/woff2", ".avif":"image/avif", ".ttf":"font/ttf"};
let server, app, browser;

async function start() {
  if (root !== "/work" && !root.startsWith("/work/")) throw Error();
  if (kind === "next") {
    if (!fs.existsSync(path.join(root,".next","BUILD_ID"))) throw Error();
    const cli = require.resolve("next/dist/bin/next", {paths:[root]});
    app = spawn(process.execPath,[cli,"start","--hostname",host,"--port","4291"],{
      cwd:root, stdio:"ignore", env:{...process.env,NODE_ENV:"production",NEXT_TELEMETRY_DISABLED:"1"}
    });
    const url = "http://" + host + ":4291";
    for (let n = 0; n < 50 && app.exitCode === null; n++) {
      try {
        const response = await fetch(url,{signal:AbortSignal.timeout(1200),redirect:"manual"});
        if (response.status < 400) return url;
      } catch {}
      await new Promise(resolve => setTimeout(resolve, 200));
    }
    throw Error();
  }
  const folder = (kind === "static" ? [root] : ["dist","build","out"].map(d => path.join(root,d)))
    .find(d => fs.existsSync(path.join(d,"index.html")));
  if (!folder || !fs.realpathSync(folder).startsWith(root)) throw Error();
  server = http.createServer((request,response) => {
    try {
      const name = decodeURIComponent(new URL(request.url,"http://localhost").pathname);
      const leaf = name.endsWith("/") ? name + "index.html" : name;
      const file = fs.realpathSync(path.resolve(folder,"." + leaf));
      const type = types[path.extname(file).toLowerCase()];
      if (request.method !== "GET" || !file.startsWith(folder + path.sep) || !type ||
          leaf.split("/").some(p => p.startsWith(".") || p === "node_modules") ||
          !fs.statSync(file).isFile() || fs.statSync(file).size > 8_000_000) throw Error();
      response.writeHead(200,{"Content-Type":type.startsWith("text/") ? type + "; charset=utf-8" : type,"X-Content-Type-Options":"nosniff","Cache-Control":"no-store"});
      fs.createReadStream(file).on("error", () => response.destroy()).pipe(response);
    } catch { response.writeHead(404).end(); }
  });
  await new Promise((resolve,reject) => server.on("error",reject).listen(0,host,resolve));
  return "http://" + host + ":" + server.address().port;
}

async function capture() {
  const origin = await start();
  browser = await chromium.launch({headless:true, timeout:12000});
  const frames = [];
  for (const [device, [width,height]] of Object.entries(devices)) {
    const context = await browser.newContext({
      viewport:{width,height}, isMobile:device !== "desktop", hasTouch:device !== "desktop",
      serviceWorkers:"block", acceptDownloads:false, reducedMotion:"reduce", deviceScaleFactor:1
    });
    let pageErrors = 0, requestErrors = 0;
    await context.route("**/*",route => new URL(route.request().url()).origin === origin ?
      route.continue() : route.abort("blockedbyclient"));
    const page = await context.newPage();
    page.on("pageerror", () => pageErrors++);
    page.on("console", item => {if (item.type() === "error") pageErrors++;});
    page.on("requestfailed", () => requestErrors++);
    page.on("response", response => {if (response.status() >= 400) requestErrors++;});
    const response = await page.goto(origin,{timeout:9000,waitUntil:"load"});
    if (!response?.ok() || new URL(page.url()).origin !== origin) throw Error();
    await page.waitForLoadState("networkidle",{timeout:2000}).catch(() => {});
    const text = await page.locator("body").innerText({timeout:3000});
    if (text.length > 128000) throw Error();
    const pixels = await page.screenshot({type:"png",timeout:5000,animations:"disabled",caret:"hide"});
    if (pixels.length > 2000000) throw Error();
    frames.push({device,text,data:pixels.toString("base64"),pageErrors,requestErrors});
    await context.close();
  }
  // The parent reads through a nonblocking pipe. Larger captures must wait for it to drain.
  await new Promise((resolve, reject) => {
    process.stdout.write(JSON.stringify({frames}), error => error ? reject(error) : resolve());
  });
}
capture().catch(() => {process.exitCode=1;}).finally(async () => {
  if (browser) await browser.close();
  if (server) server.close();
  if (app) app.kill();
});
