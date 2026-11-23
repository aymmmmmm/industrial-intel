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
const output = path.join(project, "artifacts/publication-validation-20261103");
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
  navigateBack() {},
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
  const credentials = JSON.parse(
    fs.readFileSync(
      path.join(project, "data/miniprogram-review-credentials.json"),
    ),
  );
  assert.equal(
    credentials.username,
    "miniprogram-review",
    "Only the dedicated local verification member may be modified",
  );
  const login = mount("login");
  login.setData({
    username: credentials.username,
    password: credentials.password,
  });
  await tapByText(login, "登录");
  await settle(() => api.hasSession(), "native login event");
  const requests = JSON.parse(
    fs.readFileSync(path.join(output, "digest-requests.json")),
  ).issues;
  const selected = JSON.parse(
    fs.readFileSync(path.join(output, "article-review.json")),
  );
  const all = await api.request("/reader/articles");
  assert.equal(all.total, 3);
  const phm = all.items.find((a) => a.content.category === "phm");
  assert.ok(phm);
  // Reset only this dedicated verification member's reversible states.
  for (const a of (await api.request("/reader/articles?collection=favorites"))
    .items)
    await api.request("/reader/articles/" + a.id + "/state", "PUT", {
      favorite: false,
    });
  for (const t of (await api.request("/reader/topics?followed=true")).items)
    await api.request(
      "/reader/topics/" + encodeURIComponent(t.id) + "/follow",
      "PUT",
      { followed: false },
    );
  const today = mount("today");
  await today.instance.onShow();
  assert.equal(
    today.data.daily.id,
    requests.find((r) => r.kind === "daily").id,
  );
  assert.equal(today.data.dailyItems.length, 3);
  await tapByText(today, "最新文章");
  assert.equal(today.data.mode, "latest");
  await tapByText(today, "振动与 PHM");
  await settle(() => !today.data.loading, "category filter");
  assert.equal(today.data.total, 1);
  assert.equal(today.data.items[0].id, phm.id);
  await tapNode(today.dom.querySelector("article-card wx-button"));
  await settle(() => navigation.includes(phm.id), "open article");
  const article = mount("article", { id: phm.id });
  await article.instance.onShow();
  assert.equal(article.data.value.version, 2);
  assert.match(article.dom.textContent, /双侧峭度/);
  await tapNode(article.dom.querySelector("content-section wx-button"));
  await settle(() => !!article.data.source, "evidence sheet");
  const source = article.data.source;
  const sheet = article.dom.querySelector("source-sheet");
  await tapNode(
    [...sheet.querySelectorAll("wx-button")].find(
      (b) => b.textContent.trim() === "复制原文链接",
    ),
  );
  assert.equal(clipboard, source.url);
  await tapNode(
    [...sheet.querySelectorAll("wx-button")].find(
      (b) => b.textContent.trim() === "关闭",
    ),
  );
  assert.equal(article.data.source, null);
  await tapByText(article, "收藏文章");
  await settle(() => article.data.value.favorite, "favorite saved");
  const saved = await api.request("/reader/articles?collection=favorites");
  assert.equal(saved.items[0].id, phm.id);
  const share = article.instance.onShareAppMessage();
  assert.ok(share.path.includes(phm.id));
  const favorites = mount("personal", { kind: "favorites" });
  await favorites.instance.onShow();
  assert.equal(favorites.data.total, 1);
  const topics = mount("topics");
  await topics.instance.onShow();
  assert.equal(topics.data.topics.find((t) => t.id === "field:phm").count, 1);
  for (const [facet, label] of [
    ["product", "产品"],
    ["org", "机构"],
    ["tech", "技术主题"],
    ["field", "领域"],
  ]) {
    await tapByText(topics, label);
    await settle(() => !topics.data.loading, "facet " + facet);
    assert.equal(topics.data.facet, facet);
    assert.ok(topics.data.topics.length);
  }
  topics.instance.input({ detail: { value: "Litmus" } });
  await tapByText(topics, "搜索");
  await settle(() => !topics.data.loading, "search");
  assert.equal(topics.data.total, 1);
  const topic = mount("topic", { id: "field:phm" });
  await topic.instance.onShow();
  await tapByText(topic, "＋ 关注");
  await settle(() => topic.data.topic.followed, "follow saved");
  const follows = mount("personal", { kind: "follows" });
  await follows.instance.onShow();
  assert.equal(follows.data.topics.length, 1);
  const weekly = mount("weekly");
  await weekly.instance.onShow();
  assert.equal(weekly.data.total, 1);
  assert.equal(
    weekly.data.items[0].id,
    requests.find((r) => r.kind === "weekly").id,
  );
  await tapNode(weekly.querySelector(".panel").dom);
  assert.ok(navigation.includes("/pages/report/index"));
  const report = mount("report", { id: weekly.data.items[0].id });
  await report.instance.onShow();
  assert.ok(report.data.value.content.themes.length > 0);
  await tapNode(report.dom.querySelector("article-card wx-button"));
  assert.ok(navigation.includes("report="));
  const params = Object.fromEntries(
    new URL("http://local" + navigation).searchParams,
  );
  const frozen = mount("article", params);
  await frozen.instance.onShow();
  assert.equal(frozen.data.value.version, 2);
  assert.equal(frozen.data.reportId, report.data.id);
  const preferences = mount("personal", { kind: "notifications" });
  await preferences.instance.onShow();
  const before = { ...preferences.data.prefs };
  await preferences.instance.preference({
    currentTarget: { dataset: { key: "weekly" } },
    detail: { value: true },
  });
  assert.equal(preferences.data.prefs.weekly, true);
  const me = mount("me");
  await me.instance.onShow();
  assert.equal(me.data.overview.favorites, 1);
  assert.equal(me.data.overview.follows, 1);
  assert.ok(me.data.overview.history >= 1);
  await api.logout();
  await assert.rejects(
    api.request("/reader/articles/" + phm.id),
    (e) => e.status === 401,
  );
  await article.instance.onShow();
  assert.equal(article.data.value, null);
  assert.equal(article.data.authRequired, true);
  await api.request("/auth/login", "POST", credentials);
  await favorites.instance.onShow();
  assert.equal(favorites.data.total, 1);
  assert.equal((await api.request("/reader/preferences")).weekly, true);
  await follows.instance.onShow();
  assert.equal(follows.data.topics.length, 1);
  await api.request("/reader/preferences", "PUT", {
    daily: before.daily,
    major: before.major,
    weekly: before.weekly,
  });
  // Verify cancellation, then retain one example favorite and follow for the local review account.
  await topic.instance.onShow();
  await tapByText(topic, "已关注");
  await settle(() => !topic.data.topic.followed, "unfollow");
  assert.equal((await api.request("/reader/overview")).follows, 0);
  await tapByText(topic, "＋ 关注");
  await settle(() => topic.data.topic.followed, "follow restored");
  await article.instance.onShow();
  await tapByText(article, "已收藏");
  await settle(() => !article.data.value.favorite, "unfavorite");
  assert.equal((await api.request("/reader/overview")).favorites, 0);
  await tapByText(article, "收藏文章");
  await settle(() => article.data.value.favorite, "favorite restored");
  const first = await api.request("/reader/articles?limit=2&offset=0");
  const second = await api.request("/reader/articles?limit=2&offset=2");
  assert.equal(
    new Set([...first.items, ...second.items].map((a) => a.id)).size,
    3,
  );
  today.setData({ mode: "daily", category: "" });
  await today.instance.onShow();
  await topics.instance.clear();
  await me.instance.onShow();
  for (const [c, name] of [
    [today, "today"],
    [topics, "topics"],
    [weekly, "weekly"],
    [me, "me"],
    [article, "article"],
    [report, "report"],
  ])
    snapshot(c, "published-" + name, "正式已发布内容");
  for (const a of selected)
    assert.equal((await api.request("/reader/articles/" + a.id)).version, 2);
  await api.logout();
  mounted.splice(0).forEach((c) => c.detach());
  fs.writeFileSync(
    path.join(output, "interaction-results.json"),
    JSON.stringify(
      {
        passed: true,
        environment:
          "official WXML compiler + component simulation + real HTTP API",
        native_wechat_verified: false,
        model_calls: 0,
        checks: [
          "login tap",
          "daily summary",
          "latest/category tap",
          "article navigation",
          "source tap and copy",
          "favorite/unfavorite",
          "topic facets and search",
          "follow/unfollow",
          "weekly navigation",
          "frozen article version",
          "notifications saved without sending",
          "logout access blocked",
          "state retained after login",
          "pagination",
        ],
        calls,
      },
      null,
      2,
    ),
  );
  console.log(
    "Published-content interaction flow passed; native WeChat host remains unverified",
  );
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
