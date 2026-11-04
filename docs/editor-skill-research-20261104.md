# 工业情报编辑 skill 调研与图解方案

调研日期：2026-11-04（北京时间）。目标是复用已有方法，形成适合工业资讯阅读的“解读＋洞察＋按需简图”，不是生成正式审稿报告或营销文案。

## 结论

有可借鉴的现成 skill，科学证据分析和论文图解最贴合。此次检索没有找到能直接覆盖工业产品、纯时序、振动与 PHM、工业智能体四类内容，并兼容本应用格式与审核机制的一套现成实现。这个结论仅限本次核查范围。

采用项目内 `skills/industrial-intel-editor/`：公共编辑规范、四类参考、图解规范，以及本地校验和转换脚本。规则为本项目重新编写，外部 skill 作为设计参考；没有批量安装上游库或执行其脚本。

## 已核查的候选

| 项目与具体来源 | 可借鉴部分 | 本项目处理 |
| --- | --- | --- |
| [K-Dense scientific-critical-thinking](https://github.com/K-Dense-AI/scientific-agent-skills/blob/main/skills/scientific-critical-thinking/SKILL.md) | 科学主张、方法、证据与结论范围的审查 | 参考其先核对证据再判断的方式，按时序与 PHM 场景重写；不照搬临床证据分级 |
| [K-Dense peer-review](https://github.com/K-Dense-AI/scientific-agent-skills/blob/main/skills/peer-review/SKILL.md) | 结果与证据对应、实验与统计限制、图表核查 | 参考审查维度，不引入期刊审稿流程与打分；本文处理公开资讯 |
| [vikvang mermaid-research-diagram](https://github.com/vikvang/mermaid-research-diagram-skill/blob/main/.agents/skills/mermaid-research-diagram/SKILL.md) | 从论文和技术文章提取结构，保持关系与不确定性 | 最贴近图解需求；本项目缩减节点数，增加逐节点及逐关系证据编号 |
| [Coolgiserz product-research](https://github.com/Coolgiserz/information-consolidation-skills/blob/main/product-research/SKILL.md) | 产品身份、来源偏向、事实交叉核验 | 作为调研参考；其多来源研究流程不能直接套在单篇公告生成上 |
| [Microsoft agent-evaluation-designer](https://github.com/microsoft/cat-agent-skills/blob/main/submissions/agent-evaluation-designer/SKILL.md) | 按业务任务检查回答依据、工具调用、边界情况及失败原因 | 面向 Copilot Studio，不是工业资讯写作；参考评测维度，未复制其平台流程、限额或安装执行 |
| [K-Dense scientific-schematics](https://github.com/K-Dense-AI/scientific-agent-skills/blob/main/skills/scientific-schematics/SKILL.md) | 科研图解生成及复核 | 目前要求额外的图像生成与审查接口；本项目的短流程图不采用该路线 |

GitHub 仓库元数据及已读 skill 中，K-Dense 与 vikvang 标注 MIT。Coolgiserz 仓库元数据未给出许可证，仓库树未发现根许可证文件；本项目不复制其文本或代码。若将来直接引入外部实现，应按当时具体文件的许可保留必要声明。

核查时的仓库提交：

- K-Dense：`a25cf9ec00e2745d03f8704acf6f6919694ccd9a`。
- vikvang：`bb8ab6483983df4bcb46242b1d2ebe1dedf78f78`。
- Coolgiserz：`cbd1a580fdbe48c7a7dea3076a20274a9d927945`。

本次做的是源码与文档核查，没有运行上游模型调用，也没有证据证明某一外部 skill 已提升本项目文章质量。

## 规则怎样组织

| 分类 | 解读重点 | 适合的简图 |
| --- | --- | --- |
| 工业产品 | 能力变化、解决的问题、实际结果、发布状态及厂商主张 | 数据或能力如何连接；必要时按原文画选型分支 |
| 纯时序 | 任务、方法变化、数据集、指标与比较设置、验证方式 | 输入序列与辅助信息如何形成分析输出 |
| 振动与 PHM | 设备与工况、信号、健康参考、评分含义、试件与现场验证 | 信号、方法、参考条件与判定之间的关系 |
| 工业智能体 | 任务、工具、编排、实际操作权限、失败处理与评测 | 查询、计算、判断与已报告的复核或操作步骤 |

洞察另有共同要求：说明事实如何支持行业判断，具体帮助体现在哪里，以及判断依赖哪些条件。不能把单篇厂商判断写成行业趋势，不能把台架检测写成现场成功率，不能把异常分数写成可用的寿命预测。

## 图解的阅读设计

保留原来的文章模板。按内容需要，在解读或洞察的一句话之后放一张简图，再展开正文。

- 一图一问题，通常 3—6 个短节点，优先纵向排列。
- 流程图只呈现原文支持的过程；逻辑图中的编辑推断明确标识、保留条件。
- 节点和箭头分别绑定证据，图注保留会影响判断的限制。
- 数字比较用表格，不强行转成流程图。不凭描述生成实验曲线、频谱或波形。
- 正文已经足够简单、关系不清楚或只有摘要而结构不足时，可以没有图。

已编写 Z-CHI 真实原文简图样例，表达振动特征、同转速健康参考、归一化与合成评分之间的关系；明确输出是健康状态偏离，不是直接故障定位或剩余寿命。

[图解 JSON](../skills/industrial-intel-editor/examples/phm-diagram.json)、[引用证据](../skills/industrial-intel-editor/examples/phm-evidence.json)、[Mermaid 审阅文件](../skills/industrial-intel-editor/examples/phm-diagram.mmd)。样例为本次依据原文人工整理，不是 DeepSeek 已自动生成的应用文章。

## 当前应用接入

后台已按类别加载公共规范、分类参考和图解规范。文章结构支持每篇一张可选图解，节点和关系引用与正文一起保存。后台提供编辑与预览，小程序以原生组件显示图、图注、文字说明和原文依据。发布前仍需人工审核；历史文章和历史汇总保留对应版本。

验证记录与最新手机版本见 [图解接入验证](diagram-release-20261104.md)。

## 首批效果验证

| 输入 | 需观察的行为 |
| --- | --- |
| 完整产品版本公告 | 能区分新功能、已有功能及厂商效果宣称；图中不补造功能连接 |
| 只有摘要的纯时序论文 | 保留任务与方法信息，不补造实验划分、数据泄漏结论或网络结构 |
| 当前 Z-CHI 论文 | 区分状态偏离、故障诊断与寿命预测，保留同转速条件及试件限制 |
| 只有成功演示的工业智能体原文 | 不虚构成功率、自动审批或生产控制权限 |
| 没有明确关系的产品短讯 | 保持文字或列表，不强制生成流程图 |
| 原文只有相关关系 | 图中不画成无条件因果或必然工业收益 |

当前正文生成已加载公共规则和对应分类参考，提示词版本为 `industrial-editor-0.2.0-diagram-v1`。每个新任务冻结完整规则文本、文件 SHA-256 和原文；历史任务沿用其原提示词。模型继续使用现有 DeepSeek 配置，发布内容未修改。

产品与工业智能体分别以 Litmus Edge/MaintainX 集成公告和 EMQ Device Agent 0.5.0 公告进行真实生成验证。两篇图解已加入后台文章结构，按用户授权发布；手机已接入图解组件。完整质量对照没有完成，不能据两篇样稿声称普遍提升效果。

纯时序来源改用已实测可读的 arXiv 官方标题检索，并增加官方机器学习 RSS。RSS 公告日期不能作为论文首发日期；摘要页面单独提取 `citation_date`，只读取摘要，保留预印本和全文不可见的边界。自动生成仍遵守每日上限和待审核状态。执行结果见 [本批验证记录](editor-timeseries-validation-20261104.md)。
