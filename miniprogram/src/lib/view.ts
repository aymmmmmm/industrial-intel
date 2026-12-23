import { hasSession } from "./api";
import { layoutDiagram } from "./diagram";
import { Article, ArticleCard, Block, DiagramView, Evidence, Report, ReportCard, Section, Tap } from "./types";

export const directions = [
  { id: "agent", name: "工业智能体", categories: ["agent"] },
  { id: "software", name: "工业软件与平台", categories: ["analytics", "platform"] },
  { id: "timeseries", name: "时序与故障诊断", categories: ["timeseries", "phm"] },
  { id: "cases", name: "工业落地案例", categories: ["application"] },
];

/** 北京时间的日期，格式为 YYYY-MM-DD；原文日期本身只有日期，不做换算。 */
export function beijingDay(value: string | number = Date.now()) {
  if (typeof value === "string" && value.length === 10) return value;
  return new Date(new Date(value).getTime() + 8 * 3600000).toISOString().slice(0, 10);
}
/** 显示为“12月18日”；不是今年的日期带上年份。 */
export function dayText(value?: string | null) {
  if (!value) return "日期未知";
  const [year, month, day] = beijingDay(value).split("-").map(Number);
  const text = `${month}月${day}日`;
  return year === Number(beijingDay().slice(0, 4)) ? text : `${year}年${text}`;
}
export function weekday(day: string) {
  return "周" + "日一二三四五六"[new Date(day + "T00:00:00Z").getUTCDay()];
}
export function timeText(iso: string) {
  return new Date(new Date(iso).getTime() + 8 * 3600000).toISOString().slice(11, 16);
}

export function card(a: ArticleCard) {
  const { title, category, publisher, source_date, summary } = a.content;
  return {
    id: a.id,
    title,
    publisher,
    reading: summary.reading,
    direction: directions.find((d) => d.categories.includes(category))?.name || "",
    sourceDay: dayText(source_date),
    publishedDay: beijingDay(a.first_published_at),
    read: hasSession() && !!a.read_at,
  };
}
export type Card = ReturnType<typeof card>;

export function weekly(r: ReportCard) {
  return {
    id: r.id,
    title: r.first_theme
      ? r.first_theme + (r.theme_count > 1 ? ` 等 ${r.theme_count} 个主题` : "")
      : r.title,
    range: `${dayText(r.window_start)}至${dayText(r.window_end)}`,
    count: r.article_count,
    publishedDay: r.first_published_at ? beijingDay(r.first_published_at) : "",
  };
}
export type Weekly = ReturnType<typeof weekly>;

/** 按发布日期分组；周报排在发布当天的文章前面。 */
export function groupByDay(items: Card[], weeklies: Weekly[], today: string) {
  const groups: Array<{ day: string; label: string; weeklies: Weekly[]; items: Card[] }> = [];
  for (const item of items) {
    const day = item.publishedDay;
    let group = groups[groups.length - 1];
    if (group?.day !== day) {
      group = {
        day,
        label: day === today ? "" : `${dayText(day)} ${weekday(day)}`,
        weeklies: weeklies.filter((w) => w.publishedDay === day),
        items: [],
      };
      groups.push(group);
    }
    group.items.push(item);
  }
  return groups;
}

function diagram(s: Section): DiagramView | null {
  const graph = s.diagram;
  return graph ? { title: graph.title, caption: graph.caption, alt: graph.alt, layout: layoutDiagram(graph) } : null;
}
export type BlockView = Omit<Block, "evidence_ids"> & { refs: Array<{ id: string; no: number }> };

/** 出处在全文内统一编号，正文只显示编号。 */
export function article(a: Article) {
  const { basis, reading, insight, summary } = a.content;
  const known = new Set(a.sources.map((s) => s.id));
  const numbers = new Map<string, number>();
  const blocks = (s: Section): BlockView[] =>
    s.blocks.map(({ evidence_ids, ...block }) => {
      const ids = evidence_ids.filter((id) => known.has(id));
      for (const id of ids) if (!numbers.has(id)) numbers.set(id, numbers.size + 1);
      return { ...block, refs: ids.map((id) => ({ id, no: numbers.get(id)! })).sort((x, y) => x.no - y.no) };
    });
  return {
    ...card(a),
    favorite: !!a.favorite,
    insight: summary.insight,
    basis,
    diagrams: [reading, insight].map(diagram).filter((d) => !!d),
    parts: [
      { title: "具体内容", lead: reading.lead, blocks: blocks(reading) },
      { title: "价值分析", lead: insight.lead, blocks: blocks(insight) },
    ],
    images: a.images || [],
    figures: a.image_references || [],
  };
}
export type ArticleView = ReturnType<typeof article>;

export function evidence(s: Evidence, no: number) {
  // “正文第 N 块”和论文内部段落编号对读者没有意义，只保留页码和章节名。
  const place = /^正文第/.test(s.locator)
    ? ""
    : s.locator.replace(/\s*·\s*(S\d|A\d|p\d|abstract).*$/, "").replace(/^论文正文$/, "");
  return {
    no,
    quote: s.quote,
    conditions: s.conditions,
    url: s.url,
    from: [s.source_title, place, dayText(s.source_date)].filter(Boolean).join(" · "),
  };
}
export type EvidenceView = ReturnType<typeof evidence>;

export function report(r: Report) {
  const sources = new Map(r.sources.map((a) => [a.id, a]));
  const pick = (ids: string[]) => ids.map((id) => sources.get(id)).filter((a): a is Article => !!a).map(card);
  const range = `${dayText(r.window_start)}至${dayText(r.window_end)}`;
  const isWeekly = r.kind === "weekly";
  const themes = r.content.themes.map((t) => ({
    title: t.title,
    reading: t.reading.lead,
    insight: t.insight.lead,
    blocks: t.reading.blocks.map(({ evidence_ids: _ids, ...block }) => ({ ...block, refs: [] })),
    articles: pick(t.article_ids),
  }));
  return {
    id: r.id,
    weekly: isWeekly,
    title: isWeekly ? range : `${dayText(r.window_end)} 日报`,
    shareTitle: isWeekly ? `工业情报周报 ${range}` : `${dayText(r.window_end)} 工业情报日报`,
    count: r.sources.length,
    themes: isWeekly ? themes : [],
    articles: isWeekly ? [] : themes.flatMap((t) => t.articles),
  };
}
export type ReportView = ReturnType<typeof report>;

export function openArticle(e: Tap) {
  const { id, reportId } = e.currentTarget.dataset;
  wx.navigateTo({
    url:
      "/pages/article/index?id=" + encodeURIComponent(id) +
      (reportId ? "&report=" + encodeURIComponent(reportId) : ""),
  });
}
export function openReport(e: Tap) {
  wx.navigateTo({ url: "/pages/report/index?id=" + encodeURIComponent(e.currentTarget.dataset.id) });
}
export function openPage(e: Tap) {
  wx.navigateTo({ url: e.currentTarget.dataset.url });
}
export function toast(title: string) {
  wx.showToast({ title, icon: "none" });
}
export function copyText(data: string, title: string) {
  wx.setClipboardData({
    data,
    success: () => toast(title),
    fail: () => toast("复制失败，请重试"),
  });
}
