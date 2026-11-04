import { refreshList, request } from "../../lib/api";
import { List, ReportCard } from "../../lib/types";
import {
  statusData,
  beginRefresh,
  completeRefresh,
  scrollMethods,
  checkLogin,
  failure,
  period,
  openReport,
} from "../../lib/view";
Component({
  data: {
    ...statusData,
    items: [] as ReportCard[],
    total: 0,
    pageLoading: false,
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
      beginRefresh(this);
      if (!checkLogin(this)) {
        this.setData({ items: [] });
        return;
      }
      this.setData({ loading: true, error: "", authRequired: false });
      try {
        const r = await refreshList<ReportCard>(
          "/digests?kind=weekly&compact=true",
          this.data.items.length,
        );
        this.setData({
          items: r.items.map((x) => ({
            ...x,
            period: period(x.window_start, x.window_end),
          })),
          total: r.total,
          loading: false,
        });
        completeRefresh(this);
      } catch (e) {
        failure(this, e);
      }
    },
    async loadMore() {
      if (this.data.pageLoading || this.data.items.length >= this.data.total)
        return;
      this.setData({ pageLoading: true });
      try {
        const r = await request<List<ReportCard>>(
          "/digests?kind=weekly&compact=true&limit=20&offset=" +
            this.data.items.length,
        );
        this.setData({
          items: [
            ...this.data.items,
            ...r.items.map((x) => ({
              ...x,
              period: period(x.window_start, x.window_end),
            })),
          ],
          total: r.total,
        });
      } catch (e) {
        failure(this, e);
      } finally {
        this.setData({ pageLoading: false });
      }
    },
    onReachBottom() {
      void this.loadMore();
    },
    openReport,
  },
});
