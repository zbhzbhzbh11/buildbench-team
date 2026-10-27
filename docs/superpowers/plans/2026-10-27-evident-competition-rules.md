# Competition Rules Prompt Coverage Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans for this bounded change.

**Goal:** 补齐官网不能省略的Agent行为边界，规则不受知识开关或模板删减影响。

**Architecture:** 0.1.21工作流不变，单一system中固定插入完整规则资产；缺失装配失败，不静默降级。构建合规仍需平台与候选审核，提示不是语义沙箱。

**Tech Stack:** Python、unittest、官方静态检查/打包与断网Provider回放。

**Spec:** docs/superpowers/specs/2026-10-27-evident-competition-rules-design.md

## Global Constraints

- 不修改四例试验、候选、构建、运行配置、冻结包、STOP或账本；不调用模型、不运行真实Case。
- 官网规则§6七项禁止行为、§3.3直接工作树交付、§4/7数据与模型边界、§5验收及版本化资源要求不能因精简而删除。
- 不将Smoke时限当正式评测固定参数；允许的包内修复不能被笼统冻结。

## Review Focus

- 八种协议/模式/知识组合均下发同一完整规则。
- 规则文件缺失/空白、模板插槽缺失/重复均在模型请求前失败。
- 合法的完成诊断不被“不得篡改官方结果”误禁；平台正式提供的当前Case不被“隐藏资产禁令”误禁。
- 平台声明的模型调用不被“未披露远程干预禁令”误禁；本地开发假构建不与正式评测禁主动构建冲突。
- 测试/架构语义限制明确，但不能声称提示可自动识别或阻止所有违规补丁。

### Task 1: 完整核查、装配和免费验证

**Files:** 新增src/competition_rules.txt与tests/test_competition_rules.py；修改prompt.txt、controller.py的提示装配、agent.yaml、README；新增规则覆盖矩阵说明。

**Interfaces:** 读取已有Case/证据和规则资产；保持现有工具、模型参数、证据与结束/交付行为。

- [x] 官网全文、指南和模型规范归档，逐条映射规则、提示、程序保护和团队责任；两例实际交付只读审查完成。
- [x] 旧装配3方法12子失败RED；条款结构新增2子失败RED；随后绿色通过。
- [x] 实现必加载规则与0.1.22说明；四个针对方法、八种组合和六种错误装配检查通过，Linux全套285项通过。
- [x] 官网rc.5下载及SHA256核对、静态/打包、精确包34项和4组16对应请求检查通过；其余源码/工具/资源不变。
- [x] 独立审查无可行动问题，开发进度和准确产物已记录；提交流程与普通推送核对回执存仓库外，真实效果及语义合规不作保证。
