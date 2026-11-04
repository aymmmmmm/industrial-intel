// Explicit local integration only. Does not call a model or publish live articles.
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
  getComputedStyle: dom.window.getComputedStyle,
});
const project = path.resolve(__dirname, "../..");
const output = path.join(project, "artifacts/miniprogram-validation-20261103");
fs.mkdirSync(output, { recursive: true });
const store = new Map();
let target = "http://127.0.0.1:8769";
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
  navigateTo() {},
  navigateBack() {},
  switchTab() {},
  stopPullDownRefresh() {},
  setNavigationBarTitle() {},
  setClipboardData() {},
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
(async () => {
  let credentials = JSON.parse(
    fs.readFileSync(
      path.join(project, "data/local-admin-credentials.json"),
      "utf8",
    ),
  );
  await api.request("/auth/login", "POST", {
    username: credentials.username,
    password: credentials.password,
  });
  for (const name of ["today", "topics", "weekly", "me"]) {
    const c = mount(name);
    await c.instance.onShow();
    assert.equal(c.data.error, "");
    snapshot(c, "live-" + name, "正式接口 · 尚无已发布文章");
  }
  assert.equal((await api.request("/reader/overview")).total, 0);
  await api.logout();
  mounted.splice(0).forEach((c) => c.detach());
  target = "http://127.0.0.1:8771";
  assert.equal(target, "http://127.0.0.1:8771");
  credentials = JSON.parse(
    fs.readFileSync("/tmp/intel-mini/credentials.json", "utf8"),
  );
  await api.request("/auth/login", "POST", credentials);
  const prior = await api.request("/reader/articles?collection=favorites");
  for (const a of prior.items)
    await api.request("/reader/articles/" + a.id + "/state", "PUT", {
      favorite: false,
    });
  const followed = await api.request("/reader/topics?followed=true");
  for (const t of followed.items)
    await api.request(
      "/reader/topics/" + encodeURIComponent(t.id) + "/follow",
      "PUT",
      { followed: false },
    );
  const all = await api.request("/reader/articles");
  assert.equal(all.total, 3);
  const first = all.items[0];
  const today = mount("today");
  await today.instance.onShow();
  assert.equal(today.data.dailyItems.length, 3);
  snapshot(today, "isolated-today", "独立测试库 · 发布记录为模拟");
  const article = mount("article", { id: first.id });
  await article.instance.onShow();
  assert.equal(article.data.error, "");
  await article.instance.favorite();
  assert.equal(article.data.value.favorite, true);
  snapshot(article, "isolated-article", "独立测试库 · 发布记录为模拟");
  const topic = mount("topic", { id: "field:" + first.content.category });
  await topic.instance.onShow();
  await topic.instance.follow();
  assert.equal(topic.data.topic.followed, true);
  const topics = mount("topics");
  await topics.instance.onShow();
  snapshot(topics, "isolated-topics", "独立测试库 · 发布记录为模拟");
  await topics.instance.changeFacet({
    currentTarget: { dataset: { id: "product" } },
  });
  assert.ok(topics.data.topics.some((t) => t.name === "Litmus Edge"));
  snapshot(topics, "isolated-products", "独立测试库 · 发布记录为模拟");
  topics.setData({ q: "Litmus" });
  await topics.instance.refresh();
  assert.equal(topics.data.total, 1);
  const weekly = mount("weekly");
  await weekly.instance.onShow();
  assert.equal(weekly.data.total, 1);
  snapshot(weekly, "isolated-weekly", "独立测试库 · 发布记录为模拟");
  const report = mount("report", { id: weekly.data.items[0].id });
  await report.instance.onShow();
  assert.equal(report.data.value.content.themes.length, 3);
  snapshot(report, "isolated-report", "独立测试库 · 发布记录为模拟");
  const me = mount("me");
  await me.instance.onShow();
  assert.equal(me.data.overview.favorites, 1);
  assert.equal(me.data.overview.history, 1);
  assert.equal(me.data.overview.follows, 1);
  snapshot(me, "isolated-me", "独立测试库 · 发布记录为模拟");
  const preferences = mount("personal", { kind: "notifications" });
  await preferences.instance.onShow();
  await preferences.instance.preference({
    currentTarget: { dataset: { key: "weekly" } },
    detail: { value: true },
  });
  assert.equal(preferences.data.prefs.weekly, true);
  await api.logout();
  await api.request("/auth/login", "POST", credentials);
  const favorites = mount("personal", { kind: "favorites" });
  await favorites.instance.onShow();
  assert.equal(favorites.data.items[0].id, first.id);
  const prefs = await api.request("/reader/preferences");
  assert.equal(prefs.weekly, true);
  assert.equal(prefs.channel_status, "not_connected");
  const history = await api.request("/reader/articles?collection=history");
  assert.equal(history.total, 1);
  const follows = await api.request("/reader/topics?followed=true");
  assert.equal(follows.total, 1);
  await api.logout();
  mounted.splice(0).forEach((c) => c.detach());
  fs.writeFileSync(
    path.join(output, "native-api-integration.json"),
    JSON.stringify(
      {
        passed: true,
        simulation: true,
        model_calls: 0,
        checks: [
          "formal empty content",
          "daily summaries",
          "article content and evidence",
          "favorites",
          "read history",
          "topic counts and following",
          "weekly list and themes",
          "preferences persisted after login",
        ],
        calls,
      },
      null,
      2,
    ),
  );
  console.log(
    "Real API integration passed; official store read-only, isolated member writes only; 0 model calls",
  );
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
