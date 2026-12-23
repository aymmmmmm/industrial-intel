/** 用例公共工具：模拟微信接口和网络响应，页面用实际构建结果渲染。 */
const { beforeEach, afterEach } = require("node:test");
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
const API = "http://127.0.0.1:8769/api";
const store = new Map();
/** 每个用例开始前重置；reply 处理网络请求，opened 是最近一次跳转，copied 是复制内容。 */
const t = {};
const goto = (o) => {
  t.opened = o.url;
};
global.wx = {
  getStorageSync: (k) => store.get(k) ?? "",
  setStorageSync: (k, v) => store.set(k, v),
  removeStorageSync: (k) => store.delete(k),
  request: (o) => {
    t.requests.push(o);
    t.reply(o);
  },
  navigateTo: goto,
  redirectTo: goto,
  switchTab: goto,
  navigateBack: () => goto({ url: "back" }),
  showToast: ({ title }) => t.toasts.push(title),
  stopPullDownRefresh() {},
  nextTick: (f) => f(),
  pageScrollTo: ({ scrollTop }) => {
    t.scrollTop = scrollTop;
  },
  setNavigationBarTitle: ({ title }) => {
    t.title = title;
  },
  setClipboardData: ({ data }) => {
    t.copied = data;
  },
};
const simulate = require("miniprogram-simulate");
const api = require("../dist/lib/api");
const root = path.resolve(__dirname, "../dist");
const mounted = [];

function render(file, props) {
  const c = simulate.render(simulate.load(`${root}/${file}/index`, { rootPath: root }), props);
  c.attach(document.body);
  mounted.push(c);
  return c;
}
function mount(name, q = {}) {
  const page = render("pages/" + name);
  page.instance.onLoad?.(q);
  return page;
}
/** 渲染页面并等待首次加载完成。 */
async function open(name, q) {
  const page = mount(name, q);
  await page.instance.onShow();
  await settle();
  return page;
}
const settle = () => simulate.sleep(5);
const text = (c) => c.dom.textContent.replace(/\s+/g, " ");
const tap = (dataset) => ({ currentTarget: { dataset } });
const ok = (o, data, cookies = []) => o.success({ statusCode: 200, data, header: {}, cookies });
const status = (o, statusCode, detail) => o.success({ statusCode, data: { detail }, header: {} });
const offline = (o) => o.fail({ errMsg: "request:fail" });
function loggedIn(member = "member", { cookie = "test", ...rest } = {}) {
  store.set("intel-session:" + API, {
    cookie: "intel_session=" + cookie,
    csrf: "csrf",
    member: { id: member },
    ...rest,
  });
}
/** 按地址片段给出响应；先匹配的优先，值可以是数据或处理函数。 */
function routes(table) {
  t.reply = (o) => {
    const found = Object.entries(table).find(([part]) => o.url.includes(part));
    if (!found) throw Error("没有准备这个请求的响应：" + o.url);
    if (typeof found[1] === "function") found[1](o);
    else ok(o, found[1]);
  };
}
const section = (lead = "要点", blocks = []) => ({ lead, blocks });
function article(id, { content, ...rest } = {}) {
  return {
    id,
    first_published_at: "2026-11-03T01:00:00Z",
    sources: [],
    ...rest,
    content: {
      title: "标题" + id,
      category: "phm",
      publisher: "机构",
      source_date: "2026-11-01",
      basis: "论文全文",
      summary: { reading: "讲了什么" + id, insight: "价值" + id },
      reading: section(),
      insight: section(),
      ...content,
    },
  };
}
const list = (items, total = items.length) => ({ items, total });
const overview = { total: 0, favorites: 0, history: 0, categories: {}, next_daily_at: null };

beforeEach(() => {
  api.clearSession();
  store.clear();
  global.getCurrentPages = () => [{}];
  Object.assign(t, { requests: [], toasts: [], opened: "", copied: "", title: "", scrollTop: null });
  t.reply = (o) => {
    throw Error("不应发出请求：" + o.url);
  };
});
afterEach(() => {
  for (const c of mounted.splice(0)) c.detach();
});

module.exports = {
  API, api, article, list, loggedIn, mount, offline, ok, open, overview, render,
  routes, section, settle, simulate, status, store, t, tap, text,
};
