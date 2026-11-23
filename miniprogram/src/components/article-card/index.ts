import { openArticle } from "../../lib/view";
Component({
  properties: { article: Object, reportId: String },
  data: { failedImageUrl: "" },
  methods: {
    open: openArticle,
    imageUnavailable(e: WechatMiniprogram.CustomEvent<{ url: string }>) {
      if (e.detail.url === this.data.article?.images?.[0]?.url)
        this.setData({ failedImageUrl: e.detail.url });
    },
  },
});
