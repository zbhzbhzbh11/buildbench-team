# FullFile + EvidenT 正式 Agent 来源与边界

本轮开发基点：`26b5725e8e04652ce8f78d9ce29bfcf862f29b82`。

| 来源 | 固定提交 / 路径 | 本轮使用方式 |
| --- | --- | --- |
| 项目正式原型 | main `26b5725` / `agent/src/` | 保留日志分析、开发诊断和基础文件安全工具；新增正式动作入口 |
| 项目 FullFile .2 | `57e04d777027c3a5f41d933211bdfa0cf2b49152` / `baselines/paper-fullfile/src/provider.py`, `capabilities.py` | 选择性移植协议解析、native 历史和显式能力配置；注册表和全局费用账本独立扩展 |
| EvidenT 参考 | `d425622465d831af8d8813eec950921378783924` / `evident/client.py`, `tools/repair/edit_guard.py`, `tools/analysis_and_repair/arch_know_search.py` | 参考证据、局部编辑和检索思路；本轮不复制其 MCP 控制器、付费分析工具或原始知识 CSV |
| 官方协议 | rc.3 Starter Kit / submission.html, rules.html | 只读核对 v0.1 工作树、完成记录、退出和验证合同；不修改 runner/validator/题目 |

FullFile 是本仓库项目代码。EvidenT 为 MIT 代码，参考许可随包说明保留；知识 CSV 的原始资料许可未经单独核查，因此不纳入包。最小知识资源使用自行编写的通用诊断提示，并逐条记录公开资料链接、来源说明和版本。

正式代码只依赖包内 `src/` 与 Python 3.11 标准库。实际构建由仓库外开发环境执行，退出后验证候选；正式模式没有构建工具。未构建候选保持 `unverified`。本轮不进行官方上传或评测。

初始官方来源核对日期：2026-10-09。v0.1 要求完成记录 `schema_version: "0.1"`、`status: "completed"` 和正常退出 0。当前 hosted build feedback 尚未提供。具体本地 ready 和包结果见交付报告，不能据此文件推断已经 ready。

实施步骤见 [计划](superpowers/plans/2026-10-09-fullfile-evident-success-first.md)。最终架构与能力证据在完成集成后写入交付报告。
