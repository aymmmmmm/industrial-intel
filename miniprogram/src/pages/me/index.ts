import { ApiError, hasSession, needsPasswordChange, request } from "../../lib/api";
import { begin, finish, screenMethods, statusData } from "../../lib/screen";
import { wechatSignIn } from "../../lib/session";
import { Channel, Member, Overview } from "../../lib/types";
import { openPage, toast } from "../../lib/view";

const blank = { member: null as Member | null, overview: null as Overview | null, noticeText: "" };

Component({
  data: { ...statusData, ...blank, signedIn: false, busy: false },
  methods: {
    ...screenMethods,
    async refresh() {
      const run = begin(this, "", blank);
      const signedIn = hasSession() && !needsPasswordChange();
      this.setData({ signedIn });
      if (!signedIn) {
        this.setData({ loading: false });
        return;
      }
      try {
        const [{ member }, overview, channel] = await Promise.all([
          request<{ member: Member }>("/auth/session"),
          request<Overview>("/reader/overview"),
          request<Channel>("/reader/notifications").catch(() => null),
        ]);
        if (!run.current()) return;
        const count = Object.values(channel?.grants || {}).reduce((sum, n) => sum + n, 0);
        finish(this, { member, overview, noticeText: channel?.grants ? (count ? `剩余 ${count} 次` : "未订阅") : "" });
      } catch (error) {
        run.fail(error);
        this.setData({ signedIn: hasSession() });
      }
    },
    async wechatLogin() {
      if (this.data.busy) return;
      this.setData({ busy: true });
      try {
        await wechatSignIn();
        if (needsPasswordChange()) wx.navigateTo({ url: "/pages/password/index" });
        else await this.showCached(true);
      } catch (error) {
        // 微信还没有绑定账号：先用账号密码登录，随后自动绑定。
        if (error instanceof ApiError && error.status === 404) wx.navigateTo({ url: "/pages/login/index?bind=1" });
        else toast(error instanceof Error ? error.message : "登录失败，请重试");
      } finally {
        this.setData({ busy: false });
      }
    },
    openPage,
  },
});
