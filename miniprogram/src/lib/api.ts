import { API_BASE } from "../config";
import { Member } from "./types";
interface Session {
  cookie: string;
  csrf: string;
  member: Member;
  expiresAt?: string;
}
// 两种登录都返回会话 Cookie 和校验码。
const SIGN_IN = ["/auth/login", "/reader/wechat/login"];
const KEY = "intel-session:" + API_BASE;
let session: Session | null = null;
let epoch = 0;
let revision = 0;
export const CACHE_MS = 5 * 60 * 1000;
const reads = new Map<string, { until: number; promise: Promise<unknown> }>();
export function sessionStamp() {
  return epoch;
}
export function cacheStamp() {
  return `${epoch}:${revision}`;
}
export function invalidateReads() {
  revision++;
  reads.clear();
}
function invalidateMutation(path: string) {
  if (path.startsWith("/reader/notifications/") || path === "/reader/preferences") {
    for (const key of reads.keys())
      if (key.startsWith("/reader/notifications") || key === "/reader/preferences") reads.delete(key);
    return;
  }
  revision++;
  for (const key of reads.keys()) {
    if (path.endsWith("/state")) {
      if (key.startsWith("/reader/articles") || key === "/reader/overview")
        reads.delete(key);
    } else {
      reads.delete(key);
    }
  }
}
export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}
// Only classify the error; raw platform diagnostics can contain request URLs.
export function networkErrorMessage(message: string): string {
  if (/url not in domain list|domain list|合法域名/i.test(message))
    return "服务域名配置异常，请联系管理员";
  if (/timeout|timed out/i.test(message)) return "请求超时，请重试";
  if (/ssl|tls|certificate|cert_/i.test(message))
    return "安全连接失败，请稍后重试或联系管理员";
  return "网络连接失败，请检查连接后重试";
}
function current(): Session | null {
  return session || (wx.getStorageSync(KEY) as Session | null) || null;
}
export function clearSession() {
  epoch++;
  invalidateReads();
  session = null;
  wx.removeStorageSync(KEY);
}
export function needsPasswordChange() {
  return !!current()?.member.must_change_password;
}
/** 会话已过有效期；旧版本保存的会话没有这个时间，由服务器判断。 */
export function sessionExpired() {
  const until = current()?.expiresAt;
  return !!until && Date.parse(until) <= Date.now();
}
export function memberId() {
  return current()?.member.id || "";
}
export function hasSession() {
  return !!current()?.cookie;
}
function send<T>(
  path: string,
  method: "GET" | "POST" | "PUT" = "GET",
  data?: object,
): Promise<T> {
  const saved = current();
  const started = epoch;
  return new Promise((resolve, reject) => {
    wx.request({
      url: API_BASE + path,
      method,
      data,
      timeout: 20000,
      header: {
        "Content-Type": "application/json",
        ...(saved ? { Cookie: saved.cookie, "X-CSRF-Token": saved.csrf } : {}),
      },
      success(res) {
        if (started !== epoch) {
          reject(new ApiError(401, "会话已变化，请重新加载"));
          return;
        }
        const body = res.data as Record<string, unknown>;
        if (res.statusCode >= 200 && res.statusCode < 300) {
          if (SIGN_IN.includes(path)) {
            const headers = res.header as Record<string, string>;
            const values = res.cookies?.length
              ? res.cookies
              : [headers["Set-Cookie"] || headers["set-cookie"] || ""];
            const cookie = values
              .map((x) => x.split(";")[0])
              .find((x) => x.startsWith("intel_session="));
            if (!cookie) {
              reject(new ApiError(500, "登录响应缺少会话，请检查接口配置"));
              return;
            }
            epoch++;
            invalidateReads();
            session = {
              cookie,
              csrf: body.csrf_token as string,
              member: body.member as Member,
              expiresAt: body.expires_at as string | undefined,
            };
            wx.setStorageSync(KEY, session);
          }
          if (method !== "GET") invalidateMutation(path);
          resolve(res.data as T);
        } else {
          if (res.statusCode === 401 || res.statusCode === 403) clearSession();
          reject(
            new ApiError(
              res.statusCode,
              res.statusCode >= 500
                ? "服务器暂时不可用，请稍后重试"
                : typeof body?.detail === "string"
                  ? body.detail
                  : "请求失败，请稍后重试",
            ),
          );
        }
      },
      fail(error) {
        if (started !== epoch) {
          reject(new ApiError(401, "会话已变化，请重新登录"));
          return;
        }
        reject(new ApiError(0, networkErrorMessage(error?.errMsg || "")));
      },
    });
  });
}
// Cache successful reads in memory, separated by session changes; never persist article data.
export function request<T>(
  path: string,
  method: "GET" | "POST" | "PUT" = "GET",
  data?: object,
): Promise<T> {
  if (method !== "GET" || path.startsWith("/auth/"))
    return send<T>(path, method, data);
  const saved = reads.get(path);
  if (saved && saved.until > Date.now()) return saved.promise as Promise<T>;
  const entry = {
    until: Date.now() + CACHE_MS,
    promise: null as unknown as Promise<T>,
  };
  entry.promise = send<T>(path, method, data).catch((error) => {
    if (reads.get(path) === entry) reads.delete(path);
    throw error;
  });
  reads.set(path, entry);
  if (reads.size > 200) reads.delete(reads.keys().next().value!);
  return entry.promise;
}
export function query(params: Record<string, string | number | undefined>) {
  return Object.entries(params)
    .filter(([, v]) => v !== undefined && v !== "")
    .map(
      ([k, v]) => encodeURIComponent(k) + "=" + encodeURIComponent(String(v)),
    )
    .join("&");
}
// Refresh the already loaded range so returning from details keeps pagination intact.
export async function refreshList<T>(
  path: string,
  loaded = 20,
): Promise<{ items: T[]; total: number }> {
  const clean = path
    .replace(/([?&])(limit|offset)=\d+&?/g, "$1")
    .replace(/[?&]$/, "");
  const items: T[] = [];
  let total = 0;
  do {
    const limit = Math.min(100, Math.max(20, loaded - items.length));
    const page = await request<{ items: T[]; total: number }>(
      clean +
        (clean.includes("?") ? "&" : "?") +
        query({ limit, offset: items.length }),
    );
    total = page.total;
    items.push(...page.items);
    if (!page.items.length) break;
  } while (items.length < loaded && items.length < total);
  return { items, total };
}
