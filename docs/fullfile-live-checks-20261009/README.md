# FullFile 最新接口检查

检查日期：2026-10-09。方法为 `paper-fullfile-reliability.2`，包版本 `0.2.0`。受测代码提交为 `312d68ec0fe3e63c5dcb84c8b156a09a007dd4f2`。本目录整理已有检查，未新增模型请求或软件包构建。

## 当前结果

| 配置 | 实际接口和动作模式 | 最新检查 | 尚未验证 |
| --- | --- | --- | --- |
| Luna：`gpt-5.6-luna` | NovaCode Responses，native，关闭思考 | 复测 3 次完成 read、write、finish | OpenAI 官方端点、其他模式、长期稳定性 |
| DeepSeek V4.1 Flash：`deepseek-flash` | 官方 Responses，native，关闭思考 | 3 次完成 read、write、finish | 其他协议和思考模式 |
| LongCat：`LongCat-2.0` | 官方 Chat Completions，严格 JSON，关闭思考 | 3 次完成 read、write、finish | native 原生工具、思考模式 |
| Qwen | 尚未配置 | 未运行 | 真实接口 |

Luna 实际地址为 `https://ai.novacode.top/v1/responses`，该结果只覆盖这个第三方兼容端点。DeepSeek 地址为 `https://api.deepseek.com/responses`，LongCat 地址为 `https://api.longcat.chat/openai/v1/chat/completions`。均使用 `stream=false`，单次输出上限 16000 token。Responses 显式设置 `reasoning.effort=none`；LongCat 设置 `thinking.type=disabled`。

输入是合成的单文件任务：读取现有 `probe.txt`，将 `before\n` 完整替换成 `after\n`，然后结束。服务响应来自真实接口，但任务不是软件包跨架构修复。没有目标构建、官方验证、功能保持验证或新修复率。正式比赛 Agent 与演示 Agent 的状态仍见各自文档。

机器可读汇总见 [summary.json](summary.json)。[离线兼容矩阵](../fullfile-reliability-v2/compatibility.json) 使用合成模型配置；其中通路通过不能推广为所有真实型号均可用。结果文件内的通用能力字段是代码声明，实际接口结论以本目录的具体配置和请求记录为准。

## 全部检查与费用

| 原始记录 | HTTP 尝试 | 结论 | 保守预算扣减（元） |
| --- | --- | --- | --- |
| [首次 Luna / DeepSeek](evidence/fullfile-live-interface-smoke-20261009T155349/summary.json) | 6 | Luna 读写完成但未 finish；DeepSeek 完整循环通过 | 0.175576 |
| [Luna 复测](evidence/fullfile-live-luna-retest-20261009T160609/summary.json) | 3 | 完整循环通过 | 0.004330 |
| [LongCat 检查](evidence/fullfile-live-longcat-check-20261009T161613/summary.json) | 3 | JSON 完整循环通过 | 0.003398 |
| 合计 | 12 | 保留每轮结果，不合并成修复成功率 | 0.183304 |

Luna 首轮第二次请求发生连接异常，第三次重试得到 write，随后请求次数预算耗尽。原始 `failed` 标签、未知用量和未完成状态保留。复测沿用同一型号、参数、提示词和超时；首个请求逐字节一致。本次复测通过不覆盖首轮异常，也不能证明长期稳定。

已知用量按保守单价计算为 0.017314 元，另有首轮未知用量预留 0.165990 元，合计 0.183304 元。这是本地预算记账，不是供应商账单。Luna 输入/输出按每百万 token 2/10 元，DeepSeek 和 LongCat 按 2/8 元；没有使用缓存折扣。首次四家检查授权上限为 5 元，Luna 复测另获最多 3 次、2.5 元授权；LongCat 沿用此前分配的最多 3 次、2.5 元范围。

## 实现与跨架构修复边界

基线从 Case 元数据和初始目标架构失败日志获取任务背景，再由模型按需列目录、分页读取源码。控制器仅在现有 UTF-8 文件的当前版本已完整读回后，允许模型提交完整替换内容。`finish` 只产生候选补丁；独立评估工具可随后干净重放、检查源码并运行目标架构构建。模型循环没有 shell 或构建工具，当前也不支持新建文件。

当前没有配置 RAG 知识库、向量库或检索服务。跨架构判断依赖模型已有知识、Case 信息、失败日志和本次读取的源码。实现与配置见 [基线说明](../../baselines/paper-fullfile/README.md)，工程边界见 [离线验收](../fullfile-reliability-v2/README.md)。本轮接口检查尚未实测跨架构修复能力。

## 公开证据与离线核验

[evidence-index.json](evidence-index.json) 列出 46 份导出证据的路径、大小、导出 SHA256、原始 SHA256 和工作区内原始归档编号。请求正文逐字节保留，只有合成任务内容；响应只保留动作、工具 ID、状态和原始用量等核验字段，移除无关账户、缓存元数据和私有宿主路径。原始归档保存在仓库外，未改写。连接异常没有成功响应，因此不存在对应响应正文。

仓库不包含密钥、加密凭据、本地供应商加载器或付费检查入口。以下命令只读取已有记录，不联网：

```bash
python docs/fullfile-live-checks-20261009/verify_responses_evidence.py docs/fullfile-live-checks-20261009/evidence/fullfile-live-interface-smoke-20261009T155349
python docs/fullfile-live-checks-20261009/verify_responses_evidence.py docs/fullfile-live-checks-20261009/evidence/fullfile-live-luna-retest-20261009T160609
python docs/fullfile-live-checks-20261009/verify_chat_json_evidence.py docs/fullfile-live-checks-20261009/evidence/fullfile-live-longcat-check-20261009T161613
```

整理后重新运行受保护的离线入口 `python tools/fullfile_offline_check.py`。结果见 [Windows](offline-windows.json) 和 [Linux](offline-linux.json)。Windows 133 项、Linux 137 项通过，均为零失败、零错误、零跳过。九项构建或解包集成测试被明确排除；Windows 另排除四项 POSIX 权限测试，Linux 执行这四项。排除不等于通过。入口禁止联网和构建子进程，只允许必要的离线 git diff/apply 与临时链接检查。
