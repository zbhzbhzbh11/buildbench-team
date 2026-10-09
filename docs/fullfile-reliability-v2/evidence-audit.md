# Full-File v2 证据核对

本页记录 2026-10-09 的离线核对。对象是论文 Full-File 比赛适配基线。正式比赛 Agent 不在本页归因范围内。没有调用模型、构建包、上传文件或创建平台任务。

## 已核对的证据

证据目录是工作区内、仓库外的 `测试结果/fullfile-deepseek-v41-flash-fixed24-20261008/`。

- `official-validation/archive-index.json` 的 96 份日志和反馈，SHA256 与字节数均匹配现存文件。
- `official-validation/local-agent-audit.json` 的 48 条 `agent_result`，与对应原始结果文件完全一致。
- `official-validation/trace-evidence.json` 的 48 条 `start`，与对应原始事件日志完全一致。
- `deepseek-v41-flash-fixed24-evidence-final.zip` 的 315 条文件索引，SHA256 与字节数全部匹配 `evidence-index.json`。
- 早版 `deepseek-v41-flash-fixed24-evidence.zip` 与更新后的索引不完全匹配。回放取最终 ZIP。

|证据文件|SHA256|
|---|---|
|archive-index.json|`7cf20c50e8d4224ee274cb7375e097a45f0c5580b00c5755f8de7c8bffbf5778`|
|local-agent-audit.json|`c41c4ebfd2f743f45ea1a7593530d3933b1d597e3f694b0ffc13a8336668dcce`|
|trace-evidence.json|`16055dfc43ff37aa4ab960eea3f79028d6b470e33a7390ca1661e0c29aa39383`|
|case-comparison.json|`5120a6c8b774394f8fb69ff9024e996786ae8e1cc1213b6adf0c0cf638846f74`|
|model-stage-analysis.json|`9d3745535902af0fa35b4e50703b943cfc572c2ac89834ca8af74ec7a5d14c28`|
|最终证据 ZIP|`c343ca74cdc8d4a9562c34b0fa361ea0b85ee25ce4c1b60f3460f1334540eb7b`|

## 真实响应回放

三份回放文件位于 [fixtures/fullfile](../../tools/tests/fixtures/fullfile/)。完整来源相对路径、源 SHA256、fixture SHA256 和脱敏规则见 [sources.json](../../tools/tests/fixtures/fullfile/sources.json)。

|Fixture|实际故障|来源范围|预期处理|
|---|---|---|---|
|`dsml-invalid.json`|read JSON 后附 DSML 关闭标签|DeepSeek 固定 24 例选定尝试，cysignals attempt-004|严格拒绝，不执行工具|
|`explanation-finish-invalid.json`|说明文字后附 finish JSON|DeepSeek 固定 24 例选定尝试，node-re2 attempt-001|严格拒绝，不提取末尾 JSON|
|`luna-multiple-json-invalid.json`|commentary 和 final_answer 各有一条相同 read JSON|Luna 历史诊断尝试，mantic reportlab attempt-003；不是固定 24 例选定终态|严格拒绝，不任选一条执行|

保留原始 `status`、`error`、`incomplete_details`、`usage` 和 message 的 `type`、`status`、`role`、`phase`、`output_text` 正文。正文逐项与原始源相同。删除标识、时间戳、推理正文、请求配置、工具声明和无关元数据。仓库不保存私人绝对路径、原始配置或认证材料。

三份响应的状态都是 `completed`。将所有 `output_text` 按顺序拼接后，严格 JSON 解析都失败。API 完成状态不能代替动作协议验证。本次只核对和制作回放证据，没有用回放结果推断新的模型成功率。

## 结论及边界

读文件超长反馈在 Luna 选定尝试中出现 8 例，在 DeepSeek 中出现 7 例。最大的 symbols 文件为 313025 字符。事件日志保存完整读取结果，不能证明模型历史也收到了完整内容。原控制器将 JSON 反馈直接截到 24000 字符，是可复现的协议缺陷；现有记录不足以断言每例构建失败均由截断造成。

Raa 的 DeepSeek 轨迹在第 7 轮写 symbols，第 8 轮重读同一文件时被全局重复保护终止。写后验证读不能只按历史动作签名判定为循环。

原缺陷报告的重复保护段有一处名单笔误。DeepSeek 的五例是 Raa、jammy reportlab、rust-blake3、lib2geom、kdsoap。libunwind 的终止码是 `token_reservation_exhausted`，不能计为重复保护。

平台下载范围明确是当前可见日志片段。96 份索引文件中有 15 份恰为 262144 字节，且 `full_internal_logs_available=false`。这些证据不能证明完整平台内部轨迹或全部产物语义。

DeepSeek 原模型阶段为 2 例正常完成并本地通过，22 例模型错误。官方最终工作树通过 7/24，其中 2 例来自正常完成的修改树，2 例来自错误退出保留的局部修改，3 例没有模型写入。缺少原树在相同环境的重复对照，不能把 7/24 解释为修复增益。

Luna 官方通过 12/24；本地标签总数也有 12 例 success，但逐例构成不同。两轮版本、工具协议、选定尝试和预算不同，不能据此推断同条件模型优劣。

## 论文源码依赖与限制

读取的外部源码快照位于工作区 `数据集/external/Build-bench-paper-code/`，提交为 `ccd324d0adc08fdd17c5ef09efe67857a42e2337`。核对时该源码工作树干净。

完整阅读了 `client.py`、`client_patch.py`、`server.py`、相关提示词及配置依赖。项目声明 Python >=3.11，依赖 OpenAI SDK、MCP、dotenv、YAML 等。原版 Full-File 使用 Chat Completions 原生工具调用、完整文件替换、OBS 上传和循环内构建反馈；默认最多 3 次构建尝试，每次 20 轮。比赛适配基线只有 list/read/write/finish，循环内没有构建工具。两者不能视为相同运行环境。

原版提示词要求最小修改和完整文件内容。`client_patch.py` 使用独立 Patch 提示词与 `server_patch.py`。Patch 路径不是本轮 Full-File 修复对象。

原版实现的限制包括：非法工具参数退化成空对象；每个工具结果重复追加整组 assistant tool_calls；上传成功按文本子串判断；构建成功按宽松文本子串判断。原版源码不因本次证据核对而被修改，也不能用这些限制直接替代比赛适配版的具体故障证据。
