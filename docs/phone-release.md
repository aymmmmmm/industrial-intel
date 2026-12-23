# 手机预览与发布状态

更新于 2026 年 12 月 23 日（北京时间）。

| 项目 | 当前状态 |
| --- | --- |
| AppID | wxd0654a28376cf863 |
| 正式接口 | https://api.msg4anym.cn/api；ICP备案已通过，公网 HTTPS、游客阅读和受保护接口已验证 |
| 已上传的开发版本 | 0.2.0，12 月 23 日上传并生成手机预览 |
| 0.2.0 包含 | 重新设计的界面：底部导航为今日、发现、我的；增加微信登录、到期自动续登和今日页订阅入口。依赖 12 月 23 日上线的后端 `f852d86` |
| 域名校验 | 开启，未跳过 TLS 校验 |
| 0.1.13 包含 | 「今日」默认显示当天且原文符合时效的摘要，历史内容可从「全部文章」查看。另有专题、周报、我的、图解与原文依据、页面缓存、网络恢复、微信绑定与单次订阅、搜索、免登录阅读及按需登录的收藏和关注 |
| 微信通知 | 日报模板和发送已启用，已有阅读账号绑定。微信返回允许后按本次回执编号登记授权。保存中断后回到同一账号的通知页会尝试继续保存。新版真机授权和收信待验收。[接入状态](notifications.md) |
| 真机验收 | 0.2.0：12 月 23 日用户在手机上检查后反馈正常。线上记录可确认账号密码登录、日报订阅登记和文章状态保存；微信登录接口没有收到真机请求，订阅后的收信待 12 月 24 日日报核对。0.1.13：11 月 24 日通过手机预览打开日报、阅读文章并放大原图。[验证记录](reader-delivery-20261124.md) |
| 版本用途 | 开发预览使用临时码。体验版与正式发布状态以微信公众平台「版本管理」为准 |

[0.2.0 上传回执](../artifacts/phone-release-0.2.0/upload-result.json) · [0.2.0 预览回执](../artifacts/phone-release-0.2.0/preview-result.json) · [0.1.13 上传回执](../artifacts/phone-release-0.1.13/upload-result.json) · [0.1.13 预览回执](../artifacts/phone-release-0.1.13/preview-result.json)

## 验证

缓存、账号隔离、弱网保留内容、撤回内容、图解和主动订阅由组件测试覆盖。128 上的微信开发者工具曾验证真实文章导航、固定底栏、原文弹层及四个主页面。[交互优化记录](miniprogram-ux-20261104.md) · [真机阅读与公网接口结果](reader-delivery-20261124.md)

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
INTEL_WECHAT_VERSION="$phone_version" INTEL_WECHAT_CI_PROXY=http://127.0.0.1:18871 \
  node scripts/wechat/release.cjs upload "$phone_project_dir"
INTEL_WECHAT_VERSION="$phone_version" INTEL_WECHAT_CI_PROXY=http://127.0.0.1:18871 \
  node scripts/wechat/release.cjs preview "$phone_project_dir"
```

将 `phone_version` 设为本次版本号，将 `phone_project_dir` 设为构建输出的独立手机工程目录，再建立专用转发。上传入口会核对 AppID、HTTPS 地址与域名校验。每次升级保存回执。

## 公网恢复与后续验收

2026年11月16日，用户确认ICP备案通过。128直接经公网域名完成TLS证书校验、登录、文章列表与正文、专题、个人概览与偏好、日报及周报列表与详情读取。管理接口、接口文档和OpenAPI返回404；本轮已改为未登录和会话过期可读取已发布内容，个人设置仍返回401。没有修改内容或发送通知。结果见本机 `artifacts/icp-passed-20261116/public-access.json`，这不替代实体手机验收。

1. 核对微信公众平台的体验版、审核和发布状态。
2. 用手机在 Wi-Fi 和移动数据下验证四个页面、正文、原文引用、收藏关注、分享返回、会话与弱网恢复。
3. 用已配置的日报模板完成微信绑定和一次订阅，验证实际收到通知和点击后的跳转。
4. 核对小程序自身备案、名称、类目和隐私资料，完成实际手机截图后再安排正式审核。

服务器、网络、域名与续期说明见 [云服务器接入](cloud-gateway.md)；凭据与模板说明见 [微信通知](notifications.md)。
