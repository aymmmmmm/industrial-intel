import { copyImageSource, qrImageUrl } from "../../lib/source-photo";
import { ImageReference } from "../../lib/types";

Component({
  properties: { figure: Object },
  data: {
    preview: "", kind: "", qr: "", open: "", imageError: "", qrFailed: false,
  },
  observers: {
    figure(value: ImageReference | null) {
      const kind = value?.preview_kind;
      const url = value?.preview_url || "";
      const valid = (kind === "raster" || kind === "svg") &&
        /^https:\/\/[a-z\d.-]+\//i.test(url);
      this.setData({
        preview: valid ? url : "", kind: valid ? kind : "",
        qr: qrImageUrl(value?.source_qr_url || ""),
        open: "", imageError: "", qrFailed: false,
      });
    },
  },
  methods: {
    copyImageSource,
    viewFigure() {
      const { preview, kind } = this.data;
      if (!preview) return;
      this.setData({ imageError: "" });
      if (kind === "svg") {
        this.setData({ open: this.data.open === "svg" ? "" : "svg" });
      } else {
        wx.previewImage({
          urls: [preview], current: preview,
          fail: () => {
            if (this.data.preview === preview)
              this.setData({ imageError: "原站图片暂时无法打开" });
          },
        });
      }
    },
    viewQr() {
      this.setData({ open: this.data.open === "qr" ? "" : "qr", qrFailed: false });
    },
    qrError(e: WechatMiniprogram.CustomEvent) {
      if (this.data.open === "qr" && this.data.qr === e.currentTarget.dataset.src)
        this.setData({ qrFailed: true });
    },
    svgError(e: WechatMiniprogram.CustomEvent) {
      if (this.data.open === "svg" && this.data.preview === e.currentTarget.dataset.src)
        this.setData({ open: "", imageError: "原站图片暂时无法打开" });
    },
  },
});
