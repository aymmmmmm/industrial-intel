const { test, beforeEach, afterEach } = require("node:test");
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
const store = new Map();
let handler, navigation;
global.wx = {
  getStorageSync: (k) => store.get(k),
  setStorageSync: (k, v) => store.set(k, v),
  removeStorageSync: (k) => store.delete(k),
  request: (o) => handler(o),
  navigateTo: (o) => {
    navigation = o.url;
  },
  navigateBack() {
    navigation = "back";
  },
  redirectTo: (o) => {
    navigation = o.url;
  },
  showToast() {},
  switchTab: (o) => {
    navigation = o.url;
  },
  stopPullDownRefresh() {},
  nextTick: (f) => f(),
  pageScrollTo() {},
  setNavigationBarTitle() {},
  setClipboardData: (o) => {
    navigation = o.data;
  },
};
global.getCurrentPages = () => [{}];
const simulate = require("miniprogram-simulate");
const root = path.resolve(__dirname, "../dist");
const api = require("../dist/lib/api");
const view = require("../dist/lib/view");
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
const ok = (o, data) =>
  o.success({ statusCode: 200, data, header: {}, cookies: [] });
function loggedIn(member = "member", cookie = "test") {
  store.set("intel-session:http://127.0.0.1:8769/api", {
    cookie: `intel_session=${cookie}`,
    csrf: "csrf",
    member: { id: member },
  });
}
beforeEach(() => {
  api.clearSession();
  for (const key of store.keys()) {
    if (key.startsWith("intel-subscriptions:")) store.delete(key);
  }
  global.getCurrentPages = () => [{}];
  navigation = "";
  notificationMember = `subscription-member-${++notificationTestNumber}`;
  handler = () => {
    throw Error("unexpected request");
  };
});
afterEach(() => {
  for (const c of mounted.splice(0)) c.detach();
});
test("anonymous reader sees the publication count without a personal unread total", async () => {
  handler = o => ok(o, o.url.endsWith("/overview")
    ? {total: 3, unread: 3} : {items: [], total: 0});
  const page = mount("today");
  await page.instance.onShow();
  await page.instance.changeMode({ currentTarget: { dataset: { id: "latest" } } });
  assert.match(page.dom.textContent, /3 篇已发布/);
  assert.doesNotMatch(page.dom.textContent, /篇未读/);
});
test("personal pages require login without requesting private data", async () => {
  for (const name of [
    "me",
    "personal",
  ]) {
    const c = mount(name);
    await c.instance.onShow();
    assert.match(c.dom.textContent, /请登录阅读账号/);
    assert.equal(c.data.authRequired, true);
  }
});
test("native login stores only session, forwards Cookie and CSRF, and clears expiry", async () => {
  const c = mount("login");
  c.setData({ username: "reader", password: "password" });
  handler = (o) => {
    assert.equal(o.data.password, "password");
    o.success({
      statusCode: 200,
      data: { csrf_token: "csrf", member: { id: "reader" } },
      header: {},
      cookies: ["intel_session=secret; HttpOnly; Path=/api"],
    });
  };
  await c.instance.submit();
  assert.equal(c.data.password, "");
  assert.equal(store.size, 1);
  assert.equal(JSON.stringify([...store.values()]).includes("password"), false);
  handler = (o) => {
    assert.equal(o.header.Cookie, "intel_session=secret");
    assert.equal(o.header["X-CSRF-Token"], "csrf");
    o.success({ statusCode: 401, data: { detail: "请登录后继续" } });
  };
  await assert.rejects(
    api.request("/reader/preferences", "PUT", {}),
    (e) => e.status === 401,
  );
  assert.equal(api.hasSession(), false);
});
test("old requests cannot restore login after logout", async () => {
  let deferred;
  handler = (o) => {
    deferred = o;
  };
  const pending = api.request("/auth/login", "POST", {
    username: "x",
    password: "x",
  });
  api.clearSession();
  deferred.success({
    statusCode: 200,
    data: { csrf_token: "x", member: {} },
    cookies: ["intel_session=old"],
  });
  await assert.rejects(pending, (e) => e.status === 401);
  assert.equal(api.hasSession(), false);
});
test("empty server data is rendered without prototype sample counts", async () => {
  loggedIn();
  handler = (o) =>
    ok(
      o,
      o.url.includes("overview")
        ? {
            total: 0,
            unread: 0,
            categories: {},
            favorites: 0,
            history: 0,
            follows: 0,
          }
        : { items: [], total: 0 },
    );
  const today = mount("today");
  await today.instance.onShow();
  assert.match(today.dom.textContent, /今日暂无摘要/);
  assert.doesNotMatch(today.dom.textContent, /查看最近一期/);
  await today.instance.changeMode({ currentTarget: { dataset: { id: "latest" } } });
  assert.match(today.dom.textContent, /暂无已发布文章/);
  assert.equal(today.data.total, 0);
  const weekly = mount("weekly");
  await weekly.instance.onShow();
  assert.match(weekly.dom.textContent, /暂无已发布周报/);
});
test("failed network and withdrawn article clear previously rendered content", async () => {
  loggedIn();
  handler = (o) => o.fail();
  const weekly = mount("weekly");
  await weekly.instance.onShow();
  assert.match(weekly.dom.textContent, /网络连接失败/);
  const article = mount("article", { id: "gone" });
  article.setData({ value: { content: { title: "Old title" }, sources: [] } });
  handler = (o) =>
    o.success({ statusCode: 404, data: { detail: "文章已撤回" } });
  await article.instance.onShow();
  assert.equal(article.data.value, null);
  assert.match(article.dom.textContent, /文章已撤回/);
  assert.doesNotMatch(article.dom.textContent, /Old title/);
});
test("overlapping topic searches discard late responses and paginate current results", async () => {
  loggedIn();
  const queue = [];
  handler = (o) => queue.push(o);
  const c = mount("topics");
  c.setData({ q: "first" });
  const first = c.instance.refresh();
  c.setData({ q: "second" });
  const second = c.instance.refresh();
  ok(queue[1], { items: [], total: 0 });
  await second;
  ok(queue[0], { items: [{ id: "stale" }], total: 1 });
  await first;
  assert.equal(c.data.total, 0);
  assert.deepEqual(c.data.items, []);
});
test("guests read a published report and its frozen article without recording private state", async () => {
  const ev = {
    id: "e",
    source_title: "官方原文",
    url: "https://example.org/original",
    source_date: "2026-11-01",
    locator: "正文第 2 块",
    quote: "证据原文",
    conditions: "限定工况",
  };
  const block = {
    type: "table",
    text: "对比条件",
    headers: ["方法", "条件", "结果"],
    rows: [["A", "设备一", "有效"]],
    items: [],
    evidence_ids: ["e"],
  };
  const section = { lead: "一句话判断", blocks: [block] };
  const frozen = {
    id: "a",
    version: 1,
    content: {
      title: "引用版本",
      category: "phm",
      publisher: "机构",
      source_date: null,
      summary: { reading: "解读", insight: "洞察" },
      reading: section,
      insight: section,
    },
    sources: [ev],
  };
  handler = (o) =>
    ok(o, {
      id: "r",
      kind: "weekly",
      window_start: "2026-10-23T09:00:00Z",
      window_end: "2026-10-30T09:00:00Z",
      content: {
        title: "主题周报",
        lead: "概览",
        themes: [
          {
            title: "主题",
            article_ids: ["a"],
            reading: section,
            insight: section,
          },
        ],
      },
      sources: [frozen],
    });
  const c = mount("report", { id: "r" });
  await c.instance.onShow();
  assert.match(c.dom.textContent, /主题周报/);
  assert.match(c.dom.textContent, /官方原文/);
  assert.match(c.dom.textContent, /引用版本/);
  assert.match(c.dom.textContent, /日期未知/);
  c.instance.showSource({ detail: { id: "e" } });
  assert.equal(c.data.source.quote, "证据原文");
  const a = mount("article", { id: "a", report: "r" });
  const report = c.data.value;
  handler = (o) => {
    assert.equal(o.method, "GET");
    assert.equal(o.header.Cookie, undefined);
    ok(
      o,
      o.url.includes("/digests/")
        ? report
        : o.url.endsWith("/state")
          ? {}
          : {
              ...frozen,
              version: 2,
              content: { ...frozen.content, title: "较新版本" },
            },
    );
  };
  await a.instance.onShow();
  assert.equal(a.data.authRequired, false);
  assert.equal(a.data.stateError, "");
  assert.equal(a.data.value.content.title, "引用版本");
  assert.equal(a.data.value.version, 1);
});
test("report text is available while personal statistics are delayed or fail", async () => {
  loggedIn();
  let pendingOverview;
  handler = (o) => {
    if (o.url.endsWith("/overview")) {
      pendingOverview = o;
      return;
    }
    ok(o, {id: "early", kind: "daily", window_start: "2026-11-23", window_end: "2026-11-24",
      content: {title: "晨报正文", lead: "已发布文章", themes: []}, sources: []});
  };
  const page = mount("report", { id: "early" });
  await page.instance.onShow();
  assert.match(page.dom.textContent, /晨报正文/);
  assert.ok(pendingOverview);
  pendingOverview.success({statusCode: 503, data: {}, header: {}});
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(page.data.error, "");
  assert.equal(page.data.hasContent, true);
  assert.match(page.dom.textContent, /晨报正文/);
});
test("time labels always use Beijing and date-only source values stay unchanged", () => {
  assert.equal(view.dateLabel("2026-11-03T18:00:00Z"), "2026-11-04");
  assert.equal(view.dateLabel(null), "日期未知");
  assert.equal(view.dateLabel("2026-11-03"), "2026-11-03");
});

test("return refresh keeps the loaded range and stored scroll position", async () => {
  loggedIn();
  const offsets = [];
  handler = (o) => {
    const url = new URL(o.url);
    const offset = Number(url.searchParams.get("offset"));
    const limit = Number(url.searchParams.get("limit"));
    offsets.push(offset);
    ok(o, {
      items: Array.from({ length: Math.min(limit, 145 - offset) }, (_, i) => ({
        id: String(i + offset),
      })),
      total: 145,
    });
  };
  const result = await api.refreshList("/reader/articles", 125);
  assert.equal(result.items.length, 125);
  assert.deepEqual(offsets, [0, 100]);
  const c = mount("weekly");
  c.instance.onPageScroll({ scrollTop: 420 });
  let position;
  wx.pageScrollTo = (o) => {
    position = o.scrollTop;
  };
  c.instance.restoreScroll();
  assert.equal(position, 420);
});

test("late category response does not replace the current category", async () => {
  loggedIn();
  const pending = [];
  handler = (o) => {
    if (o.url.includes("overview")) ok(o, { total: 0, unread: 0 });
    else if (o.url.includes("digests")) ok(o, { items: [], total: 0 });
    else pending.push(o);
  };
  const c = mount("today");
  c.setData({ category: "phm" });
  const first = c.instance.refresh();
  c.setData({ category: "agent" });
  const second = c.instance.refresh();
  ok(pending[1], { items: [], total: 0 });
  await second;
  ok(pending[0], { items: [], total: 99 });
  await first;
  assert.equal(c.data.category, "agent");
  assert.equal(c.data.total, 0);
});

test("encoded topic links request the original topic identifier exactly once", async () => {
  loggedIn();
  const topic = {
    id: "field:phm",
    name: "振动与 PHM",
    count: 1,
    followed: false,
  };
  const requests = [];
  handler = (o) => {
    requests.push(o.url);
    if (o.url.includes("/reader/topics/")) ok(o, topic);
    else ok(o, { items: [], total: 0 });
  };
  const c = mount("topic", { id: "field%3Aphm" });
  await c.instance.onShow();
  assert.equal(c.data.topic.id, "field:phm");
  assert.ok(requests.some((url) => url.endsWith("/reader/topics/field%3Aphm")));
  assert.ok(requests.some((url) => url.includes("topic_id=field%3Aphm")));
  assert.ok(requests.every((url) => !url.includes("%253A")));
});
test("malformed topic links show an error without a request", async () => {
  loggedIn();
  const c = mount("topic", { id: "%broken" });
  await c.instance.onShow();
  assert.equal(c.data.error, "专题链接无效");
});

test("first login requires a password change and preserves the underlying shared page", async () => {
  global.getCurrentPages = () => [
    { route: "pages/article/index", options: { id: "article-1" } },
    { route: "pages/login/index" },
  ];
  const c = mount("login");
  c.setData({ username: "reader01", password: "temporary-password" });
  handler = (o) =>
    o.success({
      statusCode: 200,
      data: {
        member: { id: "member", must_change_password: true },
        csrf_token: "csrf",
      },
      header: {},
      cookies: ["intel_session=test; HttpOnly"],
    });
  await c.instance.submit();
  assert.equal(navigation, "/pages/password/index");
  assert.equal(api.hasSession(), true);
  const change = mount("password");
  change.instance.onShow();
  assert.equal(change.data.required, true);
  change.setData({
    current: "temporary-password",
    password: "new-password-123",
    confirmation: "different",
  });
  let calls = 0;
  handler = (o) => {
    calls++;
    assert.equal(o.data.new_password, "new-password-123");
    o.success({ statusCode: 204, data: "", header: {} });
  };
  await change.instance.submit();
  assert.equal(calls, 0);
  change.setData({ confirmation: "new-password-123" });
  await change.instance.submit();
  assert.equal(calls, 1);
  assert.equal(api.hasSession(), false);
  assert.equal(change.data.current, "");
  assert.equal(navigation, "/pages/login/index");
  handler = (o) =>
    o.success({
      statusCode: 200,
      data: {
        member: { id: "member", must_change_password: false },
        csrf_token: "csrf",
      },
      header: {},
      cookies: ["intel_session=new; HttpOnly"],
    });
  c.setData({ password: "new-password-123" });
  await c.instance.submit();
  assert.equal(navigation, "back");
});

test("password-required response keeps session and redirects to password page", async () => {
  loggedIn();
  const c = mount("today");
  handler = (o) =>
    o.success({
      statusCode: 428,
      data: { detail: "请先修改初始密码" },
      header: {},
    });
  await c.instance.refresh();
  assert.equal(api.hasSession(), true);
  assert.equal(navigation, "/pages/password/index");
});

test("password change failure can retry, session expiry returns to login", async () => {
  loggedIn();
  const c = mount("password");
  c.setData({
    current: "old-password-123",
    password: "new-password-123",
    confirmation: "new-password-123",
  });
  handler = (o) => o.fail({});
  await c.instance.submit();
  assert.match(c.data.error, /网络/);
  assert.equal(c.data.busy, false);
  handler = (o) =>
    o.success({
      statusCode: 401,
      data: { detail: "请登录后继续" },
      header: {},
    });
  await c.instance.submit();
  assert.equal(navigation, "/pages/login/index");
  assert.equal(api.hasSession(), false);
});

test("tab returns retain content and scroll without network, pull refresh fetches anew", async () => {
  loggedIn();
  let calls = 0;
  handler = (o) => {
    calls++;
    ok(o, { items: [], total: 0 });
  };
  const page = mount("weekly");
  await page.instance.onShow();
  page.setData({ scrollTop: 320 });
  const first = calls;
  await page.instance.onShow();
  await page.instance.onShow();
  assert.equal(calls, first);
  assert.equal(page.data.scrollTop, 320);
  await page.instance.onPullDownRefresh();
  assert.equal(calls, first + 1);
  api.clearSession();
  await page.instance.onShow();
  assert.equal(page.data.authRequired, false);
  assert.equal(calls, first + 2);
  assert.deepEqual(page.data.items, []);
});

test("read requests coalesce, mutations invalidate related data, logout clears cache", async () => {
  loggedIn();
  let calls = [];
  handler = (o) => {
    calls.push(o);
  };
  const a = api.request("/reader/overview");
  const b = api.request("/reader/overview");
  assert.equal(calls.length, 1);
  ok(calls[0], { favorites: 0 });
  await Promise.all([a, b]);
  await api.request("/reader/overview");
  assert.equal(calls.length, 1);
  const change = api.request("/reader/articles/a/state", "PUT", {
    favorite: true,
  });
  ok(calls[1], { favorite: true });
  await change;
  const latest = api.request("/reader/overview");
  assert.equal(calls.length, 3);
  ok(calls[2], { favorites: 1 });
  assert.equal((await latest).favorites, 1);
  api.clearSession();
  loggedIn();
  const next = api.request("/reader/overview");
  assert.equal(calls.length, 4);
  ok(calls[3], { favorites: 0 });
  await next;
});

test("expired page cache requests latest content on return", async () => {
  loggedIn();
  let calls = 0;
  handler = (o) => {
    calls++;
    ok(o, { items: [], total: 0 });
  };
  const page = mount("weekly");
  await page.instance.onShow();
  const original = Date.now;
  const now = original();
  Date.now = () => now + 6 * 60 * 1000;
  try {
    await page.instance.onShow();
    assert.equal(calls, 2);
  } finally {
    Date.now = original;
  }
});

test("diagram renders branches, inference labels, source events and a text fallback", async () => {
  const { layoutDiagram } = require("../dist/lib/diagram");
  const graph = {
    kind: "logic",
    title: "告警分流",
    caption: "原文示例，非现场效果验证",
    alt: "告警判断后按恢复情况分流",
    nodes: [
      { id: "n1", label: "告警", evidence_ids: ["e1"] },
      { id: "n2", label: "已恢复", evidence_ids: ["e1"] },
      { id: "n3", label: "信息不足", evidence_ids: ["e1"] },
    ],
    edges: [
      {
        from: "n1",
        to: "n2",
        label: "状态正常",
        basis: "reported",
        evidence_ids: ["e1"],
      },
      {
        from: "n1",
        to: "n3",
        label: "补充核对",
        basis: "inference",
        evidence_ids: ["e1"],
      },
    ],
  };
  const layout = layoutDiagram(graph);
  assert.equal(layout.nodes.length, 3);
  assert.equal(layout.edges.length, 2);
  for (const n of layout.nodes) {
    assert.ok(n.x >= 0 && n.x + n.width <= layout.width);
    assert.ok(n.y + n.height <= layout.height);
  }
  const id = simulate.load(root + "/components/article-diagram/index", {
    rootPath: root,
  });
  const c = simulate.render(id, {
    graph,
    layout,
    sources: [{ id: "e1", source_title: "原文", locator: "正文1" }],
  });
  c.attach(document.body);
  mounted.push(c);
  assert.match(c.dom.textContent, /告警分流/);
  assert.match(c.dom.textContent, /条件推断/);
  c.instance.toggleText();
  c.instance.toggleSources();
  await new Promise((r) => setTimeout(r, 10));
  assert.match(c.dom.textContent, /告警判断后按恢复情况分流/);
  assert.match(c.dom.textContent, /正文1/);
  let selected;
  c.addEventListener("source", (e) => (selected = e.detail.id));
  c.instance.source({ currentTarget: { dataset: { id: "e1" } } });
  assert.equal(selected, "e1");
  const bad = {
    ...graph,
    edges: [
      ...graph.edges,
      {
        from: "n3",
        to: "n1",
        label: "循环",
        basis: "reported",
        evidence_ids: ["e1"],
      },
    ],
  };
  assert.equal(layoutDiagram(bad), null);
  c.setData({ layout: null });
  await new Promise((r) => setTimeout(r, 10));
  assert.match(c.dom.textContent, /告警判断后按恢复情况分流/);
});

test("refresh timeout preserves rendered weekly content and retry replaces it", async () => {
  loggedIn();
  const entry = {
    id: "week-a",
    title: "真实周报保留",
    lead: "周报摘要",
    window_start: "2026-11-01T00:00:00Z",
    window_end: "2026-11-04T00:00:00Z",
    theme_count: 1,
    article_count: 2,
  };
  handler = (o) => ok(o, { items: [entry], total: 1 });
  const page = mount("weekly");
  await page.instance.onShow();
  page.instance.onPageScroll({ scrollTop: 380 });
  handler = (o) => o.fail({ errMsg: "request:fail timeout" });
  await page.instance.onPullDownRefresh();
  assert.equal(page.data.hasContent, true);
  assert.equal(page.data.scrollTop, 380);
  assert.match(page.dom.textContent, /真实周报保留/);
  assert.match(page.dom.textContent, /请求超时/);
  assert.match(page.dom.textContent, /上次加载/);
  handler = (o) =>
    ok(o, { items: [{ ...entry, title: "更新后的周报" }], total: 1 });
  await page.instance.retry();
  assert.equal(page.data.error, "");
  assert.match(page.dom.textContent, /更新后的周报/);
});

test("expired page cache refresh retains content while pending and after server failure", async () => {
  loggedIn();
  handler = (o) => ok(o, { items: [], total: 0 });
  const page = mount("weekly");
  await page.instance.onShow();
  const original = Date.now,
    now = original();
  Date.now = () => now + 360001;
  let pending;
  handler = (o) => {
    pending = o;
  };
  try {
    const update = page.instance.onShow();
    assert.equal(page.data.hasContent, true);
    assert.equal(page.data.loading, true);
    pending.success({ statusCode: 503, data: { detail: "internal secret" } });
    await update;
    assert.equal(page.data.hasContent, true);
    assert.match(page.data.error, /服务器暂时不可用/);
    assert.doesNotMatch(page.dom.textContent, /internal secret/);
  } finally {
    Date.now = original;
  }
});

test("new search scope never shows old results after network failure", async () => {
  loggedIn();
  handler = (o) =>
    ok(o, { items: [{ id: "one", name: "原专题", count: 1 }], total: 1 });
  const page = mount("topics");
  await page.instance.onShow();
  assert.match(page.dom.textContent, /原专题/);
  page.instance.input({ detail: { value: "预测" } });
  assert.match(page.dom.textContent, /原专题/);
  handler = (o) => o.fail({ errMsg: "request:fail" });
  await page.instance.refresh();
  assert.equal(page.data.hasContent, false);
  assert.deepEqual(page.data.topics, []);
  assert.doesNotMatch(page.dom.textContent, /原专题/);
  assert.equal(page.data.searchQuery, "预测");
});

test("expired login and account change remove all previous content despite network failure", async () => {
  loggedIn();
  handler = (o) =>
    ok(o, { items: [{ id: "one", name: "私有专题", count: 1 }], total: 1 });
  const page = mount("topics");
  await page.instance.onShow();
  handler = (o) =>
    o.success({ statusCode: 401, data: { detail: "请重新登录" } });
  await page.instance.onPullDownRefresh();
  assert.equal(page.data.hasContent, false);
  assert.deepEqual(page.data.topics, []);
  assert.equal(page.data.authRequired, true);
  assert.doesNotMatch(page.dom.textContent, /私有专题/);
  loggedIn();
  handler = (o) =>
    ok(o, { items: [{ id: "two", name: "另一专题", count: 1 }], total: 1 });
  await page.instance.onShow();
  api.clearSession();
  loggedIn();
  handler = (o) => o.fail();
  await page.instance.onShow();
  assert.equal(page.data.hasContent, false);
  assert.doesNotMatch(page.dom.textContent, /另一专题/);
});

test("network classifications do not expose raw platform messages or retry writes", async () => {
  loggedIn();
  let calls = 0;
  for (const [raw, expected] of [
    ["request:fail url not in domain list", "服务域名配置异常"],
    [
      "request:fail ssl hand shake error https://secret/?token=hidden",
      "安全连接失败",
    ],
    ["request:fail timeout", "请求超时"],
    ["request:fail offline", "网络连接失败"],
  ]) {
    handler = (o) => {
      calls++;
      o.fail({ errMsg: raw });
    };
    const before = calls;
    await assert.rejects(
      api.request("/reader/preferences", "PUT", { daily: true }),
      (e) =>
        e.status === 0 &&
        e.message.includes(expected) &&
        !e.message.includes("hidden"),
    );
    assert.equal(calls, before + 1);
  }
});

test("late failed request after logout cannot retain another account's page", async () => {
  loggedIn();
  let pending;
  handler = (o) => {
    pending = o;
  };
  const result = api.request("/reader/overview");
  api.clearSession();
  loggedIn();
  pending.fail({ errMsg: "timeout" });
  await assert.rejects(result, (e) => e.status === 401);
});

test("loaded article survives a timeout but is removed after a withdrawal response", async () => {
  loggedIn();
  const a = {
    id: "a",
    version: 1,
    content: {
      title: "受保护正文",
      category: "phm",
      source_date: "2026-11-01",
      publisher: "期刊",
      basis: "原文",
      summary: { reading: "解读", insight: "洞察" },
      reading: { lead: "解读", blocks: [] },
      insight: { lead: "洞察", blocks: [] },
    },
    sources: [],
  };
  handler = (o) => ok(o, o.method === "PUT" ? { favorite: false } : a);
  const page = mount("article", { id: "a" });
  await page.instance.onShow();
  assert.match(page.dom.textContent, /受保护正文/);
  handler = (o) => o.fail({ errMsg: "timeout" });
  await page.instance.onPullDownRefresh();
  assert.equal(page.data.hasContent, true);
  assert.match(page.dom.textContent, /受保护正文/);
  handler = (o) =>
    o.success({ statusCode: 404, data: { detail: "文章已撤回" } });
  await page.instance.retry();
  assert.equal(page.data.value, null);
  assert.equal(page.data.hasContent, false);
  assert.doesNotMatch(page.dom.textContent, /受保护正文/);
});

test("notification preferences remain usable when WeChat templates are not configured", async () => {
  loggedIn();
  const paths = [];
  handler = (o) => {
    paths.push(o.url);
    if (o.url.endsWith("/auth/session")) return ok(o, { member: { id: "member" } });
    ok(
      o,
      o.url.endsWith("/preferences")
        ? { daily: true, major: false, weekly: true }
        : {
            configured: false,
            bound: false,
            sending_enabled: false,
            templates: {},
            grants: {},
            message: "微信通知尚缺订阅模板",
          },
    );
  };
  const page = mount("personal", { kind: "notifications" });
  await page.instance.onShow();
  assert.match(page.dom.textContent, /尚缺订阅模板/);
  assert.doesNotMatch(page.dom.textContent, /订阅一次/);
  assert.equal(paths.length, 3);
  assert.equal(paths.some((url) => url.endsWith("/prepare")), false);
});

for (const [receiptStatus, expectedNotice] of [
  ["accepted", "已授权一次通知"],
  ["rejected", "本次授权未保存，请重新订阅"],
  ["consumed", "本次授权已用于通知"],
])
  test(`subscription shows the backend receipt (${receiptStatus})`, async (t) => {
    loggedIn();
    const writes = [];
    const notices = [];
    let invoked = 0;
    t.mock.method(global.wx, "showToast", ({ title }) => notices.push(title));
    handler = (o) => notificationReplies(o, {
      confirm: () => { writes.push(o.data); ok(o, { id: "grant-one", status: receiptStatus }); },
      grantCount: writes.length > 0 && receiptStatus === "accepted" ? 1 : 0,
    });
    global.wx.requestSubscribeMessage = (o) => {
      invoked++;
      assert.deepEqual(o.tmplIds, ["template-one"]);
      assert.equal(writes.length, 0);
      void o.success({ "template-one": "accept" });
    };
    t.after(() => delete global.wx.requestSubscribeMessage);
    const page = mount("personal", { kind: "notifications" });
    await page.instance.onShow();
    assert.equal(invoked, 0);
    assert.equal(writes.length, 0);
    await page.instance.subscribe(dailyTap);
    assert.equal(invoked, 1);
    assert.equal(writes.length, 1);
    assert.match(writes[0].receipt_id, receiptPattern);
    assert.deepEqual(writes[0], { kind: "daily", template_id: "template-one", receipt_id: writes[0].receipt_id });
    assert.deepEqual(notices, [expectedNotice]);
    assert.equal(page.data.channel.grants.daily, receiptStatus === "accepted" ? 1 : 0);
    assert.equal(page.data.saving, false);
  });

const dailyTap = { currentTarget: { dataset: { kind: "daily" } } };
const receiptPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
let notificationTestNumber = 0;
let notificationMember;
const storedReceipts = (member = notificationMember) => `intel-subscriptions:http://127.0.0.1:8769/api:${member}`;
function notificationReplies(o, options = {}) {
  if (o.url.endsWith("/auth/session")) return ok(o, { member: { id: options.member || notificationMember } });
  if (o.url.endsWith("/preferences")) return ok(o, { daily: true, major: false, weekly: false });
  if (o.url.endsWith("/confirm") && options.confirm) return options.confirm();
  assert.equal(o.method, "GET");
  return ok(o, {
    configured: true,
    bound: true,
    templates: { daily: options.template || "template-one" },
    grants: { daily: options.grantCount || 0 },
  });
}

for (const [choice, notice] of [
  ["reject", "你未允许本次订阅"],
  ["ban", "微信不允许订阅这类通知，请检查订阅设置"],
  [undefined, "微信未返回授权结果，请重试"],
  [20004, "微信的订阅消息总开关已关闭，请在小程序设置中开启"],
])
  test(`WeChat result ${choice} without acceptance never submits a confirmation`, async (t) => {
    loggedIn();
    const notices = [];
    t.mock.method(global.wx, "showToast", ({ title }) => notices.push(title));
    handler = notificationReplies;
    global.wx.requestSubscribeMessage = (o) => choice === 20004
      ? o.fail({ errCode: choice })
      : o.success({ "template-one": choice });
    t.after(() => delete global.wx.requestSubscribeMessage);
    const page = mount("personal", { kind: "notifications" });
    await page.instance.onShow();
    await page.instance.subscribe(dailyTap);
    assert.deepEqual(notices, [notice]);
    assert.deepEqual(page.data.acceptedSubscriptions, {});
    assert.equal(page.data.saving, false);
  });

test("a lost confirmation response retries the same receipt on reopening without a new WeChat prompt", async (t) => {
  loggedIn();
  let prompts = 0;
  const writes = [];
  global.wx.requestSubscribeMessage = (o) => {
    prompts++;
    o.success({ "template-one": "accept" });
  };
  t.after(() => delete global.wx.requestSubscribeMessage);
  handler = (o) => notificationReplies(o, {
    confirm: () => {
      writes.push(o.data);
      if (writes.length === 1) o.fail({ errMsg: "timeout" });
      else ok(o, { id: "grant-one", status: "accepted" });
    },
  });

  const first = mount("personal", { kind: "notifications" });
  await first.instance.onShow();
  await first.instance.subscribe(dailyTap);
  assert.match(first.dom.textContent, /重试保存日报授权/);
  api.clearSession();
  loggedIn();
  const openedAgain = mount("personal", { kind: "notifications" });
  await openedAgain.instance.onShow();
  assert.equal(prompts, 1);
  assert.equal(writes.length, 2);
  assert.deepEqual(writes[0], writes[1]);
  assert.doesNotMatch(openedAgain.dom.textContent, /重试保存日报授权/);
});

test("failed count refresh still reports confirmed authorization without displaying a stale zero", async (t) => {
  loggedIn();
  let saved = false;
  const notices = [];
  t.mock.method(global.wx, "showToast", ({ title }) => notices.push(title));
  global.wx.requestSubscribeMessage = (o) => o.success({ "template-one": "accept" });
  t.after(() => delete global.wx.requestSubscribeMessage);
  handler = (o) => {
    if (saved && o.url.endsWith("/reader/notifications")) return o.fail({ errMsg: "timeout" });
    return notificationReplies(o, {
      confirm: () => { saved = true; ok(o, { id: "grant-one", status: "accepted" }); },
    });
  };
  const page = mount("personal", { kind: "notifications" });
  await page.instance.onShow();
  assert.match(page.dom.textContent, /剩余 0 次/);
  await page.instance.subscribe(dailyTap);
  assert.deepEqual(notices, ["授权已保存，剩余次数暂未更新，请刷新"]);
  assert.doesNotMatch(page.dom.textContent, /剩余 0 次|重试保存日报授权/);
});

test("storage write failure still submits and a manual retry reuses the in-memory receipt", async (t) => {
  loggedIn();
  let prompts = 0;
  const writes = [];
  const notices = [];
  t.mock.method(global.wx, "showToast", ({ title }) => notices.push(title));
  const setStorage = global.wx.setStorageSync;
  t.mock.method(global.wx, "setStorageSync", (key, value) => {
    if (key === storedReceipts()) throw Error("storage full");
    setStorage(key, value);
  });
  global.wx.requestSubscribeMessage = (o) => { prompts++; o.success({ "template-one": "accept" }); };
  t.after(() => delete global.wx.requestSubscribeMessage);
  handler = (o) => notificationReplies(o, {
    confirm: () => {
      writes.push(o.data);
      if (writes.length === 1) o.fail({ errMsg: "timeout" });
      else ok(o, { id: "grant-one", status: "accepted" });
    },
  });
  const page = mount("personal", { kind: "notifications" });
  await page.instance.onShow();
  await page.instance.subscribe(dailyTap);
  assert.match(notices.at(-1), /微信已允许，保存授权失败/);
  assert.match(page.dom.textContent, /重试保存日报授权/);
  await page.instance.subscribe(dailyTap);
  assert.equal(prompts, 1);
  assert.equal(writes.length, 2);
  assert.deepEqual(writes[0], writes[1]);
  assert.doesNotMatch(page.dom.textContent, /重试保存日报授权/);
  assert.equal(store.has(storedReceipts()), false);
});

test("an accepted receipt is not restored for another account or another template", async (t) => {
  loggedIn();
  global.wx.requestSubscribeMessage = (o) => o.success({ "template-one": "accept" });
  t.after(() => delete global.wx.requestSubscribeMessage);
  handler = (o) => notificationReplies(o, { confirm: () => o.fail({ errMsg: "timeout" }) });
  const page = mount("personal", { kind: "notifications" });
  await page.instance.onShow();
  await page.instance.subscribe(dailyTap);
  assert.match(page.dom.textContent, /重试保存日报授权/);
  for (const opts of [{ member: "other-member" }, { template: "template-two" }]) {
    api.clearSession();
    loggedIn();
    handler = (o) => notificationReplies(o, opts);
    const reopened = mount("personal", { kind: "notifications" });
    await reopened.instance.onShow();
    assert.doesNotMatch(reopened.dom.textContent, /重试保存日报授权/);
  }
});

test("switching accounts during the native prompt keeps acceptance with the original account", async (t) => {
  loggedIn(notificationMember, "original");
  const notices = [];
  t.mock.method(global.wx, "showToast", ({ title }) => notices.push(title));
  let prompt;
  let prompts = 0;
  global.wx.requestSubscribeMessage = (options) => { prompts++; prompt = options; };
  t.after(() => delete global.wx.requestSubscribeMessage);
  const writes = [];
  handler = (o) => notificationReplies(o, {
    member: o.header.Cookie.endsWith("other") ? "other-member" : notificationMember,
    confirm: () => {
      writes.push([o.header.Cookie, o.data.receipt_id]);
      ok(o, { id: "grant-one", status: "accepted" });
    },
  });
  const original = mount("personal", { kind: "notifications" });
  await original.instance.onShow();
  const tapped = original.instance.subscribe(dailyTap);
  assert.ok(prompt);
  api.clearSession();
  loggedIn("other-member", "other");
  prompt.success({ "template-one": "accept" });
  await tapped;
  assert.deepEqual(writes, []);
  assert.match(notices.at(-1), /回到原账号/);
  const id = store.get(storedReceipts()).pending[0].receiptId;
  const other = mount("personal", { kind: "notifications" });
  await other.instance.onShow();
  assert.deepEqual(writes, []);
  assert.doesNotMatch(other.dom.textContent, /重试保存日报授权/);
  api.clearSession();
  loggedIn(notificationMember, "original");
  await original.instance.onShow();
  assert.equal(prompts, 1);
  assert.deepEqual(writes, [["intel_session=original", id]]);
  assert.deepEqual(store.get(storedReceipts()).pending, []);
});

test("auto-confirm uses legacy stored grant ID and keeps it on response loss", async (t) => {
  loggedIn();
  const legacyGrant = "1862201f-b03b-45ee-82d7-6dda80501b4e";
  store.set(storedReceipts(), { daily: { templateId: "template-one", grantId: legacyGrant } });
  global.wx.requestSubscribeMessage = () => assert.fail("should not prompt again");
  t.after(() => delete global.wx.requestSubscribeMessage);
  const writes = [];
  handler = (o) => notificationReplies(o, {
    confirm: () => {
      writes.push(o.data);
      const stored = store.get(storedReceipts());
      assert.equal(stored.version, 2);
      assert.equal(stored.pending[0].receiptId, legacyGrant);
      if (writes.length === 1) o.fail({ errMsg: "timeout" });
      else ok(o, { id: legacyGrant, status: "reserved" });
    },
  });
  const page = mount("personal", { kind: "notifications" });
  await page.instance.onShow();
  assert.match(page.dom.textContent, /重试保存日报授权/);
  await page.instance.subscribe(dailyTap);
  const confirmation = { kind: "daily", template_id: "template-one", receipt_id: legacyGrant, legacy_grant_id: legacyGrant };
  assert.deepEqual(writes, [confirmation, confirmation]);
  assert.doesNotMatch(page.dom.textContent, /重试保存日报授权/);
});

test("rapid taps share one native prompt; a later accept has a distinct receipt", async (t) => {
  loggedIn();
  const prompts = [];
  global.wx.requestSubscribeMessage = (options) => prompts.push(options);
  t.after(() => delete global.wx.requestSubscribeMessage);
  const writes = [];
  handler = (o) => notificationReplies(o, {
    confirm: () => { writes.push(o.data.receipt_id); ok(o, { id: `grant-${writes.length}`, status: "accepted" }); },
  });
  const page = mount("personal", { kind: "notifications" });
  await page.instance.onShow();
  const first = page.instance.subscribe(dailyTap);
  await page.instance.subscribe(dailyTap);
  assert.equal(prompts.length, 1);
  prompts[0].success({ "template-one": "accept" });
  await first;
  const next = page.instance.subscribe(dailyTap);
  assert.equal(prompts.length, 2);
  prompts[1].success({ "template-one": "accept" });
  await next;
  assert.equal(new Set(writes).size, 2);
  for (const id of writes) assert.match(id, receiptPattern);
});

test("confirming one restored receipt does not remove other accepted receipts", async () => {
  loggedIn();
  const receipts = [
    { kind: "daily", templateId: "template-one", receiptId: "1862201f-b03b-45ee-82d7-6dda80501b4e" },
    { kind: "daily", templateId: "template-one", receiptId: "1862201f-b03b-45ee-82d7-6dda80501b4f" },
  ];
  store.set(storedReceipts(), { version: 2, pending: receipts });
  const writes = [];
  handler = (o) => notificationReplies(o, {
    confirm: () => {
      writes.push(o.data.receipt_id);
      if (writes.length === 1) o.fail({ errMsg: "timeout" });
      else ok(o, { id: o.data.receipt_id, status: "accepted" });
    },
  });
  const page = mount("personal", { kind: "notifications" });
  await page.instance.onShow();
  assert.deepEqual(writes, receipts.map((receipt) => receipt.receiptId));
  assert.deepEqual(store.get(storedReceipts()).pending, receipts.slice(0, 1));
  assert.match(page.dom.textContent, /重试保存日报授权/);
});

test("a failed WeChat login explains why no binding was submitted", async (t) => {
  loggedIn();
  const requests = [];
  const notices = [];
  t.mock.method(global.wx, "showToast", ({ title }) => notices.push(title));
  global.wx.login = ({ fail }) => fail({ errMsg: "platform failure" });
  t.after(() => delete global.wx.login);
  handler = (o) => {
    requests.push(o.method);
    if (o.url.endsWith("/auth/session")) return ok(o, { member: { id: "member" } });
    ok(
      o,
      o.url.endsWith("/preferences")
        ? { daily: true, major: false, weekly: false }
        : { configured: true, bound: false, templates: {}, grants: {} },
    );
  };
  const page = mount("personal", { kind: "notifications" });
  await page.instance.onShow();
  await page.instance.bindWechat();
  assert.deepEqual(requests, ["GET", "GET", "GET"]);
  assert.deepEqual(notices, ["微信登录未完成，绑定请求尚未提交"]);
  assert.equal(page.data.hasContent, true);
  assert.equal(page.data.saving, false);
});

test("topic follow ignores duplicate taps and updates in place without reloading the list", async () => {
  loggedIn();
  const topic = {
    id: "field:时序",
    name: "时序分析",
    count: 2,
    followed: false,
  };
  let reads = 0,
    writes = 0,
    pending;
  handler = (o) => {
    if (o.method === "GET") {
      reads++;
      ok(o, { items: [topic], total: 1 });
    } else {
      writes++;
      pending = o;
    }
  };
  const page = mount("topics");
  await page.instance.onShow();
  page.setData({ scrollTop: 234 });
  const tap = { currentTarget: { dataset: { id: topic.id } } };
  const first = page.instance.follow(tap);
  await page.instance.follow(tap);
  assert.equal(writes, 1);
  assert.match(page.dom.textContent, /保存中/);
  ok(pending, { ...topic, followed: true });
  await first;
  assert.equal(page.data.topics[0].followed, true);
  assert.equal(page.data.followingId, "");
  assert.equal(page.data.scrollTop, 234);
  assert.equal(reads, 1);
  await page.instance.changeFacet({
    currentTarget: { dataset: { id: "field" } },
  });
  assert.equal(reads, 1);
});

test("failed follow leaves the list readable and permits retry", async () => {
  loggedIn();
  handler = (o) =>
    o.method === "GET"
      ? ok(o, {
          items: [{ id: "t", name: "数据平台", followed: false }],
          total: 1,
        })
      : o.success({ statusCode: 400, data: { detail: "关注未保存" } });
  const page = mount("topics");
  await page.instance.onShow();
  await page.instance.follow({ currentTarget: { dataset: { id: "t" } } });
  assert.equal(page.data.hasContent, true);
  assert.equal(page.data.topics[0].followed, false);
  assert.equal(page.data.followingId, "");
  assert.match(page.dom.textContent, /数据平台/);
});

test("search labels the submitted query while edits remain unsubmitted", async () => {
  loggedIn();
  handler = (o) => ok(o, { items: [], total: 0 });
  const page = mount("topics");
  page.setData({ q: "振动分析" });
  await page.instance.refresh();
  page.instance.input({ detail: { value: "时序分析" } });
  assert.match(page.dom.textContent, /“振动分析” · 0 篇文章/);
  assert.match(page.dom.textContent, /返回专题浏览/);
  await page.instance.clear();
  assert.equal(page.data.searchQuery, "");
});

test("article section anchors and collapsed references remain reachable beside persistent actions", async () => {
  loggedIn();
  const section = { lead: "判断", blocks: [] };
  const evidence = {
    id: "e",
    source_title: "完整论文",
    locator: "第3节",
    url: "https://example.org/paper",
    quote: "原文",
  };
  handler = (o) =>
    ok(
      o,
      o.method === "PUT"
        ? {}
        : {
            id: "a",
            version: 1,
            category: "timeseries",
            sources: [evidence],
            content: {
              title: "长文",
              category: "timeseries",
              reading: section,
              insight: section,
              summary: {},
              basis: "全文",
            },
          },
    );
  const page = mount("article", { id: "a" });
  await page.instance.onShow();
  assert.equal(page.querySelectorAll(".source-link").length, 0);
  assert.equal(page.querySelectorAll(".reading-actions").length, 1);
  page.instance.toggleSources();
  assert.equal(page.querySelectorAll(".source-link").length, 1);
  page.instance.sourceRow({ currentTarget: { dataset: { id: "e" } } });
  assert.equal(page.data.source.quote, "原文");
  const old = wx.pageScrollTo;
  let target;
  wx.pageScrollTo = (o) => {
    target = o;
  };
  try {
    page.instance.jumpSection({
      currentTarget: { dataset: { id: "insight" } },
    });
    assert.equal(target.selector, "#insight");
    page.instance.backToTop();
    assert.equal(target.scrollTop, 0);
  } finally {
    wx.pageScrollTo = old;
  }
});

test("empty personal pages offer topic browsing and keep content visible during refresh", async () => {
  loggedIn();
  handler = (o) => ok(o, { items: [], total: 0 });
  const page = mount("personal", { kind: "favorites" });
  await page.instance.onShow();
  assert.match(page.dom.textContent, /浏览专题文章/);
  page.instance.browseTopics();
  assert.equal(navigation, "/pages/topics/index");
  page.setData({ loading: true });
  assert.match(page.dom.textContent, /浏览专题文章/);
});


test("guests read today, search, topics and weekly without login and retain tab content", async () => {
  let calls = 0;
  handler = (o) => {
    calls++;
    assert.equal(o.header.Cookie, undefined);
    assert.equal(o.method, "GET");
    ok(o, o.url.includes("overview") ? {total: 0, unread: 0, categories: {}, favorites: 0, history: 0, follows: 0} : {items: [], total: 0});
  };
  for (const name of ["today", "topics", "weekly"]) {
    const c = mount(name);
    await c.instance.onShow();
    assert.equal(c.data.authRequired, false);
    assert.equal(c.data.hasContent, true);
    const count = calls;
    await c.instance.onShow();
    assert.equal(calls, count);
  }
  const topics = mount("topics");
  topics.setData({q: "时序"});
  await topics.instance.refresh();
  assert.equal(topics.data.searchQuery, "时序");
  assert.equal(topics.data.hasContent, true);
});

test("guest personal actions open login and preserve the reading screen", async () => {
  const c = mount("article", {id: "public"});
  const value = {id: "public", favorite: false, content: {title: "公开文章"}};
  c.setData({value, hasContent: true});
  await c.instance.favorite();
  assert.equal(navigation, "/pages/login/index");
  assert.equal(c.data.hasContent, true);
  assert.deepEqual(c.data.value, value);
  const t = mount("topic", {id: "field:phm"});
  t.setData({topic: {id: "field:phm", followed: false}, hasContent: true});
  await t.instance.follow();
  assert.equal(navigation, "/pages/login/index");
  assert.equal(t.data.hasContent, true);
});

test("today defaults to the current digest and all articles retain category selection", async (t) => {
  t.mock.method(Date, "now", () => Date.parse("2026-11-24T01:00:00Z"));
  const section = { lead: "摘要", blocks: [] };
  const entry = (id, category) => ({
    id, version: 1, sources: [],
    content: { title: id, category, source_date: "2026-11-17", summary: {}, reading: section, insight: section },
  });
  const articles = [entry("TPT", "phm"), entry("Seeq", "analytics")];
  const date = "2026-11-23T16:15:00Z";
  handler = (o) => {
    if (o.url.endsWith("/overview")) return ok(o, {total: 2, unread: 2});
    if (o.url.includes("/digests?")) return ok(o, {items: [{id: "d", window_start: date, window_end: date}]});
    if (o.url.endsWith("/digests/d")) return ok(o, {
      sources: [articles[1]], content: { themes: [{article_ids: ["Seeq"], reading: section, insight: section}] }
    });
    const items = o.url.includes("category=phm") ? [articles[0]] : articles;
    ok(o, {items, total: items.length});
  };
  const page = mount("today");
  await page.instance.onShow();
  assert.equal(page.data.mode, "daily");
  assert.equal(page.data.today, "2026-11-24");
  assert.match(page.dom.textContent, /今日摘要/);
  assert.match(page.dom.textContent, /全部文章/);
  assert.doesNotMatch(page.dom.textContent, /篇已发布|TPT/);
  assert.match(page.dom.textContent, /Seeq/);
  await page.instance.changeMode({ currentTarget: { dataset: { id: "latest" } } });
  assert.match(page.dom.textContent, /Seeq/);
  assert.match(page.dom.textContent, /TPT/);
  assert.match(page.dom.textContent, /时序分析/);
  await page.instance.changeCategory({currentTarget: {dataset: {id: "phm"}}});
  assert.match(page.dom.textContent, /TPT/);
  assert.doesNotMatch(page.dom.textContent, /Seeq/);
  page.instance.changeMode({currentTarget: {dataset: {id: "daily"}}});
  assert.match(page.dom.textContent, /Seeq/);
  assert.doesNotMatch(page.dom.textContent, /TPT/);
});

test("all articles render before daily detail arrives and the same-day digest survives a timeout", async (t) => {
  t.mock.method(Date, "now", () => Date.parse("2026-11-24T01:00:00Z"));
  const date = "2026-11-23T16:05:00Z";
  const section = {lead: "阶段摘要", blocks: []};
  const daily = {id: "daily", title: "已发布日报", window_start: date, window_end: date};
  let title = "原列表", delayed, delayDaily = false;
  handler = (request) => {
    if (request.url.endsWith("/overview")) return ok(request, {total: 1, unread: 1});
    if (request.url.includes("/digests?")) return ok(request, {items: [daily]});
    if (request.url.endsWith("/digests/daily")) {
      if (delayDaily) { delayed = request; return; }
      return ok(request, {content: {themes: []}, sources: []});
    }
    return ok(request, {total: 1, items: [{
      id: title, first_published_at: date,
      content: {title, source_date: "2026-11-13", category: "phm", summary: {}, reading: section, insight: section},
    }]});
  };
  const page = mount("today");
  await page.instance.onShow();
  await page.instance.changeMode({ currentTarget: { dataset: { id: "latest" } } });
  title = "刚发布的文章";
  delayDaily = true;
  const refresh = page.instance.onPullDownRefresh();
  await simulate.sleep(0);
  assert.match(page.dom.textContent, /刚发布的文章/);
  assert.match(page.dom.textContent, /应用发布：2026-11-24/);
  assert.match(page.dom.textContent, /原文日期：2026-11-13/);
  await page.instance.changeMode({currentTarget: {dataset: {id: "daily"}}});
  delayed.fail({errMsg: "request:fail timeout"});
  await refresh;
  assert.equal(page.data.mode, "daily");
  assert.match(page.dom.textContent, /请求超时/);
  assert.match(page.dom.textContent, /当前显示上次加载的内容/);
  assert.match(page.dom.textContent, /已发布日报/);
  await page.instance.changeMode({currentTarget: {dataset: {id: "latest"}}});
  assert.match(page.dom.textContent, /刚发布的文章/);
  assert.doesNotMatch(page.dom.textContent, /请求超时/);
});

test("daily remains readable when latest and overview fail, and switching to expired latest fetches new articles", async () => {
  const now = Date.now;
  let time = Date.parse("2026-11-24T00:50:00Z"), failure = true, title = "第一篇", listRequests = 0;
  const date = "2026-11-24T00:30:00Z";
  Date.now = () => time;
  try {
    handler = (request) => {
      if (request.url.includes("/digests?")) return ok(request, {items: [{id: "d", title: "日报可读", window_start: date, window_end: date}]});
      if (request.url.endsWith("/digests/d")) return ok(request, {sources: [], content: {themes: []}});
      if (request.url.endsWith("/overview")) {
        if (failure) return request.fail({errMsg: "request:fail timeout"});
        return ok(request, {total: 1, unread: 1});
      }
      listRequests++;
      if (failure) return request.success({statusCode: 503, data: {}});
      return ok(request, {total: 1, items: [{id: title, content: {title, category: "phm", summary: {}}}]});
    };
    const page = mount("today");
    const select = (id) => page.instance.changeMode({currentTarget: {dataset: {id}}});
    await page.instance.onShow();
    assert.match(page.dom.textContent, /日报可读/);
    assert.doesNotMatch(page.dom.textContent, /文章统计：请求超时/);
    await select("latest");
    assert.match(page.dom.textContent, /服务器暂时不可用/);
    assert.match(page.dom.textContent, /文章统计：请求超时/);
    assert.doesNotMatch(page.dom.textContent, /暂无已发布文章/);
    await select("daily");
    assert.match(page.dom.textContent, /日报可读/);
    failure = false;
    await select("latest");
    assert.match(page.dom.textContent, /第一篇/);
    const freshRequests = listRequests;
    await select("daily");
    await select("latest");
    assert.equal(listRequests, freshRequests);
    title = "第二篇";
    await select("daily");
    time += 5 * 60000 + 1;
    await select("latest");
    assert.equal(listRequests, freshRequests + 1);
    assert.match(page.dom.textContent, /第二篇/);
    assert.doesNotMatch(page.dom.textContent, /第一篇/);
  } finally {
    Date.now = now;
  }
});

test("a previous-day digest offers a button without downloading its detail or rendering its title", async (t) => {
  t.mock.method(Date, "now", () => Date.parse("2026-11-27T00:45:00Z"));
  const cutoff = "2026-11-26T15:59:59Z";
  const requests = [];
  handler = (o) => {
    requests.push(o.url);
    if (o.url.includes("/digests?")) {
      return ok(o, { items: [{ id: "previous", title: "旧日报正文", window_end: cutoff }] });
    }
    return ok(o, o.url.endsWith("/overview") ? { total: 0 } : { items: [], total: 0 });
  };
  const page = mount("today");
  await page.instance.onShow();
  assert.match(page.dom.textContent, /今日暂无摘要/);
  assert.match(page.dom.textContent, /最近一期：2026-11-26/);
  assert.doesNotMatch(page.dom.textContent, /旧日报正文/);
  assert.equal(requests.some((url) => url.endsWith("/digests/previous")), false);
  const customEvent = global.CustomEvent;
  global.CustomEvent = dom.window.CustomEvent;
  t.after(() => { global.CustomEvent = customEvent; });
  page.querySelector(".empty-action").dispatchEvent("tap");
  await simulate.sleep(0);
  assert.equal(navigation, "/pages/report/index?id=previous");
});

for (const [scenario, dates] of [
  ["old originals", ["2026-11-18", "2026-11-13"]],
  ["one old original", ["2026-11-26", "2026-11-13"]],
  ["missing original date", ["2026-11-27", null]],
  ["invalid original date", ["2026-11-27", "2026-11-32"]],
  ["future original", ["2026-11-27", "2026-11-28"]],
])
  test(`today keeps a digest with ${scenario} out of the default preview`, async (t) => {
    t.mock.method(Date, "now", () => Date.parse("2026-11-27T03:00:00Z"));
    const cutoff = "2026-11-27T02:27:00Z";
    const section = { lead: "旧内容", blocks: [] };
    const sources = dates.map((source_date, index) => ({
      id: `source-${index}`,
      content: { title: `旧稿${index}`, category: "phm", source_date },
    }));
    handler = (o) => {
      if (o.url.includes("/digests?")) {
        return ok(o, { items: [{ id: "interim", title: "今天发布的阶段摘要", window_end: cutoff }] });
      }
      if (o.url.endsWith("/digests/interim")) {
        return ok(o, {
          sources,
          content: { themes: [{ article_ids: sources.map(({ id }) => id), reading: section, insight: section }] },
        });
      }
      return ok(o, o.url.endsWith("/overview") ? { total: 0 } : { items: [], total: 0 });
    };
    const page = mount("today");
    await page.instance.onShow();
    assert.match(page.dom.textContent, /今日暂无符合时效的摘要/);
    assert.match(page.dom.textContent, /查看最近一期/);
    assert.doesNotMatch(page.dom.textContent, /今天发布的阶段摘要|旧稿0/);
    assert.equal(page.data.recentDaily.id, "interim");
  });

for (const offline of [false, true])
  test(`Beijing midnight clears yesterday's preview even within cache time (${offline ? "offline" : "online"})`, async (t) => {
    const cutoff = "2026-11-26T15:59:00Z";
    let now = Date.parse("2026-11-26T15:59:30Z");
    let listings = 0, details = 0;
    t.mock.method(Date, "now", () => now);
    handler = (o) => {
      if (o.url.includes("/digests?")) {
        listings++;
        if (offline && listings === 2) return o.fail({ errMsg: "request:fail timeout" });
        return ok(o, { items: [{ id: "prior", title: "跨日前的摘要", window_start: cutoff, window_end: cutoff }] });
      }
      if (o.url.endsWith("/digests/prior")) {
        details++;
        return ok(o, { sources: [], content: { themes: [] } });
      }
      return ok(o, o.url.endsWith("/overview") ? { total: 0 } : { items: [], total: 0 });
    };
    const page = mount("today");
    await page.instance.onShow();
    assert.equal(page.data.today, "2026-11-26");
    assert.match(page.dom.textContent, /跨日前的摘要/);
    now += 31 * 1000;
    await page.instance.onShow();
    assert.equal(page.data.today, "2026-11-27");
    assert.deepEqual([listings, details], [2, 1]);
    assert.doesNotMatch(page.dom.textContent, /跨日前的摘要/);
    assert.match(page.dom.textContent, offline ? /请求超时/ : /今日暂无摘要/);
    if (offline) assert.doesNotMatch(page.dom.textContent, /今日暂无摘要/);
  });

test("versioned article figures share a same-origin request, credit the source and survive image failure", async () => {
  const {readPhoto} = require("../dist/lib/source-photo");
  const path = "/api/reader/articles/a/images/rev1/plot.png";
  const source_url = "https://example.org/paper#figure1";
  const photo = {url: path, source_url, caption: "振动频谱", attribution: "论文作者", license: "https://creativecommons.org/licenses/by/4.0/"};
  const section = {lead: "研究结果", blocks: []};
  const data = {
    id: "a", version: 1, images: [photo], image_references: [{caption: "数据流程", source_url}],
    content: {title: "频谱对照", category: "phm", summary: {}, reading: section, insight: section},
    sources: [],
  };
  const requests = [];
  let bytesRequest;
  handler = (o) => {
    requests.push(o);
    if (o.responseType === "arraybuffer") bytesRequest = o;
    else ok(o, data);
  };
  const previous = {create: wx.createBufferURL, revoke: wx.revokeBufferURL};
  let revoked;
  wx.createBufferURL = () => "wxblob://test-image";
  wx.revokeBufferURL = (src) => { revoked = src; };
  try {
    const page = mount("article", {id: "a"});
    await page.instance.onShow();
    await simulate.sleep(5);
    const pending = readPhoto(path);
    assert.ok(bytesRequest);
    assert.equal(bytesRequest.url, "http://127.0.0.1:8769" + path);
    assert.equal(bytesRequest.header, undefined);
    const bytes = new Uint8Array([1,2,3]).buffer;
    ok(bytesRequest, bytes);
    assert.equal(await pending, bytes);
    assert.equal(await readPhoto(path), bytes);
    assert.equal(requests.filter((r) => r.responseType === "arraybuffer").length, 1);
    await simulate.sleep(5);
    const image = page.querySelector(".source-photo");
    assert.equal(image.data.src, "wxblob://test-image");
    assert.match(page.dom.textContent, /振动频谱/);
    assert.match(page.dom.textContent, /论文作者/);
    assert.match(page.dom.textContent, /CC BY 4.0/);
    assert.doesNotMatch(page.dom.textContent, /creativecommons.org/);
    assert.equal(image.data.licenseUrl, photo.license);
    image.instance.copyImageSource({currentTarget: {dataset: {url: image.data.licenseUrl}}});
    assert.equal(navigation, photo.license);
    assert.match(page.dom.textContent, /数据流程/);
    image.instance.copyImageSource({currentTarget: {dataset: {url: source_url}}});
    assert.equal(navigation, source_url);
    image.instance.imageError({currentTarget: {dataset: {src: image.data.src}}});
    assert.equal(revoked, "wxblob://test-image");
    assert.equal(image.querySelectorAll(".photo").length, 0);
    assert.match(page.dom.textContent, /研究结果/);
    const before = requests.length;
    for (const invalid of ["https://other.org/image.png", "/api/reader/articles/a/images/v/../evil.png"]) {
      await assert.rejects(readPhoto(invalid), /无效图片地址/);
    }
    assert.equal(requests.length, before);
  } finally {
    wx.createBufferURL = previous.create;
    wx.revokeBufferURL = previous.revoke;
  }
});

test("article thumbnails load near the viewport and release image memory off screen", async () => {
  const photo = {
    url: "/api/reader/articles/b/images/v1/diagram.jpg",
    caption: "研究流程", source_url: "https://example.org/paper",
  };
  const old = {observer: wx.createIntersectionObserver, create: wx.createBufferURL, revoke: wx.revokeBufferURL};
  let onIntersect, requestCount = 0, urlCount = 0;
  const revoked = [];
  wx.createIntersectionObserver = () => ({
    relativeToViewport() { return this; },
    observe(selector, callback) { onIntersect = callback; },
    disconnect() {},
  });
  wx.createBufferURL = () => "wxblob://thumb-" + (++urlCount);
  wx.revokeBufferURL = (url) => revoked.push(url);
  handler = (o) => {
    requestCount++;
    ok(o, new Uint8Array([10]).buffer);
  };
  const component = simulate.render(simulate.load(root + "/components/source-photo/index", {rootPath: root}), {photo, compact: true});
  try {
    component.attach(document.body);
    await simulate.sleep(5);
    assert.equal(requestCount, 0);
    onIntersect({intersectionRatio: 1});
    await simulate.sleep(5);
    assert.equal(component.data.src, "wxblob://thumb-1");
    onIntersect({intersectionRatio: 0});
    assert.equal(component.data.src, "");
    assert.deepEqual(revoked, ["wxblob://thumb-1"]);
    onIntersect({intersectionRatio: 1});
    await simulate.sleep(5);
    assert.equal(component.data.src, "wxblob://thumb-2");
    assert.equal(requestCount, 1);
  } finally {
    component.detach();
    wx.createIntersectionObserver = old.observer;
    wx.createBufferURL = old.create;
    wx.revokeBufferURL = old.revoke;
  }
});

test("a report article opens with the figure belonging to its frozen source", async () => {
  const section = {lead: "结论", blocks: []};
  const content = {title: "日报引用版本", category: "analytics", summary: {}, reading: section, insight: section};
  const image = (doc) => ({
    url: "/api/reader/articles/report-a/images/" + doc + "/chart.png",
    caption: doc, attribution: "发布机构", source_url: "https://example.org/" + doc,
  });
  const frozen = {id: "report-a", version: 1, sources: [], images: [image("included")], content};
  const current = {...frozen, version: 2, images: [image("updated")]};
  const seen = [];
  handler = (o) => {
    if (o.responseType === "arraybuffer") {
      seen.push(o.url);
      return o.fail({});
    }
    ok(o, o.url.includes("/digests/") ? {sources: [frozen]} : current);
  };
  const page = mount("article", {id: "report-a", report: "daily"});
  await page.instance.onShow();
  await simulate.sleep(5);
  assert.deepEqual(page.data.value.images, frozen.images);
  assert.deepEqual(seen, ["http://127.0.0.1:8769" + frozen.images[0].url]);
  assert.match(page.dom.textContent, /复制原图出处/);
  assert.doesNotMatch(page.dom.textContent, /updated/);
  frozen.images = [];
  const fresh = mount("article", {id: "report-a", report: "later-digest"});
  await fresh.instance.onShow();
  await simulate.sleep(5);
  assert.equal(fresh.querySelectorAll(".source-photo").length, 0);
});

test("cards show the supplied article diagram when a source image is absent or unavailable", async (t) => {
  const original = wx.createIntersectionObserver;
  wx.createIntersectionObserver = () => ({
    relativeToViewport() { return this; },
    observe(selector, callback) { callback({intersectionRatio: 1}); },
    disconnect() {},
  });
  t.after(() => { wx.createIntersectionObserver = original; });
  const component = simulate.load(root + "/components/article-card/index", {rootPath: root});
  const entry = {
    id: "preview-a", content: {title: "工业分析方法", summary: {}},
    diagram_preview: {from: "异常测点", label: "定位", to: "设备"},
  };
  const card = simulate.render(component, {article: entry});
  card.attach(document.body);
  mounted.push(card);
  assert.match(card.dom.textContent, /文章图解/);
  assert.match(card.dom.textContent, /异常测点\s*定位\s*设备/);
  const photo = {url: "/api/reader/articles/preview-a/images/version/illustration.jpg", caption: "截图"};
  let pending;
  handler = (o) => { pending = o; };
  card.setData({article: {...entry, images: [photo]}});
  await simulate.sleep(5);
  assert.equal(card.querySelectorAll(".diagram-preview").length, 0);
  pending.fail({});
  await simulate.sleep(5);
  assert.equal(card.data.failedImageUrl, photo.url);
  assert.match(card.dom.textContent, /文章图解/);
  card.setData({article: {...entry, diagram_preview: null}});
  assert.doesNotMatch(card.dom.textContent, /文章图解/);
  assert.match(card.dom.textContent, /工业分析方法/);
});

test("source figure opens only on tap, offers origin QR fallback and keeps SVG as a native image", async (t) => {
  const source_url = "https://example.org/paper#fig-4";
  const preview_url = "https://media.example.org/results/plot.png";
  const source_qr_url = "/api/reader/articles/a/figure-links/doc/0123456789abcdef0123/qr.png";
  const figure = { caption: "图 4", source_url, preview_kind: "raster", preview_url, source_qr_url };
  const before = wx.previewImage;
  const opened = [];
  wx.previewImage = (o) => opened.push(o);
  t.after(() => { wx.previewImage = before; });
  const id = simulate.load(root + "/components/figure-reference/index", {rootPath: root});
  const ref = simulate.render(id, {figure});
  ref.attach(document.body);
  t.after(() => ref.detach());
  assert.equal(opened.length, 0);
  assert.equal(ref.querySelectorAll("image").length, 0);
  assert.match(ref.dom.textContent, /查看原图/);
  ref.instance.viewFigure();
  assert.deepEqual(opened[0].urls, [preview_url]);
  assert.equal(opened[0].current, preview_url);
  opened[0].fail({});
  assert.match(ref.dom.textContent, /原站图片暂时无法打开/);
  ref.instance.viewQr();
  assert.match(ref.dom.textContent, /从相册打开原文/);
  assert.ok(ref.querySelector(".qr"));
  assert.equal(ref.data.qr, "http://127.0.0.1:8769" + source_qr_url);
  assert.equal(opened.length, 1);
  ref.instance.qrError({currentTarget: {dataset: {src: ref.data.qr}}});
  assert.match(ref.dom.textContent, /二维码暂时无法加载/);
  assert.match(ref.dom.textContent, /复制原图出处/);
  const svg = "https://arxiv.org/html/1234/example.svg";
  ref.setData({figure: {...figure, preview_url: svg, preview_kind: "svg"}});
  assert.equal(ref.querySelectorAll(".art").length, 0);
  ref.instance.viewFigure();
  assert.ok(ref.querySelector(".art"));
  assert.equal(ref.data.preview, svg);
  assert.equal(opened.length, 1);
  ref.instance.svgError({currentTarget: {dataset: {src: svg}}});
  assert.match(ref.dom.textContent, /原站图片暂时无法打开/);
  ref.setData({figure: {...figure, preview_url: null}});
  assert.doesNotMatch(ref.dom.textContent, /查看原图/);
  assert.match(ref.dom.textContent, /原文二维码/);
});

test("published image full-screen preview uses the application's checked image path", (t) => {
  const { previewCachedPhoto, qrImageUrl } = require("../dist/lib/source-photo");
  const before = wx.previewImage;
  const visits = [];
  wx.previewImage = (options) => visits.push(options.current);
  t.after(() => { wx.previewImage = before; });
  const path = "/api/reader/articles/a/images/v/plot.jpg";
  previewCachedPhoto(path);
  previewCachedPhoto("https://othersite.example.org/unsafe");
  assert.deepEqual(visits, ["http://127.0.0.1:8769" + path]);
  assert.equal(qrImageUrl("https://othersite.example.org/qr.png"), "");
  assert.equal(qrImageUrl("/api/reader/articles/foo/figure-links/d/abc/qr.png"), "");
});
