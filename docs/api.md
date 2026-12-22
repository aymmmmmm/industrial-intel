# 数据与接口说明

接口前缀为 `/api`。管理接口要求管理员会话；成员接口要求有效成员会话。请求和响应使用 JSON，时间以带时区的 UTC 返回，来源日期是独立的日期字段。日期缺失时保存 `null`。

当前接口结构由运行服务生成，交互文档位于 `/api/docs`，OpenAPI 定义位于 `/api/openapi.json`。仓库中的 [OpenAPI 文件](openapi.json) 是历史快照。[日报与周报](digests.md) · [微信订阅通知](notifications.md)

小程序成员阅读、收藏、关注与偏好接口见[成员阅读接口](member-reading-api.md)。

## 身份与权限

| 方法与路径 | 行为 |
| --- | --- |
| `POST /auth/login` | 使用本地账号和密码登录，设置 HttpOnly 会话 Cookie，返回成员和 CSRF 标记 |
| `GET /auth/session` | 返回当前成员及 CSRF 标记；不返回密码或会话密钥 |
| `POST /auth/logout` | 删除服务器会话并清除 Cookie |
| `GET /admin/members` | 管理员查看成员 |
| `PATCH /admin/members/{id}` | 修改成员启用状态；不能停用当前管理员自身 |

除登录外，写请求需要携带会话 Cookie 和 `X-CSRF-Token`。有 `Origin` 的写请求还需匹配配置中的允许来源。账号连续五次失败会暂时锁定十五分钟。会话有效期默认八小时；成员停用立即阻止已有会话访问。

初始账号通过命令行创建。当前本地账号只用于管理与接口联调，不等于微信身份接入。

## 原文导入与证据

| 方法与路径 | 行为 |
| --- | --- |
| `POST /admin/imports` | 提交 `url` 和客户端生成的 `request_key`，返回已保存的任务；HTTP 202 不表示解析完成 |
| `GET /admin/imports` | 分页查询任务、次数、错误、原文版本编号和执行时间 |
| `POST /admin/imports/{id}/retry` | 重新提交等待或失败任务；已完成、执行中或超过次数限制时返回冲突 |
| `GET /admin/documents/{version_id}` | 查询已解析原文、日期、正文块、表格、定位、parser_version 和解析限制 |
| `POST /admin/evidence` | 保存原文版本、正文块、准确摘录、事实、证据性质与限制 |
| `GET /admin/evidence` | 分页查询证据；可按原文版本过滤 |
| `GET /admin/sources` | 查询从真实导入登记的来源 |

导入状态为 `queued`、`processing`、`succeeded`、`failed`。同一 `request_key` 与相同成员、规范 URL 对应同一任务；将同一请求编号用于不同链接返回 409。处理任务采用条件更新领取，防止重复投递同时处理。

规范 URL 去掉片段和已知跟踪参数，保留其他业务查询参数。每份原文通过规范 URL 识别；版本通过原文内容校验值识别。发布日期和采集日期不会互相替换。

证据摘录必须是所选正文块中的原文片段。证据新增后不提供修改或删除接口，文章引用因此保持稳定；需要修正时创建新的证据。正文块与原文版本一起保存，重新抓取不会覆盖旧引用。

PDF 支持文字和页码提取，不能自动保证复杂表格列关系，也不处理图片文字。无法提取足够正文时任务失败，不生成占位正文。

## 自动生成

| 方法与路径 | 行为 |
| --- | --- |
| `POST /admin/generations` | 提交原文版本、类别、发布机构、证据性质和请求编号；返回等待任务 |
| `GET /admin/generations` | 分页查询，可按 `document_version_id` 过滤 |
| `GET /admin/generations/{id}` | 查询状态、模型、推理强度、输入校验值、实际用量、验证警告与草稿编号 |
| `POST /admin/generations/{id}/retry` | 手动重新投递等待或失败任务；执行中、已成功或三次启动后拒绝 |

请求示例：

```json
{
  "document_version_id": "原文版本编号",
  "category": "platform",
  "publisher": "Litmus",
  "nature": "vendor",
  "request_key": "客户端生成的唯一请求编号"
}
```

生成状态使用 `queued`、`processing`、`succeeded`、`failed`。`succeeded` 表示结构与引用校验通过且已保存草稿，不代表内容经过人工审核。生成文章仍使用 `draft`，界面显示“待审核草稿”。成员读取时返回 404，直到人工发布。

每份原文版本只创建一个生成任务；相同请求编号幂等返回，同编号不同参数返回 409。不会覆盖已有文章。原文、提示词、JSON Schema、模型和推理强度在创建任务时冻结。引用校验要求摘录是指定正文块的连续原文、编号全部匹配，并保留来源日期。证据、文章、版本和任务成功状态在同一事务中写入。

任务响应的 `attempts` 是 CLI 启动尝试次数，包含配置启动失败；`usage=null` 表示未取得用量，不能当作零费用。日志目录只在服务器文件系统中保留，不通过成员接口暴露。配置关闭后拒绝新请求及重试。

## 文章编辑发布与读取

| 方法与路径 | 行为 |
| --- | --- |
| `POST /admin/articles` | 根据唯一事件标识创建文章草稿 |
| `GET /admin/articles` | 分页查询管理员可见的最新草稿与发布状态 |
| `GET /admin/articles/{id}` | 查询最新内容、事件标识、版本目录和已引用来源 |
| `PUT /admin/articles/{id}` | 按 `expected_revision` 保存新内容版本 |
| `GET /admin/articles/{id}/checks` | 返回结构、内容是否为空、证据关联检查与人工核对提示 |
| `POST /admin/articles/{id}/publish` | 再次检查当前内容与期望修订号，记录人工核对并固定发布版本 |
| `POST /admin/articles/{id}/withdraw` | 撤回文章，阻止成员读取；保留历史记录 |
| `GET /articles` | 有效成员分页读取已发布文章，支持 `q` 和 `category` |
| `GET /articles/{id}` | 返回已发布的固定版本及对应引用 |

正文结构与原型一致：

```json
{
  "title": "文章标题",
  "category": "phm",
  "publisher": "发布机构或期刊",
  "source_date": null,
  "basis": "依据论文全文",
  "summary": {"reading": "首页短版解读", "insight": "首页短版洞察"},
  "reading": {
    "lead": "一句话解读",
    "blocks": [{"type": "paragraph", "text": "解读正文", "evidence_ids": ["实际保存的证据编号"]}]
  },
  "insight": {
    "lead": "一句话行业判断",
    "blocks": [{"type": "paragraph", "text": "判断依据、行业帮助和适用条件", "evidence_ids": []}]
  }
}
```

正文块支持 `paragraph`、`list`、`table`，分别使用 `text`、`items`、`headers` 与 `rows`。表格各行列数必须一致。详情不依赖浏览器执行原始 HTML。

`revision` 用于并发控制，每次文章状态或内容变化会递增；`version` 表示保存的正文版本号，允许不连续。`published_version` 固定成员可见的正文。编辑已发布文章时，查询和搜索仍使用旧发布版本，直到管理员重新发布，避免草稿标题、分类或内容提前出现在成员列表中。

发布检查要求标题、机构、依据、两种短摘要、解读与洞察导语及正文完整；解读的每个正文块必须关联存在的证据。日期未知可以发布，但保留未知状态。发布请求必须同时提交 `expected_revision` 和 `evidence_reviewed=true`，表示管理员已核对关键事实与判断；该字段不能代替实际内容审核。

`GET /articles` 当前只搜索已发布标题和机构，并支持主要类别。全文、实体别名、日期和产品等综合搜索在 M2／M3 扩展，不能把当前接口当成完整专题搜索能力。

## 运行记录

| 方法与路径 | 行为 |
| --- | --- |
| `GET /health` | 检查接口进程与数据库连接，不代表队列或外部来源正常 |
| `GET /admin/overview` | 返回任务状态、文章状态、原文及证据数量，以及模型启用状态、配置模型和推理强度 |
| `GET /admin/audit` | 查询最近的导入、证据、编辑、发布、撤回和成员状态操作 |

列表使用 `limit` 与 `offset`，返回 `items` 和 `total`，最大分页数量为 100。任务按创建时间与编号、文章按更新时间或首次发布时间与编号稳定排序。轻量来源和成员登记接口直接返回数组。

常见状态码：401 未登录或会话过期；403 成员无效、权限不足或写请求校验失败；404 内容不存在或成员不可见；409 重复事件、编辑冲突或无效状态操作；422 输入或发布检查失败；429 登录尝试过多。

## 数据表与关系

| 数据表 | 保存内容 |
| --- | --- |
| `members`、`login_sessions` | 成员身份、角色、停用状态、密码校验值、会话及 CSRF 标记 |
| `sources`、`documents`、`document_versions` | 来源、规范 URL、原始文件校验值、日期、解析结果与不可变版本 |
| `import_tasks` | 可恢复的导入请求、状态、次数、版本结果及失败原因 |
| `generation_tasks` | 冻结原文与提示词、模型、状态、调用次数、用量、验证结果及草稿关联 |
| `evidence` | 原文版本与正文位置、摘录、事实、依据类型和条件 |
| `events` | 人工确认的事件标识、标题与主要类别 |
| `articles`、`article_versions` | 当前状态、并发修订号、正文版本与固定发布版本 |
| `audit_entries` | 操作者、操作对象、内容版本与时间 |

原文版本按文档、原始文件 SHA256 和 `parser_version` 去重。同一解析器重复导入复用版本；解析器升级后可保存新版本，既有文章的证据仍引用旧版本。当前解析器为 v3，新增文章 JSON-LD 的明确发布日期；已有 v1、v2 版本保持不变。网页支持段落标签和叶级 div 正文；PDF 日期只读取明确的 Published 标签，不使用文件创建时间。

数据库由 Alembic 显式迁移管理，启动接口不会自动改表。实体专题、汇总版本、通知任务和个人收藏等表在对应批次增加迁移，当前未创建空的业务实现来冒充已完成能力。

## 实现参考

- [SQLAlchemy 版本计数机制](https://docs.sqlalchemy.org/en/20/orm/versioning.html)：应用在文章更新时检查修订冲突。
- [Celery 任务说明](https://docs.celeryq.dev/en/stable/userguide/tasks.html)：队列允许重新投递，业务通过任务状态和唯一约束处理重复执行。
- [pypdf 文本提取说明](https://pypdf.readthedocs.io/en/stable/user/extract-text.html)：PDF 文字提取与图像识别、可靠表格解析是不同能力。
- [Cloudflare DNS HTTPS JSON 接口](https://developers.cloudflare.com/1.1.1.1/encryption/dns-over-https/make-api-requests/dns-json/)：仅用于可选的固定公共 DNS 解析方式。

## 固定来源采集

采集配置、运行记录、候选、去重和额度接口见[固定来源采集与自动草稿](fixed-source-collection.md)。它复用本接口的原文导入、生成任务和文章审核，不创建另一套文章协议。


## 阅读账号与运行监测

- `POST /api/admin/members`：管理员创建阅读账号，输入 username、display_name；返回 member 和 temporary_password，密码仅此次返回。
- `POST /api/admin/members/{id}/reset-password`：管理员重置阅读账号，立即撤销全部会话并要求首次改密；不支持重置管理员。
- `POST /api/auth/password`：登录会话及 CSRF 校验，输入 current_password、new_password（12～256 字符）；成功返回 204，撤销所有会话并要求重登。
- 会话和成员响应包含 must_change_password。需要改密时除 session、password、logout 外返回 428；客户端保留会话进入改密页。
- 登录、密码修改和重置使用成员行锁。停用也删除已有会话，重新启用不会恢复原会话。
- `GET /api/admin/operations`：管理员读取独立运行监测。stale 表示结果过期，不能作为当前正常状态。missing 或解析失败返回 unknown。

本轮迁移为 `a917e340b128`，新增 must_change_password，既有成员默认 false。
