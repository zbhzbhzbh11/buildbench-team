# FullFile + EvidenT 正式 Agent 来源与边界

本轮开发基点：`26b5725e8e04652ce8f78d9ce29bfcf862f29b82`。

| 来源 | 固定提交 / 路径 | 本轮使用方式 |
| --- | --- | --- |
| 项目正式原型 | main `26b5725` / `agent/src/` | 保留日志分析、开发诊断和基础文件安全工具；新增正式动作入口 |
| 项目 FullFile .2 | `57e04d777027c3a5f41d933211bdfa0cf2b49152` / `baselines/paper-fullfile/src/provider.py`, `capabilities.py` | 选择性移植协议解析、native 历史和显式能力配置；注册表和全局费用账本独立扩展 |
| EvidenT 参考 | `d425622465d831af8d8813eec950921378783924` / `evident/client.py`, `tools/repair/edit_guard.py`, `tools/analysis_and_repair/arch_know_search.py` | 参考证据、局部编辑和检索思路；本轮不复制其 MCP 控制器、付费分析工具或原始知识 CSV |
| 官方协议 | rc.3 Starter Kit / submission.html, rules.html | 只读核对 v0.1 工作树、完成记录、退出和验证合同；不修改 runner/validator/题目 |

FullFile 是本仓库项目代码。EvidenT 为 MIT 代码，参考许可随包说明保留；知识 CSV 的原始资料许可未经单独核查，因此不纳入包。最小知识资源使用自行编写的通用诊断提示，并逐条记录公开资料链接、来源说明和版本。

正式代码只依赖包内 `src/` 与 Python 3.11 标准库。实际构建由独立宿主工具执行，退出后验证候选；正式模式没有构建工具。未构建候选保持 `unverified`。本轮不进行官方上传或评测。

初始官方来源核对日期：2026-10-09。v0.1 要求完成记录 `schema_version: "0.1"`、`status: "completed"` 和正常退出 0。当前 hosted build feedback 尚未提供。具体本地 ready 和包结果见交付报告，不能据此文件推断已经 ready。

实施步骤见 [计划](superpowers/plans/2026-10-09-fullfile-evident-success-first.md)。最终架构与能力证据在完成集成后写入交付报告。

## 最终模块与受测版本

正式 Agent 为 0.4.1。最终受测/打包代码 c9f38ac，Provider/账本选择性整合固定 FullFile，编辑/候选/诊断/检索为独立实现。`tools/formal_case_validation.py` 的构建脚本和 profile 适配同一 FullFile 固定提交的 `tools/fullfile_validate.py`；宿主新增可信归档、Git 重放、源码包一致性、完整依赖构建、实际产物与多平台镜像审计、BuildFeedback转换。宿主工具不随正式 Agent 包携带。

`regression/suite.json` 与 `full_cases.json` 只恢复该固定提交的清单元数据。知识是6条原创MIT内容，独立于未经许可核验的CSV。许可保存在 `agent/src/THIRD_PARTY_NOTICES.md`。

最终证据与未完成项见 [验证报告](fullfile-evident-validation-20261009.md)。三模型接口冒烟通过，但真实六次尝试无修改；包可生成，官方ready未通过。
