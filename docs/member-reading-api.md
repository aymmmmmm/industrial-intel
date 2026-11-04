# 成员阅读接口

本批新增原生小程序所需的阅读接口。全部接口要求有效成员会话，写操作沿用 CSRF 和来源校验。文章只取 `status=published` 对应的固定发布版本，不取最新草稿；撤回文章立即从列表、专题数量、收藏和阅读统计中排除。历史成员状态记录保留，不因撤回删除。

| 接口 | 行为 |
| --- | --- |
| `GET /api/reader/articles` | 轻量文章卡片；支持 q、category、topic_id、collection=favorites/history、limit、offset |
| `GET /api/reader/articles/{id}` | 已发布全文、证据、当前成员的 read_at 与 favorite |
| `PUT /api/reader/articles/{id}/state` | 接收 favorite 布尔值或 read=true，保存收藏和最近阅读时间；重复操作不新增重复记录 |
| `GET /api/reader/overview` | 已发布总数、未读、类别数量、可阅读收藏数、阅读记录数、关注数及已发布文章的成员状态 |
| `GET /api/reader/topics` | 支持 facet=field/product/org/tech、followed、q；返回真实数量和关注状态 |
| `GET /api/reader/topics/{id}` | 主题名称、分类、关联文章数量及成员关注状态 |
| `PUT /api/reader/topics/{id}/follow` | 保存或取消关注，接收 followed 布尔值 |
| `GET /api/reader/preferences` | daily、major、weekly 偏好以及 not_connected 渠道状态 |
| `PUT /api/reader/preferences` | 保存三个偏好；不发送消息或申请微信授权 |
| `GET /api/digests?compact=true` | 已发布日报／周报的轻量列表，包含标题、概览、窗口、主题和关联文章数量 |

文章按首次应用发布时间倒序、文章编号稳定排序；收藏和阅读记录按相应成员操作时间倒序、编号稳定排序。未知来源日期保持 null。详情读取本身不写阅读记录，小程序成功加载后单独提交 read=true，状态保存失败可见，不影响已经读到的内容。

新表 `reader_article_states` 以成员及文章为联合主键；`topic_follows` 以成员及专题为联合主键；`reader_preferences` 以成员为主键。写入按成员行锁串行处理，避免同一成员同时操作产生重复记录。迁移编号为 `ff66cc033e42`。

专题字面规则和当前性能范围见 [小程序说明](../miniprogram/README.md)。完整结构见 [OpenAPI](openapi.json)。
