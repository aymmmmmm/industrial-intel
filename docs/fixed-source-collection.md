# 固定来源采集与自动草稿

更新日期：2026 年 11 月 4 日。项目：`/home/ym/dev/industrial-intel`。

固定栏目检查、候选去重、原文导入和模型生成已连接。运行结果只保存为待审核草稿，沿用既有“解读／洞察”模板、来源证据和人工发布流程。当前新任务使用 `deepseek-flash`，推理强度为 `low`，正文按类别加载编辑 skill；历史任务使用自身冻结的提供方、模型和规则。

## 当前来源

配置文件为 `configs/fixed-sources.json`。它与完整候选来源清单 `configs/source-candidates.json` 分开，不能用登记数量代替实际接入情况。

| 栏目 | 实际方式与范围 | 本机状态 |
| --- | --- | --- |
| [EMQ 中文博客](https://www.emqx.com/zh/blog) | 公开列表，筛选 Device Agent、工业 AI 相关材料 | 已启用 |
| [Litmus 更新栏目](https://litmus.io/updates) | 公开列表，工业数据平台、边缘分析及相关产品文章 | 已启用 |
| [Seeq 博客](https://www.seeq.com/resources/blog/) | 公开列表，工业分析、流程优化及工业 AI | 已启用 |
| [Siemens 新闻列表](https://press.siemens.com/global/en/press-search) | 公开列表，筛选工业 AI、自主工厂、数字孪生和智能体 | 已启用 |
| [HiveMQ 博客](https://www.hivemq.com/feed.xml) | 订阅，筛选工业数据、OPC UA 和制造相关文章 | 待部署写入 |
| [Inductive Automation 博客](https://inductiveautomation.com/blog/rss.xml) | 订阅，SCADA 与工业软件文章 | 待部署写入 |
| [Emerson 新闻](https://www.emerson.com/en/corporate/news) | 公开列表，筛选工业 AI、智能体、排产优化和工程软件 | 待部署写入 |
| [天谋科技博客](https://www.timecho.com/blog) | 公开列表，筛选智能体、大模型、集成与实践 | 待部署写入 |
| [Tulip 博客](https://tulip.co/blog/) | 公开列表，制造现场软件与智能体应用 | 待部署写入 |
| [TrendMiner 资料](https://www.trendminer.com/resources) | 公开列表，流程工业案例；发布日期取页面显示日期 | 待部署写入 |
| [卡奥斯新闻](https://www.cosmoplat.com/news) | 公开列表，筛选工厂、产线、基地和调度项目 | 待部署写入 |
| [UptimeAI 案例](https://www.uptimeai.com/resources/type/case-studies/) | 公开列表，设备故障诊断与工艺优化案例；厂商自述，客户多为匿名 | 待部署写入 |
| [朗坤智慧动态](https://www.luculent.net/pc/dynamic) | 公开列表，筛选智能体、现场应用、案例和钢铁、监盘相关文章 | 待部署写入 |
| [和利时新闻](https://www.hollysys.com/about-us/news) | 公开列表，筛选投产、并网、试运行和改造项目 | 待部署写入 |
| [International Mining 自动化栏目](https://im-mining.com/category/automation/feed/) | 订阅，筛选人工智能、无人化和首次应用 | 待部署写入 |
| [Control Global 行业新闻](https://www.controlglobal.com/industry-news) | 公开列表，筛选数字化、可靠性和优化项目 | 待部署写入 |
| arXiv 工业智能体、制造智能体检索 | 标题检索，排除短剧制作和软件开发类论文 | 待部署写入 |
| [PHM Society 期刊订阅](https://papers.phmsociety.org/index.php/ijphm/gateway/plugin/WebFeedGatewayPlugin/atom) | Atom，振动、轴承、故障和寿命预测；导入论文摘要页 | 已启用；按“仅摘要”生成，不补写全文实验 |
| [arXiv 官方标题检索](https://arxiv.org/search/?query=%22time+series%22&searchtype=title&abstracts=show&order=-announced_date_first&size=50) | 纯时序论文标题与摘要，最新 10 个候选 | 已启用；发现链接后自动获取 HTML／PDF 全文 |
| [arXiv 机器学习订阅](https://rss.arxiv.org/rss/cs.LG) | 官方 RSS，按时序关键词筛选，最多 100 个候选 | 已启用；摘要页只用于元数据，生成依据为 HTML／PDF 全文，公告日期不充当首发日期 |

读取公开列表或订阅，不绕过登录和付费墙。本批只检查配置的当前列表页或 API 返回窗口，没有多页历史回补。每个配置按 `max_entries` 保留唯一链接，当前检索为 10 个，其余为 100 个，网页结构改变而匹配不到链接会报错；HTTP 错误不会记作“没有新内容”。

## 定时与处理流程

1. 独立 Celery Beat 进程每分钟投递一次检查任务。数据库保存来源下次检查时间，当前各栏目间隔为 6 小时。
2. 到期配置创建持久化运行记录。栏目原始响应按 SHA256 保存在 `data/collections/`，记录成功、失败、新候选和重复链接数。
3. 使用配置的路径范围和关键词筛选候选。首次发现的旧文保留跳过原因；列表日期晚于当前日期的内容等待人工核对。
4. 每轮状态推进按 `max_imports` 提交原文导入任务：arXiv 每来源 1 个，其他来源 3 个。原文始终通过现有下载器重新读取，检查公网地址、重定向、文件大小和可解析内容。arXiv 优先读取 HTML 全文，失败后尝试 PDF，保留可解析附录；两者均失败则记录导入失败，不降级成摘要稿。列表摘要不会直接输入模型冒充全文。
5. 原文日期未知、未来日期或列表与原文日期冲突时，转为“需人工核对”。日期早于当前北京时间日期减 30 天时跳过。不会用发现时间替代原始发布时间。
6. 原文通过检查后，在同一数据库事务中预留每日名额并创建冻结生成任务，再投递现有生成队列。模型进程仍同时处理一篇，完成后生成任务与候选关联到同一待审核草稿。
7. 后台“固定采集”显示栏目、检查记录、处理原因和草稿入口；“原文与生成任务”用于核对来源及手动处理生成失败。

128 已通过 systemd 用户服务托管接口、原文采集、模型生成和定时调度：`industrial-intel-api`、`industrial-intel-imports`、`industrial-intel-generation`、`industrial-intel-scheduler`。接口监听 `127.0.0.1:8769`，云端通过现有连接转发。域名 ICP 备案仍在审核，不能把服务器内验证等同于手机公网访问已恢复；也尚未完成跨周稳定性验收。

## 去重与版本边界

| 情况 | 当前行为 |
| --- | --- |
| 相同栏目重复调度 | 来源行锁、运行状态和下次时间避免重复创建有效检查；重复投递不会再次读取已经处理的运行 |
| 相同文章链接再次出现 | 去掉跟踪参数和片段后，按全局唯一标识复用候选；保留每次运行的重复数量 |
| arXiv 摘要、HTML 与 PDF 链接 | 采集候选保留版本差异；文章按不含版本号的论文编号去重，修订版转为人工处理，不重复发布或自动覆盖 |
| DOI 链接 | 统一 DOI 主机和大小写；不声称已自动识别任意网页正文中的 DOI |
| 相同原文再次导入 | 原始文件校验值和解析器版本一致时复用原文版本 |
| 已有生成任务或完全相同文件 | 复用任务，包含正在运行、失败和已完成任务；不会因采集重新调用模型 |
| 不同链接但正文一致 | 对规范化后的完整正文计算校验值，阻止自动创建重复任务，保留关联候选 |
| 已有文章的同一规范网址 | 转为人工处理，不覆盖已保存文章 |

不同媒体对同一事件的改写、标题相似、HTML 与 PDF 语义相同，尚未实现自动事件合并。同一链接原地更新正文也不会定期重新生成；须重新导入核对版本。产品新版本使用不同网址，或 arXiv 有明确版本后缀时，可成为新候选；已有论文的修订版仍需人工核对，不自动覆盖已发布解读。这些边界与开放搜索、实体发现一起列为后续工作。

## 额度、暂停与恢复

本机配置：

```dotenv
INTEL_COLLECTION_ENABLED=true
INTEL_COLLECTION_DAILY_GENERATION_LIMIT=6
INTEL_GENERATION_PROVIDER=deepseek
INTEL_DEEPSEEK_MODEL=deepseek-flash
INTEL_DEEPSEEK_REASONING_EFFORT=low
```

每日上限按 `Asia/Shanghai` 日期计算，限制固定来源自动创建的生成任务数。名额与任务一起提交；失败或暂停后没有返还名额。排队候选在次日再次核对原文日期和有效期。人工生成、人工重试和其他模型调用用量不计入这个自动任务数，因此它不是账户总费用上限。实际词元用量保存在原有生成记录中。

暂停来源后停止创建新读取任务和新生成任务，尚未开始的自动模型任务会被停止并记录原因。已经开始的读取或模型调用可以完成，结果仍只保存为待审核草稿。提交管理员停用或失去权限后不继续推进该配置；另一管理员重新启用即可接管。

栏目读取失败按原检查间隔逐次延长，最多 7 天；管理员可立即检查。原文失败可从候选或导入页手动重试，最多读取三次。模型失败不自动重跑，需在原文详情核对日志后手动重试，沿用最多三次启动的限制。人工重试后的状态会同步回候选。

调度每分钟重新投递尚未进入执行的持久任务，恢复队列短暂不可用造成的等待。读取超过 5 分钟、生成超过 32 分钟仍未结束时标记中断；中断模型调用不会自动重跑。单个来源或候选失败不阻塞其他来源。

## 初始化与运行

```bash
# 在 backend 目录执行数据库迁移
.venv/bin/alembic upgrade head

# 配置所有来源；默认暂停，--enable 只启用配置文件中已验证的来源
.venv/bin/python -m app.cli seed-collection --owner <管理员账号> --enable

# 在项目根目录启动定时调度和采集进程
make scheduler
make worker
```

初始化命令不会覆盖已有配置。新增来源通过管理员 API 创建；URL、方式、类别、机构、证据性质、关键词、间隔和近期窗口都属于配置。候选冻结发现时的配置，后续修改文件不会改变已排队任务。

## 接口

以下路径都以 `/api/admin/collection` 开头，需要有效管理员会话；写操作检查 CSRF。

| 方法与路径 | 用途 |
| --- | --- |
| `GET /plans` | 配置列表、总开关、每日自动生成上限、模型和推理强度 |
| `POST /plans` | 创建经校验的栏目配置；默认暂停 |
| `PUT /plans/{id}` | 更新后续检查使用的配置，已有运行及候选的配置快照保持不变 |
| `POST /plans/{id}/enabled` | 启用或暂停，启用时由当前管理员接管 |
| `POST /plans/{id}/check` | 立即检查，已有等待或执行记录时复用 |
| `GET /runs?plan_id=&limit=&offset=` | 检查结果、新发现与重复数量、错误及原始响应文件位置 |
| `GET /items?plan_id=&limit=&offset=` | 候选状态、处理原因、导入与生成关联、草稿编号 |
| `POST /items/{id}/retry` | 手动继续失败候选；模型失败仍要求从生成详情明确重试 |

数据表为 `collection_plans`、`collection_runs`、`collection_items`、`collection_content`、`collection_budgets`。既有导入、生成、证据及文章表继续复用。迁移 `8696dbb3caf0` 已应用；原文解析器升级为 v3，新增 Article 类 JSON-LD 的 `datePublished` 读取，旧原文版本与引用保持不变。

## 验证与后续

本批实际运行记录见 [固定采集验证](collection-validation-20261103.md)。自动测试使用替代模型验证流程；真实运行另行核对任务、来源快照、生成输出和草稿状态，二者不混为一谈。

下一步仍需完善时序研究源可用性、事件级合并、同址更新检测、分页回补和开放搜索。日报和周报由后续汇总批次接入，见[汇总与审核](digests.md)。微信小程序、通知及生产部署尚未实现。
