import { layoutDiagram } from "./diagram";
import {
  ApiError,
  hasSession,
  needsPasswordChange,
  cacheStamp,
  sessionStamp,
  invalidateReads,
} from "./api";
import { Article, Evidence, Report, Section, Tap } from "./types";
export const categories = [
  { id: "", name: "全部" },
  { id: "analytics", name: "工业分析" },
  { id: "platform", name: "数据平台" },
  { id: "timeseries", name: "时序分析" },
  { id: "phm", name: "振动与 PHM" },
  { id: "agent", name: "工业智能体" },
  { id: "application", name: "生产应用" },
];
export const facets = [
  { id: "field", name: "领域" },
  { id: "product", name: "产品" },
  { id: "org", name: "机构" },
  { id: "tech", name: "技术主题" },
];
export function dateLabel(iso?: string | null) {
  if (!iso) return "日期未知";
  if (iso.length === 10) return iso;
  return new Date(new Date(iso).getTime() + 8 * 3600000)
    .toISOString()
    .slice(0, 10);
}
export function period(start: string, end: string) {
  const at = (value: string) =>
    new Date(new Date(value).getTime() + 8 * 3600000)
      .toISOString()
      .slice(0, 16)
      .replace("T", " ");
  return at(start) + " — " + at(end) + "（北京时间）";
}
export function card(a: Article): Article {
  return {
    ...a,
    readStateKnown: hasSession() && a.read_at !== undefined,
    categoryName:
      categories.find((x) => x.id === a.content.category)?.name ||
      a.content.category,
    displayDate: dateLabel(a.content.source_date),
    publishedDate: dateLabel(a.first_published_at),
  };
}
export function section(s: Section, sources: Evidence[]): Section {
  return {
    ...s,
    diagramView: s.diagram ? layoutDiagram(s.diagram) : null,
    diagramRefs: s.diagram
      ? sources.filter((e) =>
          [...s.diagram!.nodes, ...s.diagram!.edges].some((n) =>
            n.evidence_ids.includes(e.id),
          ),
        )
      : [],
    blocks: s.blocks.map((b) => ({
      ...b,
      refs: b.evidence_ids
        .map((id) => sources.find((e) => e.id === id))
        .filter((e): e is Evidence => !!e),
    })),
  };
}
export function article(a: Article): Article {
  return {
    ...card(a),
    content: {
      ...a.content,
      reading: section(a.content.reading, a.sources),
      insight: section(a.content.insight, a.sources),
    },
  };
}
export function report(r: Report): Report {
  const sources = r.sources.flatMap((a) => a.sources);
  return {
    ...r,
    period: period(r.window_start, r.window_end),
    content: {
      ...r.content,
      themes: r.content.themes.map((t) => ({
        ...t,
        reading: section(t.reading, sources),
        insight: section(t.insight, sources),
        articles: t.article_ids
          .map((id) => r.sources.find((a) => a.id === id))
          .filter((a): a is Article => !!a)
          .map(card),
      })),
    },
  };
}
export const statusData = {
  loading: false,
  error: "",
  authRequired: false,
  scrollTop: 0,
  hasContent: false,
};
interface Screen {
  setData(data: Record<string, unknown>): void;
}
export function checkLogin(page: Screen) {
  if (needsPasswordChange()) {
    clearContent(page);
    wx.navigateTo({ url: "/pages/password/index" });
    page.setData({
      authRequired: true,
      loading: false,
      error: "请先修改初始密码",
    });
    return false;
  }
  if (hasSession()) return true;
  clearContent(page);
  page.setData({ authRequired: true, loading: false, error: "" });
  return false;
}
export function failure(page: Screen, e: unknown) {
  // Retain only a previously loaded result for transient failures.
  if (!(e instanceof ApiError) || (e.status !== 0 && e.status < 500))
    clearContent(page);
  if (e instanceof ApiError && e.status === 428)
    wx.navigateTo({ url: "/pages/password/index" });
  page.setData({
    loading: false,
    error: e instanceof Error ? e.message : "加载失败，请重试",
    authRequired: e instanceof ApiError && [401, 403].includes(e.status),
  });
}
export function login() {
  wx.navigateTo({ url: "/pages/login/index" });
}
export function openArticle(e: Tap) {
  const { id, reportId } = e.currentTarget.dataset;
  wx.navigateTo({
    url:
      "/pages/article/index?id=" +
      encodeURIComponent(id) +
      (reportId ? "&report=" + encodeURIComponent(reportId) : ""),
  });
}
export function openReport(e: Tap) {
  wx.navigateTo({
    url:
      "/pages/report/index?id=" +
      encodeURIComponent(e.currentTarget.dataset.id),
  });
}
export function openTopic(e: Tap) {
  wx.navigateTo({
    url:
      "/pages/topic/index?id=" + encodeURIComponent(e.currentTarget.dataset.id),
  });
}

const contentOwners = new WeakMap<object, { epoch: number; scope: string }>();
function clearContent(page: Screen) {
  page.setData({
    hasContent: false,
    items: [],
    dailyItems: [],
    topics: [],
    value: null,
    source: null,
    daily: null,
    overview: null,
    member: null,
    topic: null,
    prefs: null,
    total: 0,
  });
  pageSnapshots.delete(page);
}
export function beginRefresh(page: Screen & { data: Record<string, unknown> }) {
  const d = page.data;
  const scope = JSON.stringify([
    d.id,
    d.reportId,
    d.category,
    d.facet,
    d.searchQuery,
    d.kind,
  ]);
  const owner = contentOwners.get(page);
  if (!owner || owner.epoch !== sessionStamp() || owner.scope !== scope) {
    clearContent(page);
    page.setData({ scrollTop: 0 });
  }
  contentOwners.set(page, { epoch: sessionStamp(), scope });
}
export function completeRefresh(page: Screen) {
  page.setData({ hasContent: true, loading: false, error: "" });
  pageSnapshots.set(page, { stamp: cacheStamp(), at: Date.now() });
}

interface CachedScreen extends Screen {
  data: {
    loading: boolean;
    error: string;
    authRequired: boolean;
    scrollTop: number;
  };
  refresh(): Promise<void>;
  restoreScroll(): void;
}
const pageSnapshots = new WeakMap<object, { stamp: string; at: number }>();

export function actionFailure(page: Screen, error: unknown) {
  if (error instanceof ApiError && [401, 403, 428].includes(error.status)) {
    failure(page, error);
    return;
  }
  wx.showToast({
    title: error instanceof Error ? error.message : "操作未完成，请重试",
    icon: "none",
  });
}

export const scrollMethods = {
  browseTopics() {
    wx.switchTab({ url: "/pages/topics/index" });
  },
  browseToday() {
    wx.switchTab({ url: "/pages/today/index" });
  },
  backToTop() {
    wx.pageScrollTo({ scrollTop: 0, duration: 200 });
  },
  async retry(
    this: CachedScreen & { showCached(force?: boolean): Promise<void> },
  ) {
    await this.showCached(true);
  },
  async showCached(this: CachedScreen, force = false) {
    if (this.data.loading) return;
    const saved = pageSnapshots.get(this);
    if (force) invalidateReads();
    if (
      !force &&
      !needsPasswordChange() &&
      saved &&
      saved.stamp === cacheStamp() &&
      Date.now() - saved.at < 5 * 60 * 1000 &&
      !this.data.error &&
      !this.data.authRequired
    ) {
      this.restoreScroll();
      return;
    }
    await this.refresh();
    if (!this.data.error && !this.data.authRequired)
      pageSnapshots.set(this, { stamp: cacheStamp(), at: Date.now() });
    else pageSnapshots.delete(this);
    this.restoreScroll();
  },
  onPageScroll(
    this: Screen & { data: { loading: boolean; scrollTop: number } },
    event: { scrollTop: number },
  ) {
    if (!this.data.loading) this.setData({ scrollTop: event.scrollTop });
  },
  restoreScroll(
    this: Screen & { data: { loading: boolean; scrollTop: number } },
  ) {
    const scrollTop = this.data.scrollTop;
    wx.nextTick(() => wx.pageScrollTo({ scrollTop, duration: 0 }));
  },
};
