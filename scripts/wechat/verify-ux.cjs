// 使用已发布内容验证阅读导航、底部操作和原文弹层。
// 构建并完整编译后运行；验证使用独立阅读账号，不清除应用数据或发布内容。
const fs = require("node:fs"),
  assert = require("node:assert/strict");
const {
  chromium,
} = require("/home/ym/dev/industrial-intel/admin/node_modules/@playwright/test");
const {
  connect,
} = require("/home/ym/dev/industrial-intel/scripts/wechat/cdp.cjs");
const r = "/home/ym/dev/industrial-intel",
  out = r + "/artifacts/ux-release-20261104";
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
  fs.mkdirSync(out, { recursive: true });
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
  async function snap(name) {
    const c = await view();
    try {
      const dims = await ev(
        c,
        `({viewport:innerWidth, page:document.documentElement.scrollWidth, height:innerHeight})`,
      );
      assert.ok(dims.page <= dims.viewport + 1, name + " overflows");
      const image = await c.call("Page.captureScreenshot");
      fs.writeFileSync(
        out + "/" + name + ".png",
        Buffer.from(image.data, "base64"),
      );
      checks.push({ name, ...dims });
    } finally {
      c.close();
    }
  }
  async function navigate(path, tab = false) {
    await ev(
      app,
      `void wx.${tab ? "switchTab" : "navigateTo"}({url:${JSON.stringify("/pages/" + path)}})`,
    );
    const route = "pages/" + path.split("?")[0];
    await until(async () => {
      const s = await state();
      return s.route === route && s.data.hasContent && !s.data.loading;
    });
    await pause(350);
  }
  for (const tab of ["today", "topics", "weekly", "me"]) {
    await navigate(tab + "/index", true);
    await snap(tab);
  }
  await navigate("article/index?id=55e3e36d-7fe4-4cf6-a6cd-4bc2c535669a");
  await snap("article-top");
  let c = await view();
  const geometry = await ev(
    c,
    `(()=>{const b=document.querySelector('.reading-actions').getBoundingClientRect();const buttons=[...document.querySelectorAll('.action-buttons wx-button')].map(e=>({text:e.textContent.trim(),height:e.getBoundingClientRect().height}));return {top:b.top,bottom:b.bottom,height:innerHeight,buttons};})()`,
  );
  assert.ok(geometry.bottom <= geometry.height + 1 && geometry.top > 0);
  assert.ok(geometry.buttons.every((b) => b.height >= 43));
  c.close();
  checks.push({ name: "fixed-actions", ...geometry });
  await click("洞察");
  c = await view();
  const anchor = await ev(
    c,
    `document.querySelector('#insight').getBoundingClientRect().top`,
  );
  assert.ok(Math.abs(anchor) < 12, "insight anchor not reached: " + anchor);
  c.close();
  await snap("article-insight");
  await click("回顶部 ↑");
  await click("原文来源");
  const sourceCount = (await state()).data.value.sources.length;
  await click(sourceCount + " 条原文依据 展开 ＋");
  await until(async () => (await state()).data.sourcesExpanded);
  c = await view();
  const first = await ev(
    c,
    `document.querySelector('.source-link').textContent.trim()`,
  );
  c.close();
  await click(first);
  await until(async () => !!(await state()).data.source);
  await snap("source-sheet");
  c = await view();
  const sheet = await ev(
    c,
    `(()=>{const b=document.querySelector('.sheet-actions').getBoundingClientRect();const body=document.querySelector('.body');return {top:b.top,bottom:b.bottom,height:innerHeight,bodyHeight:body.getBoundingClientRect().height};})()`,
  );
  assert.ok(
    sheet.top > 0 && sheet.bottom <= sheet.height + 1,
    "copy action outside viewport",
  );
  c.close();
  checks.push({ name: "source-copy-action", ...sheet });
  await click("关闭");
  await ev(app, `void wx.navigateBack()`);
  await navigate("weekly/index", true);
  const reports = (await state()).data.items;
  if (reports.length) {
    await navigate("report/index?id=" + reports[0].id);
    await snap("report-contents");
  }
  fs.writeFileSync(
    out + "/native-results.json",
    JSON.stringify(
      {
        runtime: "WeChat developer tool on 128",
        real_api: true,
        actual_phone: false,
        checks,
      },
      null,
      2,
    ),
  );
  console.log(
    JSON.stringify({ success: true, checks: checks.length, output: out }),
  );
  app.close();
  await browser.close();
})().catch((e) => {
  console.error(e.message);
  if (app) app.close();
  process.exit(1);
});
