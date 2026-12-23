# 工业情报

自动收集工业 AI 方向的公开资料，写成带原文依据的中文文章，汇总成日报和周报，在微信小程序中阅读，并通过微信通知推送。

内容分四个方向：工业智能体、工业软件与平台、时序与故障诊断、工业落地案例。目标是每个工作日 1 至 3 篇；没有通过审核的文章不发布，当天可以空缺。

## 小程序界面

以下是界面原型，内容为已发布的真实文章。小程序按原型实现，页面说明见[小程序工程](miniprogram/README.md)，上传和手机检查情况见[手机预览与发布状态](docs/phone-release.md)。

| 今日 | 发现 | 文章 | 原文依据 |
| :---: | :---: | :---: | :---: |
| <img src="docs/images/miniprogram/today.png" width="200" alt="今日：按日期排列的文章和下一期日报的订阅入口"> | <img src="docs/images/miniprogram/discover.png" width="200" alt="发现：搜索、四个方向、周报和全部文章"> | <img src="docs/images/miniprogram/article.png" width="200" alt="文章：讲了什么、价值和前提、图解"> | <img src="docs/images/miniprogram/source.png" width="200" alt="原文依据：原文摘录和复制原文链接"> |

| 周报 | 搜索 | 我的 | 推送 |
| :---: | :---: | :---: | :---: |
| <img src="docs/images/miniprogram/weekly.png" width="200" alt="周报：每个主题的要点和关联文章"> | <img src="docs/images/miniprogram/search.png" width="200" alt="搜索：按文章、产品或机构查找"> | <img src="docs/images/miniprogram/me.png" width="200" alt="我的：收藏、阅读记录、推送和账号"> | <img src="docs/images/miniprogram/notice.png" width="200" alt="推送：日报、周报和重要文章的订阅"> |

## 从资料到推送

```mermaid
flowchart LR
  A[固定栏目采集] --> C[导入原文]
  B[新闻搜索] --> B2[核对原始链接] --> C
  C --> D[模型写稿] --> E[模型对照原文审核]
  E -->|通过| F[自动发布] --> G[日报和周报] --> H[微信通知]
  E -->|有意见| R[模型自动修订] --> E
  E -->|仍不通过| X[不发布，满 7 天删除]
```

| 环节 | 当前做法 | 限制 |
| --- | --- | --- |
| 采集 | `configs/fixed-sources.json` 列出 25 个栏目，定时读取，按链接、正文和事件去重 | 不绕过登录和付费限制。初始化命令只新增栏目，不修改已有配置 |
| 搜索 | 中英文新闻搜索，找到的线索核对原始链接后才能导入 | 线索不自动发布，超过 30 天未核实自动关闭 |
| 原文 | 网页、表格、arXiv 全文和 PDF，保存日期与版本。临时网络故障自动重试两次。每 7 天检查近 60 天发布文章的原文是否变化，变化时提醒 | 单份不超过 12 MB、100 页。PDF 图表和扫描件需要人工核对 |
| 写稿 | 每天默认最多 6 篇，每条事实附原文摘录，摘录的文字和数字须与原文一致 | 一次写一篇 |
| 审核与修订 | 模型对照原文逐条核对，有意见时自动修订并复审，每个工作日最多修订 6 次 | 修订后，未改动句子上新提的表述类提醒不拦截发布；事实问题一律拦截。自动检查不能保证没有错误 |
| 发布 | 工作日 08:00 至 20:00 排期，每天最多 3 篇 | 后台可以暂缓、编辑、人工发布和撤回 |
| 草稿清理 | 最后修改满 7 天仍未发布的草稿自动删除，保留原文和写稿记录 | 删除后只能从备份中找回 |
| 汇总 | 工作日 08:30 生成日报，周五 17:00 生成周报，收录的文章版本固定 | 只使用已发布的文章，没有合格文章时为空。放假和调休已录入 2027 年，其他年份按周一至周五处理 |
| 通知 | 日报、周报和重要文章，发布后推送 | 微信每次授权只能推送一条。[接入状态与排查方法](docs/notifications.md) |

详细规则：[自动发布](docs/automatic-publication-20261116.md) · [固定来源采集](docs/fixed-source-collection.md) · [来源发现与复核](docs/discovery-and-review.md) · [日报与周报](docs/digests.md)

## 系统组成

| 部分 | 目录 | 说明 |
| --- | --- | --- |
| 接口与任务 | `backend/` | FastAPI、PostgreSQL、Redis 和 Celery |
| 管理后台 | `admin/` | 来源、原文、草稿、排期、汇总、成员和运行状态，由接口服务提供页面 |
| 小程序 | `miniprogram/` | 原生 TypeScript。阅读不需要登录，收藏、阅读记录和推送需要阅读账号 |
| 云端入口 | `deploy/gateway/` | 腾讯云通过 HTTPS 提供公开阅读副本，账号和写操作转发到 128。[云端副本部署](deploy/gateway/reader-replica.md) |
| 运维脚本 | `scripts/` | 发布、备份、监控和告警。[服务托管与备份](docs/service-operations.md) |

阅读账号由管理员创建，不开放注册。微信绑定阅读账号后可以直接用微信登录。

## 本机查看

本地后台：[http://127.0.0.1:8769](http://127.0.0.1:8769)。接口文档：[http://127.0.0.1:8769/api/docs](http://127.0.0.1:8769/api/docs)。

开发过程中创建的随机管理员凭据保存在 `data/local-admin-credentials.json`，文件仅当前用户可读，且不进入 Git。该文件只用于当前本机开发环境；新环境请使用下述命令创建自己的账号。

数据库和 Redis 绑定本机 `55439` 和 `56379` 端口，容器与卷使用 `industrial-intel` 项目名。128 上的 API、任务与调度由 systemd 用户服务托管，数据库和 Redis 容器配置了自动重启。通知状态通过后台「通知发送」查询。[服务运行说明](docs/service-operations.md)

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

4. 从项目根目录启动接口、导入、生成及定时调度进程。四个命令各占一个终端。固定采集的初始化与开关见[固定来源采集](docs/fixed-source-collection.md)。

```bash
make api
make worker
make generation-worker
make scheduler
```

后台静态文件由接口服务提供。修改前端后重新运行 `make admin-build`；日常前端开发也可以在 `admin` 中运行 `npm run dev`，访问 `http://127.0.0.1:5179`，接口请求会代理到本地服务。

128 使用 systemd 托管，新环境执行 `python3 scripts/install-services.py` 安装：

```bash
systemctl --user start industrial-intel.target
systemctl --user status 'industrial-intel-*' --no-pager
systemctl --user stop industrial-intel.target
```

日志通过 `journalctl --user -u industrial-intel-api.service` 等命令查看。服务状态不代替数据库和实际接口结果，运维说明见[服务托管与备份](docs/service-operations.md)。

首次构建后台应在接口进程启动前完成。生产部署时需另行配置 HTTPS、正式域名、`INTEL_COOKIE_SECURE=true` 与实际允许的来源地址，示例配置不能直接用于公网。

## 后台操作

采集、写稿、审核、发布和汇总自动进行，不需要逐篇确认。需要人工处理时：

1. **导入指定资料：** 在“原文导入”提交网页或 PDF 链接，解析完成后生成草稿，也可以手工整理成文章。
2. **处理未通过的草稿：** 查看审核意见，修改后发布，或等待自动删除。
3. **暂缓或撤回：** 暂缓后不会自动发布；撤回后小程序不能再读取正文，也不会自动重新发布。
4. **修改已发布的文章：** 编辑只产生新草稿，重新发布前，小程序仍显示原来的版本。

事件标识使用规范原文链接、DOI 或明确的产品版本，同一事件不能重复创建文章。

## 写稿模型

文章、汇总、审核和主题建议共用一个模型入口，由 `.env` 中的 `INTEL_GENERATION_PROVIDER` 选择：

| 取值 | 模型 | 说明 |
| --- | --- | --- |
| `internal` | 内网部署的 OpenAI 兼容模型 | 128 当前使用。地址和名称只写在 `.env`，接口须支持 JSON Schema 约束 |
| `deepseek` | DeepSeek API | 密钥文件权限为 600，`.env` 只配置文件路径 |
| `codex` | 本机 Codex | 使用本机账号授权 |

`INTEL_GENERATION_ENABLED=false` 时停止所有模型任务。配置方法见 [DeepSeek 与内网模型接入](docs/deepseek-generation.md)和 [Codex 接入](docs/codex-generation.md)。

- **任务记录：** 每个任务固定使用创建时的模型、原文版本和提示词，切换模型只影响新任务。请求、用量和最终正文保存在 `data/generations/<任务编号>/<执行次数>/`，不保存推理过程和认证信息。
- **失败处理：** 写稿失败由管理员手动重试，最多执行三次。余额不足或密钥失效时暂停 6 小时，不占用每日名额；不会自动改用其他模型。

中断后可以重新提交等待中的任务。执行超过 32 分钟的任务会标记为中断，不会自动重新调用模型：

```bash
cd backend
.venv/bin/python -m app.cli recover-generations
```

## 导入失败与网络

导入任务保存在 PostgreSQL；Redis 队列不可用时，任务仍保留为等待状态。恢复任务进程后可在页面重新提交，或执行：

```bash
cd backend
.venv/bin/python -m app.cli recover-imports
```

恢复命令将超过五分钟仍处于处理中的任务标记为中断，并重新提交等待任务。失败任务每条最多执行五次，包括自动重试；超过上限应先处理来源或环境问题。已经完成的任务重复投递不会重复解析；同一原文版本再次导入不重复保存。

导入器拒绝本机、内网和保留地址，对每次重定向重新检查，并将校验后的公网地址固定到实际连接，同时保留 HTTPS 主机名与证书校验。

部分代理环境使用 `198.18.0.0/15` 返回公网域名的替代地址，本机属于此情况。项目可配置 `INTEL_DNS_MODE=cloudflare`，仅使用固定的公共 DNS HTTPS 服务查询 IPv4 地址，再执行同样的地址检查。默认 `system` 不使用该服务。本机开发配置已启用该选项，未修改主机 DNS、代理或 Docker 网络策略；目标服务器应根据实际网络选择。该模式会把来源域名发送给公共 DNS 服务，不发送模型密钥或原文内容。

## 检查

```bash
make check
make test
make admin-build
npm run typecheck --prefix miniprogram
npm test --prefix miniprogram
```

`make test` 使用临时 SQLite。PostgreSQL 用例通过 `INTEL_TEST_DATABASE_URL` 指向独立的、名称以 `_test` 结尾的数据库。测试会清空该库中的应用表，禁止指定实际使用的数据库。

后台的浏览器检查需要后台和任务进程已启动，并有本机管理员凭据文件，在 `admin` 目录执行 `npm run test:e2e`。它会导入一份公开文档并生成标明“联调验证”的文章，发布后撤回；部分用例依赖本机已有的草稿样本。

GitHub 的 Project checks 在 `main`、`codex/` 开头的分支推送和合并请求时运行，检查后端、PostgreSQL 迁移与并发、后台构建和小程序，不使用模型或微信密钥，不自动部署。

## 发布

| 对象 | 做法 |
| --- | --- |
| 后端与后台 | `scripts/release.py build` 从已提交的代码构建快照，`scripts/release.py activate <快照>` 切换版本；健康检查失败时自动切回。[升级与回退](docs/release/upgrade-and-rollback.md) |
| 小程序 | 构建手机版后经云服务器上传。[上传步骤](docs/phone-release.md)。小程序用到新接口时，先部署后端 |

## 文档

| 类别 | 文档 |
| --- | --- |
| 接口 | [数据与接口](docs/api.md) · [成员阅读接口](docs/member-reading-api.md) |
| 小程序 | [工程说明](miniprogram/README.md) · [微信开发者工具](docs/wechat-devtools-20261103.md) · [微信账号与域名](docs/wechat-owner-setup.md) · [发布资料](docs/release/README.md) |
| 运维 | [服务托管与备份](docs/service-operations.md) · [云服务器连接](docs/cloud-gateway.md) · [微信通知](docs/notifications.md) |
| 方案 | [采编与阅读架构](docs/reader-delivery-20261124.md) · [主题跟踪](docs/research-topic-tracking.md) · [产品方案](docs/reference/product-plan.md) · [开发计划](docs/reference/development-plan.md) |

文件名带日期的文档是当时的方案或验证记录。

## Git 仓库范围

仓库保存后台、小程序、接口、数据库迁移、依赖锁定文件、部署脚本、配置示例、编辑技能和开发文档。环境变量、服务密钥、成员凭据、数据库、原文文件、生成记录、备份和构建产物保存在本机排除目录，不随 Git 提交。

文档中指向 `data/` 或 `artifacts/` 的链接是本地验证记录；新克隆的仓库不含这些文件。新环境应按配置示例设置自己的凭据并初始化数据库，不能依靠克隆代码恢复线上文章或账号。
