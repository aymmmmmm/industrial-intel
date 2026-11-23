# 工业情报应用

应用提供原文导入、模型自动生成、证据核对和自动发布，以及基于已发布文章的日报和周报。新文章通过来源与模型检查后进入工作日排期；定时汇总检查通过后发布，异常保留草稿。成员接口只能读取已发布版本。详见[自动发布方案与运行说明](docs/automatic-publication-20261116.md)。

## 当前能力

| 部分 | 已实现 | 边界 |
| --- | --- | --- |
| 原文 | 人工链接导入、网页与表格、arXiv 全文、PHM Society 公开 PDF、页码、日期及版本 | PDF 图表、扫描件和复杂表格仍需人工核对；不绕过登录和付费限制 |
| 证据 | 从实际正文块保存摘录、事实、证据性质、限制及定位 | 摘录必须与原文一致；人工填写的事实仍需内容审核 |
| 文章 | 结构化编辑、原文定位、版本差异、独立重新生成候选稿、版本检查、自动排期发布和撤回 | 自动检查不能保证零错误；来源变化、具体问题及人工暂缓保留处理 |
| 小程序 | 今日、专题、周报、我的及正文来源；服务端收藏、关注、阅读和通知偏好 | 0.1.5 已上传；ICP 已通过，公网接口和手机阅读已验证；订阅消息待模板和用户授权 |
| 权限 | 本地账号、管理员与成员权限、会话、停用即时生效、操作记录 | 微信绑定用于订阅通知；阅读免登录，个人收藏与关注仍需已有账号，不开放微信自动注册 |
| 运行 | PostgreSQL、Redis、Celery 导入任务、失败原因、有限重试和恢复命令 | 固定采集、关键词发现、汇总与通知调度已接入；通知待模板和用户单次授权 |
| 固定采集 | 已验证栏目定时发现、近期筛选、链接与正文去重、自动生成待审核草稿 | 每日自动任务上限、失败单独处理；语义事件合并和同址更新检测尚未实现 |
| 汇总 | 工作日日报、周五周报、文章版本固定、主题生成、预览编辑、来源检查及自动发布 | 仅从已发布文章选取；无合格材料不调用模型；法定节假日和调休尚未接入 |
| 新来源 | 中英文新闻搜索、候选去重、核对原始链接后导入 | 不把搜索摘要作为原文；不自动发布候选内容 |
| 通知 | 绑定微信、单次订阅、发布后排队、去重、失败处理、文章与汇总跳转 | AppSecret 已验证；模板列表为空，发送关闭 |
| 模型 | 通过 DeepSeek API 生成事实证据、解读、洞察和短摘要，保存待审核草稿 | 同时处理一篇；验证结构与摘录对应，另行对照来源检查事实与行业判断，异常留待人工处理 |

当前后台和原生小程序沿用既定原型。小程序已加入阅读导航、固定操作栏、专题关注反馈和搜索优化，见[交互优化记录](docs/miniprogram-ux-20261104.md)。`api.msg4anym.cn` 的域名和证书已配置，2026年11月16日用户确认ICP备案通过，公网HTTPS、登录与阅读接口已验证恢复，用户已确认手机可看到最新内容。0.1.6 开发版本已上传并生成预览码，支持免登录阅读；本次未执行提审或正式发布。见[当前手机发布状态](docs/phone-release.md)、[通知接入](docs/notifications.md)、[来源发现与复核](docs/discovery-and-review.md)和[本批验证记录](docs/batch-five-validation-20261104.md)。

## 本机查看

本地后台：[http://127.0.0.1:8769](http://127.0.0.1:8769)。接口文档：[http://127.0.0.1:8769/api/docs](http://127.0.0.1:8769/api/docs)。

开发过程中创建的随机管理员凭据保存在 `data/local-admin-credentials.json`，文件仅当前用户可读，且不进入 Git。该文件只用于当前本机开发环境；新环境请使用下述命令创建自己的账号。

数据库和 Redis 只绑定本机 `55439` 和 `56379` 端口，容器与卷使用 `industrial-intel` 项目名。接口也只绑定本机。当前执行主机为 192.168.0.128（tzzy-gpu），服务只监听该主机回环地址；API、任务与调度已由 systemd 用户服务托管，数据库及队列容器已配置自动重启。云服务器到 128 的加密连接已建立，公网 HTTPS 与登录后的阅读接口已验证；通知代码已部署，模板和授权未就绪，发送关闭。

## 从新环境启动

需要 Python 3.10 至 3.12、uv、Node.js 22.12 以上或 24、Docker 和 Compose。Python 的实际验证版本为 3.11.14，Node.js 为 24.11.1。依赖分别由 `backend/uv.lock` 和 `admin/package-lock.json` 锁定。

1. 将 `.env.example` 复制为 `.env`，为 PostgreSQL 设置独立密码，并同步修改 `INTEL_DATABASE_URL`。不要提交 `.env`。
2. 安装依赖并启动数据库。

```bash
make setup
make infra
make migrate
make admin-build
```

本机 Compose 命令为 `docker-compose`；其他环境若使用 `docker compose`，可按同一配置文件执行。数据卷应保留，不要使用带 `-v` 的停止命令作为日常重启方式。

3. 创建管理员，密码在终端中交互输入，不写进命令参数。

```bash
cd backend
.venv/bin/python -m app.cli create-member admin --name 管理员 --role admin
```

4. 从项目根目录启动接口、导入、生成及定时调度进程。固定采集的初始化与开关见下方运行说明。

```bash
make api
```

```bash
make worker
```

```bash
make generation-worker
```

后台静态文件由接口服务提供。修改前端后重新运行 `make admin-build`；日常前端开发也可以在 `admin` 中运行 `npm run dev`，访问 `http://127.0.0.1:5179`，接口请求会代理到本地服务。

当前 128 使用 systemd 托管。新环境安装托管服务可执行 `python3 scripts/install-services.py`，接管时会先停止旧调度并检查任务空闲。原管理入口在已托管环境中调用 systemd；未托管的开发环境仍使用本地进程：

```bash
python3 scripts/dev-services.py start
python3 scripts/dev-services.py status
python3 scripts/dev-services.py stop
```

托管服务日志通过 `journalctl --user -u industrial-intel-api.service` 等命令查看。未托管的开发环境仍写入 `data/logs/`。服务状态不代替数据库和实际接口结果，运维说明见[服务托管与备份](docs/service-operations.md)。

首次构建后台应在接口进程启动前完成。生产部署时需另行配置 HTTPS、正式域名、`INTEL_COOKIE_SECURE=true` 与实际允许的来源地址，本批本机设置不能直接作为公网发布配置。

## 使用流程

1. 在“原文导入”提交公开网页或 PDF 链接，查看等待、解析完成或失败状态。
2. 打开解析结果，核对日期、表格和提示；从正文块提取证据，填写事实、证据性质与限制。
3. 填写文章类别、发布机构和原文性质，选择“生成待审核草稿”。任务完成后打开草稿，核对解读、洞察、摘要和逐段引用。也可选择“整理为文章”手工编写。
4. 保存草稿并预览。新生成文章通过结构、证据、相关性和模型检查后进入排期；发现问题的版本在后台核对、修改或人工发布。
5. 发布后的文章可从成员接口读取。继续编辑只生成新草稿；重新发布前，成员仍读取旧的已发布版本。撤回后成员不能再读取正文。
6. 在“日报与周报”查看收录范围。定时汇总通过独立检查后自动发布；手动生成或编辑的汇总保留人工发布。北京时间周一至周五 08:30 生成日报、周五 17:00 生成周报；周一包含周末期间发布的文章。

事件标识使用规范原文链接、DOI 或明确的产品版本键。同一事件不能重复创建文章。URL 和原文内容版本去重已实现；跨站转载合并与语义去重属于后续内容处理工作。

## 模型自动生成

当前运行配置为 `DeepSeek / deepseek-flash / low`，文章、日报和周报使用同一适配器。详见 [DeepSeek 接入与验证](docs/deepseek-generation.md)。`.env` 只配置密钥文件路径，密钥保存在 `data/credentials/deepseek-api.key`，权限为 600，不进入源码、日志或业务备份。

每次任务冻结提供方、原文版本、提示词、模型、推理强度和输出结构。历史 Codex 任务保留原提供方；新任务使用 DeepSeek，失败时不自动切换提供方。任务和调用记录位于 `data/generations/<任务编号>/<执行次数>/`。每份原文版本只创建一个生成任务；失败任务由管理员手动重试，最多启动三次。生成任务不会覆盖已有文章；新稿交由独立的检查与发布流程处理。

DeepSeek 请求失败不自动重试。保存 API 返回的词元用量和最终正文，不保存推理文本或认证头。2026-11-04 真实 Litmus 原文验证共调用两次：首次输出不是合法 JSON，被拒绝；补充格式要求后第二次通过引用与结构校验，保存为待审核草稿。此结果不代表内容已完成人工审核。

```bash
cd backend
.venv/bin/python -m app.cli recover-generations
```

此命令重新投递等待任务，并把超过 32 分钟仍在执行的记录标记为中断；中断任务不会自动重新调用模型。

## 失败恢复与网络

导入任务保存在 PostgreSQL；Redis 队列不可用时，任务仍保留为等待状态。恢复任务进程后可在页面重新提交，或执行：

```bash
cd backend
.venv/bin/python -m app.cli recover-imports
```

恢复命令将超过五分钟仍处于处理中的任务标记为中断，并重新提交等待任务。失败任务每条最多执行三次；超过上限应先处理来源或环境问题。已经完成的任务重复投递不会重复解析；同一原文版本再次导入不重复保存。

导入器拒绝本机、内网和保留地址，对每次重定向重新检查，并将校验后的公网地址固定到实际连接，同时保留 HTTPS 主机名与证书校验。

部分代理环境使用 `198.18.0.0/15` 返回公网域名的替代地址，本机属于此情况。项目可配置 `INTEL_DNS_MODE=cloudflare`，仅使用固定的公共 DNS HTTPS 服务查询 IPv4 地址，再执行同样的地址检查。默认 `system` 不使用该服务。本机开发配置已启用该选项，未修改主机 DNS、代理或 Docker 网络策略；目标服务器应根据实际网络选择。该模式会把来源域名发送给公共 DNS 服务，不发送模型密钥或原文内容。

## 检查与开发资料

[持续供稿与辅助审核方案](docs/continuous-delivery-five-20261110.md) · [本轮实施和实际验证记录](docs/continuous-delivery-results-20261110.md)。


```bash
make check
make test
make admin-build
```

PostgreSQL 集成检查通过 `INTEL_TEST_DATABASE_URL` 指向独立的、名称以 `_test` 结尾的数据库。测试会清空该测试库中的应用表，禁止指定实际使用的数据库。普通 `make test` 使用临时 SQLite。

浏览器检查需后台和任务进程已启动，并存在本机管理员凭据文件：

```bash
cd admin
npm run test:e2e
```

基础流程检查真实导入 Litmus 公开文档，生成标明“联调验证”的人工文章，验证发布后撤回。导入记录、证据与已撤回测试文章保留，便于复查。浏览器检查不调用模型、不发送通知，不能作为内容质量验收。`generation-review.spec.ts` 与 `two-samples.spec.ts` 读取本机已保存的真实生成草稿，检查内容展示、引用和成员访问隔离；运行前需要对应的本机样本导出。

- [数据与接口说明](docs/api.md)
- [小程序工程与导入](miniprogram/README.md)
- [128 微信开发者工具安装与实际验证](docs/wechat-devtools-20261103.md)
- [手机体验版接入与交付](docs/phone-release.md)
- [云服务器与 128 的连接](docs/cloud-gateway.md)
- [服务托管、备份与恢复验证](docs/service-operations.md)
- [微信账号、权限和域名准备步骤](docs/wechat-owner-setup.md)
- [小程序与真实接口验证](docs/miniprogram-validation-20261103.md)
- [真实文章、日报周报发布及阅读交互验证](docs/publication-validation-20261103.md)
- [成员阅读接口](docs/member-reading-api.md)
- [第一批验证记录](docs/first-batch-status.md)
- [Codex 接入与运行说明](docs/codex-generation.md)
- [固定来源采集与运行说明](docs/fixed-source-collection.md)
- [日报、周报与审核说明](docs/digests.md)
- [日报和周报验证记录](docs/digest-validation-20261103.md)
- [本批采集验证](docs/collection-validation-20261103.md)
- [振动与 PHM、工业智能体生成验证](docs/generation-validation-20261103.md)
- [产品方案](docs/reference/product-plan.md)
- [开发计划](docs/reference/development-plan.md)
- [参考原型](docs/reference/prototype.html)
- [结构化参考样稿](configs/article-reference-samples.json)

参考样稿与候选来源不会自动写入正式数据库。`configs/source-candidates.json` 的 32 个带链接来源条目均保持未验证、未启用；它不是正在运行的采集列表。

日常阅读账号、密码管理、运行监测和异地备份见[本批实施结果](docs/domain-pending-implementation.md)；微信发布简介、隐私清单、图标和截图见[发布资料](docs/release/README.md)。

## Git 仓库范围

仓库保存后台、小程序、接口、数据库迁移、依赖锁定文件、部署脚本、配置示例、编辑技能和开发文档。环境变量、服务密钥、成员凭据、数据库、原文文件、生成记录、备份和构建产物保存在本机排除目录，不随 Git 提交。

文档中指向 `data/` 或 `artifacts/` 的链接是本地验证记录；新克隆的仓库不含这些文件。新环境应按配置示例设置自己的凭据并初始化数据库，不能依靠克隆代码恢复线上文章或账号。

## 自动检查与发布准备

GitHub 的 Project checks 工作流在 main、codex 分支推送和合并请求时运行，也可手动触发。检查后台静态规则及隔离测试、PostgreSQL 迁移和并发行为、后台构建、小程序类型与组件交互；只读仓库权限，不使用模型或微信密钥，不自动部署。

[本批方案](docs/release-readiness-plan-20261105.md) · [升级与回退](docs/release/upgrade-and-rollback.md) · [发布检查表](docs/release/acceptance-checklist.md) · [版本说明](docs/release/version-notes.md)。GitHub 构建产物保留七天，测试报告与实际手机验收分别记录。
