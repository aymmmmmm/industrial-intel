// Verify the current native simulator build against the published articles and tab pages.
// Complete compilation first; the script does not clear app data or publish content.
const fs = require("node:fs"),
  assert = require("node:assert/strict");
const {
  chromium,
} = require("/home/ym/dev/industrial-intel/admin/node_modules/@playwright/test");
const {
  connect,
} = require("/home/ym/dev/industrial-intel/scripts/wechat/cdp.cjs");
const r = "/home/ym/dev/industrial-intel",
  out = r + "/artifacts/filing-wait";
const pause = (ms) => new Promise((r) => setTimeout(r, ms));
let app;
async function ev(c, expression) {
  const v = await c.call("Runtime.evaluate", {
    expression,
    returnByValue: true,
    awaitPromise: true,
  });
  if (v.exceptionDetails)
    throw Error(
      JSON.stringify({
        description: v.exceptionDetails.exception?.description,
        preview: v.exceptionDetails.exception?.preview?.properties?.filter(
          (x) => ["errMsg", "message"].includes(x.name),
        ),
      }),
    );
  return v.result.value;
}
async function state() {
  return JSON.parse(
    await ev(
      app,
      `JSON.stringify((()=>{const p=typeof getCurrentPages === "function" ? getCurrentPages().at(-1) : null;return {route:p?.route||"",data:p?.data||{}}})())`,
    ),
  );
}
async function until(fn) {
  for (let i = 0; i < 80; i++) {
    if (await fn()) return;
    await pause(250);
  }
  throw Error("native wait timed out");
}
async function view() {
  const s = await state();
  return connect((t) => t.url.includes("/__pageframe__/" + s.route));
}
async function click(text) {
  const v = await view();
  try {
    const rect = await ev(
      v,
      `(()=>{const e=[...document.querySelectorAll('wx-button')].find(e=>e.textContent.trim()===${JSON.stringify(text)});if(!e)throw Error('button missing');e.scrollIntoView({block:'center'});return JSON.stringify(e.getBoundingClientRect().toJSON());})()`,
    );
    await pause(200);
    const b = JSON.parse(rect);
    for (const type of ["mousePressed", "mouseReleased"])
      await v.call("Input.dispatchMouseEvent", {
        type,
        x: b.x + b.width / 2,
        y: b.y + b.height / 2,
        button: "left",
        clickCount: 1,
      });
  } finally {
    v.close();
  }
  await pause(250);
}
(async () => {
  const browser = await chromium.connectOverCDP("http://127.0.0.1:9420");
  const ide = browser
    .contexts()[0]
    .pages()
    .find((p) => p.url().includes("electron-project"));
  await pause(3000);
  app = await connect((t) => t.url.includes("/appservice/"));
  await app.call("Runtime.enable");
  await until(async () => !!(await state()).route);
  await ev(app, `void wx.navigateTo({url:'/pages/login/index'})`);
  await until(async () => (await state()).route === "pages/login/index");
  console.log("native login page ready");
  const credentials = JSON.parse(
    fs.readFileSync(r + "/data/miniprogram-review-credentials.json"),
  );
  await until(async () => {
    const c = await view();
    try {
      return await ev(c, `document.querySelectorAll('input').length===2`);
    } finally {
      c.close();
    }
  });
  const v = await view();
  for (const [index, val] of [
    credentials.username,
    credentials.password,
  ].entries())
    await ev(
      v,
      `(()=>{const e=document.querySelectorAll('input')[${index}];e.focus();e.value=${JSON.stringify(val)};e.dispatchEvent(new Event('input',{bubbles:true}));e.dispatchEvent(new Event('change',{bubbles:true}));})()`,
    );
  v.close();
  await click("登录");
  await until(async () => !(await state()).route.includes("/login/"));
  const checks = [];
  for (const name of ["product", "phm", "agent"]) {
    const a = JSON.parse(fs.readFileSync(out + "/" + name + ".json"));
    await ev(
      app,
      `void wx.navigateTo({url:${JSON.stringify("/pages/article/index?id=" + a.id)}})`,
    );
    await until(async () => {
      const s = await state();
      return (
        s.route === "pages/article/index" &&
        s.data.value?.id === a.id &&
        !s.data.loading
      );
    });
    const s = await state();
    assert.equal(
      s.data.hasContent,
      true,
      "latest build must expose retained-content state",
    );
    const graph = s.data.value.content.reading.diagram;
    if (graph) assert.equal(graph.nodes.length, 5);
    assert.equal(s.data.value.version, 2);
    await pause(500);
    let c = await view();
    const dims = JSON.parse(
      await ev(
        c,
        `JSON.stringify({viewport:innerWidth,page:document.documentElement.scrollWidth,nodes:document.querySelectorAll('.diagram-node').length,tableCount:document.querySelectorAll('scroll-view,wx-scroll-view').length})`,
      ),
    );
    assert.ok(dims.page <= dims.viewport + 1);
    if (graph) assert.equal(dims.nodes, 5);
    fs.writeFileSync(
      out + "/" + name + "-native.png",
      Buffer.from((await c.call("Page.captureScreenshot")).data, "base64"),
    );
    c.close();
    if (graph) {
      await click("文字说明");
      await click("原文依据");
      c = await view();
      const title = await ev(
        c,
        `document.querySelector('.diagram-citation').textContent.trim()`,
      );
      c.close();
      await click(title);
    } else {
      c = await view();
      const title = await ev(
        c,
        `document.querySelector('.source-link').textContent.trim()`,
      );
      c.close();
      await click(title);
    }
    await until(async () => !!(await state()).data.source);
    assert.ok((await state()).data.source.quote);
    checks.push({
      name,
      article: a.id,
      version: 2,
      ...dims,
      source_opened: true,
    });
    console.log(name, "native real API and graph interaction passed");
    await ev(app, `void wx.navigateBack()`);
    await pause(300);
  }
  for (const tab of ["today", "topics", "weekly", "me"]) {
    await ev(app, `void wx.switchTab({url:'/pages/${tab}/index'})`);
    await until(async () => {
      const s = await state();
      return (
        s.route === `pages/${tab}/index` && s.data.hasContent && !s.data.loading
      );
    });
    await pause(400);
    const c = await view();
    fs.writeFileSync(
      out + "/" + tab + "-native.png",
      Buffer.from((await c.call("Page.captureScreenshot")).data, "base64"),
    );
    c.close();
    checks.push({ tab, hasContent: true, real_api: true });
  }
  fs.writeFileSync(
    out + "/native-results.json",
    JSON.stringify(
      {
        runtime: "WeChat Linux adapted developer tool 2.02.2609240-2",
        host: "128",
        virtual_display: true,
        wechat_identity: "tourist",
        application_account: "miniprogram-review",
        actual_phone: false,
        real_published_api: true,
        checks,
      },
      null,
      2,
    ),
  );
  app.close();
  await browser.close();
})().catch((e) => {
  console.error(e.message);
  if (app) app.close();
  process.exit(1);
});
