Component({
  properties: { source: Object },
  methods: {
    close() {
      this.triggerEvent("close");
    },
    hold() {},
    copy() {
      if (!this.data.source?.url) return;
      wx.setClipboardData({
        data: this.data.source.url,
        fail: () => wx.showToast({ title: "复制失败，请重试", icon: "none" }),
      });
    },
  },
});
