# 工业情报小程序日报与微信通知交接单

核对时间为 **2026 年 12 月 2 日 14:13，北京时间**。本单覆盖本轮日报供应恢复、前一轮微信订阅回执修复，以及两者的生产验收。

## 已确认的事实

**小程序内容已恢复自动发布。微信通知仍在等待有效授权。**

| 环节 | 已确认的结果 | 依据 |
| --- | --- | --- |
| 早间日报 | 11 月 30 日、12 月 1 日、12 月 2 日的 08:30 定时日报均为空期次。 | 生产 `digest_issues` 记录显示 `scheduled / empty`。 |
| 文章自动发布 | 12 月 2 日 14:05:30，LACE 不规则时序预测文章通过独立审核后自动发布。FSE 频谱蒸馏文章已恢复为草稿，仍需通过发布检查。 | 生产文章版本及独立审核记录。 |
| 阶段摘要与公开阅读 | 12 月 2 日 14:06:32，定时任务自动发布阶段摘要，收录 LACE 一篇。公开阅读接口返回该期，期次 ID 为 `9f7c48a8-8f9e-4ae8-ae81-497138d94829`。 | `publication_tick` 日志、生产期次记录、[小程序「今日」使用的公开日报列表接口](https://api.msg4anym.cn/api/digests?kind=daily&compact=true&limit=1)。 |
| 微信通知 | 发送已启用，日报模板可用，`reader01` 已绑定微信并开启日报偏好。有效授权为 **0 次**，只有 1 条旧的待确认记录，`wechat.consent` 审计为 0。该阶段摘要通知处于 `blocked`，尝试次数为 0。 | 生产订阅授权、审计和通知记录。当前缺少有效授权，服务端尚未调用微信发送接口。 |
| 小程序构建 | 0.1.13 已生成预览包，包含授权回执保存与补传。微信管理员侧的正式版本状态需以公众平台为准，该预览构建记录为未提审、未发布、未做真机验收。 | [0.1.13 预览构建记录](/home/ym/dev/industrial-intel/artifacts/phone-release-0.1.13/preview-result.json)。 |

服务端能确认授权未登记。目前没有证据判断上次手机点「允许」之后，微信回调是否返回了接受结果，或者结果已返回但没有保存到服务端。公开接口验证也只证明「今日」的读取数据已更新，手机界面与微信实收需各自验收。

排查确认了三个供稿问题。自动生成的候选范围比日报使用的来源日期范围宽。生成名额紧张时，早到的同类来源可能占满全天名额。部分草稿因引文格式差异或审核指出的局部问题停在生成、返修阶段。12 月 2 日已核对的样本中，调整后的选题顺序在五篇 arXiv 候选后留出一个名额给中控技术候选。引文修复回放了五个失败任务，其中两篇保存的输出通过原文校验，其余仍需按原有流程处理。

## 本轮部署与改动文件

128 的 API、采集及发布处理进程、生成进程使用 [当前运行快照](/home/ym/dev/industrial-intel-runtime/current)，指向 `20261202-editorial-recovery`。Celery 定时调度进程从开发仓库的 `backend` 启动，采集、发布、日报与通知队列均有实际执行日志。快照与原生产环境共用配置和业务数据。

本轮实际部署的五个源码文件相对于 `20261127-subscription-receipts` 如下。文件指向生产快照，便于和开发工作区逐一核对。

| 文件 | 改动 |
| --- | --- |
| [backend/app/collection.py](/home/ym/dev/industrial-intel-runtime/20261202-editorial-recovery/backend/app/collection.py) | 统一来源日期的筛选。原文日期须在当天或此前 7 天内，并在创建自动生成任务前复查。 |
| [backend/app/collection_selection.py](/home/ym/dev/industrial-intel-runtime/20261202-editorial-recovery/backend/app/collection_selection.py) | 排序时先选直接相关内容，再考虑类别、发布机构和新近程度。缺少类别或机构变化时，04:00 前为其他候选保留最后一个生成名额。 |
| [backend/app/collection_worker.py](/home/ym/dev/industrial-intel-runtime/20261202-editorial-recovery/backend/app/collection_worker.py) | 在处理待生成队列时应用上述规则，结合已用额度和当天已选内容判断何时暂缓候选。04:00 后正常使用剩余名额。 |
| [backend/app/content_recovery.py](/home/ym/dev/industrial-intel-runtime/20261202-editorial-recovery/backend/app/content_recovery.py) | 将独立审核指出的可定位问题限制到具体字段、正文块或图解。保留原来有效的内容和证据，修订版重新独立审核。提供本地重验入口，可回收已保存且重新通过原文校验的模型输出。现有定时流程仅调用自动修订，失败输出重验由运维显式调用。 |
| [backend/app/generation.py](/home/ym/dev/industrial-intel-runtime/20261202-editorial-recovery/backend/app/generation.py) | 针对同一原文段落内的句号前空格差异，仅在存在唯一可定位的原句时恢复逐字引文。 |

本轮保留上一轮服务端订阅修复，以及小程序 0.1.13 预览使用的客户端改动。

| 文件 | 改动 |
| --- | --- |
| [backend/app/notifications.py](/home/ym/dev/industrial-intel-runtime/20261127-subscription-receipts/backend/app/notifications.py) | `POST /api/reader/notifications/confirm` 以同一回执编号登记一次有效授权并写审计。发送前遇到可重试故障时释放授权，按间隔和次数限制重试。 |
| [miniprogram/src/lib/subscription-receipts.ts](/home/ym/dev/industrial-intel-runtime/20261127-subscription-receipts/miniprogram/src/lib/subscription-receipts.ts) | 缓存微信返回的接受回执，按账号、接口和模板恢复；重复上传同一回执使用原编号。 |
| [miniprogram/src/pages/personal/index.ts](/home/ym/dev/industrial-intel-runtime/20261127-subscription-receipts/miniprogram/src/pages/personal/index.ts) | 通知页重试保存已有回执，服务端确认后刷新可用次数。 |
| [miniprogram/src/pages/personal/index.wxml](/home/ym/dev/industrial-intel-runtime/20261127-subscription-receipts/miniprogram/src/pages/personal/index.wxml) | 显示授权保存、可用次数及失败提示。 |

随快照更新的检查文件为 `test_collection.py`、`test_collection_selection.py`、`test_content_recovery.py`、`test_morning_reader_impact.py` 和 `test_paper_source.py`，新增 `test_saved_quote_recovery.py`，位置均在[快照的后端测试目录](/home/ym/dev/industrial-intel-runtime/20261202-editorial-recovery/backend/tests)。上一轮在隔离 PostgreSQL 上运行的 18 项检查全部通过。微信回执去重和定时发送已做模拟验证。真实发送与手机实收仍需核对。

[当前部署清单](/home/ym/dev/industrial-intel-runtime/20261202-editorial-recovery/release.json) 记录了上一版路径和五个文件的 SHA-256。开发仓库在 `codex/first-batch`，本地 `HEAD` 与已取回的 `origin/main` 都是 `2bd7140`，工作区还有多轮未提交的改动。五个已部署源码文件均不同于该提交。其中四个与当前工作区逐字一致，`collection.py` 仍有差异，涉及 RSS 链接校验和发现候选关联。交接时以生产快照为准，后续按改动归属核对后再提交。本文是本次新增的交接文档。

本轮快照保留了管理后台及小程序的现有源码和构建结果，并省去了上一版内的一份临时手机构建副本、小程序依赖目录链接及部分缓存。独立保存的 0.1.13 预览记录仍可查。

## 尚未完成

| 事项 | 接手后的验收点 |
| --- | --- |
| 验证真实授权 | 在原来授权的同一部手机打开 0.1.13 的「我的 → 通知与订阅」。先由新版补传已有回执，再查生产是否出现对应的 `wechat.consent` 和该模板的 `accepted`。仅在确认手机没有可补传回执时，才需重新授权一次。 |
| 验证真实推送 | 等符合条件的当期日报由定时任务处理，同时核对通知记录 `sent`、授权被消耗一次、手机确实收到并可点开该期。微信接口成功和手机实收分别记录。 |
| 验证下一次固定时间的更新 | 下一次日报为 12 月 3 日 08:30，周报为 12 月 4 日 17:00。核对早间期次、是否有符合条件的已发布文章、自动发布记录和公开接口。12 月 2 日自动发布的是下午阶段摘要，早间连续供稿能力还需后续工作日验证。 |
| 对齐 Git 与实际部署 | 先将部署清单中的文件与工作区逐一对照，补齐对应测试和文档的归属，准备独立提交。正式版需要单独核对公众平台版本，届时再确认是否用包含回执修复的构建提审。 |

## 约束

- 以北京时间执行。日报周一至周五 08:30，周报周五 17:00，目前按星期执行，尚无节假日及调休日历。工作日每日目标 1–3 篇，优先直接相关内容，供应不足时可用相近主题。缺少合格来源时保留空期次，供稿在截止后恢复则交由当日阶段摘要流程处理。
- 文章和汇总通过检查后自动发布。正文已经说明的适用条件可保留，证据不符、无法定位的审核问题或人工暂停留待审核。自动修订只处理近期未发布的稿件，工作日最多 3 次，同一篇最多 2 次，修订后重新接受独立审核。
- 日报微信通知只在期次所属北京时间当天发送，每个账号每天最多一条，优先当天较新的合格期次。微信发送前还要核对作用于本模板的一次性授权，以及来源日期在期次当天和此前七天内。跨日通知按过期处理，发送结果不明时避免重复发送。
- 保留真实微信授权边界。通知偏好、账号绑定和待确认记录各自有独立含义；后台只能登记手机返回的接受回执。已保存回执优先自动补传，授权可用于一条对应模板的通知。
- 生产文章生成沿用现有 DeepSeek 配置，当前模型为 `deepseek-flash`。本轮沿用现有生成额度和微信配置。交接材料仅记录配置位置和状态，密钥与私人识别信息保留在服务端受限文件中。

## 快速核对入口

- [日报与周报规则](/home/ym/dev/industrial-intel/docs/digests.md)、[微信通知规则与失败状态](/home/ym/dev/industrial-intel/docs/notifications.md)、[服务运行说明](/home/ym/dev/industrial-intel/docs/service-operations.md)。
- 看定时处理日志可运行 `journalctl --user -u industrial-intel-imports.service --since today --no-pager`，依次查找 `collection_tick`、`publication_tick`、`digest_tick`、`notification_tick`。通知任务执行成功表示本轮处理结束，实际发送结果以具体通知记录为准。
- 核对线上读取时先查公开日报列表里的期次和收录数，再核对文章详情。核对发送时用同一个账号、同一期次 ID 关联授权审计和通知状态，最后对照手机实收。
