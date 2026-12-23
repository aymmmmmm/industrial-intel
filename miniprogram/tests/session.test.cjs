const { test } = require("node:test");
const assert = require("node:assert/strict");
const { API, api, list, loggedIn, mount, offline, ok, open, overview, routes, status, store, t, text } = require("./helper.cjs");

const KEY = "intel-session:" + API;
const signIn = (member = { id: "reader" }) => (o) =>
  ok(o, { csrf_token: "csrf", member }, ["intel_session=secret; HttpOnly; Path=/api"]);
const wechat = (test_, result = (o) => o.success({ code: "one-time" })) => {
  global.wx.login = result;
  test_.after(() => delete global.wx.login);
};

test("账号登录只保存会话，后续请求带上会话和校验码，失效后清除", async () => {
  const c = mount("login");
  c.setData({ username: " reader ", password: "password" });
  t.reply = signIn();
  await c.instance.submit();
  assert.deepEqual(t.requests[0].data, { username: "reader", password: "password" });
  assert.equal(c.data.password, "");
  assert.equal(JSON.stringify([...store.values()]).includes("password"), false);
  assert.equal(t.opened, "/pages/today/index");
  t.reply = (o) => {
    assert.equal(o.header.Cookie, "intel_session=secret");
    assert.equal(o.header["X-CSRF-Token"], "csrf");
    status(o, 401, "请登录后继续");
  };
  await assert.rejects(api.request("/reader/preferences", "PUT", {}), (e) => e.status === 401);
  assert.equal(api.hasSession(), false);
});

test("退出后，之前发出的登录请求和失败请求都不影响当前会话", async () => {
  let pending;
  t.reply = (o) => (pending = o);
  const login = api.request("/auth/login", "POST", {});
  api.clearSession();
  signIn()(pending);
  await assert.rejects(login, (e) => e.status === 401);
  assert.equal(api.hasSession(), false);
  loggedIn();
  const read = api.request("/reader/overview");
  api.clearSession();
  loggedIn();
  pending.fail({ errMsg: "timeout" });
  await assert.rejects(read, (e) => e.status === 401);
});

test("未登录打开个人页面时显示登录入口，不请求个人数据", async () => {
  const me = await open("me");
  assert.match(text(me), /微信登录 ?账号密码登录/);
  for (const [name, q] of [["list", { kind: "favorites" }], ["list", { kind: "history" }], ["notice"], ["account"]]) {
    const page = await open(name, q);
    assert.equal(page.data.authRequired, true, name);
    assert.match(text(page), /登录后可以查看/);
  }
  assert.equal(t.requests.length, 0);
});

test("已绑定的微信直接登录，不需要密码", async (test_) => {
  wechat(test_);
  const me = await open("me");
  routes({
    "/wechat/login": signIn(),
    "/auth/session": { member: { id: "reader", display_name: "读者", username: "reader" } },
    "/overview": { ...overview, favorites: 3, history: 7 },
    "/notifications": { configured: true, bound: true, templates: {}, grants: { daily: 1, weekly: 1 } },
  });
  await me.instance.wechatLogin();
  assert.deepEqual(t.requests[0].data, { code: "one-time" });
  assert.match(text(me), /读者 ?收藏 ?3 篇 › ?阅读记录 ?7 篇 › ?推送 ?剩余 2 次/);
});

test("没有绑定的微信先用账号登录，再自动绑定", async (test_) => {
  wechat(test_);
  const me = await open("me");
  t.reply = (o) => status(o, 404, "这个微信还没有绑定阅读账号");
  await me.instance.wechatLogin();
  assert.equal(t.opened, "/pages/login/index?bind=1");
  const login = mount("login", { bind: "1" });
  assert.match(text(login), /登录后会自动绑定/);
  login.setData({ username: "reader", password: "password" });
  global.getCurrentPages = () => [{}, {}];
  routes({ "/auth/login": signIn(), "/notifications/bind": {} });
  await login.instance.submit();
  assert.equal(t.requests.at(-1).url, API + "/reader/notifications/bind");
  assert.deepEqual(t.toasts, ["已登录并绑定微信"]);
  assert.equal(t.opened, "back");
});

test("绑定失败时账号仍然登录，并说明原因", async (test_) => {
  wechat(test_, (o) => o.fail({ errMsg: "platform failure" }));
  const login = mount("login", { bind: "1" });
  login.setData({ username: "reader", password: "password" });
  t.reply = signIn();
  await login.instance.submit();
  assert.equal(api.hasSession(), true);
  assert.deepEqual(t.toasts, ["已登录，微信未绑定：微信登录未完成，请重试"]);
});

test("用微信登录过的设备在会话到期后自动续上，主动退出后不再续", async (test_) => {
  wechat(test_);
  store.set("intel-wechat-login:" + API, true);
  loggedIn("reader", { cookie: "old", expiresAt: "2020-01-01T00:00:00Z" });
  routes({
    "/wechat/login": signIn(),
    "/auth/session": { member: { id: "reader", username: "reader" } },
    "/reader/notifications": { configured: true, bound: true, templates: {}, grants: {} },
    "/reader/preferences": { daily: false, weekly: false, major: false },
    "/auth/logout": offline,
  });
  const account = await open("account");
  assert.equal(t.requests[0].url, API + "/reader/wechat/login");
  assert.equal(account.data.member.username, "reader");
  await account.instance.logout();
  assert.equal(api.hasSession(), false);
  const before = t.requests.length;
  await open("me");
  assert.equal(t.requests.length, before);
});

test("首次登录必须改密码；改密后回到登录页，并保留微信绑定步骤", async () => {
  const login = mount("login", { bind: "1" });
  login.setData({ username: "reader", password: "temporary-password" });
  t.reply = signIn({ id: "member", must_change_password: true });
  await login.instance.submit();
  assert.equal(t.opened, "/pages/password/index?bind=1");
  const change = mount("password", { bind: "1" });
  change.instance.onShow();
  assert.match(text(change), /首次登录需要修改初始密码/);
  change.setData({ current: "temporary-password", password: "new-password-123", confirmation: "different" });
  t.requests.length = 0;
  await change.instance.submit();
  assert.equal(t.requests.length, 0);
  change.setData({ confirmation: "new-password-123" });
  t.reply = (o) => o.success({ statusCode: 204, data: "", header: {} });
  await change.instance.submit();
  assert.equal(t.requests[0].data.new_password, "new-password-123");
  assert.equal(api.hasSession(), false);
  assert.equal(change.data.current, "");
  assert.equal(t.opened, "/pages/login/index?bind=1");
});

test("改密失败可以重试，会话失效则返回登录页", async () => {
  loggedIn();
  const c = mount("password");
  c.setData({ current: "old-password-123", password: "new-password-123", confirmation: "new-password-123" });
  t.reply = offline;
  await c.instance.submit();
  assert.match(c.data.error, /网络/);
  assert.equal(c.data.busy, false);
  t.reply = (o) => status(o, 401, "请登录后继续");
  await c.instance.submit();
  assert.equal(t.opened, "/pages/login/index");
  assert.equal(api.hasSession(), false);
});

test("服务器要求先改密码时保留会话并打开改密页", async () => {
  loggedIn();
  t.reply = (o) => status(o, 428, "请先修改初始密码");
  await open("list", { kind: "favorites" });
  assert.equal(api.hasSession(), true);
  assert.equal(t.opened, "/pages/password/index");
});

test("相同读取合并为一次；收藏后重新读取；退出后清空缓存", async () => {
  loggedIn();
  const queue = [];
  t.reply = (o) => queue.push(o);
  const both = [api.request("/reader/overview"), api.request("/reader/overview")];
  assert.equal(queue.length, 1);
  ok(queue[0], { favorites: 0 });
  await Promise.all(both);
  await api.request("/reader/overview");
  assert.equal(queue.length, 1);
  const change = api.request("/reader/articles/a/state", "PUT", { favorite: true });
  ok(queue[1], { favorite: true });
  await change;
  const latest = api.request("/reader/overview");
  ok(queue[2], { favorites: 1 });
  assert.equal((await latest).favorites, 1);
  api.clearSession();
  loggedIn();
  void api.request("/reader/overview");
  assert.equal(queue.length, 4);
  ok(queue[3], list([]));
});

test("网络错误按原因提示，不显示平台原始信息，写入不自动重发", async () => {
  loggedIn();
  for (const [raw, expected] of [
    ["request:fail url not in domain list", "服务域名配置异常"],
    ["request:fail ssl hand shake error https://secret/?token=hidden", "安全连接失败"],
    ["request:fail timeout", "请求超时"],
    ["request:fail offline", "网络连接失败"],
  ]) {
    t.reply = (o) => o.fail({ errMsg: raw });
    const before = t.requests.length;
    await assert.rejects(
      api.request("/reader/preferences", "PUT", { daily: true }),
      (e) => e.status === 0 && e.message.includes(expected) && !e.message.includes("hidden"),
    );
    assert.equal(t.requests.length, before + 1);
  }
});
