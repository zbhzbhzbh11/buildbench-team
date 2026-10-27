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

- [ ] 阅读现有范围、模式和知识集成检查。保留此前基线 263 项证据，不重复无关构建。
- [ ] 修改提示及版本说明。不添加只能检查文字复述的测试；该选择遵循开发指令“不写镜像实现的测试”。
- [ ] 运行 Linux 全套；若已有文字断言失败，先确认语义是否保留，再调整断言。任何行为失败须修复。
- [ ] 从 0.1.18 精确包生成候选，用官方打包器检查，核对 23 成员和控制器执行 AST。
- [ ] 对比两协议 × 知识开关共 16 对应请求；除 system 之外必须一致。运行精确 ZIP 的 12 项合成入口检查。
- [ ] 独立审查、更新仓库外进度、提交和普通推送，核对远端。

### Task 2: 准备并行修改合并

**Files:** 仓库外测试结果目录的合并核查记录；需要时集成已完成且可审查的日志检索提交。

**Interfaces:** 消费两支精确提交及其免费验证记录；输出合并冲突与验证结论。

- [ ] 再核查日志检索分支和 Runner 草稿状态，只读取已提交成果作集成输入。
- [ ] 在独立集成位置做三方合并检查；明确 prompt/controller/README/version 的重叠处理，保留日志工具和本次提示。
- [ ] 集成发生时运行相关测试和完整必要检查；未完成的其他任务列为待合并依赖。
- [ ] 记录合并准备状态及真实评估仍未知的边界，不修改共享 main 或现场实验。
