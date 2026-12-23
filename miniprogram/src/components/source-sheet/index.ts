import { copyText } from "../../lib/view";
Component({
  properties: { source: Object },
  methods: {
    close() {
      this.triggerEvent("close");
    },
    copy() {
      if (this.data.source?.url) copyText(this.data.source.url, "原文链接已复制");
    },
  },
});
