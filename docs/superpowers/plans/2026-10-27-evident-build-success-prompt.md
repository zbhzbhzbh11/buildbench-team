# EvidenT Build Success Prompt Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** 精简当前提示中与当前修复无关的说明，明确最小完整修复和证据要求，准备可审查合并的 0.1.20 候选。

**Architecture:** 沿用 e4ee0c3 的单一控制器和现有工具，只修改主提示、知识提示和模式提示措辞。与并行日志工具保持独立提交，再核对集成边界。

**Tech Stack:** Python 3.11、unittest、官方静态打包器、离线 Provider transport。

**Spec:** docs/superpowers/specs/2026-10-27-evident-build-success-prompt-design.md

## Global Constraints

- 不调用真实模型，不构建真实 Case，不操作官网、现场运行配置、STOP、账本或冻结包。
- 工具 schema、Provider 参数、证据、知识数据、30 请求/1200 秒及结束/恢复/写入保护不变。
- 保留有效功能、测试、文档和 ABI 要求；不制造无依据修改。
- 提交前更新仓库外开发进度；并行未提交修改不得混入本任务。

## Review Focus

- after_delivery 不得插入同步构建要求；已有两种协议的模式测试和精确入口检查覆盖。
- 知识关闭时不得注入新知识提示或加载索引；已有开关测试覆盖。
- 简化不能删掉过期反馈、参考非指令和符号检查的边界；源码逐条核对和独立审查。
- 支持包内关联修改，不改变 validator 冻结和合法未修改退出；已有范围/协议行为测试覆盖。
- 日志检索并行修改不得被后续合并覆盖；记录提交身份并做三方合并检查。

### Task 1: 精进提示并验证独立候选

**Files:** 修改 agents/evident-buildbench/src/{prompt.txt,knowledge_prompt.txt,controller.py}、agent.yaml、README.md；按新措辞更新既有文字断言，保留行为断言。

**Interfaces:** 消费现有 Case JSON 和工具返回；输出相同协议/证据/工具，只改变 system 正文。

- [x] 阅读现有范围、模式和知识集成检查。保留此前基线 263 项证据，不重复无关构建。
- [x] 修改提示及版本说明。不添加只能检查文字复述的测试；该选择遵循开发指令“不写镜像实现的测试”。
- [x] 运行 Linux 全套；旧词序断言改为接受同义优先关系，行为断言保留，263 项通过。
- [x] 从 0.1.18 精确包生成独立候选，官方打包器通过，23 成员和控制器执行 AST 已核对。
- [x] 两协议 × 知识开关共 16 对应请求仅 system 不同；精确 ZIP 的 12 项合成入口通过。
- [x] 独立审查、更新仓库外进度并提交 `52e5a88`；与集成结果统一普通推送。

### Task 2: 准备并行修改合并

**Files:** 仓库外测试结果目录的合并核查记录；需要时集成已完成且可审查的日志检索提交。

**Interfaces:** 消费两支精确提交及其免费验证记录；输出合并冲突与验证结论。

- [x] 核查日志检索最终提交 `c4b09ba`；Runner 合同修复现已提交 `58739412`，峰时预算仍是独立草稿。
- [x] 在本聊天隔离工作树合并；解决 prompt/README/version 三处冲突，controller 自动合并后执行 AST 与日志分支相同。
- [x] 集成 Linux 281 项、精确 ZIP 入口 12 项、4 组16对应请求、官方静态和打包均通过；独立集成审查无问题。
- [x] 合并清单与真实评估未知边界已记录；共享 main、现场实验、其他工作树不改。统一推送回执保存在仓库外最终交付材料。
