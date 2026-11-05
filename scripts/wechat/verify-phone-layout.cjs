// 使用已发布内容验证阅读导航、底部操作和原文弹层。
// 构建并完整编译后运行；验证使用独立阅读账号，不清除应用数据或发布内容。
const fs = require("node:fs"),
  assert = require("node:assert/strict");
const { connect } = require("./cdp.cjs");
const r = require("node:path").resolve(__dirname, "../.."),
  expected = Number(process.argv[2]),
  out = r + "/artifacts/release-readiness/phone-" + expected;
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
  assert.ok(
    [375, 390, 430].includes(expected),
    "Supply expected native width: 375, 390 or 430",
  );
  fs.mkdirSync(out, { recursive: true });
  await until(async () => {
    try {
      app = await connect((t) => t.url.includes("/appservice/"));
      return true;
    } catch (error) {
      if (error.message === "Target missing") return false;
      throw error;
    }
  });
  await app.call("Runtime.enable");
  await until(() =>
    ev(
      app,
      'typeof wx !== "undefined" && typeof wx.getWindowInfo === "function" && typeof getCurrentPages === "function"',
    ),
  );

  const info = await ev(app, "wx.getWindowInfo()");
  assert.equal(
    info.windowWidth,
    expected,
    "Select the matching device in WeChat Devtools first",
  );
  const checks = [];
  async function navigate(path, tab = false) {
    await ev(
      app,
      `void wx.${tab ? "switchTab" : "navigateTo"}({url:${JSON.stringify("/pages/" + path)}})`,
    );
    await until(async () => {
      const s = await state();
      return (
        s.route === "pages/" + path.split("?")[0] &&
        !s.data.loading &&
        (s.data.hasContent || s.data.authRequired)
      );
    });
    await pause(300);
  }
  async function login() {
    if ((await state()).route !== "pages/login/index")
      await ev(app, `void wx.navigateTo({url:'/pages/login/index'})`);
    await until(async () => (await state()).route === "pages/login/index");
    const credentials = JSON.parse(
      fs.readFileSync(r + "/data/miniprogram-review-credentials.json"),
    );
    await until(async () => {
      const v = await view();
      try {
        return await ev(v, `document.querySelectorAll('input').length===2`);
      } finally {
        v.close();
      }
    });
    const v = await view();
    for (const [index, value] of [
      credentials.username,
      credentials.password,
    ].entries())
      await ev(
        v,
        `(()=>{const e=document.querySelectorAll('input')[${index}];e.focus();e.value=${JSON.stringify(value)};e.dispatchEvent(new Event('input',{bubbles:true}));e.dispatchEvent(new Event('change',{bubbles:true}));})()`,
      );
    v.close();
    await click("登录");
    await until(async () => {
      const s = await state();
      return s.route !== "pages/login/index" && s.data.hasContent;
    });
  }
  async function snap(name) {
    const v = await view();
    try {
      const layout = await ev(
        v,
        `({width:innerWidth,scrollWidth:document.documentElement.scrollWidth,height:innerHeight,actions:[...document.querySelectorAll('.action-buttons wx-button')].map(e=>({top:e.getBoundingClientRect().top,bottom:e.getBoundingClientRect().bottom,height:e.getBoundingClientRect().height})),tables:[...document.querySelectorAll('.table')].map(e=>({width:e.getBoundingClientRect().width,container:e.closest('.table-scroll').getBoundingClientRect().width}))})`,
      );
      assert.equal(layout.width, expected);
      assert.ok(layout.scrollWidth <= expected + 1, name + " page overflow");
      for (const a of layout.actions)
        assert.ok(
          a.top >= 0 && a.bottom <= layout.height + 1 && a.height >= 40,
        );
      const image = await v.call("Page.captureScreenshot");
      fs.writeFileSync(
        out + "/" + name + ".png",
        Buffer.from(image.data, "base64"),
      );
      checks.push({ name, ...layout });
    } finally {
      v.close();
    }
  }
  await login();
  for (const name of ["today", "topics", "weekly", "me"]) {
    await navigate(name + "/index", true);
    await snap(name);
  }
  const articleId = "a36d1c9c-3024-46ce-9e2c-d94e60b114ab";
  await navigate("article/index?id=" + articleId);
  await snap("long-article");
  let v = await view();
  const tables = await ev(v, `document.querySelectorAll('.table').length`);
  if (tables)
    await ev(
      v,
      `document.querySelector('.table-scroll').scrollIntoView({block:'start'})`,
    );
  v.close();
  assert.ok(tables > 0, "Real article must exercise tables");
  await pause(250);
  await snap("table");
  const sources = (await state()).data.value.sources;
  const longest = [...sources].sort(
    (a, b) => (b.quote || "").length - (a.quote || "").length,
  )[0];
  await ev(
    app,
    `getCurrentPages().at(-1).showSource({detail:{id:${JSON.stringify(longest.id)}}})`,
  );
  await until(async () => !!(await state()).data.source);
  await snap("source");
  v = await view();
  const copy = await ev(
    v,
    `(()=>{const r=document.querySelector('.sheet-actions').getBoundingClientRect();return {top:r.top,bottom:r.bottom,height:innerHeight};})()`,
  );
  v.close();
  assert.ok(copy.top >= 0 && copy.bottom <= copy.height + 1);
  checks.push({ name: "source-copy-visible", ...copy });
  await click("关闭");
  await navigate("me/index", true);
  await click("退出登录");
  await until(async () => (await state()).data.authRequired);
  await navigate("article/index?id=" + articleId);
  assert.equal((await state()).data.authRequired, true);
  await snap("shared-link-login-required");
  await click("登录");
  await login();
  const returned = await state();
  assert.equal(returned.route, "pages/article/index");
  assert.equal(returned.data.id, articleId);
  assert.ok(returned.data.value);
  checks.push({ name: "protected-article-login-return", passed: true });
  fs.writeFileSync(
    out + "/result.json",
    JSON.stringify(
      {
        device: info,
        actual_phone: false,
        real_api: true,
        keyboard:
          "Desktop input focus only; iOS and Android system keyboards require physical-phone acceptance",
        checks,
      },
      null,
      2,
    ),
  );
  console.log(
    JSON.stringify({ success: true, width: expected, checks: checks.length }),
  );
  app.close();
})().catch((e) => {
  console.error(e.message);
  if (app) app.close();
  process.exit(1);
});
