/** 微信登录、绑定和退出。会话只有几小时有效，用微信登录或绑定过的设备会自动续上。 */
import { API_BASE } from "../config";
import { ApiError, clearSession, hasSession, request, sessionExpired } from "./api";

const KEY = "intel-wechat-login:" + API_BASE;
let resuming: Promise<void> | null = null;

function wechatCode() {
  return new Promise<string>((resolve, reject) =>
    wx.login({
      success: ({ code }) => (code ? resolve(code) : reject(new Error("微信未返回登录凭据，请重试"))),
      fail: () => reject(new Error("微信登录未完成，请重试")),
    }),
  );
}
export async function wechatSignIn() {
  const code = await wechatCode();
  await request("/reader/wechat/login", "POST", { code });
  wx.setStorageSync(KEY, true);
}
export async function bindWechat() {
  const code = await wechatCode();
  await request("/reader/notifications/bind", "POST", { code });
  wx.setStorageSync(KEY, true);
}
export function forgetSession() {
  wx.removeStorageSync(KEY);
  clearSession();
}
export async function logout() {
  try {
    await request("/auth/logout", "POST");
  } catch {
    // 服务器会话会自行过期，本机仍然退出。
  } finally {
    forgetSession();
  }
}
/** 页面显示前调用。续登失败时按未登录处理，不打断阅读。 */
export async function resumeSession() {
  if (sessionExpired()) clearSession();
  if (hasSession() || !wx.getStorageSync(KEY)) return;
  resuming ??= wechatSignIn()
    .catch((error) => {
      if (error instanceof ApiError && [403, 404].includes(error.status)) wx.removeStorageSync(KEY);
    })
    .finally(() => {
      resuming = null;
    });
  await resuming;
}
