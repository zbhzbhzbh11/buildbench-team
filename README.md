# buildbench-team

Build-Bench 挑战赛（ICSE 2027）团队开发仓库。

当前版本为 **my-agent 0.3.0 通用修复开发基线**，源码、配置和自测位于 [`agent/`](agent/)，运行方法见 [Agent 使用说明](agent/README.md)。使用 Python 3.11 标准库，无第三方依赖。

已完成证据提取、模型接口、受控修改与回滚流程。正式入口可在显式配置开发 Provider 后执行通用修复，但比赛 Provider 尚待接入。

[`examples/hello-agent/`](examples/hello-agent/) 保存官方 rc.3 快速开始 Agent 的已验证快照。该示例已通过 Hosted Smoke Test 的 `hello` Case，用于复现打包、上传、执行与验证协议；它包含 Case 专用固定修复，不得作为正式评测方案。验证记录见 [`docs/hello-smoke-test.md`](docs/hello-smoke-test.md)。

独立论文基线位于 [`baselines/paper-fullfile/`](baselines/paper-fullfile/)，当前方法为 `paper-fullfile-reliability.2`。已完成离线工程验收；Luna、DeepSeek 和 LongCat 的具体接口检查结果见 [FullFile 最新记录](docs/fullfile-live-checks-20261009/README.md)。这些检查使用合成读写任务，尚未验证软件包跨架构修复或目标构建。
