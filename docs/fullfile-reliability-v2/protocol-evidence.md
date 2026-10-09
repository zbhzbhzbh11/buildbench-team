# FullFile v2 协议依据

核对日期：2026-10-09，Asia/Shanghai。只读访问官方文档，没有调用模型，没有构建或平台验证。文档说明与合成响应合同都不能证明本项目真实接口或修复能力。

## 依据版本与接入路径

| 供应商 | SDK 风格 base | 本轮 route | 依据与版本 |
| --- | --- | --- | --- |
| OpenAI | `https://api.openai.com/v1` | `/responses`；有型号依据时 `/chat/completions` | [Function calling](https://developers.openai.com/api/docs/guides/function-calling)、[Responses reference](https://developers.openai.com/api/reference/resources/responses/methods/create)、[Chat reference](https://developers.openai.com/api/reference/resources/chat)。没有取得稳定的页面发布日期。 |
| DeepSeek | `https://api.deepseek.com` | `/responses`、`/chat/completions` | [Responses](https://api-docs.deepseek.com/zh-cn/guides/responses_api/)、[Thinking Mode](https://api-docs.deepseek.com/guides/thinking_mode/)、[Chat API](https://api-docs.deepseek.com/api/create-chat-completion/)。当前示例型号为 `deepseek-flash`，不能自动替换历史配置。 |
| Qwen | `https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/compatible-mode/v1` | `/chat/completions` | [Function Calling](https://help.aliyun.com/zh/model-studio/qwen-function-calling)、[Chat 参数](https://help.aliyun.com/zh/model-studio/qwen-api-via-openai-chat-completions)。按地域和业务空间配置；旧 DashScope 域名仍可用。页面更新时间没有取得可确认的数值。 |
| LongCat | `https://api.longcat.chat/openai/v1` | `/chat/completions` | [Chat API](https://longcat.ai/platform/docs/zh/api/chat)、[API 概述](https://longcat.ai/platform/docs/zh/api-docs)、[更新日志](https://longcat.ai/platform/docs/ChangeLog.html)。日志最新可见条目为 2026-09-25。 |

base 不能已经包含 operation。离线合同检查最终 URL，拒绝重复 `/v1`、远程 HTTP、URL 凭据、query 和 fragment。本地测试 HTTP 端点的许可不证明任何供应商服务可用。

## 原生历史与参数差异

OpenAI Responses 用 `function_call_output.call_id` 配对，保留工具响应对应的 reasoning 项。Chat 每次模型响应只追加一次完整 assistant 工具消息，再逐项追加 `role=tool` 与原 `tool_call_id`。严格 schema 必须闭合 object 的额外字段，并将属性列为 required；选填用 null 表达。GPT-6 Astra 和 GPT-6.1 Sol 的工具调用需要 Responses。这些当前说明不能代替历史型号核对。

DeepSeek Responses 是无状态接口。`previous_response_id` 不可用于恢复历史；`parallel_tool_calls` 和 `max_tool_calls` 被忽略。回传 reasoning 的明文 `content`，不回传不支持的 summary 或 encrypted_content。思考开关使用 `reasoning.effort`：none 关闭，low/high/max 开启，默认 high。Chat 的 `thinking` 与 `reasoning_effort` 不能机械搬到 Responses。

DeepSeek Chat 携带 tools 时，后续各轮均需完整回传 `reasoning_content`，包括没有工具调用的轮。思考开启时 required 与指定工具不支持。strict 是 Beta，另需 [Tool Calls](https://api-docs.deepseek.com/guides/tool_calls/) 所述 `/beta` base；本轮保守 profile 未实现该 Beta 路径，不接受 strict=true。该页经 web 抓取失败后，用只读 HTTP 得到 200 核对，未请求模型服务。

Qwen 的工具调用与思考能力按型号核对。Qwen required 在非思考模式也不保证调用，思考模式不支持 required 或指定工具。Python SDK 的 `enable_thinking`、`thinking_budget`、`preserve_thinking` 通过 extra_body 传递；本项目直接 HTTP 应放 body 顶层，不能发送 extra_body 外壳。当前 qwen3.8-max/flash 的历史思考保留要求不能套给全部 Qwen 型号。正文 response_format 的 strict 不等于 tools.function.strict；本轮不声称 Qwen 工具严格 schema 已获完整依据。

四家保守 profile 当前只允许 `tool_choice=auto`。这是本项目的明确能力限制，不能写成供应商都不支持其他选择。原生模式和正文 JSON 动作模式独立配置；失败后不能自动换接口或动作模式。

## 思考与计量

OpenAI Responses 用 max_output_tokens，Chat 的完整输出限制按型号使用 max_completion_tokens。报告的 output/completion tokens 包含不可见输出；reasoning 是其中的子项。详见 [Counting tokens](https://developers.openai.com/api/docs/guides/token-counting)。

DeepSeek Responses 用 input_tokens/output_tokens，缓存和推理为子项；Chat 用 prompt_tokens/completion_tokens，另有缓存 hit/miss 和推理细项。不能把已经包含在总量中的子项再次相加。

Qwen 的旧 max_tokens 通常仅限制回答，不含思考。开启思考时另需显式 thinking_budget，并在请求前预留回答与思考之和；缺少上限不能借默认最大思维链运行。Max 3.7+ 等明确型号支持 max_completion_tokens 限完整输出，官方注明最多 10 token 误差，应额外预留。Qwen3.8 thinking_budget 与 reasoning_effort 不可同传。参见 [限制思考长度](https://help.aliyun.com/zh/model-studio/deep-thinking)。控制台参数范围不能当成所有型号 API 的统一范围。

Qwen usage 的 reasoning_tokens 已包含在 text_tokens 内。缓存数也属于输入子项。LongCat 基础 Chat 文档没有完整的 usage 细项约束，矩阵将标准 Chat 用量解析作为代码合同，具体计费与细项保持未知。

## LongCat 证据缺口

官方 Chat schema 当前列 `LongCat-2.5-Preview`、`LongCat-2.0`，有 thinking 对象与 max_tokens。该页没有完整列 tools、tool_choice、tool role、tool_call_id、reasoning 历史和用量细项。本轮不能声称托管 REST 工具字段已全部得到官方 schema 确认。

2026-06-30 更新日志声明 LongCat-2.0 支持原生工具；2026-05-29 条目记录六个 Flash 型号退役。历史型号不能成为当前默认配置。

补充证据只用于解释能力层级：

- [官方 LongCat-2.0 源码](https://github.com/meituan-longcat/LongCat-2.0) 的本地 tokenizer 工具样例使用 dict arguments 与 tool name，格式不同于标准 HTTP 字符串参数和 ID。
- [官方 LongCat-DeepResearch 源码](https://github.com/meituan-longcat/LongCat-DeepResearch) 的 backend contract 有 OpenAI 工具字段，但 backend 可由用户接入自己的服务，不能作为托管 endpoint 的完整承诺。
- [官方 Hermes 配置](https://longcat.ai/platform/docs/zh/hermes-agent) 确认 `/openai/v1` base，没有补齐 HTTP 工具 schema。

LongCat 原生实现与合成合同的证据标记为 `hosted_schema_pending`。strict、并行控制及 Responses 保持未知；本轮 LongCat Responses 未实现。Qwen [Responses API](https://help.aliyun.com/zh/model-studio/qwen-api-via-openai-responses) 有附加路径与型号依据，但本轮最低范围不实现该路径。Claude Messages、Gemini 原生接口未实现。

## 离线合同状态

`compatibility.json` 中的 `explicit-fixture-model` 只表示显式设置的合成模型标识，不是可调用的实际型号。native 和 JSON 的读取、写入、结束循环仍须由完整 Provider 与控制器合同证明。

配置合同首次执行命令：`python -m unittest discover -s tools/tests -p test_fullfile_config.py -v`。

首次结果：35 个测试方法，16 个失败、10 个错误（计数包含 subtest）。发现供方变量与默认地址未接入、旧开发凭据可跨供方回退、未显式选择供方也可运行、未知协议可被猜为 Chat、空白型号及若干资源上限未拒绝，以及 DeepSeek 原生 Chat 无动作纠错丢失 reasoning 历史。后续实现由主执行 Agent 修复；本文不预写通过状态。

真实接口验证、真实修复验证、目标构建和官方平台验证均未运行。
