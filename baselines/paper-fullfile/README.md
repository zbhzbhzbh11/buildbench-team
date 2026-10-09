# FullFile 可靠性修复版 .2

方法编号：`paper-fullfile-reliability.2`，包版本 `0.2.0`。这是独立改进版论文基线，已完成离线工程验收和三个具体配置的真实接口小规模检查。正式比赛 `agent/` 和演示 Agent 均未修改。历史 Luna / DeepSeek 受测方法和固定分母 24 不变。

从 main `26b5725` 建立修复分支，导入受测提交 `8bd515ec83b0f6b56de79a110592daa2b3820236` 的独立基线及直接评估工具/测试。外部论文源码仅参考接口设计，没有复制源码或提示词。

`python -m src.main` 在比赛工作区使用 list_files、read_file、write_file、finish 四类动作，提交对象是 work/repo 的最终净变化。模型结束只得到候选补丁；构建结果始终另行验证。没有 shell、构建、OBS 或 patch 工具；不支持新建文件。

## 显式配置

每次运行设置 `BB_FULLFILE_PROVIDER`（openai/deepseek/qwen/longcat；meituan 是 longcat 的别名）、`BB_FULLFILE_PROTOCOL`（responses/chat_completions）和 `BB_FULLFILE_MODE`（native/json）。原生和文本 JSON 独立，失败后不切换协议。

模型 ID 必须显式配置，不提供默认型号。各供应商分别使用 `OPENAI_MODEL`/`OPENAI_API_KEY`/`OPENAI_BASE_URL`、`DEEPSEEK_MODEL`/`DEEPSEEK_API_KEY`/`DEEPSEEK_BASE_URL`、`QWEN_MODEL`/`QWEN_API_KEY`/`QWEN_BASE_URL`、`LONGCAT_MODEL`/`LONGCAT_API_KEY`/`LONGCAT_BASE_URL`。配置示例只列变量名；密钥由环境注入。

`BB_FULLFILE_BASE_URL`、`BB_FULLFILE_MODEL`、`BB_FULLFILE_API_KEY` 是选定供应商的显式覆盖。`BB_DEV_MODEL_*` 仅在显式 openai 配置下兼容回退。通用 `API_KEY` 不会自动发往其他供应商。base 必须不含操作名。Qwen 地域/业务空间需匹配账号，LongCat base 路径必须是 `/openai/v1`。

`BB_FULLFILE_PARAMETERS_JSON` 指定受限参数配置；不支持字段直接报配置错误。OpenAI Responses 用 max_output_tokens，OpenAI Chat 用 max_completion_tokens；DeepSeek/LongCat Chat 用 max_tokens；Qwen 按具体型号选择，旧 qwen3-max 不套用新型号的 max_completion_tokens。Qwen 思考加独立 thinking_budget 时会额外预留 token；不知道边界不能开启无上限思考。temperature、required、strict 和 JSON response_format 不向所有型号统一发送。

费用配置选一种货币：`BB_FULLFILE_MAX_USD`、`BB_FULLFILE_INPUT_USD_PER_M`、`BB_FULLFILE_OUTPUT_USD_PER_M`，或对应 CNY 三变量。保留默认 12 次请求、80000 累计 token、600 秒、16000 输出 token、240000 字节上下文限制。格式纠正与传输重试共享全部上限；不是增加调用预算。未知用量采用保守预留，与已知实际用量互斥计入。

## 文件与结果

读取按 Unicode 码点 offset/limit 分页，每片最多 4096 码点；目录最多每页 200 项。反馈是完整 JSON，包含哈希、总大小、范围和续读位置。仅当同版本全部范围已回传，且写入前版本仍一致时，允许完整替换。大 diff 整体省略并明确标记。路径、链接、测试、元数据和检查保护保留；-c0 拒绝，删除测试或文档资产引用进入语义待审。保守规则可能拒绝合理修改，需要另行审阅，不能自动判为有效修复。

每个响应最多处理 8 个动作。只读合法项可独立执行并逐项回执；非法参数项不丢弃先前合法结果。ID 不可配对则不执行副作用，用合法纠错消息继续。写入串行；同批读取不授权盲写，冲突写入和 finish 混用拒绝。连续三次相同动作且相关状态未变才终止。

output/agent-result.json 分别记录 model_completed、net_tree_change、changed_paths、written_paths、termination_kind、semantic_review、tool_errors、error_details、usage.ledger 和 build_result。changed_paths 来自最终树哈希，撤回写入不会算净修改。completed 是控制器终态，不是构建成功。

## 离线复现

仓库根目录执行：`python tools/fullfile_offline_check.py`。入口封禁网络和构建子进程，保留必要的离线 git diff/apply 与临时链接检查。九项会实际构建/解包 Debian 包的历史集成测试明确排除；Windows 另排除四项 POSIX 权限测试。排除清单写入 JSON，不能视为通过。

工程证据、合成矩阵和测试结果见 [离线验收文档](../../docs/fullfile-reliability-v2/)。最新具体配置和请求证据见 [真实接口检查](../../docs/fullfile-live-checks-20261009/)。NovaCode Luna 和官方 DeepSeek 的原生 Responses，以及官方 LongCat-2.0 的严格 JSON Chat 往返已通过；Luna 首轮未完成记录保留。Qwen 未配置，LongCat native 原生工具仍待实测。真实修复、目标构建和官方验证尚未运行；不支持 LongCat Responses、Claude Messages 或 Gemini 原生接口。

跨架构修复依赖 Case 信息、初始目标失败日志和按需读取的源码，最终候选补丁由独立工具验证。当前未配置 RAG、向量知识库或检索服务。
