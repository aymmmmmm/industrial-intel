Component({
  properties: { title: String },
  methods: {
    close() {
      this.triggerEvent("close");
    },
    hold() {},
  },
});
