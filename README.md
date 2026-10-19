# buildbench-team

Build-Bench 团队修复 Agent，当前版本 **my-agent 0.5.7**。源码、配置和离线测试位于 `agent/`，运行方法见 [Agent 使用说明](agent/README.md)。使用 Python 3.11 标准库，无第三方依赖；正式入口为 `python -m src.main`。

## 修复流程

正式 Agent 根据初始失败日志和仓库，通过受控工具读取源码、提出修改、检查实际候选差异并结束。它不启动目标构建，也不接收本轮修改后的构建反馈。宿主工具在 Agent 退出后独立完成干净源码重放、源码回包和完整构建，`completed` 不等于修复成功。

## 0.5.7 主要变化

- `read_context` 按精确文本定位周围函数、声明或行窗口。Python 使用 AST，其余支持语言明确标注启发式边界；截断不会授权未展示源码。
- `inspect_errors` 从初始日志提取有界错误义务，与实际候选核对，避免遗漏必需符号条目；未知错误仍需语义审查。
- 可选 `record_reasoning` 记录带当前源码引用的假设和反证，避免以改写理由重复失败修改。没有跨 Case 自动学习或按包名选择预写补丁。
- 候选自评绑定源码哈希和错误覆盖，完善工具拒绝恢复与证据进展记录。

包含此前 0.5.6 的离散编辑、测试契约保护、候选复核和预算修正。默认预算为 480000 累计 Token、24 次 HTTP、600 秒、估算 1 元；显式更低配置及持久账本仍然生效。

## 验证与范围

0.5.7 冻结快照此前 Linux Python 3.11 离线测试为 505 项：504 通过、1 平台跳过；官方 Starter Kit 静态检查为 valid。该版本尚未进行真实付费 Case 回归或 Hosted Smoke Test，不能据此宣称官方修复成功率。

`tools/formal_case_validation.py` 和 `tools/tests/` 是通用本地验证工具，不是 Agent 的赛事运行依赖。目前本地验证使用 Ubuntu 容器与在线依赖，与官方固定 Validator、逐 Case 锁定依赖及 chroot 环境尚未对齐；本地通过需官方环境复核。

保留原仓库的 `agent/`、`tools/`、`docs/`、`examples/`、`regression/` 结构。此次仅更新必要源码、配置、测试和使用说明，不上传数据集、凭据、模型历史或 Case 修复工作树。`examples/hello-agent/` 是保留的官方协议冒烟示例，其中固定修复不属于通用 Agent 流程。
