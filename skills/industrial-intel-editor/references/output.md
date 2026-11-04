# 输出约定与审核

正文生成通过 `backend/app/editorial.py` 加载公共规则、分类参考和图解规范；规则全文、版本及文件哈希保存在冻结提示词中。历史任务继续使用其原提示词。

## API 输出

只输出 `content`、`evidence`、`warnings` 三个字段，符合给定 JSON Schema。

`content` 保留标题、类别、机构、原始日期、证据性质、短摘要、reading 与 insight。每个部分有 lead、blocks 和可选 diagram。整篇最多一张图：在 reading.diagram 或 insight.diagram 中提供，不画图时为 null。旧文章没有 diagram 字段仍可读取。

图包含 kind、title、caption、alt、nodes、edges，不包含 placement。节点有 id、label、evidence_ids；边有 from、to、label、basis、evidence_ids。流程图的关系仅允许 reported；逻辑图可有 inference，但需说明条件。图例、节点和关系的说明应与原文范围一致。

图解与正文共用 evidence 集合。每条 quote 必须逐字来自指定原文块；block_id 必须复制 source_json.blocks[].id，不能编造为 reading-b1 等输出段落编号。至少三条独立证据，无孤立引用。正文每块和图中每个节点、每条边都有依据。保存时临时证据 key 统一映射为持久化证据 ID。

图解校验覆盖节点和关系数量、文本长度、重复关系、节点存在、连通性、无环及引用完整性。不会把这些结构检查写成语义审核通过。图解或正文修改会创建新的文章版本，须重新核对后发布。

## 手机及后台展示

在解读或洞察的一句话之后显示简图，随后是正文。后台可修改图标题、条件、文字说明、节点、连线及各自证据，并预览。小程序采用原生节点和连线，提供图注、文字说明和原文依据；复杂分支保持可读字号，超出容器时横向滚动。

日报、周报主题不生成新图解；点击来源文章时，展示该期冻结文章版本中的图。不得将新修改的图替换到历史汇总中。

## 独立 Markdown 样稿

文章顺序仍为标题；类别 · 发布日期 · 发布机构；解读（一句话与正文）；洞察（一句话判断与解释）。独立图稿可用 diagram.json 保存 placement，并通过 skill 脚本转换为 Mermaid；嵌入应用时把它放入对应部分，移除 placement。正文及图中的原文链接放在对应内容附近。

自动生成只保存待审核草稿，不自动发布或覆盖已发布版本。
