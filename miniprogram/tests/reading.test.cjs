const { test } = require("node:test");
const assert = require("node:assert/strict");
const { API, api, article, list, loggedIn, mount, offline, ok, open, overview, render, routes, section, settle, status, t, tap, text } = require("./helper.cjs");
const view = require("../dist/lib/view");

const WEEKLY = {
  id: "w", title: "周报标题", first_theme: "数据底座", theme_count: 3, article_count: 8,
  window_start: "2026-11-20T09:00:00Z", window_end: "2026-11-27T09:00:00Z", first_published_at: "2026-11-27T10:00:00Z",
};
/** 今日和发现页的三个请求。 */
const home = (items, { total, weeklies = [], ...rest } = {}) =>
  routes({ "/reader/articles": list(items, total), "/digests?": list(weeklies), "/overview": { ...overview, ...rest } });
function clock(test_, iso) {
  test_.mock.method(Date, "now", () => Date.parse(iso));
}

test("日期按北京时间显示；原文日期不换算；往年日期带年份", (test_) => {
  clock(test_, "2026-12-23T02:00:00Z");
  assert.equal(view.beijingDay("2026-11-03T18:00:00Z"), "2026-11-04");
  assert.equal(view.dayText("2026-11-03"), "11月3日");
  assert.equal(view.dayText("2025-12-30"), "2025年12月30日");
  assert.equal(view.dayText(null), "日期未知");
  assert.equal(view.weekday("2026-12-23"), "周三");
});

test("今日按发布日期分组，周报排在发布当天", async (test_) => {
  clock(test_, "2026-11-28T02:00:00Z");
  home([
    article("a", { first_published_at: "2026-11-28T00:00:00Z" }),
    article("b", { first_published_at: "2026-11-27T01:00:00Z" }),
  ], { weeklies: [WEEKLY], next_daily_at: "2026-11-30T00:30:00Z" });
  const page = await open("today");
  assert.match(text(page), /11月28日 周六.*今天 1 篇.*下一期日报.*11月30日 08:30.*标题a.*11月27日 周五.*周报.*数据底座 等 3 个主题.*标题b/);
  assert.match(text(page), /故障诊断 ?机构 · 11月1日/);
});

test("当天没有文章时接着显示以前的文章；日报时间已过则不显示", async (test_) => {
  clock(test_, "2026-11-28T02:00:00Z");
  home([article("a")], { next_daily_at: "2026-11-28T00:30:00Z" });
  const page = await open("today");
  assert.match(text(page), /今天还没有新文章.*下一期日报 ?订阅.*11月3日 周二.*标题a/);
});

test("周报和日程读取失败不影响今日文章", async () => {
  routes({ "/reader/articles": list([article("a")]), "/digests?": offline, "/overview": (o) => status(o, 503, "") });
  const page = await open("today");
  assert.equal(page.data.error, "");
  assert.match(text(page), /标题a/);
});

test("过了北京时间零点，返回今日页会重新读取", async (test_) => {
  let at = "2026-11-28T15:59:00Z";
  test_.mock.method(Date, "now", () => Date.parse(at));
  home([article("a", { first_published_at: "2026-11-28T00:00:00Z" })]);
  const page = await open("today");
  assert.match(text(page), /今天 1 篇/);
  const before = t.requests.length;
  at = "2026-11-28T16:01:00Z";
  t.reply = offline;
  await page.instance.onShow();
  assert.ok(t.requests.length > before);
  assert.match(text(page), /11月29日 周日.*更新失败.*今天还没有新文章.*标题a/);
});

test("游客可以读今日、发现、方向、周报和搜索，不需要登录", async () => {
  home([article("a")], { total: 1, weeklies: [WEEKLY], categories: { platform: 2, analytics: 3, phm: 1 } });
  const discover = await open("discover");
  assert.match(text(discover), /工业智能体 ?0 篇 ?工业软件与平台 ?5 篇 ?时序与故障诊断 ?1 篇/);
  assert.match(text(discover), /全部 1 期.*11月20日至11月27日 · 8 篇.*全部文章 ?1 篇.*标题a/);
  const direction = await open("list", { kind: "direction", id: "software" });
  assert.equal(t.title, "工业软件与平台");
  assert.match(t.requests.at(-1).url, /direction=software/);
  assert.match(text(direction), /1 篇.*标题a/);
  assert.match(text(await open("list", { kind: "weekly" })), /数据底座 等 3 个主题/);
  assert.equal(t.opened, "");
});

test("列表没有内容时说明是哪一类", async () => {
  loggedIn();
  t.reply = (o) => ok(o, list([]));
  for (const [q, empty] of [
    [{ kind: "direction", id: "cases" }, "这个方向还没有文章"],
    [{ kind: "weekly" }, "还没有发布周报"],
    [{ kind: "favorites" }, "还没有收藏文章"],
    [{ kind: "history" }, "还没有阅读记录"],
  ])
    assert.match(text(await open("list", q)), new RegExp(empty));
});

test("读过的文章标题变浅；阅读记录里不区分", async () => {
  loggedIn();
  t.reply = (o) => ok(o, list([article("a", { read_at: "2026-11-04T00:00:00Z" })]));
  const page = await open("list", { kind: "direction", id: "timeseries" });
  assert.equal(page.data.items[0].read, true);
  assert.equal((await open("list", { kind: "history" })).data.items[0].read, false);
});

test("加载更多接在后面；返回时重新读取已加载的全部条数并保持位置", async (test_) => {
  const all = Array.from({ length: 145 }, (_, i) => article(String(i)));
  t.reply = (o) => {
    const q = new URL(o.url).searchParams;
    const from = Number(q.get("offset"));
    ok(o, list(all.slice(from, from + Number(q.get("limit"))), 145));
  };
  const page = await open("list", { kind: "direction", id: "agent" });
  assert.equal(page.data.items.length, 20);
  await page.instance.loadMore();
  assert.deepEqual(page.data.items.map((a) => a.id), all.slice(0, 40).map((a) => a.id));
  page.instance.onPageScroll({ scrollTop: 420 });
  const now = Date.now();
  test_.mock.method(Date, "now", () => now + 6 * 60000);
  await page.instance.onShow();
  assert.equal(page.data.items.length, 40);
  assert.equal(t.scrollTop, 420);
  assert.equal((await api.refreshList("/reader/articles", 125)).items.length, 125);
});

test("五分钟内返回页面不重新请求，下拉刷新会重新请求", async () => {
  t.reply = (o) => ok(o, list([]));
  const page = await open("list", { kind: "weekly" });
  await page.instance.onShow();
  assert.equal(t.requests.length, 1);
  await page.instance.onPullDownRefresh();
  assert.equal(t.requests.length, 2);
});

test("刷新时和刷新失败后都保留已有内容，重试成功后替换", async () => {
  t.reply = (o) => ok(o, list([article("a")]));
  const page = await open("list", { kind: "direction", id: "agent" });
  let pending;
  t.reply = (o) => (pending = o);
  const refresh = page.instance.onPullDownRefresh();
  await settle();
  assert.match(text(page), /标题a/);
  status(pending, 503, "internal secret");
  await refresh;
  assert.match(text(page), /更新失败，当前是上次加载的内容.*服务器暂时不可用.*标题a/);
  assert.doesNotMatch(text(page), /internal secret/);
  t.reply = (o) => ok(o, list([article("b")]));
  await page.instance.retry();
  assert.match(text(page), /标题b/);
  assert.doesNotMatch(text(page), /更新失败|标题a/);
});

test("登录失效或换账号后，断网时也不显示之前的个人内容", async () => {
  loggedIn();
  t.reply = (o) => ok(o, list([article("a")]));
  const page = await open("list", { kind: "favorites" });
  t.reply = (o) => status(o, 401, "请重新登录");
  await page.instance.onPullDownRefresh();
  assert.equal(page.data.authRequired, true);
  assert.doesNotMatch(text(page), /标题a/);
  loggedIn();
  t.reply = (o) => ok(o, list([article("b")]));
  await page.instance.onShow();
  assert.match(text(page), /标题b/);
  api.clearSession();
  loggedIn("other");
  t.reply = offline;
  await page.instance.onShow();
  assert.equal(page.data.hasContent, false);
  assert.doesNotMatch(text(page), /标题b/);
});

test("搜索只显示最近一次关键词的结果；断网时不留旧结果", async () => {
  routes({ "/reader/topics": list([{ name: "Litmus", facet: "org", count: 6 }, { name: "时序", facet: "field", count: 9 }]) });
  const page = mount("search");
  await settle();
  assert.deepEqual(page.data.names, ["Litmus"]);
  const queue = [];
  t.reply = (o) => queue.push(o);
  page.setData({ q: "first" });
  const first = page.instance.submit();
  page.setData({ q: "second" });
  const second = page.instance.submit();
  await settle();
  ok(queue.find((o) => o.url.includes("q=second")), list([article("b")]));
  await second;
  ok(queue.find((o) => o.url.includes("q=first")), list([article("a")], 99));
  await first;
  assert.deepEqual([page.data.total, page.data.items[0].id], [1, "b"]);
  t.reply = offline;
  await page.instance.pick(tap({ name: "Litmus" }));
  assert.match(text(page), /网络连接失败/);
  assert.doesNotMatch(text(page), /标题b/);
  t.reply = (o) => ok(o, list([]));
  await page.instance.retry();
  assert.match(text(page), /没有找到“Litmus”/);
});

const SOURCE = {
  id: "e1", source_title: "官方原文", url: "https://example.org/original", source_date: "2026-11-01",
  locator: "正文第 2 块", quote: "证据原文", conditions: "限定工况",
};
const block = (text_, ids = [], rest = {}) => ({ type: "paragraph", text: text_, items: [], headers: [], rows: [], evidence_ids: ids, ...rest });

test("正文先显示第一段，展开后显示全部；出处统一编号，点开显示原文", async () => {
  const other = { ...SOURCE, id: "e2", quote: "另一段原文", locator: "3.2 Results · S3.p1" };
  const value = article("a", {
    sources: [SOURCE, other],
    content: {
      reading: section("要点一", [
        block("第一段", ["e2"]),
        block("", ["e1", "e2", "missing"], { type: "table", headers: ["方法", "条件"], rows: [["A", "设备一"]] }),
      ]),
      insight: section("要点二", [block("分析段", ["e1"])]),
    },
  });
  t.reply = (o) => ok(o, value);
  const page = await open("article", { id: "a" });
  assert.match(text(page), /标题a.*讲了什么.*价值和前提.*资料性质：论文全文.*具体内容 ?要点一 ?第一段 \[1\] ?展开其余 1 段.*价值分析.*分析段 \[2\]/);
  assert.doesNotMatch(text(page), /设备一/);
  page.instance.showSource({ detail: { id: "e1", no: 2 } });
  assert.match(text(page), /原文依据 \[2\].*证据原文.*适用条件：限定工况.*官方原文 · 11月1日/);
  page.instance.showSource({ detail: { id: "e2", no: 1 } });
  assert.match(text(page), /官方原文 · 3\.2 Results · 11月1日/);
  page.instance.closeSheet();
  assert.doesNotMatch(text(page), /原文依据/);
  page.instance.copyLink();
  assert.equal(t.copied, SOURCE.url);
});

test("展开后显示表格，并把点击的出处交给页面", () => {
  const [first, table] = view.article(article("a", {
    sources: [SOURCE],
    content: { reading: section("", [block("第一段", ["e1"]), block("", [], { type: "table", headers: ["方法"], rows: [["设备一"]] })]) },
  })).parts[0].blocks;
  const c = render("components/content-blocks", { blocks: [first, table] });
  assert.doesNotMatch(text(c), /设备一/);
  c.instance.toggle();
  assert.match(text(c), /第一段 \[1\].*方法.*设备一.*收起/);
  let cited;
  c.addEventListener("cite", (e) => (cited = e.detail));
  c.instance.cite(tap({ id: "e1", no: 1 }));
  assert.deepEqual(cited, { id: "e1", no: 1 });
});

test("登录后打开文章会记录已读；收藏失败时状态不变", async () => {
  loggedIn();
  t.reply = (o) => ok(o, o.method === "PUT" ? { favorite: true } : article("a", { favorite: false }));
  const page = await open("article", { id: "a" });
  assert.deepEqual(t.requests.at(-1).data, { read: true });
  t.reply = offline;
  await page.instance.favorite();
  assert.match(text(page), / ?收藏 ?分享/);
  assert.match(t.toasts.at(-1), /网络连接失败/);
  t.reply = (o) => ok(o, { favorite: true });
  await page.instance.favorite();
  assert.match(text(page), /已收藏/);
});

test("游客点收藏时打开登录页，当前文章保留，不记录已读", async () => {
  t.reply = (o) => ok(o, article("a"));
  const page = await open("article", { id: "a" });
  await page.instance.favorite();
  assert.equal(t.opened, "/pages/login/index");
  assert.equal(t.requests.length, 1);
  assert.match(text(page), /标题a/);
});

test("断网时保留已打开的文章；文章撤回后清除并提供返回入口", async () => {
  t.reply = (o) => ok(o, article("a"));
  const page = await open("article", { id: "a" });
  t.reply = offline;
  await page.instance.onPullDownRefresh();
  assert.match(text(page), /更新失败.*标题a/);
  t.reply = (o) => status(o, 404, "文章不存在或已撤回");
  await page.instance.retry();
  assert.equal(page.data.value, null);
  assert.match(text(page), /文章不存在或已撤回 ?返回今日/);
  assert.doesNotMatch(text(page), /标题a/);
});

const report = (kind, rest) => ({
  id: "r", kind, window_start: "2026-11-20T09:00:00Z", window_end: "2026-11-27T09:00:00Z",
  content: { title: "汇总", themes: [{ title: "主题甲", article_ids: ["a", "gone"], reading: section("主题要点", [block("解读段", ["x"])]), insight: section("主题价值") }] },
  sources: [article("a", { content: { title: "收录时的标题" } })],
  ...rest,
});

test("周报每个主题先列要点，文章按本期收录的版本打开", async () => {
  routes({ "/digests/": report("weekly"), "/overview": overview, "/reader/articles/": article("a", { content: { title: "更新后的标题" } }) });
  const page = await open("report", { id: "r" });
  assert.equal(t.title, "周报");
  assert.match(text(page), /11月20日至11月27日 ?1 个主题 · 1 篇文章 ?主题甲 ?讲了什么 ?主题要点.*主题价值 ?展开解读 ?收录时的标题/);
  assert.doesNotMatch(text(page), /解读段|订阅/);
  page.instance.openArticle(tap({ id: "a", reportId: "r" }));
  assert.equal(t.opened, "/pages/article/index?id=a&report=r");
  const opened = await open("article", { id: "a", report: "r" });
  assert.match(text(opened), /收录时的标题/);
  assert.equal(page.instance.onShareAppMessage().path, "/pages/report/index?id=r");
  assert.equal(opened.instance.onShareAppMessage().path, "/pages/article/index?id=a&report=r");
});

test("日报列出文章和下一期订阅；日程读取失败时仍可阅读", async () => {
  routes({ "/digests/": report("daily"), "/overview": offline });
  const page = await open("report", { id: "r" });
  assert.equal(t.title, "日报");
  assert.match(text(page), /11月27日 日报 ?1 篇 ?下一期日报 ?订阅.*收录时的标题.*更早的文章/);
  assert.match(page.instance.onShareAppMessage().title, /11月27日 工业情报日报/);
});
