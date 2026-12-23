import { copyImageSource, previewCachedPhoto, readPhoto } from "../../lib/source-photo";

interface PhotoState {
  path: string;
  revision: number;
  bufferUrl?: string;
}
const states = new WeakMap<object, PhotoState>();

function release(state: PhotoState) {
  state.revision++;
  if (state.bufferUrl) {
    wx.revokeBufferURL(state.bufferUrl);
    state.bufferUrl = undefined;
  }
}

Component({
  properties: { photo: Object },
  data: { src: "", failed: false, licenseLabel: "", licenseUrl: "" },
  observers: {
    "photo.license"(license: string) {
      const url = /^https?:\/\//i.test(license) ? license : "";
      const cc = /^https?:\/\/creativecommons\.org\/(licenses|publicdomain)\/([a-z-]+)\/([0-9.]+)(?:\/|$)/i.exec(url);
      let label = url ? "使用许可" : license || "";
      if (cc) {
        if (cc[1] === "licenses") label = "CC " + cc[2].toUpperCase() + " " + cc[3];
        else if (cc[2] === "zero") label = "CC0 " + cc[3];
      }
      this.setData({ licenseLabel: label, licenseUrl: url });
    },
    "photo.url"() {
      const state = states.get(this);
      if (!state || state.path === this.data.photo?.url) return;
      release(state);
      state.path = this.data.photo?.url || "";
      this.setData({ src: "", failed: false });
      void this.loadPhoto();
    },
  },
  lifetimes: {
    attached() {
      const state: PhotoState = {
        path: this.data.photo?.url || "",
        revision: 0,
      };
      states.set(this, state);
      void this.loadPhoto();
    },
    detached() {
      const state = states.get(this);
      if (!state) return;
      release(state);
      states.delete(this);
    },
  },
  methods: {
    copyImageSource,
    previewPhoto() {
      previewCachedPhoto(this.data.photo?.url || "");
    },
    failPhoto() {
      this.setData({ failed: true, src: "" });
    },
    async loadPhoto() {
      const state = states.get(this);
      if (!state || !state.path || this.data.src || this.data.failed) return;
      const revision = ++state.revision;
      try {
        const bytes = await readPhoto(state.path);
        if (revision !== state.revision) return;
        if (typeof wx.createBufferURL === "function") {
          state.bufferUrl = wx.createBufferURL(bytes);
          this.setData({ src: state.bufferUrl });
        } else if (bytes.byteLength <= 600 * 1024) {
          const mime = /\.png$/i.test(state.path) ? "png" : "jpeg";
          const encoded = wx.arrayBufferToBase64(bytes);
          this.setData({ src: "data:image/" + mime + ";base64," + encoded });
        } else {
          this.failPhoto();
        }
      } catch {
        if (revision === state.revision) this.failPhoto();
      }
    },
    imageError(e: WechatMiniprogram.CustomEvent) {
      if (e.currentTarget.dataset.src !== this.data.src) return;
      const state = states.get(this);
      if (!state) return;
      release(state);
      this.failPhoto();
    },
  },
});
