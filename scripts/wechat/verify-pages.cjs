/**
 * 在微信开发者工具模拟器中逐页打开当前构建并截图，检查横向溢出和基本操作。
 * 用法：node scripts/wechat/verify-pages.cjs <截图目录>
 * 只以访客身份读取接口；会清空模拟器中的小程序本地数据。
 */
const fs = require("node:fs");
const path = require("node:path");
const assert = require("node:assert/strict");
const { connect } = require("./cdp.cjs");
const { pause, simulator } = require("./simulator.cjs");

const out = path.resolve(process.argv[2] || "artifacts/pages");
let app;
const { ev, state, until, view } = simulator(() => app);
const run = (code) => ev(app, code);
const page = (code) => run(`(async()=>{const p=getCurrentPages().at(-1);${code}})()`);

async function go(target) {
  const tab = ["today", "discover", "me"].includes(target);
  const url = tab ? `/pages/${target}/index` : `/pages/${target}`;
  await run(`void wx.${tab ? "switchTab" : "navigateTo"}({url:${JSON.stringify(url)}})`);
  await until(async () => {
    const s = await state();
    return "/" + s.route === url.split("?")[0] && !s.data.loading;
  });
}
async function snap(name, expected) {
  await pause(400);
  const c = await view();
  try {
    await until(() => ev(c, "!!document.body?.innerText.trim()"));
    const { text, wide } = await ev(
      c,
      `({text:document.body.innerText,wide:document.documentElement.scrollWidth-innerWidth})`,
    );
    assert.ok(wide <= 1, `${name} 横向溢出 ${wide}px`);
    assert.match(text, expected, name);
    const { data } = await c.call("Page.captureScreenshot");
    fs.writeFileSync(path.join(out, name + ".png"), Buffer.from(data, "base64"));
    console.log("通过", name);
  } finally {
    c.close();
  }
}
const back = async () => {
  await run("void wx.navigateBack()");
  await until(async () => (await run("getCurrentPages().length")) === 1);
};

async function main() {
  fs.mkdirSync(out, { recursive: true });
  app = await connect((t) => t.url.includes("/appservice/"));
  await app.call("Runtime.enable");
  await run("wx.clearStorageSync()");
  await go("today");
  const [first] = (await state()).data.items;
  assert.ok(first, "没有已发布文章，无法检查");
  await snap("today", /下一期日报/);
  await go("discover");
  await snap("discover", /工业落地案例/);
  await go("me");
  await snap("me", /微信登录/);

  await go("article/index?id=" + first.id);
  await snap("article", /讲了什么/);
  await page(
    `const r=p.data.value.parts.flatMap(x=>x.blocks).flatMap(b=>b.refs)[0];p.showSource({detail:r})`,
  );
  await snap("source", /原文依据 \[\d+\]/);
  await back();
  await go("list/index?kind=weekly");
  await snap("weeklies", /周报|还没有发布周报/);
  const [weekly] = (await state()).data.items;
  await back();
  if (weekly) {
    await go("report/index?id=" + weekly.id);
    await snap("weekly", /展开解读/);
    await back();
  }
  await go("search/index");
  await page(`p.setData({q:${JSON.stringify(first.publisher)}});await p.submit()`);
  await snap("search", /\d+ 篇/);
  await back();
  await go("login/index");
  await snap("login", /密码/);
  await back();
}
main().then(
  () => process.exit(0),
  (error) => {
    console.error(error.message);
    process.exit(1);
  },
);
