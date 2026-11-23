import { API_BASE } from "../config";
import { Tap } from "./types";

// The reader API publishes immutable, version-specific image paths.
const imagePath = /^\/api\/reader\/articles\/[\w-]+\/images\/[\w-]+\/[\w-]+\.(?:png|jpe?g)$/i;
const recent = new Map<string, ArrayBuffer>();
const inFlight = new Map<string, Promise<ArrayBuffer>>();

export function readPhoto(path: string): Promise<ArrayBuffer> {
  if (!imagePath.test(path)) return Promise.reject(new Error("无效图片地址"));
  const previous = recent.get(path);
  if (previous) return Promise.resolve(previous);
  const loading = inFlight.get(path);
  if (loading) return loading;
  const load = new Promise<ArrayBuffer>((resolve, reject) => {
    wx.request<ArrayBuffer>({
      url: API_BASE.replace(/\/api\/?$/, "") + path,
      method: "GET",
      responseType: "arraybuffer",
      timeout: 15000,
      success(response) {
        const bytes = response.data;
        if (response.statusCode !== 200 || !(bytes instanceof ArrayBuffer) ||
            !bytes.byteLength || bytes.byteLength > 2 * 1024 * 1024) {
          reject(new Error("原图暂不可用"));
          return;
        }
        recent.set(path, bytes);
        if (recent.size > 4) recent.delete(recent.keys().next().value!);
        resolve(bytes);
      },
      fail: reject,
    });
  }).finally(() => inFlight.delete(path));
  inFlight.set(path, load);
  return load;
}

export function copyImageSource(e: Tap) {
  const url = e.currentTarget.dataset.url;
  if (typeof url !== "string" || !/^https?:\/\//i.test(url)) return;
  wx.setClipboardData({
    data: url,
    fail: () => wx.showToast({ title: "复制失败，请重试", icon: "none" }),
  });
}
