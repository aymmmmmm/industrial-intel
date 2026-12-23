import {
  request,
  hasSession,
  needsPasswordChange,
  ApiError,
} from "../../lib/api";
import { forgetSession } from "../../lib/session";
Component({
  data: {
    current: "",
    password: "",
    confirmation: "",
    busy: false,
    error: "",
    required: false,
    bind: false,
  },
  methods: {
    onLoad(q: Record<string, string>) {
      this.setData({ bind: q.bind === "1" });
    },
    onShow() {
      if (!hasSession()) {
        wx.redirectTo({ url: "/pages/login/index" });
        return;
      }
      this.setData({ required: needsPasswordChange() });
    },
    current(e: WechatMiniprogram.Input) {
      this.setData({ current: e.detail.value });
    },
    password(e: WechatMiniprogram.Input) {
      this.setData({ password: e.detail.value });
    },
    confirmation(e: WechatMiniprogram.Input) {
      this.setData({ confirmation: e.detail.value });
    },
    async submit() {
      if (this.data.busy) return;
      const { current, password, confirmation } = this.data;
      if (password.length < 12 || password.length > 256) {
        this.setData({ error: "新密码需要 12 至 256 个字符" });
        return;
      }
      if (password !== confirmation) {
        this.setData({ error: "两次输入的新密码不一致" });
        return;
      }
      this.setData({ busy: true, error: "" });
      try {
        await request("/auth/password", "POST", {
          current_password: current,
          new_password: password,
        });
        forgetSession();
        this.setData({ current: "", password: "", confirmation: "" });
        wx.showToast({ title: "密码已修改，请重新登录", icon: "none" });
        wx.redirectTo({ url: "/pages/login/index" + (this.data.bind ? "?bind=1" : "") });
      } catch (e) {
        if (e instanceof ApiError && [401, 403].includes(e.status))
          wx.redirectTo({ url: "/pages/login/index" });
        this.setData({
          error: e instanceof Error ? e.message : "修改失败，请重试",
        });
      } finally {
        this.setData({ busy: false });
      }
    },
    onUnload() {
      this.setData({ current: "", password: "", confirmation: "" });
    },
  },
});
