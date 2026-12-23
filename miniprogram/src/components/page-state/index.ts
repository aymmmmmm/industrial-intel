import { login } from "../../lib/screen";
Component({
  properties: {
    loading: Boolean,
    hasContent: Boolean,
    error: String,
    gone: Boolean,
    authRequired: Boolean,
  },
  methods: {
    login,
    today() {
      wx.switchTab({ url: "/pages/today/index" });
    },
    retry() {
      this.triggerEvent("retry");
    },
  },
});
