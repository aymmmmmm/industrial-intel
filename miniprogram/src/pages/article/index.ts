import { copyImageSource } from "../../lib/source-photo";
import { ApiError, request, query, hasSession } from "../../lib/api";
import { Article, Report, Evidence, Tap } from "../../lib/types";
import {
  statusData,
  beginRefresh,
  completeRefresh,
  scrollMethods,
  checkLogin,
  failure,
  article,
} from "../../lib/view";
Component({
  data: {
    ...statusData,
    id: "",
    reportId: "",
    value: null as Article | null,
    source: null as Evidence | null,
    saving: false,
    stateError: "",
    sourcesExpanded: false,
  },
  methods: {
    ...scrollMethods,
    copyImageSource,
    onLoad(q: Record<string, string>) {
      this.setData({ id: q.id || "", reportId: q.report || "" });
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

      this.setData({
        loading: true,
        error: "",
        authRequired: false,
        source: null,
        stateError: "",
        sourcesExpanded: false,
      });
      try {
        let value = await request<Article>(
          "/reader/articles/" + encodeURIComponent(this.data.id),
        );
        if (this.data.reportId) {
          const report = await request<Report>(
            "/digests/" + encodeURIComponent(this.data.reportId),
          );
          const frozen = report.sources.find((a) => a.id === this.data.id);
          if (!frozen) throw new Error("本期汇总未引用这篇文章");
          value = {
            ...frozen,
            favorite: value.favorite,
            read_at: value.read_at,
          };
        }
        this.setData({ value: article(value), loading: false });
        completeRefresh(this);
        if (!hasSession()) return;
        try {
          await request(
            "/reader/articles/" + encodeURIComponent(this.data.id) + "/state",
            "PUT",
            { read: true },
          );
        } catch (e) {
          if (e instanceof ApiError && [401, 403, 428].includes(e.status))
            return;
          this.setData({
            stateError: e instanceof Error ? e.message : "阅读记录保存失败",
          });
        }
      } catch (e) {
        failure(this, e);
      }
    },
    async favorite() {
      if (!this.data.value || this.data.saving) return;
      if (!hasSession()) {
        wx.navigateTo({ url: "/pages/login/index" });
        return;
      }
      if (!checkLogin(this)) return;
      this.setData({ saving: true, stateError: "" });
      try {
        const s = await request<{ favorite: boolean }>(
          "/reader/articles/" + encodeURIComponent(this.data.id) + "/state",
          "PUT",
          { favorite: !this.data.value.favorite },
        );
        this.setData({ value: { ...this.data.value, favorite: s.favorite } });
        wx.showToast({
          title: s.favorite ? "已收藏" : "已取消收藏",
          icon: "none",
        });
      } catch (e) {
        if (e instanceof ApiError && [401, 403, 404, 428].includes(e.status))
          failure(this, e);
        this.setData({
          stateError: e instanceof Error ? e.message : "收藏保存失败",
        });
      } finally {
        this.setData({ saving: false });
      }
    },
    jumpSection(e: Tap) {
      const section = e.currentTarget.dataset.id;
      if (!["reading", "insight", "sources"].includes(section)) return;
      wx.pageScrollTo({ selector: "#" + section, duration: 200 });
    },
    toggleSources() {
      this.setData({ sourcesExpanded: !this.data.sourcesExpanded });
    },
    showSource(e: WechatMiniprogram.CustomEvent<{ id: string }>) {
      this.setData({
        source:
          this.data.value?.sources.find((s) => s.id === e.detail.id) || null,
      });
    },
    sourceRow(e: Tap) {
      this.setData({
        source:
          this.data.value?.sources.find(
            (s) => s.id === e.currentTarget.dataset.id,
          ) || null,
      });
    },
    closeSource() {
      this.setData({ source: null });
    },
    onShareAppMessage() {
      return {
        title: this.data.value?.content.title || "工业情报",
        path:
          "/pages/article/index?" +
          query({ id: this.data.id, report: this.data.reportId }),
      };
    },
  },
});
