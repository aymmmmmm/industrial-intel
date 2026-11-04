import { refreshList, request, query } from "../../lib/api";
import {
  Article,
  List,
  Overview,
  ReportCard,
  Report,
  Tap,
} from "../../lib/types";
import {
  statusData,
  beginRefresh,
  completeRefresh,
  scrollMethods,
  checkLogin,
  failure,
  categories,
  card,
  dateLabel,
  period,
  openReport,
} from "../../lib/view";
let sequence = 0;
Component({
  data: {
    ...statusData,
    mode: "daily",
    category: "",
    categories,
    items: [] as Article[],
    total: 0,
    overview: null as Overview | null,
    daily: null as ReportCard | null,
    today: dateLabel(new Date().toISOString()),
    pageLoading: false,
    dailyItems: [] as Article[],
  },
  methods: {
    ...scrollMethods,
    async onShow() {
      await this.showCached();
    },
    async onPullDownRefresh() {
      try {
        await this.showCached(true);
      } finally {
        wx.stopPullDownRefresh();
      }
    },
    async refresh() {
      const started = ++sequence;
      beginRefresh(this);
      if (!checkLogin(this)) {
        this.setData({ items: [], daily: null, overview: null });
        return;
      }
      this.setData({
        loading: true,
        error: "",
        authRequired: false,
        today: dateLabel(new Date().toISOString()),
      });
      try {
        const [overview, reports, list] = await Promise.all([
          request<Overview>("/reader/overview"),
          request<List<ReportCard>>("/digests?kind=daily&compact=true&limit=1"),
          refreshList<Article>(
            "/reader/articles?" + query({ category: this.data.category }),
            this.data.items.length,
          ),
        ]);
        let dailyItems: Article[] = [];
        if (reports.items[0]) {
          const full = await request<Report>(
            "/digests/" + encodeURIComponent(reports.items[0].id),
          );
          dailyItems = full.content.themes.flatMap((t) =>
            t.article_ids
              .map((id) => full.sources.find((a) => a.id === id))
              .filter((a): a is Article => !!a)
              .map((a) =>
                card({
                  ...a,
                  ...overview.article_states?.[a.id],
                  content: {
                    ...a.content,
                    summary: {
                      reading: t.reading.lead,
                      insight: t.insight.lead,
                    },
                  },
                }),
              ),
          );
        }
        if (started !== sequence) return;
        this.setData({
          dailyItems,
          overview,
          daily: reports.items[0]
            ? {
                ...reports.items[0],
                period: period(
                  reports.items[0].window_start,
                  reports.items[0].window_end,
                ),
              }
            : null,
          items: list.items.map(card),
          total: list.total,
          loading: false,
        });
        completeRefresh(this);
      } catch (e) {
        if (started !== sequence) return;
        failure(this, e);
      }
    },
    async loadMore() {
      if (this.data.pageLoading || this.data.items.length >= this.data.total)
        return;
      const started = sequence;
      this.setData({ pageLoading: true, error: "" });
      try {
        const r = await request<List<Article>>(
          "/reader/articles?" +
            query({
              category: this.data.category,
              offset: this.data.items.length,
              limit: 20,
            }),
        );
        if (started !== sequence) return;
        this.setData({
          items: [...this.data.items, ...r.items.map(card)],
          total: r.total,
        });
      } catch (e) {
        failure(this, e);
      } finally {
        this.setData({ pageLoading: false });
      }
    },
    onReachBottom() {
      if (this.data.mode === "latest") void this.loadMore();
    },
    changeMode(e: Tap) {
      this.setData({ mode: e.currentTarget.dataset.id });
    },
    async changeCategory(e: Tap) {
      if (this.data.category === e.currentTarget.dataset.id) return;
      this.setData({
        category: e.currentTarget.dataset.id,
        items: [],
        scrollTop: 0,
      });
      await this.refresh();
    },
    openReport,
  },
});
