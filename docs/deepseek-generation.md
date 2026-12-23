# DeepSeek 内容生成

文章、日报和周报的新任务使用 `deepseek-flash`，启用思考，推理强度为 `low`。历史任务保留原来的 Codex 提供方和模型；重试沿用任务记录。提供方选择只影响这个应用。

## 配置与调用

`.env` 中设置 `INTEL_GENERATION_PROVIDER=deepseek`，其余配置见 `.env.example`。密钥从 `INTEL_DEEPSEEK_API_KEY_FILE` 指向的权限为 600 的文件读取，不把密钥写入环境示例、请求记录或业务备份。当前密钥文件是 `data/credentials/deepseek-api.key`。

固定调用官方 `https://api.deepseek.com/chat/completions`，使用 JSON 输出模式，把现有输出结构和编辑要求发送给模型。没有工具调用，也不自动切换到其他模型服务。默认最多 16384 个输出词元，网络读取等待不超过 60 秒，整个响应另受 600 秒时间检查和大小限制约束。

文章、汇总、审核和主题建议都通过 `model_provider.run_model` 调用模型。任务新增 `provider` 字段，迁移为 `c48f20261104`，旧记录默认 `codex`。后台概览及生成记录显示实际提供方、模型和推理强度。

## 改用内网模型

设置 `INTEL_GENERATION_PROVIDER=internal`，并在 `.env` 填写 `INTEL_INTERNAL_MODEL_URL`（完整的 chat/completions 地址）和 `INTEL_INTERNAL_MODEL`。该服务须兼容 OpenAI 接口并支持 JSON Schema 约束，不使用密钥。推理强度由 `INTEL_INTERNAL_REASONING_EFFORT` 设置，默认 `low`。地址只写在 `.env` 中。切换只影响新建任务，已有任务继续使用原来的模型服务。

## 校验与审核

响应必须完整结束、最终正文必须为 JSON 对象，空结果、截断和工具调用均不接收。文章继续逐字核对原文摘录、引用编号和发布机构、类别、日期；汇总只使用期次内已审核发布的文章版本。校验通过后仍只保存草稿，不自动发布。

每次调用记录使用量、耗时、状态和最终正文。认证头、密钥和思考文本不记录。`provider-content.txt` 保存最终正文，便于定位模型返回格式错误。失败的正文不会被修补成事实或自动发布。

## 本次验证

- 原文：[Which Category of Industrial AI Software Do You Need?](https://litmus.io/blog/guide-industrial-ai-software-categories)，Litmus，2026-09-02；使用已有导入版本。
- 任务：`9ef92405-1946-4dff-bd02-ac3e1e8e7891`，共两次真实调用。第一次返回不合法 JSON 被拒绝；第二次通过结构与逐字引用校验。
- 草稿：`a5b37f9d-a36f-42a2-b1ec-540a8e67dc9b`，未发布，`semantic_reviewed=false`。记录保存在 `artifacts/deepseek-validation-20261104/`。
- 后端既有生成、汇总、采集相关测试 48 项通过；新增适配器及文章、日报、周报路由测试 15 项通过。日报和周报的 DeepSeek 路由采用模拟响应验证，本次未额外付费生成真实汇总。
- 密钥可用性和文章生成已经真实验证；内容准确性及行业判断仍需审核。

## 解读和洞察的后续质量设计

目前已执行的是统一提示词、结构和引用校验，还没有按内容类别加载 skill。可把公共文章模板和分类规则维护为有版本的文件，由后台在创建任务时加载，并把完整提示词及版本冻结在任务中。DeepSeek API 不会自行读取服务器上的 SKILL.md。

公共规则保留“解读／洞察”和各自的一句话开头。产品规则检查功能变化、解决的问题、可核验的结果与厂商自述；时序规则检查任务、数据、预测跨度、切分方式、指标、对照方法、泄漏风险与跨工况适用性；PHM 规则检查对象、测点、采样、转速负载、故障标签与现场验证；智能体规则检查工具权限、流程编排、失败处理与评测。未在原文给出的内容应明确未知，不能补造。

洞察应从原文事实推导具体工业价值，保留条件，不把单篇厂商观点扩大为已成立的行业趋势。后续用同一批真实原文对照生成并人工审查，再判断规则是否改善质量。本轮只完成设计说明，未宣称已接入或验证 skill。
