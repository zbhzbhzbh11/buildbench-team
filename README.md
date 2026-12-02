# buildbench-team

Build-Bench 挑战赛（ICSE 2027）团队开发仓库。

## ICSE 2027 Build-Bench Challenge submission

The frozen repair agent is **my-agent 0.6.1+diag.1**. [Browse the source](agents/frozen-agent/) or [download the original submission ZIP](artifacts/my-agent-0.6.1-diag.1.zip?raw=1). The package manifest specifies Python 3.11 and the entry point `python -m src.release_061`.

The organizer evaluated submission `20261106T131548Z-d933fc5f` in run `FE-20261111T121035Z-bdb27107`. The SHA-256 of the original ZIP is `68ebc97972e40b67c882c2e24822793502c338448c0eede347176461735923a7`.

## 开发版本与历史基线

当前集成开发版为 **EvidenT 0.1.21**，包括 [比赛 Agent](agents/evident-buildbench/README.md)、本地 Runner 和结果汇总工具。来源、验证范围与待合并项见 [0.1.21 集成说明](docs/evident-buildbench/integrated-0.1.21.md)。这是开发集成版本，现有冻结实验不会自动切换。

仓库另保留 **my-agent 0.3.0 历史通用修复基线**，源码、配置和自测位于 [`agent/`](agent/)，运行方法见 [历史 Agent 使用说明](agent/README.md)。以下两段仅描述该历史基线与演示 Agent。

已完成证据提取、模型接口、受控修改与回滚流程。正式入口可在显式配置开发 Provider 后执行通用修复，但比赛 Provider 尚待接入。

[`examples/hello-agent/`](examples/hello-agent/) 保存官方 rc.3 快速开始 Agent 的已验证快照。该示例已通过 Hosted Smoke Test 的 `hello` Case，用于复现打包、上传、执行与验证协议；它包含 Case 专用固定修复，不得作为正式评测方案。验证记录见 [`docs/hello-smoke-test.md`](docs/hello-smoke-test.md)。
