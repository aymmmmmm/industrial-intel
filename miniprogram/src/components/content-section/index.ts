Component({
  properties: { section: Object, tone: { type: String, value: "reading" } },
  methods: {
    diagramSource(e: WechatMiniprogram.CustomEvent) {
      this.triggerEvent("source", e.detail);
    },
    source(e: WechatMiniprogram.TouchEvent) {
      this.triggerEvent("source", { id: e.currentTarget.dataset.id });
    },
  },
});
