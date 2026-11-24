import { hasSession, request, sessionStamp } from "../../lib/api";
import { Report, Evidence, Overview, Tap } from "../../lib/types";
import {
  statusData,
  beginRefresh,
  completeRefresh,
  scrollMethods,
  failure,
  report,
} from "../../lib/view";
const refreshes = new WeakMap<object, object>();
Component({
  data: {
    ...statusData,
    id: "",
    value: null as Report | null,
    source: null as Evidence | null,
  },
  methods: {
    ...scrollMethods,
    onLoad(q: Record<string, string>) {
      this.setData({ id: q.id || "" });
    },
    onUnload() {
      refreshes.delete(this);
    },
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
      const id = this.data.id;
      const epoch = sessionStamp();
      const refresh = {};
      refreshes.set(this, refresh);
      const current = () => refreshes.get(this) === refresh && this.data.id === id && sessionStamp() === epoch;
      beginRefresh(this);

      this.setData({
        loading: true,
        error: "",
        authRequired: false,
        source: null,
      });
      try {
        const r = await request<Report>("/digests/" + encodeURIComponent(id));
        if (!current()) return;
        this.setData({ value: report(r), loading: false });
        completeRefresh(this);
        if (hasSession()) {
          void request<Overview>("/reader/overview").then((overview) => {
            if (!current() || !overview.article_states) return;
            const sources = r.sources.map((a) => ({
              ...a,
              ...overview.article_states?.[a.id],
            }));
            this.setData({ value: report({ ...r, sources }) });
          }).catch(() => {
            // The report remains readable when personal statistics are unavailable.
          });
        }
      } catch (e) {
        if (refreshes.get(this) !== refresh || this.data.id !== id) return;
        failure(this, e);
      }
    },
    jumpTheme(e: Tap) {
      const index = Number(e.currentTarget.dataset.index);
      if (
        !Number.isInteger(index) ||
        index < 0 ||
        index >= (this.data.value?.content.themes.length || 0)
      )
        return;
      wx.pageScrollTo({ selector: "#theme-" + index, duration: 200 });
    },
    showSource(e: WechatMiniprogram.CustomEvent<{ id: string }>) {
      this.setData({
        source:
          this.data.value?.sources
            .flatMap((a) => a.sources)
            .find((s) => s.id === e.detail.id) || null,
      });
    },
    closeSource() {
      this.setData({ source: null });
    },
    onShareAppMessage() {
      return {
        title: this.data.value?.content.title || "工业情报汇总",
        path: "/pages/report/index?id=" + encodeURIComponent(this.data.id),
      };
    },
  },
});
