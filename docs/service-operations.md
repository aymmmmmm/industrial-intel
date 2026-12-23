# 服务托管、备份和手机接入准备

更新日期：2026 年 11 月 5 日。服务、域名解析和 HTTPS 证书已配置，0.1.5 开发预览版已上传。域名首次备案当前处于腾讯云审核中，公网访问仍受阻断；云端内部接口正常不能替代手机访问验收。

## 当前部署

128 的 API、采集任务、生成任务和定时调度已从后台进程切换为 systemd 用户服务，设置开机启动和异常退出自动重启。用户 `ym` 已启用退出登录后保留服务。PostgreSQL、Redis 容器采用 `unless-stopped` 重启策略，Docker 已启用开机启动。

| 服务 | 职责 |
| --- | --- |
| industrial-intel.target | 统一启动或停止四个应用进程 |
| industrial-intel-infra.service | 启动现有数据库和队列，等待两者可用 |
| industrial-intel-api.service | 提供本机 8769 接口和后台 |
| industrial-intel-imports.service | 解析原文、采集与汇总调度任务 |
| industrial-intel-generation.service | 单并发生成文章与汇总 |
| industrial-intel-scheduler.service | 唯一的 Celery 定时调度进程 |
| industrial-intel-tunnel.service | 到云服务器的加密连接与自动重连 |
| industrial-intel-backup.timer | 北京时间每天 03:15 执行本机备份并加密复制到云端 |
| industrial-intel-monitor.timer | 每分钟采集独立运行状态 |

当前生成使用 DeepSeek `deepseek-flash`、`low`。现有生成上限、工作日日报与周五周报设置不变。服务启动不会主动执行恢复重投或增加模型调用测试。

```bash
systemctl --user start industrial-intel.target
systemctl --user status 'industrial-intel-*' --no-pager
systemctl --user stop industrial-intel.target
```

所有服务都从 `industrial-intel-runtime/current` 指向的代码快照运行；没有快照的新环境从安装目录运行。修改开发目录不影响线上服务。

停止应用不删除数据卷，也不停止独立的加密连接。安装命令为 `python3 scripts/install-services.py`；需要已有依赖、`.env`、数据库和用户 systemd 会话。开机运行还要求该用户启用 linger。安装前应核对实际主机和当前任务状态。

## 备份范围与使用

备份保存在本机 `data/backups/<UTC 时间>/`，目录权限 700，文件按 600 创建。每份包含：

- `database.dump`：PostgreSQL 自定义格式备份，包含文章、证据、汇总、成员和阅读状态等业务表。
- `originals.tar.gz`：原始网页和 PDF 文件。
- `manifest.json`：文件大小与 SHA-256 校验值。

备份先写入 `.partial` 目录，成功后改为完成目录；失败备份不会被检查工具当作完成备份。并发备份由文件锁阻止。SSH 私钥、模型登录凭据及 `.env` 不包含在备份内。

手动执行与检查：

```bash
systemctl --user start industrial-intel-backup.service
systemctl --user show industrial-intel-backup.service -p Result -p ExecMainStatus
TZ=Asia/Shanghai systemctl --user list-timers industrial-intel-backup.timer
```

本机备份完成后，由 `scripts/offsite-backup.py` 用 age 公钥加密，复制到云端 `/home/ubuntu/industrial-intel-backups/`。远端文件按 600 保存，SHA256 验证通过才标记完成。失败时保留本机备份，systemd 任务显示失败；可单独重试 `python3 scripts/offsite-backup.py data/backups/备份目录`。

128 恢复私钥为 `data/credentials/backup-recovery.agekey`（600）；云端不保存私钥。必须本人另存一份到独立的受控位置，才能应对 128 整机损坏。SSH/模型授权和 `.env` 不在业务备份内；重建服务还需要重新配置这些凭据。另存后执行 `python3 scripts/offsite-backup.py --confirm-recovery-key` 记录确认；更换备份公钥后需要重新确认。

每次异地备份校验通过后清理过期备份：最近 7 天全部保留，更早的每周保留最新一份，共 8 周，本机与云端相同。本机加密副本只保留最新一份。最新备份在本机或云端缺失时不清理。执行 `python3 scripts/offsite-backup.py --list-expired` 可只查看将清理的备份。

age 1.0.0 来自 Ubuntu 22.04 更新仓库的 `age` 包，解包安装到 `data/tools/age/`，不依赖系统 sudo。实际使用 `data/tools/age/usr/bin/age` 和 `age-keygen`。

异地恢复检查：

```bash
backend/.venv/bin/python scripts/verify-offsite-backup.py
```

该命令下载最近一次成功传输的密文，校验后在 128 解密，恢复到随机命名的临时数据库，验证结束清理临时文件和库，不覆盖正式数据库。[实际取回恢复结果](../artifacts/domain-pending/offsite-restore.json)确认 3 篇文章、2 份汇总、41 份原文和 3 个成员可恢复。

## 运行监测

后台“运行状态”每 30 秒读取监测结果。独立 systemd timer 每分钟写入 `data/operations/latest.json`，不依赖 Celery；超过 3 分钟显示未知。管理员接口为 `GET /api/admin/operations`，公网代理不开放。每小时将当前快照保存至 `data/operations/history/YYYYMMDDTHH.json`，时间为 UTC，保留八天；仅清理此目录中超过八天的运行快照，不删除备份、原文或业务记录。

监测分别列出云端内部转发与公网 HTTPS，从 128 检查正式域名健康接口。遇到腾讯云实际返回的备案阻断重定向时显示明确原因，其他网络失败不擅自判定为备案问题。汇总下次执行时间按北京时间显示，自动生成限额单独列示。

磁盘使用率按 `used / (used + available)` 计算，与普通用户可使用容量一致；80% 提醒、90% 异常。本次 128 约 96%，可用约 22 GB；没有清理其他项目。已启用来源、任务近期失败、过久处理、本地/异地备份年龄和云端密文校验分别展示。

```bash
systemctl --user start industrial-intel-monitor.service
systemctl --user list-timers industrial-intel-monitor.timer
journalctl --user -u industrial-intel-monitor.service -n 30
```

监测还检查日报是否连续没有内容、周报是否积压、模型账户是否可用、已发布文章的原文是否变化，以及下一年放假安排是否录入。

异常通过钉钉或企业微信群机器人通知。把机器人地址写入 `data/credentials/alert-webhook`，权限设为 600，下一分钟生效；钉钉机器人的安全设置选择自定义关键词“工业情报”。异常持续 5 分钟后发送一次，恢复时再发送一次，严重异常每 24 小时重复提醒。未配置地址时只在后台显示。

告警由 128 发出，128 整机断电或断网时无法发送。

## 已完成验证

1. 接管后四个应用进程均运行，API 可读取数据库。
2. 中断一次 API 进程，systemd 自动创建新进程，健康接口恢复正常；云端代理随后仍返回健康状态，未登录阅读为 401，后台入口为 404。
3. 实际备份恢复到随机命名的隔离数据库。恢复后的 3 篇已发布文章和 2 份已发布汇总通过应用读取函数验证；同时保留 2 个成员、2 条阅读状态、1 个专题关注，41 份原始文件归档可读。结束后删除临时数据库，没有覆盖正式库。
4. 备份服务通过 systemd 手动执行一次成功，日程配置已启用。
5. 云端 HTTPS 模板使用临时测试证书通过 nginx 配置检查，未监听公网端口，也未将测试证书用于正式服务。
6. 手机接入检查确认应用服务、连接、上传密钥和备份就绪，准确指出缺少实际 HTTPS 地址。

验证记录：

- [API 自动恢复](../artifacts/phone-readiness-20261104/service-recovery-check.json)
- [隔离数据库恢复](../artifacts/phone-readiness-20261104/backup-restore-check.json)
- [手机接入检查](../artifacts/phone-readiness-20261104/readiness.json)

没有重启 128 或云服务器，因此不把进程恢复测试等同于整机重启验收。未执行新的模型调用测试，也未改变任何文章或汇总的发布状态。

可重复执行恢复检查：

```bash
backend/.venv/bin/python scripts/verify-backup.py data/backups/实际备份目录
```

该命令只恢复到自动创建的临时库，不提供覆盖正式数据库的快捷操作。

## 备案通过后的步骤

1. 核对腾讯云备案接入状态并重新检查公网 HTTPS、健康接口、登录和受保护内容访问。
2. 使用已配置 AppID 与 request 合法域名，上传包含本轮网络恢复改动的独立手机工程。
3. 在实体手机 Wi-Fi 与移动数据下验证阅读、收藏关注、分享、重新登录及网络恢复。
4. 更新微信发布资料中的真机结果，核对小程序自身备案和实际服务类目后再安排提交审核。

本轮实施和连续观察起点见[备案等待期间实施方案与结果](filing-wait-work.md)。

## 持续验收与代码升级

现有分钟监测同时生成 `data/operations/readiness.json`，汇总真实自动日报/周报、重复链接跳过数、采集条目状态和小时记录覆盖；未发生的周报、无材料的空期次和内容生成成功分别表示。连续七天记录要求最近监测不超过三分钟、观察跨度至少七天且小时快照无超过两小时的缺口；服务异常仍在 attention 中单独列出，记录完整不等于服务健康或手机可用。

```bash
backend/.venv/bin/python scripts/runtime_audit.py --output artifacts/release-readiness/runtime.json
```

[代码升级与回退](release/upgrade-and-rollback.md)复用现有备份，隔离验证不会修改正式数据库。[发布检查表](release/acceptance-checklist.md)分别记录代码检查、模拟器和实际手机验收。
