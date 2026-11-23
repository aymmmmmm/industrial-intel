# 手机预览与发布状态

更新于 2026-11-23（北京时间）。

| 项目 | 当前状态 |
| --- | --- |
| AppID | wxd0654a28376cf863 |
| 正式接口 | https://api.msg4anym.cn/api；ICP备案已通过，公网 HTTPS、游客阅读和受保护接口已验证 |
| 最新开发版本 | 0.1.6；已上传，11月23日17:10生成临时预览码 |
| 独立工程 | artifacts/phone-builds/miniprogram-Pmhjnn |
| 域名校验 | 开启，未跳过 TLS 校验 |
| 已包含 | 今日、专题、周报、我的、图解与原文依据、页面缓存、网络恢复、微信绑定与单次订阅入口、阅读导航与底栏、专题关注与搜索优化、免登录阅读，收藏和关注按需登录 |
| 微信通知 | 密钥已验证，模板与类目列表为空；发送关闭 |
| 真机验收 | 游客阅读通过组件测试和公网接口验证，实体手机尚未验证 |
| 本次平台操作 | 仅上传开发版本和生成临时预览码，未执行提审或正式发布 |

[上传回执](../artifacts/phone-release-0.1.6/upload-result.json) · [预览回执](../artifacts/phone-release-0.1.6/preview-result.json) · [预览二维码](../artifacts/phone-release-0.1.6/preview.jpg)。最新预览码于2026年11月23日17:10（北京时间）生成。临时预览码不是长期体验版入口。

## 验证

类型检查和 35 项组件交互测试通过，包括缓存、账号隔离、弱网保留内容、会话失效、撤回内容、图解、通知未配置与主动订阅。官方 miniprogram-ci 上传及预览均成功，包大小 114648 字节。128 上的微信开发者工具已验证真实文章导航、固定底栏、原文弹层及四个主页面，详见 [交互优化](miniprogram-ux-20261104.md)。以上不能代替真实手机验收。

今日、专题、搜索、文章和汇总均可免登录阅读。收藏、关注、阅读记录及通知设置需要阅读账号；管理操作仍需管理员登录。本地后台为 `http://127.0.0.1:8769`，密码不写入本文。账户首次改密和密码重置沿用现有流程。原生开发者工具安装与本地联调见 [开发者工具记录](wechat-devtools-20261103.md)。

## 后续构建与上传

在项目根目录执行：

```bash
npm run typecheck --prefix miniprogram
npm test --prefix miniprogram
npm run build:phone --prefix miniprogram
```

使用输出的独立 phone-builds 工程上传，不能上传本地调试配置。上传私钥保留在 `data/credentials/wechat-upload.key`。CI 使用云端回环代理与 SSH 专用转发，出口为已加入微信白名单的云服务器；代理仅允许 CONNECT 到 servicewechat.com:443，限时运行，完成后关闭。不得把它配置成全局代理。

```bash
INTEL_WECHAT_VERSION=0.1.6 INTEL_WECHAT_CI_PROXY=http://127.0.0.1:18871 \
  node scripts/wechat/release.cjs upload artifacts/phone-builds/miniprogram-Pmhjnn
INTEL_WECHAT_VERSION=0.1.6 INTEL_WECHAT_CI_PROXY=http://127.0.0.1:18871 \
  node scripts/wechat/release.cjs preview artifacts/phone-builds/miniprogram-Pmhjnn
```

上述命令要求专用转发已经建立。上传入口只接受项目的独立手机工程，核对 AppID、HTTPS 地址和域名校验；不提交审核或正式发布。每次升级应填写新版本号并保存回执。

## 公网恢复与后续验收

2026年11月16日，用户确认ICP备案通过。128直接经公网域名完成TLS证书校验、登录、文章列表与正文、专题、个人概览与偏好、日报及周报列表与详情读取。管理接口、接口文档和OpenAPI返回404；本轮已改为未登录和会话过期可读取已发布内容，个人设置仍返回401。没有修改内容或发送通知。结果见本机 `artifacts/icp-passed-20261116/public-access.json`，这不替代实体手机验收。

1. 公网接口验证已通过；小程序平台审核和实体手机验收仍需分别完成。
2. 用手机在 Wi-Fi 和移动数据下验证四个页面、正文、原文引用、收藏关注、分享返回、会话与弱网恢复。
3. 在实际服务类目下配置可用订阅模板，绑定微信并由用户主动授权，再验证通知及文章跳转。
4. 核对小程序自身备案、名称、类目和隐私资料，完成实际手机截图后再安排正式审核。

服务器、网络、域名与续期说明见 [云服务器接入](cloud-gateway.md)；凭据与模板说明见 [微信通知](notifications.md)。
