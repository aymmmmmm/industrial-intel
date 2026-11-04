import { request, logout } from "../../lib/api";
import { Member, Overview, Tap } from "../../lib/types";
import {
  beginRefresh,
  completeRefresh,
  statusData,
  scrollMethods,
  checkLogin,
  failure,
} from "../../lib/view";
Component({
  data: {
    ...statusData,
    member: null as Member | null,
    overview: null as Overview | null,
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
        this.setData({ member: null, overview: null });
        return;
      }
      this.setData({ loading: true, error: "", authRequired: false });
      try {
        const [s, overview] = await Promise.all([
          request<{ member: Member }>("/auth/session"),
          request<Overview>("/reader/overview"),
        ]);
        this.setData({ member: s.member, overview, loading: false });
        completeRefresh(this);
      } catch (e) {
        failure(this, e);
      }
    },
    open(e: Tap) {
      wx.navigateTo({
        url: "/pages/personal/index?kind=" + e.currentTarget.dataset.kind,
      });
    },
    async logout() {
      try {
        await logout();
      } catch {}
      this.setData({ member: null, overview: null, authRequired: true });
    },
  },
});
