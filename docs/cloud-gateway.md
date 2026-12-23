# 手机访问入口：云服务器与 128 的连接

## 当前部署

用户的个人小程序 AppID 为 `wxd0654a28376cf863`。云服务器位于北京六区，实例 `INSTANCE_ID`，公网 IP 为 `GATEWAY_HOST`，系统为 Ubuntu 24.04。128 继续运行应用、数据库、采集和内容生成。

`api.msg4anym.cn` 已解析到 `GATEWAY_HOST`，正式 Let's Encrypt 证书已签发，云端 443 服务和自动续期已启用。云端本机能够通过域名和可信证书访问后端。

2026年11月16日用户确认ICP备案通过。128直接经公网域名完成TLS 1.3证书校验，健康、登录、文章、专题、个人信息、日报及周报接口均正常。管理接口及接口文档返回404，退出后的会话返回401。公网访问已恢复；实体手机验收仍待完成。

小程序0.1.5已上传开发版本，request合法域名和上传IP白名单已由用户保存。手机工程包含阅读状态和网络恢复功能；当前公网接口验证不等于实体手机验证。

## 数据请求路径

当前验证路径：云服务器 `127.0.0.1:18770` 的 nginx → 云服务器 `127.0.0.1:18769` 的 SSH 转发 → 128 的 `127.0.0.1:8769` API。

128 主动连接云服务器的 SSH 端口，不需要修改公司路由器或开放 128 的入站端口。HTTPS 容器已接入同一转发目标；原回环网关保留用于内部运行监测。

| 组件 | 已部署位置与限制 |
| --- | --- |
| 自动重连 | 128 用户服务 `industrial-intel-tunnel.service`，启动后保持连接；断线后自动重试 |
| 转发账号 | 云服务器 `intel-tunnel`，禁止密码登录、交互终端和命令会话，仅允许在 `127.0.0.1:18769` 建立远程监听 |
| 部署账号 | 云服务器 `ubuntu`，使用项目专用部署密钥；与长期运行的转发密钥分开 |
| nginx | 云端容器 `industrial-intel-gateway`，仅监听 `127.0.0.1:18770`，只读文件系统，128MB 内存上限及日志滚动 |
| 接口范围 | 健康检查、账号会话、成员阅读、已发布汇总；其他路径返回 404，内容接口仍须登录 |

云服务器没有将 18769 或 18770 绑定到公网地址。公网 80 用于 ACME 验证，443 用于 HTTPS。内部检查使用 HTTP，但跨主机通信经过 SSH 加密；内部检查不能替代手机 HTTPS 验收。

## 文件与运行管理

- `deploy/gateway/install-tunnel.sh`：在云端配置受限转发账号，执行前需提供专用公钥路径。
- `deploy/gateway/industrial-intel-tunnel.service`：128 的用户服务配置，已安装至 `~/.config/systemd/user/` 并启用。
- `deploy/gateway/nginx-internal.conf`：内部检查代理配置，云端部署路径为 `/opt/industrial-intel/nginx-internal.conf`。
- `deploy/gateway/compose.yaml`：与当前容器配置对应的维护文件。当前容器由 `docker run` 创建，后续改由 Compose 管理时须有计划地替换当前同名容器，不能直接重复创建。
- `data/phone-gateway.json`：实例和接入状态，排除在版本控制之外。
- `data/credentials/phone-gateway-ed25519`、`phone-tunnel-ed25519`：本机部署及转发私钥，权限 600，不上传至云服务器或小程序。

在 128 查看连接状态：

```bash
systemctl --user status industrial-intel-tunnel.service
journalctl --user -u industrial-intel-tunnel.service -n 30
```

停止连接：`systemctl --user stop industrial-intel-tunnel.service`。恢复连接：`systemctl --user start industrial-intel-tunnel.service`。

云服务器上的 nginx 配置修改后，先通过 `docker exec industrial-intel-gateway nginx -t` 检查，再通过 `docker exec industrial-intel-gateway nginx -s reload` 加载。镜像挂载文件只读，配置应在宿主机维护。登录接口按来源地址限制为每分钟 10 次，规则在 `deploy/gateway/nginx-public.conf`，修改后需同步到云服务器。

128 已启用用户服务退出登录后继续运行。API、采集、生成和调度已接入 systemd；API 异常退出自动恢复已验证。128 重启后的完整恢复尚未验收。每日备份和恢复验证见[服务托管与备份](service-operations.md)。

## 实际验证结果

已通过云端代理完成真实账号登录，读取 3 篇已发布文章、1 份日报和 1 份周报及各自详情，读取专题、个人概览和偏好，再退出登录。未登录阅读返回 401，后台、接口文档和 OpenAPI 路径返回 404。没有修改文章、汇总或个人收藏关注。

终止一次专用 SSH 转发进程后，用户服务自动启动新进程，云端代理的健康接口恢复成功。仅验证了连接进程故障恢复，未重启云服务器或 128。

结果见 [gateway-check.json](../artifacts/phone-readiness-20261104/gateway-check.json)。正式证书的云端本机检查见 [official-tls-cloud-check.json](../artifacts/phone-readiness-20261104/official-tls-cloud-check.json)。2026年11月16日公网恢复验证见本机 `artifacts/icp-passed-20261116/public-access.json`；真实手机验收尚未完成。

## HTTPS 与续期

- 公网容器：`industrial-intel-https`，独立于回环网关；配置 `/opt/industrial-intel/nginx-public.conf`。
- 80 端口仅供 ACME 验证，其余路径返回 404；443 仅转发健康、成员会话与阅读接口，后台和文档路径返回 404。
- 证书：`/etc/letsencrypt/live/api.msg4anym.cn/`；私钥留在云端，不进入仓库或小程序。
- 当前证书到期：2027-02-02 10:28:49（北京时间）。签发时未向 CA 提供联系邮箱。
- `certbot.timer` 已启用；成功续期后运行 `/etc/letsencrypt/renewal-hooks/deploy/industrial-intel-nginx`，检查并重新加载 nginx。
- 本轮续期演练未通过：测试签发服务连接被重置（Connection reset by peer）。正式证书不受影响；定时器已启用，但续期演练需要重试确认，不能视为已验证成功。

现有两个容器均由 docker run 创建，Compose 文件反映配置但不能未经计划直接重复创建同名容器。

## 微信接入状态

- 用户已在微信后台保存 request 合法域名 `https://api.msg4anym.cn`，并启用上传 IP 白名单 `GATEWAY_HOST`。
- 手机接口配置为 `https://api.msg4anym.cn/api`；域名校验开启。
- 开发版本0.1.5已上传；临时预览码不等于长期体验版入口，也不表示已提交审核或正式发布。
- 由管理员微信扫码，使用 reader01 登录，首次修改密码后验证四个主页面和阅读交互。手机实际结果仍待用户反馈。

上传和预览证据见[手机发布说明](phone-release.md)。
