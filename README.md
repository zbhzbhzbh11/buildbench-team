# buildbench-team

Build-Bench 挑战赛（ICSE 2027）团队开发仓库。

本分支新增 [EvidenT 修改版](evident/README.md)，项目源码位于 `evident/`。本次包含 RPM 归档处理、基于 SHA-256 的局部编辑、真实构建结果保存及相关回归测试，并保留上游许可证。进入 `evident/` 后按项目说明配置依赖、运行环境、数据集和知识库文件。

当前 EvidenT 快照同步自 `evident-model-longcat-20261011` 开发工作树，包含 LongCat 模型传输与历史知识检索改动。历史检索及相关测试依赖 `config/paths.yaml` 指定的本地知识资源，包括 `knowledge_base/build_history_enriched.jsonl` 和 `knowledge_base/build_history_selection.json`；运行前需另行配置这些文件。本次按该工作树的实际文件同步，也移除了当前工作树已不存在的上一版功能质量核验模块。

当前版本为 **my-agent 0.3.0 通用修复开发基线**，源码、配置和自测位于 [`agent/`](agent/)，运行方法见 [Agent 使用说明](agent/README.md)。使用 Python 3.11 标准库，无第三方依赖。

已完成证据提取、模型接口、受控修改与回滚流程。正式入口可在显式配置开发 Provider 后执行通用修复，但比赛 Provider 尚待接入。

[`examples/hello-agent/`](examples/hello-agent/) 保存官方 rc.3 快速开始 Agent 的已验证快照。该示例已通过 Hosted Smoke Test 的 `hello` Case，用于复现打包、上传、执行与验证协议；它包含 Case 专用固定修复，不得作为正式评测方案。验证记录见 [`docs/hello-smoke-test.md`](docs/hello-smoke-test.md)。
