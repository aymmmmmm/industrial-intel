import { request } from "../../lib/api";
import { Report, Evidence, Overview, Tap } from "../../lib/types";
import {
  statusData,
  beginRefresh,
  completeRefresh,
  scrollMethods,
  checkLogin,
  failure,
  report,
} from "../../lib/view";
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
      beginRefresh(this);
      if (!checkLogin(this)) {
        this.setData({ value: null, source: null });
        return;
      }
      this.setData({
        loading: true,
        error: "",
        authRequired: false,
        source: null,
      });
      try {
        const [r, overview] = await Promise.all([
          request<Report>("/digests/" + encodeURIComponent(this.data.id)),
          request<Overview>("/reader/overview"),
        ]);
        r.sources = r.sources.map((a) => ({
          ...a,
          ...overview.article_states?.[a.id],
        }));
        this.setData({ value: report(r), loading: false });
        completeRefresh(this);
      } catch (e) {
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
