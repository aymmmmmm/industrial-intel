import { request } from "../../lib/api";
import { begin, finish, screenMethods, statusData } from "../../lib/screen";
import { Overview, Report } from "../../lib/types";
import { ReportView, openArticle, report } from "../../lib/view";

const blank = { value: null as ReportView | null, nextAt: "" };

/** 日报和周报；微信通知和分享都打开这个页面。 */
Component({
  data: { ...statusData, ...blank, id: "" },
  methods: {
    ...screenMethods,
    onLoad(q: Record<string, string>) {
      this.setData({ id: q.id || "" });
    },
    async refresh() {
      const { id } = this.data;
      const run = begin(this, id, blank);
      try {
        const [data, overview] = await Promise.all([
          request<Report>("/digests/" + encodeURIComponent(id)),
          request<Overview>("/reader/overview").catch(() => null),
        ]);
        if (!run.current()) return;
        const value = report(data);
        wx.setNavigationBarTitle({ title: value.weekly ? "周报" : "日报" });
        finish(this, { value, nextAt: overview?.next_daily_at || "" });
      } catch (error) {
        run.fail(error);
      }
    },
    openArticle,
    onShareAppMessage() {
      return {
        title: this.data.value?.shareTitle || "工业情报",
        path: "/pages/report/index?id=" + encodeURIComponent(this.data.id),
      };
    },
  },
});
