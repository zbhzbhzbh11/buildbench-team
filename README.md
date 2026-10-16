# buildbench-team

Build-Bench 挑战赛（ICSE 2027）团队开发仓库。

独立的 **EvidenT Build-Bench 0.1.4** 位于 [`agents/evident-buildbench/`](agents/evident-buildbench/)，
支持 x86_64、ARM64、RISC-V 六个跨架构方向。固定本地镜像、独立案例清单及四个新增
RISC-V 方向的验收方法见 [跨架构说明](docs/evident-buildbench/riscv-directions.md)。
工程验收使用合成包、真实 Docker 构建和离线测试模型，不能当作真实案例修复率。

当前版本为 **my-agent 0.3.0 通用修复开发基线**，源码、配置和自测位于 [`agent/`](agent/)，运行方法见 [Agent 使用说明](agent/README.md)。使用 Python 3.11 标准库，无第三方依赖。

已完成证据提取、模型接口、受控修改与回滚流程。正式入口可在显式配置开发 Provider 后执行通用修复，但比赛 Provider 尚待接入。

[`examples/hello-agent/`](examples/hello-agent/) 保存官方 rc.3 快速开始 Agent 的已验证快照。该示例已通过 Hosted Smoke Test 的 `hello` Case，用于复现打包、上传、执行与验证协议；它包含 Case 专用固定修复，不得作为正式评测方案。验证记录见 [`docs/hello-smoke-test.md`](docs/hello-smoke-test.md)。
