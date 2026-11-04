Component({
  properties: { graph: Object, layout: Object, sources: Array },
  data: { showText: false, showSources: false },
  observers: {
    graph() {
      this.setData({ showText: false, showSources: false });
    },
  },
  methods: {
    toggleText() {
      this.setData({ showText: !this.data.showText });
    },
    toggleSources() {
      this.setData({ showSources: !this.data.showSources });
    },
    source(e: WechatMiniprogram.TouchEvent) {
      this.triggerEvent("source", { id: e.currentTarget.dataset.id });
    },
  },
});
