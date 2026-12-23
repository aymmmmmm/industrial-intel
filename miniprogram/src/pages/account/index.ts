import { request } from "../../lib/api";
import { noticeData, noticeMethods } from "../../lib/notice";
import { begin, checkLogin, finish, screenMethods, statusData } from "../../lib/screen";
import { logout } from "../../lib/session";
import { Member } from "../../lib/types";
import { openPage } from "../../lib/view";

const blank = { ...noticeData, member: null as Member | null };

Component({
  data: { ...statusData, ...blank },
  methods: {
    ...screenMethods,
    ...noticeMethods,
    async refresh() {
      if (!checkLogin(this, blank)) return;
      const run = begin(this, "", blank);
      try {
        const [{ member }] = await Promise.all([request<{ member: Member }>("/auth/session"), this.loadNotice()]);
        if (run.current()) finish(this, { member });
      } catch (error) {
        run.fail(error);
      }
    },
    async logout() {
      if (this.data.saving) return;
      this.setData({ saving: true });
      await logout();
      wx.switchTab({ url: "/pages/me/index" });
    },
    openPage,
  },
});
