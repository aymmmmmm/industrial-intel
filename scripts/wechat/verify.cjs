const fs = require("node:fs");
const assert = require("node:assert/strict");
const {
  chromium,
} = require("/home/ym/dev/industrial-intel/admin/node_modules/@playwright/test");
const { connect } = require("./cdp.cjs");
const out =
  "/home/ym/dev/industrial-intel/artifacts/devtools-validation-20261103";
const pause = (ms) => new Promise((r) => setTimeout(r, ms));
let app, browser, ide;
const checks = [],
  shots = [];
async function evalOn(c, expression) {
  const r = await c.call("Runtime.evaluate", {
    expression,
    returnByValue: true,
    awaitPromise: true,
  });
  if (r.exceptionDetails)
    throw Error(
      r.exceptionDetails.exception?.description || r.exceptionDetails.text,
    );
  return r.result.value;
}
async function state() {
  return JSON.parse(
    await evalOn(
      app,
      `JSON.stringify((()=>{const p=getCurrentPages().at(-1);return {route:p.route,data:p.data}})())`,
    ),
  );
}
async function until(fn, label) {
  for (let i = 0; i < 60; i++) {
    if (await fn()) return;
    await pause(200);
  }
  throw Error("Timeout: " + label);
}
async function ready(route) {
  await until(async () => {
    const s = await state();
    return (
      s.route === "pages/" + route + "/index" && !s.data.loading && !s.data.busy
    );
  }, route);
  await pause(250);
}
async function view() {
  const s = await state();
  return connect((t) => t.url.includes("/__pageframe__/" + s.route));
}
async function clickSelector(selector, index = 0) {
  const c = await view();
  try {
    await evalOn(
      c,
      `document.querySelectorAll(${JSON.stringify(selector)})[${index}].scrollIntoView({block:'center'})`,
    );
    await pause(150);
    const r = JSON.parse(
      await evalOn(
        c,
        `JSON.stringify(document.querySelectorAll(${JSON.stringify(selector)})[${index}].getBoundingClientRect().toJSON())`,
      ),
    );
    for (const type of ["mousePressed", "mouseReleased"])
      await c.call("Input.dispatchMouseEvent", {
        type,
        x: r.x + r.width / 2,
        y: r.y + r.height / 2,
        button: "left",
        clickCount: 1,
      });
  } finally {
    c.close();
  }
  await pause(300);
}
async function button(text, contains = false) {
  const c = await view();
  let index;
  try {
    index = await evalOn(
      c,
      `[...document.querySelectorAll('wx-button')].findIndex(e=>${contains ? "e.textContent.includes(" + JSON.stringify(text) + ")" : "e.textContent.trim()===" + JSON.stringify(text)})`,
    );
  } finally {
    c.close();
  }
  assert.ok(index >= 0, "button " + text);
  await clickSelector("wx-button", index);
}
async function input(index, value) {
  const c = await view();
  try {
    await evalOn(
      c,
      `(()=>{const e=document.querySelectorAll('input')[${index}];e.focus();e.value=${JSON.stringify(value)};e.dispatchEvent(new Event('input',{bubbles:true}));e.dispatchEvent(new Event('change',{bubbles:true}));})()`,
    );
  } finally {
    c.close();
  }
  await pause(250);
}
async function tab(name, route) {
  await ide.getByText(name, { exact: true }).last().click();
  await ready(route);
}
async function back(route) {
  await evalOn(
    app,
    `new Promise((resolve,reject)=>wx.navigateBack({success:resolve,fail:reject}))`,
  );
  await ready(route);
}
async function snap(name) {
  const c = await view();
  try {
    await evalOn(c, "window.scrollTo(0,0)");
    await pause(200);
    const width = await evalOn(
      c,
      "({viewport:innerWidth,document:document.documentElement.scrollWidth})",
    );
    assert.ok(width.document <= width.viewport + 1, "page overflow " + name);
    const r = await c.call("Page.captureScreenshot");
    fs.writeFileSync(out + "/" + name + ".png", Buffer.from(r.data, "base64"));
    shots.push({ name, ...width });
  } finally {
    c.close();
  }
  await ide.screenshot({ path: out + "/" + name + "-ide.png", timeout: 10000 });
}
async function checked(label) {
  checks.push(label);
  console.log("PASS", label);
}
(async () => {
  browser = await chromium.connectOverCDP("http://127.0.0.1:9420");
  ide = browser
    .contexts()[0]
    .pages()
    .find((p) => p.url().includes("electron-project"));
  app = await connect((t) => t.url.includes("/appservice/"));
  await app.call("Runtime.enable");
  assert.equal(
    await evalOn(
      app,
      `wx.getStorageSync('intel-session:http://127.0.0.1:8769/api')?.member?.username`,
    ),
    "miniprogram-review",
  );
  await tab("今日", "today");
  await button("最新");
  await button("全部");
  await button("每日摘要");
  await ready("today");
  assert.equal((await state()).data.overview.total, 3);
  assert.equal((await state()).data.dailyItems.length, 3);
  await snap("today");
  await checked("真实登录后显示三篇已发布文章与阶段日报");
  await button("最新");
  await button("振动与 PHM");
  await until(async () => (await state()).data.total === 1, "PHM filter");
  await button("低速轴承监测", true);
  await ready("article");
  assert.equal((await state()).data.value.version, 2);
  await snap("article");
  await checked("最新分类筛选并打开 PHM 正文版本 2");
  await clickSelector("wx-button.source-link", 0);
  await until(async () => !!(await state()).data.source, "source");
  const sourceUrl = (await state()).data.source.url;
  await button("复制原文链接");
  assert.equal(
    await evalOn(
      app,
      `new Promise((resolve,reject)=>wx.getClipboardData({success:r=>resolve(r.data),fail:reject}))`,
    ),
    sourceUrl,
  );
  await button("关闭");
  await until(async () => !(await state()).data.source, "source close");
  await checked("原文依据弹层打开、复制链接按钮和关闭");
  const originalFavorite = (await state()).data.value.favorite;
  await button(originalFavorite ? "已收藏" : "收藏文章");
  await until(
    async () => (await state()).data.value.favorite !== originalFavorite,
    "favorite toggle",
  );
  await button(originalFavorite ? "收藏文章" : "已收藏");
  await until(
    async () => (await state()).data.value.favorite === originalFavorite,
    "favorite restore",
  );
  await checked("收藏切换并恢复，真实服务端保存");
  await back("today");
  await tab("专题", "topics");
  await snap("topics");
  for (const [label, facet] of [
    ["产品", "product"],
    ["机构", "org"],
    ["技术主题", "tech"],
    ["领域", "field"],
  ]) {
    await button(label);
    await until(async () => {
      let d = (await state()).data;
      return d.facet === facet && !d.loading;
    }, label);
    assert.ok((await state()).data.topics.length > 0);
  }
  await input(0, "Litmus");
  await button("搜索");
  await until(async () => (await state()).data.total === 1, "search");
  await button("清空");
  await until(async () => !(await state()).data.q, "clear");
  await button("振动与 PHM", true);
  await ready("topic");
  const originalFollow = (await state()).data.topic.followed;
  await button(originalFollow ? "已关注" : "＋ 关注");
  await until(
    async () => (await state()).data.topic.followed !== originalFollow,
    "follow",
  );
  await button(originalFollow ? "＋ 关注" : "已关注");
  await until(
    async () => (await state()).data.topic.followed === originalFollow,
    "follow restore",
  );
  await checked("专题四维度、关键词搜索、关注及取消关注");
  await back("topics");
  await tab("周报", "weekly");
  assert.equal((await state()).data.total, 1);
  await snap("weekly");
  await clickSelector("wx-button.panel");
  await ready("report");
  await snap("report");
  assert.equal((await state()).data.value.content.themes.length, 3);
  await button("西门子", true);
  await ready("article");
  assert.ok((await state()).data.reportId);
  assert.equal((await state()).data.value.version, 2);
  await checked("周报详情及固定文章版本跳转");
  await back("report");
  await back("weekly");
  await tab("我的", "me");
  assert.equal((await state()).data.overview.favorites, 1);
  assert.equal((await state()).data.overview.follows, 1);
  await snap("me");
  await button("我的收藏", true);
  await ready("personal");
  assert.equal((await state()).data.total, 1);
  await back("me");
  await button("关注的专题", true);
  await ready("personal");
  assert.equal((await state()).data.topics.length, 1);
  await back("me");
  await button("阅读记录", true);
  await ready("personal");
  assert.ok((await state()).data.total >= 2);
  await back("me");
  await checked("我的收藏、专题关注与阅读记录");
  await button("通知与订阅", true);
  await ready("personal");
  const pref = (await state()).data.prefs.weekly;
  await clickSelector("wx-switch", 2);
  await until(
    async () => (await state()).data.prefs.weekly !== pref,
    "preference",
  );
  await clickSelector("wx-switch", 2);
  await until(
    async () => (await state()).data.prefs.weekly === pref,
    "preference restore",
  );
  await back("me");
  await checked("通知偏好保存并恢复，未发送消息");
  await button("退出登录");
  await until(async () => {
    const s = await state();
    return s.data.authRequired || s.route === "pages/login/index";
  }, "logout");
  await tab("今日", "today");
  await button("每日摘要");
  await until(async () => !!(await state()).data.daily, "guest daily digest");
  assert.equal((await state()).data.authRequired, false);
  await tab("我的", "me");
  assert.equal((await state()).data.authRequired, true);
  await button("登录");
  await ready("login");
  const cred = JSON.parse(
    fs.readFileSync(
      "/home/ym/dev/industrial-intel/data/miniprogram-review-credentials.json",
    ),
  );
  assert.equal(cred.username, "miniprogram-review");
  await input(0, cred.username);
  await input(1, cred.password);
  await button("登录");
  await ready("me");
  await tab("今日", "today");
  assert.equal((await state()).data.overview.total, 3);
  await tab("我的", "me");
  assert.equal((await state()).data.overview.favorites, 1);
  assert.equal((await state()).data.overview.follows, 1);
  await checked("退出后可读日报，个人页需登录，重新登录后收藏关注保留");
  await tab("今日", "today");
  await button("每日摘要");
  await snap("today");
  const errors = app.events
    .filter(
      (e) =>
        e.method === "Runtime.exceptionThrown" ||
        (e.method === "Runtime.consoleAPICalled" && e.params.type === "error"),
    )
    .map((e) => ({
      method: e.method,
      message:
        e.params.exceptionDetails?.text ||
        e.params.args?.map((a) => a.value || a.description).join(" "),
    }));
  assert.equal(errors.length, 0, "小程序运行时出现错误");
  fs.writeFileSync(
    out + "/interaction-results.json",
    JSON.stringify(
      {
        passed: true,
        tool: "WeChat DevTools Linux port 2.02.2609240-2",
        base_library: "3.17.6",
        mode: "tourist",
        native_phone_verified: false,
        checks,
        screenshots: shots,
        runtime_errors: errors,
      },
      null,
      2,
    ),
  );
  console.log("ALL PASSED", checks.length, "runtime errors", errors.length);
})()
  .catch((e) => {
    fs.writeFileSync(
      out + "/interaction-failure.json",
      JSON.stringify({ checks, error: e.message }, null, 2),
    );
    console.error(e);
    process.exitCode = 1;
  })
  .finally(async () => {
    app?.close();
    await browser?.close();
  });
