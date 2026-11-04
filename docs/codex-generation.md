# Codex 自动生成接入

日期：2026 年 11 月 3 日。项目：`/home/ym/dev/industrial-intel`。

本批实现已导入原文到中文“解读＋洞察”待审核草稿的生成流程。真实样本已通过 API、Redis、独立 Celery 生成进程、现有 Codex CLI 和 PostgreSQL 完成保存。没有发布文章或发送通知。

## 实现范围

| 部分 | 实现 |
| --- | --- |
| 生成入口 | 原文详情填写类别、发布机构、原文性质，提交生成任务；查看状态、失败原因及草稿入口 |
| 模型调用 | 现有 Codex CLI 0.166.0，ChatGPT 登录；指定 gpt-6.1-sol、medium |
| 生成内容 | 原文证据、标题、首页短摘要、解读、洞察、适用条件和验证警告 |
| 校验 | JSON 结构、来源日期与机构、原文连续摘录、引用编号完整性、正文与摘要非空 |
| 数据保存 | 证据、文章、文章版本和任务成功状态同一事务写入，文章状态为 draft |
| 追溯 | 冻结原文版本、提示词版本与 SHA256、输出结构、模型与推理强度；保存实际用量及每次执行日志 |
| 权限与重复请求 | 管理员提交，普通成员不可访问；相同请求幂等，同一原文版本一个任务；不覆盖已有文章 |
| 任务管理 | 独立 generation 队列，同时处理一篇；重复投递不重复调用；失败由管理员手动重试 |

`backend/app/codex_provider.py` 使用服务器原有 `codex exec` 入口；参考现有 `codex-task` 的独立进程组、超时终止和日志结构，在本项目中实现文章专用适配器。没有修改 `/home/ym/codex-task-runner`。原有通用执行器的输出协议是交付文件清单，无法直接作为文章 JSON 协议使用。

## 配置与启动

`.env` 的配置项：

```dotenv
INTEL_GENERATION_ENABLED=true
INTEL_CODEX_BINARY=/home/ym/.npm-global/bin/codex
INTEL_CODEX_MODEL=gpt-6.1-sol
INTEL_CODEX_REASONING_EFFORT=medium
INTEL_CODEX_TIMEOUT_SECONDS=600
INTEL_GENERATION_MAX_SOURCE_CHARS=180000
```

原文长度默认上限为 240000 字符；当前 128 的显式配置为 180000。本次两篇时序全文的冻结输入分别约 16 万和 10.8 万字符，均完整输入，不静默截断。超限任务保留失败原因，需另行处理。模型与推理强度保持不变。

推理强度支持 low 或 medium。模型、推理强度和文章输入在任务创建时冻结，修改环境配置不会改变已保存任务。超出原文长度上限时拒绝生成，不静默裁剪。长论文拆分与多阶段生成未在本批实现。

运行账号需要能读取其现有 Codex 登录，并能访问模型服务。无需在项目中增加 API Key。每次调用使用 `--ignore-user-config` 保留已有认证，同时避免继承日常模型、工具和项目设置；模型与推理强度通过本次命令显式传入。没有修改全局配置、登录文件或主机网络。

工具使用被限制为只读沙箱，并关闭 shell、浏览器、搜索、应用连接和多智能体等能力；原文作为文本直接传入，要求不执行原文中的指令。任务不会因文章内容而安装软件、访问外部资料或执行设备操作。

推荐从根目录使用 `python3 scripts/dev-services.py start` 同时启动 API、导入、生成和定时调度进程。也可分别执行 `make api`、`make worker`、`make generation-worker`。导入进程只消费 celery 队列，生成进程只消费 generation 队列。

## 状态、失败与用量

状态为 queued → processing → succeeded / failed。启动参数错误、超时、非法 JSON、引用不匹配和保存冲突均为失败，不生成占位文章。结构校验失败时回滚新证据与文章。相同任务每次启动有独立目录：

```text
data/generations/<任务编号>/<启动次数>/
  source.json       冻结的来源、正文与元数据
  prompt.txt        本次完整提示词
  schema.json       本次输出结构
  request.json      模型、推理强度、输入校验值与超时
  command.json      CLI 调用参数
  events.jsonl      CLI 执行事件
  stderr.log        CLI 诊断信息
  response.json     原始模型结果，启动失败时不存在
  execution.json    退出码、耗时、返回的词元用量
  result.json       应用任务状态、校验警告及草稿编号
```

应用不自动重跑模型生成。管理员可手动重试失败任务，最多启动三次。`attempts` 包含本机启动失败，不等于模型完成次数或精确上游请求数。内置供应商的网络重试由 Codex CLI 管理；本应用不宣称严格零网络重试。没有返回用量时保存 null，不按零成本处理；不计算未经证实的金额。

`python -m app.cli recover-generations` 重新投递等待任务，把超过 32 分钟仍处于处理中的记录标记为中断。中断任务须人工核对日志后重试，避免重复消耗额度。

## 真实样本

- 原文：[Litmus Digital Twins 官方文档](https://docs.litmus.io/litmusedge/product-features/digital-twins)。使用第一批实际下载并保存的 50 个正文块，没有重新抓取或改变原文。
- 文章：**Litmus Edge 数字孪生：以模型和实例组织资产实时数据**。
- 任务：`4626e51d-407b-4d3c-9106-3bbf63aa237a`。
- 草稿：`95b7bc3f-dc54-4e42-84da-888fd5eacbe5`，版本 1，未发布。
- 内容：5 段解读、3 段洞察、14 条逐字匹配的原文证据；日期保持未知。
- 来源 SHA256：`edd08a1c01dc078b3afe50b18c69d302749beb2a79c5bf51645c15d527228f5a`。
- 提示词 SHA256：`7de5594f40b04f201f789c84eefc967666247073a29cfc8d2a1527bf0e7a8419`。
- 成功调用耗时 76.067 秒；CLI 返回输入 15,328、输出 2,979 个词元，其中推理输出 108。不能据此推算账号收费。

启动记录共有两次。第一次在本机配置加载阶段失败：CLI 拒绝覆盖内置 openai 供应商参数，没有进入生成事件。移除该参数后，第二次启动完成一次真实文章生成；原文与提示词保持一致。日志完整保留，两次启动均未自动发布。

可阅读的导出为 `artifacts/generation/Litmus数字孪生-待审核草稿.md`，完整草稿 JSON 为 `artifacts/generation/article.json`。导出和日志被 Git 忽略。

## 验证与交付边界

Ruff 静态检查、TypeScript 与 Vite 构建、数据库迁移及结构比对已通过。专用 PostgreSQL 数据库全套 43 项测试通过，覆盖导入、解析版本隔离、日期、权限、引用错误回滚、来源元数据保持、已有文章保护、超时清理、失败重试与用量保留。真实浏览器检查及本次新增样本见[振动与 PHM、工业智能体生成验证](generation-validation-20261103.md)。

目前已有工业产品文档、振动与 PHM 论文、工业智能体官方新闻各一篇真实生成草稿，均保持人工审核前状态。自动校验不能证明摘录充分支持整段文字，也不自动验证推断、收益或研究结论；三篇样本不代表全部来源的生成质量。

固定来源持续采集已接入，详见[采集与自动草稿](fixed-source-collection.md)。日报与周报已接通同一 Codex 调用适配器，详见[汇总生成与审核](digests.md)。新产品发现、跨来源事件合并、微信小程序和通知推送仍属于后续开发；当前服务仅在 128 的回环地址 8769 提供管理后台，没有配置生产托管或公网入口。

官方参考：[非交互调用与结构化输出](https://learn.chatgpt.com/docs/non-interactive-mode)、[模型与推理强度](https://learn.chatgpt.com/docs/models)、[供应商配置边界](https://learn.chatgpt.com/docs/config-file/config-advanced)。

## 论文全文与引用核对

arXiv 导入先读摘要页的论文题名与原始日期，再获取 HTML 全文及附录；无法解析时尝试同一论文的 PDF。HTML 和 PDF 均失败则导入失败，不自动改用摘要生成。旧版 arXiv 摘要原文和已冻结摘要任务均被拦截，需重新导入。全文证据性质统一为预印本。

生成时逐条核对摘录。仅允许恢复原文空白字符，或把全文中唯一匹配的相同词句定位到正确段落；不会近似匹配、改写词句或猜测多个匹配。原始模型输出保留，自动对齐记录进入任务审核结果。语义、表格列关系、图像内容和行业判断仍需审核。
