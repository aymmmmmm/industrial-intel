// 在独立阅读账号中验证缓存、连接失败、服务错误和会话失效；不停止正式服务。
const fs = require("node:fs");
const assert = require("node:assert/strict");
const path = require("node:path");
const { connect } = require("./cdp.cjs");
const root = path.resolve(__dirname, "../..");
const out = path.join(root, "artifacts/operations-followup-20261105");
const pause = (ms) => new Promise((r) => setTimeout(r, ms));
let app;
async function ev(code) {
  const result = await app.call("Runtime.evaluate", {
    expression: code,
    returnByValue: true,
    awaitPromise: true,
  });
  if (result.exceptionDetails)
    throw Error(
      result.exceptionDetails.exception?.description ||
        "Runtime evaluation failed",
    );
  return result.result.value;
}
async function state() {
  return ev(
    "({route:getCurrentPages().at(-1)?.route,data:getCurrentPages().at(-1)?.data})",
  );
}
async function until(fn) {
  for (let i = 0; i < 120; i++) {
    if (await fn()) return;
    await pause(250);
  }
  throw Error("Page did not settle");
}
async function screenshot(name) {
  const s = await state();
  const v = await connect((t) => t.url.includes("/__pageframe__/" + s.route));
  try {
    const image = await v.call("Page.captureScreenshot");
    fs.writeFileSync(
      path.join(out, name + ".png"),
      Buffer.from(image.data, "base64"),
    );
  } finally {
    v.close();
  }
}
async function login() {
  const credentials = JSON.parse(
    fs.readFileSync(
      path.join(root, "data/miniprogram-review-credentials.json"),
    ),
  );
  await ev("void wx.navigateTo({url:'/pages/login/index'})");
  await until(async () => (await state()).route === "pages/login/index");
  await ev(
    `(async()=>{const p=getCurrentPages().at(-1);p.setData(${JSON.stringify({ username: credentials.username, password: credentials.password })});await p.submit();})()`,
  );
  await until(async () => (await state()).route !== "pages/login/index");
}
async function refresh() {
  await ev("getCurrentPages().at(-1).retry()");
  await until(async () => !(await state()).data.loading);
}
(async () => {
  fs.mkdirSync(out, { recursive: true });
  app = await connect((t) => t.url.includes("/appservice/"));
  const names = await ev(
    "wx.getStorageInfoSync().keys.filter(k=>k.startsWith('intel-session:')).map(k=>wx.getStorageSync(k)?.member?.username)",
  );
  assert.ok(
    names.length === 0 ||
      (names.length === 1 && names[0] === "miniprogram-review"),
    "Use only the independent test reading account",
  );
  await login();
  const checks = [];
  for (const tab of ["today", "topics", "weekly", "me"]) {
    await ev(`void wx.switchTab({url:'/pages/${tab}/index'})`);
    await pause(300);
    await ev("getCurrentPages().at(-1).showCached()");
    await until(async () => {
      const s = await state();
      return (
        s.route === `pages/${tab}/index` && s.data.hasContent && !s.data.loading
      );
    });
  }
  await ev(
    `globalThis.__intelNetworkTest={original:wx.request,mode:'offline',calls:0,paths:[]};wx.request=function(options){const test=globalThis.__intelNetworkTest;test.calls++;test.paths.push(options.url.split('/api/')[1]);if(test.mode==='server'){setTimeout(()=>{options.success?.({statusCode:503,data:{detail:'Temporary test failure'},header:{}});options.complete?.({});},0);return {abort(){}};}return test.original.call(wx,test.mode==='offline'?{...options,url:'http://127.0.0.1:18999/unavailable'}:options);};`,
  );
  for (const tab of ["today", "topics", "weekly", "me"]) {
    await ev(`void wx.switchTab({url:'/pages/${tab}/index'})`);
    await pause(300);
    await ev("getCurrentPages().at(-1).showCached()");
    await until(async () => {
      const s = await state();
      return (
        s.route === `pages/${tab}/index` && s.data.hasContent && !s.data.loading
      );
    });
  }
  assert.equal(
    await ev("__intelNetworkTest.calls"),
    0,
    `Cached tab navigation fetched: ${JSON.stringify(await ev("__intelNetworkTest.paths"))}`,
  );
  checks.push({ name: "cached-four-tabs", requests: 0 });
  await ev(
    "__intelNetworkTest.mode='normal';void wx.navigateTo({url:'/pages/article/index?id=a36d1c9c-3024-46ce-9e2c-d94e60b114ab'})",
  );
  await until(async () => {
    const s = await state();
    return s.data.value && s.data.hasContent && !s.data.loading;
  });
  const article = (await state()).data.value.id;
  await ev("__intelNetworkTest.mode='offline'");
  await refresh();
  let s = await state();
  assert.ok(s.data.hasContent);
  assert.equal(s.data.value.id, article);
  assert.match(s.data.error, /网络连接失败/);
  await screenshot("network-failure");
  checks.push({ name: "connection-refused-keeps-article", passed: true });
  await ev("__intelNetworkTest.mode='server'");
  await refresh();
  s = await state();
  assert.ok(s.data.hasContent);
  assert.match(s.data.error, /服务器暂时不可用/);
  checks.push({ name: "injected-503-keeps-article", passed: true });
  await ev("__intelNetworkTest.mode='normal'");
  await refresh();
  s = await state();
  assert.ok(s.data.hasContent && !s.data.error);
  checks.push({ name: "retry-reads-real-api", passed: true });
  const loggedOut = await ev(
    `new Promise((resolve,reject)=>{const key=wx.getStorageInfoSync().keys.find(k=>k.startsWith('intel-session:'));const session=wx.getStorageSync(key);__intelNetworkTest.original.call(wx,{url:key.slice('intel-session:'.length)+'/auth/logout',method:'POST',header:{Cookie:session.cookie,'X-CSRF-Token':session.csrf},success:r=>resolve(r.statusCode),fail:()=>reject(Error('Test account logout failed'))});})`,
  );
  assert.equal(loggedOut, 204);
  await refresh();
  s = await state();
  assert.ok(s.data.authRequired);
  assert.ok(!s.data.hasContent && !s.data.value);
  await screenshot("session-expired");
  checks.push({
    name: "server-invalidated-session-clears-content",
    passed: true,
  });
  await ev(
    "wx.request=__intelNetworkTest.original;delete globalThis.__intelNetworkTest;",
  );
  await login();
  checks.push({ name: "test-account-login-restored", passed: true });
  fs.writeFileSync(
    path.join(out, "native-network.json"),
    JSON.stringify(
      {
        actual_phone: false,
        real_api: true,
        connection_failure:
          "Request redirected only in this simulator to a closed loopback port",
        server_failure: "Injected HTTP 503 in this simulator",
        session_failure: "Actual server logout of test account",
        checks,
      },
      null,
      2,
    ),
  );
  console.log(JSON.stringify({ success: true, checks }));
})()
  .catch((error) => {
    console.error(error.message);
    process.exitCode = 1;
  })
  .finally(async () => {
    if (app) {
      try {
        await ev(
          "if(globalThis.__intelNetworkTest){wx.request=__intelNetworkTest.original;delete globalThis.__intelNetworkTest;}",
        );
      } finally {
        app.close();
      }
    }
  });
