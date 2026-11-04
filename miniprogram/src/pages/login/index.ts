import { request, needsPasswordChange } from "../../lib/api";
Component({
  data: { username: "", password: "", busy: false, error: "" },
  methods: {
    username(e: WechatMiniprogram.Input) {
      this.setData({ username: e.detail.value });
    },
    password(e: WechatMiniprogram.Input) {
      this.setData({ password: e.detail.value });
    },
    async submit() {
      if (this.data.busy) return;
      this.setData({ busy: true, error: "" });
      try {
        await request("/auth/login", "POST", {
          username: this.data.username.trim(),
          password: this.data.password,
        });
        this.setData({ password: "" });
        if (needsPasswordChange()) {
          wx.redirectTo({ url: "/pages/password/index" });
          return;
        }
        if (getCurrentPages().length > 1) wx.navigateBack();
        else wx.switchTab({ url: "/pages/today/index" });
      } catch (e) {
        this.setData({ error: e instanceof Error ? e.message : "登录失败" });
      } finally {
        this.setData({ busy: false });
      }
    },
    onUnload() {
      this.setData({ password: "" });
    },
  },
});
