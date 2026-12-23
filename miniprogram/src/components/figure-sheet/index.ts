import { copyImageSource, qrImageUrl } from "../../lib/source-photo";
import { ImageReference } from "../../lib/types";

/** 原站配图只在打开时加载；无法直接打开的网页可用二维码在微信中打开。 */
Component({
  properties: { figure: Object },
  data: { preview: "", svg: false, failed: false, qr: "", showQr: false, qrFailed: false },
  observers: {
    figure(value: ImageReference | null) {
      const url = value?.preview_url || "";
      const valid = /^https:\/\/[a-z\d.-]+\//i.test(url) && ["raster", "svg"].includes(value?.preview_kind || "");
      this.setData({
        preview: valid ? url : "",
        svg: value?.preview_kind === "svg",
        failed: false,
        qr: qrImageUrl(value?.source_qr_url || ""),
        showQr: false,
        qrFailed: false,
      });
    },
  },
  methods: {
    copyImageSource,
    close() {
      this.triggerEvent("close");
    },
    zoom() {
      const { preview, svg } = this.data;
      if (!svg) wx.previewImage({ urls: [preview], current: preview });
    },
    imageError() {
      this.setData({ failed: true });
    },
    toggleQr() {
      this.setData({ showQr: !this.data.showQr, qrFailed: false });
    },
    qrError() {
      this.setData({ qrFailed: true });
    },
  },
});
