# buildbench-team

Build-Bench 挑战赛（ICSE 2027）团队开发仓库。

当前开发版本为 **my-agent 0.5.4**，源码、配置和自测位于 [`agent/`](agent/)，运行方法见 [Agent 使用说明](agent/README.md)。使用 Python 3.11 标准库，无第三方依赖。正式入口仅根据初始证据读取和修改源码，退出后由独立验证器构建。

已完成证据提取、模型接口、受控修改与回滚流程。正式入口可在显式配置开发 Provider 后执行通用修复，但比赛 Provider 尚待接入。

[`examples/hello-agent/`](examples/hello-agent/) 保存官方 rc.3 快速开始 Agent 的已验证快照。该示例已通过 Hosted Smoke Test 的 `hello` Case，用于复现打包、上传、执行与验证协议；它包含 Case 专用固定修复，不得作为正式评测方案。验证记录见 [`docs/hello-smoke-test.md`](docs/hello-smoke-test.md)。

## 本分支的修改与验证

本分支以队友原版 0.4.10（`9a098678199e93d70cf42696452ee95ea49cf965`）为基线，保存本地开发和测试过的 0.5.4，不合并原分支后续的独立开发改动。保留原仓库目录结构；本次提交包含 Agent 源码、配置、测试和通用本地验证器，不包含数据集、API Key、模型运行历史、Case 答案或虚拟机配置。

主要变更是正式入口改用直接工具循环，改善结构化工具错误反馈、初始日志搜索、内部相对符号链接的只读处理，以及实际请求预算提示。修改仍需满足已读源码、版本与事务校验；不按 Case ID 或包名选用预设补丁。

0.5.4 的 Linux Agent 离线测试共 416 项：415 项通过，1 项 Windows 专用测试跳过；官方 `bb check` 已通过。这不代表真实用例全部修复成功。历史版本 0.5.2 已有 libbpp-raa、python-reportlab、node-re2 三例构建通过证据，其中 node-re2 的相同补丁复用了之前完整构建证据。0.5.4 的 EEG 候选补丁已通过独立完整构建，但验证器的前后环境一致性检查未通过（`same_build_environment=false`），因此暂不计作已验证修复；Go 本地工具链与官方失败环境仍有差异。最新版本尚未完成五例真实修复回归，尚未运行 24 例总测。

通用宿主验证逻辑位于 `tools/formal_case_validation.py`，其测试位于 `tools/tests/`。该工具在 Agent 退出后进行干净源码补丁重放、源码包回包与完整构建；它不属于 Agent 在赛事环境中的执行依赖。
