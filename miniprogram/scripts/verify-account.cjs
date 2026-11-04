// Explicit authorized member interaction verification against the local published API.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { JSDOM } = require("jsdom");
const dom = new JSDOM("<html><head></head><body></body></html>");
Object.assign(global, {
  window: dom.window,
  document: dom.window.document,
  Element: dom.window.Element,
  HTMLElement: dom.window.HTMLElement,
  Event: dom.window.Event,
  CustomEvent: dom.window.CustomEvent,
  getComputedStyle: dom.window.getComputedStyle,
});
const project = path.resolve(__dirname, "../..");
const output = path.join(project, "artifacts/domain-pending");
fs.mkdirSync(output, { recursive: true });
const store = new Map();
const target = "http://127.0.0.1:8769";
let navigation = "",
  clipboard = "";
const calls = [];
global.getCurrentPages = () => [{}];
global.wx = {
  getStorageSync: (k) => store.get(k),
  setStorageSync: (k, v) => store.set(k, v),
  removeStorageSync: (k) => store.delete(k),
  request: async (o) => {
    const url = o.url.replace("http://127.0.0.1:8769", target);
    calls.push({ method: o.method, url });
    try {
      const r = await fetch(url, {
        method: o.method,
        headers: o.header,
        body: o.method === "GET" ? undefined : JSON.stringify(o.data),
      });
      const data = r.status === 204 ? "" : await r.json();
      o.success({
        statusCode: r.status,
        data,
        header: Object.fromEntries(r.headers),
        cookies: r.headers.getSetCookie(),
      });
    } catch (e) {
      o.fail({ errMsg: e.message });
    }
  },
  navigateTo(o) {
    navigation = o.url;
  },
  navigateBack() {
    navigation = "back";
  },
  redirectTo: (o) => {
    navigation = o.url;
  },
  showToast() {},
  switchTab() {},
  stopPullDownRefresh() {},
  setNavigationBarTitle() {},
  setClipboardData(o) {
    clipboard = o.data;
  },
  nextTick: (f) => f(),
  pageScrollTo() {},
};
const simulate = require("miniprogram-simulate");
// Match the 390px review viewport; the test tool defaults to one px per rpx.
require("miniprogram-simulate/src/utils").transformRpx = (style) =>
  style.replace(/(-?[\d.]+)rpx/g, (_, n) => (Number(n) * 390) / 750 + "px");
require("j-component/src/tool/utils").transformRpx = (style) =>
  style.replace(/(-?[\d.]+)rpx/g, (_, n) => (Number(n) * 390) / 750 + "px");
const root = path.resolve(__dirname, "../dist");
const api = require("../dist/lib/api");
const mounted = [];
function mount(name, q = {}) {
  const id = simulate.load(root + "/pages/" + name + "/index", {
    rootPath: root,
  });
  const c = simulate.render(id);
  c.attach(document.body);
  c.instance.onLoad?.(q);
  mounted.push(c);
  return c;
}
function snapshot(c, name, label) {
  const base = fs.readFileSync(path.join(root, "app.wxss"), "utf8");
  const prefixes = [
    "main",
    "article-card",
    "content-section",
    "page-state",
    "source-sheet",
  ];
  const shared = base
    .replace(
      /\.([a-zA-Z][\w-]*)/g,
      (_, cls) =>
        ":is(." +
        cls +
        "," +
        prefixes.map((p) => "." + p + "--" + cls).join(",") +
        ")",
    )
    .replace(/\bpage\b/g, "body");
  const componentStyles = [...document.querySelectorAll("style")]
    .map((x) => x.textContent)
    .join("\n");
  const styles = (shared + "\n" + componentStyles).replace(
    /(-?[\d.]+)rpx/g,
    (_, n) => (Number(n) * 390) / 750 + "px",
  );
  // The simulator renders wx-* elements. This wrapper supplies their browser layout for visual review.
  const reset =
    "wx-view,wx-button,wx-input,wx-scroll-view{box-sizing:border-box}main,article-card,content-section,page-state,source-sheet{display:block}body{margin:0}wx-view,wx-scroll-view,wx-button,wx-input,wx-switch{display:block}wx-button{cursor:pointer}wx-text{display:inline}wx-scroll-view{overflow:auto;max-width:100%}.validation-note{background:#fff3cd;color:#755a14;font:12px sans-serif;padding:8px}.sim-nav{background:#fff;padding:14px;text-align:center;font-weight:600}.sim-tabs{position:fixed;bottom:0;left:0;right:0;background:#fff;border-top:1px solid #e5e6eb;display:flex;justify-content:space-around;padding:12px;font:13px sans-serif}body{padding-bottom:52px}";
  const html =
    '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><style>' +
    reset +
    "\n" +
    styles +
    '</style><body><div class="validation-note">' +
    label +
    ' · 组件模拟渲染，非微信真机</div><div class="sim-nav">工业情报</div>' +
    c.dom.outerHTML +
    '<div class="sim-tabs"><span>今日</span><span>专题</span><span>周报</span><span>我的</span></div></body></html>';
  fs.writeFileSync(path.join(output, name + ".html"), html);
}
async function settle(check, label) {
  for (let i = 0; i < 100; i++) {
    if (check()) return;
    await new Promise((r) => setTimeout(r, 40));
  }
  throw Error("Timed out: " + label);
}
async function tapByText(comp, text) {
  const candidates = [
    ".primary",
    ".secondary",
    ".tab",
    ".chip",
    ".follow",
    ".link",
  ].flatMap((selector) => comp.querySelectorAll(selector));
  const el = candidates.find((x) => x.dom?.textContent.trim() === text);
  assert.ok(el, "Button not found: " + text);
  el.dispatchEvent("tap");
  await new Promise((resolve) => setTimeout(resolve, 0));
}
async function tapNode(node) {
  assert.ok(node?.__wxElement, "Native component node missing");
  const exparser = require("miniprogram-exparser");
  exparser.Event.dispatchEvent(
    node.__wxElement,
    exparser.Event.create(
      "tap",
      {},
      { bubbles: true, capturePhase: true, composed: true },
    ),
  );
  await new Promise((resolve) => setTimeout(resolve, 0));
}
(async () => {
  const admin = JSON.parse(
    fs.readFileSync(path.join(project, "data/local-admin-credentials.json")),
  );
  const ar = await fetch(target + "/api/auth/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      username: admin.username,
      password: admin.password,
    }),
  });
  assert.equal(ar.status, 200);
  const session = await ar.json();
  const headers = {
    "Content-Type": "application/json",
    Cookie: ar.headers
      .getSetCookie()
      .map((s) => s.split(";")[0])
      .join("; "),
    "X-CSRF-Token": session.csrf_token,
  };
  const username = "verify-" + Date.now();
  const created = await fetch(target + "/api/admin/members", {
    method: "POST",
    headers,
    body: JSON.stringify({ username, display_name: "账号流程验证" }),
  });
  assert.equal(created.status, 201);
  const issued = await created.json();
  try {
    global.getCurrentPages = () => [
      { route: "pages/article/index", options: { id: "shared" } },
      { route: "pages/login/index" },
    ];
    const login = mount("login");
    login.setData({ username, password: issued.temporary_password });
    await login.instance.submit();
    assert.equal(navigation, "/pages/password/index");
    await assert.rejects(
      api.request("/reader/overview"),
      (e) => e.status === 428,
    );
    const password = mount("password");
    password.instance.onShow();
    assert.equal(password.data.required, true);
    snapshot(password, "password-first-login", "首次改密 · 真实本地接口");
    const freshPassword = require("node:crypto")
      .randomBytes(24)
      .toString("base64url");
    password.setData({
      current: issued.temporary_password,
      password: freshPassword,
      confirmation: freshPassword,
    });
    await password.instance.submit();
    assert.equal(api.hasSession(), false);
    assert.equal(navigation, "/pages/login/index");
    login.setData({ username, password: freshPassword });
    await login.instance.submit();
    assert.equal(navigation, "back");
    const articles = await api.request("/reader/articles");
    assert.equal(articles.total, 3);
    const article = mount("article", { id: articles.items[0].id });
    await article.instance.onShow();
    assert.equal(article.data.value.id, articles.items[0].id);
    const personal = mount("personal", { kind: "account" });
    await personal.instance.onShow();
    assert.equal(personal.data.member.username, username);
    personal.instance.changePassword();
    assert.equal(navigation, "/pages/password/index");
    // A reset must invalidate the active reading session immediately.
    const reset = await fetch(
      target + "/api/admin/members/" + issued.member.id + "/reset-password",
      { method: "POST", headers, body: "{}" },
    );
    assert.equal(reset.status, 200);
    await assert.rejects(
      api.request("/reader/overview"),
      (e) => e.status === 401,
    );
    assert.equal(api.hasSession(), false);
    fs.writeFileSync(
      path.join(output, "account-native-integration.json"),
      JSON.stringify(
        {
          passed: true,
          environment: "WXML component simulation with live local API",
          actual_phone: false,
          checks: [
            "temporary login",
            "reading blocked until password change",
            "password change",
            "relogin returns to underlying page",
            "published article reading",
            "account password entry",
            "admin reset revokes active session",
          ],
        },
        null,
        2,
      ),
    );
    console.log("Real local account and mini-program password flow passed.");
  } finally {
    const disabled = await fetch(
      target + "/api/admin/members/" + issued.member.id,
      { method: "PATCH", headers, body: JSON.stringify({ active: false }) },
    );
    assert.equal(disabled.status, 200);
    await fetch(target + "/api/auth/logout", { method: "POST", headers });
    api.clearSession();
    mounted.splice(0).forEach((c) => c.detach());
  }
})().catch((e) => {
  console.error(e.message);
  process.exitCode = 1;
});
