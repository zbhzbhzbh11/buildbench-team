# Hosted Smoke模型通道排障反馈（草稿，未发送）

组织方您好，我们是西电构智队。

我们按模型接入规范使用平台注入的地址、模型别名和短期凭据，Chat Completions非流式调用，store=false、n=1、parallel_tool_calls=false、max_completion_tokens=16000，不使用个人端点或自动重试。

2026年10月20日，我们进行了以下有记录的排查：

| 版本/目的 | 提交ID | 结果 |
| --- | --- | --- |
| 0.1.7首次脱敏诊断 | 20261020T081110Z-d256099d | 首请求27.331秒后502，upstream_rejected |
| 0.2.5原始历史通过包同期对照 | 20261020T082203Z-5a5ead68 | 模型接入失败，HostedModelError，旧日志不含状态码/请求序号 |
| 0.1.8补充状态码提取 | 20261020T083019Z-d1f20bf4 | 首请求0.741秒后502，upstream_rejected |

0.2.5对照包与历史已通过提交`20261016T150613Z-4f351fa7`完全相同，SHA256为`d9bf3632420b64bc4b39131e3dd7c962c1991a6e02e4574a4689eae02f492453`。此次创建独立提交，原历史通过记录保留。

最新0.1.8 Run：
`hosted-20261020T083019Z-d1f20bf4-46dc9070f46b`

该Run的直接观测：

- 首个生成请求，13267字节，只有system/user两条消息，尚无assistant/tool续轮。
- HTTP502，error.code=`upstream_rejected`，error.type=`buildbench_gateway_error`。
- 完整读取142字节JSON错误。限定状态字段及错误消息中明确的HTTP/status code数字提取结果为空；检查x-request-id、request-id、x-correlation-id、traceparent头未取得追踪信息。
- Agent退出1，独立最终构建未运行。没有自动重试、切换凭据或个人模型回退。
- 新版与历史版均使用规范允许的请求字段；这不是对服务端内部原因的断言。

烦请按该Run核查：

1. 网关转发至上游的原始HTTP状态和可公开的脱敏拒绝原因。
2. 是否为路由/模型可用性、上游认证、限流或请求字段兼容问题；若为字段问题，请指出字段名和支持的格式。
3. 这些失败请求的用量是否确认、如何结算，以及何时适合重新验证冻结包。

可提供官方可见日志、截图、受测ZIP哈希及离线请求结构比较；附件不含凭据和源码正文。谢谢。
