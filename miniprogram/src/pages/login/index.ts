import { needsPasswordChange, request } from "../../lib/api";
import { bindWechat } from "../../lib/session";
import { toast } from "../../lib/view";
Component({
  data: { username: "", password: "", busy: false, error: "", bind: false },
  methods: {
    onLoad(q: Record<string, string>) {
      this.setData({ bind: q.bind === "1" });
    },
    username(e: WechatMiniprogram.Input) {
      this.setData({ username: e.detail.value });
    },
    password(e: WechatMiniprogram.Input) {
      this.setData({ password: e.detail.value });
    },
    async submit() {
      const { busy, username, password, bind } = this.data;
      if (busy || !username || !password) return;
      this.setData({ busy: true, error: "" });
      try {
        await request("/auth/login", "POST", { username: username.trim(), password });
        this.setData({ password: "" });
        if (needsPasswordChange()) {
          wx.redirectTo({ url: "/pages/password/index" + (bind ? "?bind=1" : "") });
          return;
        }
        if (bind) await this.bindAfterLogin();
        if (getCurrentPages().length > 1) wx.navigateBack();
        else wx.switchTab({ url: "/pages/today/index" });
      } catch (e) {
        this.setData({ error: e instanceof Error ? e.message : "登录失败" });
      } finally {
        this.setData({ busy: false });
      }
    },
    async bindAfterLogin() {
      try {
        await bindWechat();
        toast("已登录并绑定微信");
      } catch (e) {
        toast("已登录，微信未绑定：" + (e instanceof Error ? e.message : "请稍后重试"));
      }
    },
    onUnload() {
      this.setData({ password: "" });
    },
  },
});
