# 128 微信开发者工具安装与实际运行验证

2026 年 11 月 3 日，北京时间。用户授权在 128 安装并直接完成验证，无需中途人工操作。

## 完成结果

已在 128 的 Ubuntu 22.04 x86_64 上安装并运行微信开发者工具 Linux 适配版，使用工具内置游客模式导入 `/home/ym/dev/industrial-intel/miniprogram`。基础库 3.17.6 已由工具从腾讯地址下载并校验。实际模拟器连接本机 8769 接口，读取三篇正式文章、一份阶段日报及一份周中汇总，完整阅读交互通过。

这是 [msojocs 的 Linux 适配项目](https://github.com/msojocs/wechat-web-devtools-linux)，不是腾讯发布的官方 Linux 安装包。本次证明该版本在当前 Ubuntu 环境中的运行结果，不能替代官方 Windows/macOS 工具、手机真机或正式微信身份的验收。

## 安装与运行

| 项目 | 实际值 |
| --- | --- |
| 工具版本 | 2.02.2609240-2；界面核心版本 2.02.2609240 |
| 发布包 | [GitHub 发布 v2.02.2609240-2](https://github.com/msojocs/wechat-web-devtools-linux/releases/tag/v2.02.2609240-2) 中的 amd64.deb |
| SHA256 | `ab91e72b0ddef489ccb023bc3bdca7c99292c1dab0fcf50f27710307fcaac58a`，与 GitHub 发布摘要一致 |
| 安装目录 | `/home/ym/.local/opt/wechat-devtools-2.02.2609240-2` |
| 显示组件 | Ubuntu 仓库的 Xvfb、xdotool、libxdo3，解压至 `/home/ym/.local/opt/wechat-display` |
| 显示环境 | 独立 `:99`，1440 × 1000，Xauthority 认证，禁止 X11 TCP 监听 |
| 配置与日志 | 项目 `data/wechat-devtools/`；用户配置目录链接到这份配置 |
| 调试入口 | `127.0.0.1:9420`，只供本机自动验证 |
| 业务接口 | `http://127.0.0.1:8769/api` |
| 身份 | 工具游客模式，应用使用普通成员 `miniprogram-review` |

安装采用下载并解压到用户目录的方式，不需要管理员密码，没有修改系统桌面、安装系统服务或改动其他应用。工具和虚拟显示保持运行。工具附带的 Node HTTP 服务通过 `scripts/wechat/bind-local.cjs` 限制为本机回环地址，已检查实际监听状态；未修改系统防火墙或代理。

```bash
cd /home/ym/dev/industrial-intel
python3 scripts/wechat-devtools.py status
python3 scripts/wechat-devtools.py start
# 不需要运行时：
python3 scripts/wechat-devtools.py stop
```

这些命令管理本项目登记的工具与显示进程，不安装开机启动。安装包来源和校验结果见 [下载记录](../artifacts/devtools-validation-20261103/download.json)。当前工具 CLI 包装脚本存在参数偏移及配置路径兼容问题，本次使用图形界面完成导入，再通过其本机调试接口执行交互；没有启用 CLI 服务端口。

## 工程配置

`project.config.json` 保持 `touristappid` 和 `urlCheck=true`；开发者工具补充了常规编译选项。仅不入库的 `project.private.config.json` 设置 `urlCheck=false`，用于本机 HTTP 接口联调；这不是正式发布配置。

本地 `compileHotReLoad=false`。现有构建会先重建 `dist/`，在开发者工具监控中间状态时会暂时报组件找不到；构建完成后完整编译即可恢复。当前操作顺序为：

```bash
cd /home/ym/dev/industrial-intel/miniprogram
npm run build
```

构建完成后在工具中执行“编译”（当前快捷键 Ctrl+R）。不要把构建过程中的热更新错误当成最终编译结果。本次在完整编译后执行验证，没有组件注册缺失或小程序运行错误。

## 发现并修复的问题

| 实际问题 | 修复 | 验证结果 |
| --- | --- | --- |
| 微信原生按钮默认宽度为 184px，今日页两个标签右边界达到 404px，超过 390px 视口 | 在共享 WXSS 显式重置非 mini 按钮的宽度和外边距 | 标签按内容宽度排列；六类页面截图未发生整页横向溢出 |
| 跳转传入 `field%3Aphm`，详情页再次编码成 `%253A`，真实接口返回专题不存在 | 专题页初始化时解码一次；非法编码显示“专题链接无效” | 振动与 PHM 专题详情、文章列表和关注请求成功；新增两个回归用例通过 |

## 实际模拟器验证

在工具运行的微信基础库和实际页面中执行，网络使用真实 `wx.request` 与正式数据库。没有用模拟 HTTP 响应替代这些结果。

| 流程 | 实际结果 |
| --- | --- |
| 团队登录 | 实际输入控件提交专用成员账号，服务端返回成功；今日显示三篇文章与日报 |
| 今日 | 每日摘要、最新文章、PHM 分类和正文跳转正常；分类筛选状态在返回及重新登录后保留 |
| 文章 | 读取发布版本 2，解读、洞察和表格正常渲染；来源弹层能打开和关闭 |
| 原文复制 | 点击复制链接后，使用实际 `wx.getClipboardData` 核对链接一致 |
| 收藏 | 收藏、取消及恢复均保存到服务端，“我的收藏”显示一篇 |
| 专题 | 领域、产品、机构、技术主题可切换；搜索 Litmus 返回一篇；专题详情及关注切换正常 |
| 周报 | 读取已发布周中汇总和三个主题；关联文章打开本期固定版本 2 |
| 我的 | 收藏、关注和阅读记录与服务端一致 |
| 通知偏好 | 开关保存后恢复原值；没有发送任何消息 |
| 退出和再次登录 | 今日清空正文并要求登录；再次登录后收藏和关注仍保留 |

页面按钮通过模拟器鼠标事件触发；文本通过实际输入元素的 input/change 事件录入。顶部四个页面通过工具内的底部导航切换；详情返回使用基础库 `wx.navigateBack`。这是自动化操作实际模拟器，不能据此声称验证了实体手机输入法、手势或系统剪贴板权限体验。

`npm test --prefix miniprogram` 的 12 个组件用例通过。完整开发者工具验证记录包含 9 组业务流程，捕获的小程序运行错误为 0。工具自身的游客能力提示和 Electron 警告另行存在，不描述为整个工具没有任何警告。

[交互结果与页面宽度](../artifacts/devtools-validation-20261103/interaction-results.json) · [开发者工具桌面](../artifacts/devtools-validation-20261103/desktop.png)

专用账号保留一项收藏和一项关注，通知偏好已恢复；密码只保存在 `data/miniprogram-review-credentials.json`，未写入源码或验证文档。

当前页面用下面的命令逐页检查并截图，运行前须在开发者工具中完整编译：

```bash
node scripts/wechat/verify-pages.cjs artifacts/pages
```

## 查看与未验证范围

[现有本机预览](http://127.0.0.1:8772/) 已换为真实开发者工具截图，当前转发页面刷新即可。它是截图浏览器，不是远程操作开发者工具的入口。截图服务代码为 `scripts/wechat/preview.py`，仅监听回环地址。

- [今日](../artifacts/devtools-validation-20261103/today.png)
- [专题](../artifacts/devtools-validation-20261103/topics.png)
- [周报](../artifacts/devtools-validation-20261103/weekly.png)
- [我的](../artifacts/devtools-validation-20261103/me.png)
- [文章](../artifacts/devtools-validation-20261103/article.png)
- [周报详情](../artifacts/devtools-validation-20261103/report.png)

游客模式没有微信账号登录或实际 AppID。微信身份绑定、合法域名与 HTTPS、实体手机阅读、分享接收、订阅授权、消息送达和上传发布仍未完成。本次没有新增模型调用、发布新内容、发送消息、提交或推送代码。
