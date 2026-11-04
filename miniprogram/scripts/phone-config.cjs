const net = require("node:net");
function validatePhoneConfig(value) {
  if (!value || !/^wx[a-f0-9]{16}$/i.test(value.appid || "")) {
    throw new Error("请填写实际小程序 AppID；游客 AppID 不能用于手机体验版。");
  }
  let url;
  try {
    url = new URL(value.apiBase);
  } catch {
    throw new Error("请填写手机可访问的 HTTPS 接口地址。");
  }
  if (
    url.protocol !== "https:" ||
    url.username ||
    url.password ||
    url.search ||
    url.hash ||
    url.port ||
    net.isIP(url.hostname.replace(/^\[|\]$/g, "")) ||
    !url.hostname.includes(".") ||
    /(^|\.)(localhost|local|internal|test|invalid)$/.test(url.hostname) ||
    url.pathname.replace(/\/$/, "") !== "/api"
  ) {
    throw new Error(
      "手机接口须为 https://实际域名/api，不接受 IP、本机地址、自定义端口或携带凭据的地址。",
    );
  }
  return { appid: value.appid, apiBase: url.origin + "/api" };
}
module.exports = { validatePhoneConfig };
