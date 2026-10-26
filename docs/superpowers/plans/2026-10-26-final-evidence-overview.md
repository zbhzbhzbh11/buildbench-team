# 最终证据接线与真实总览 Implementation Plan

> 使用已授权的inline实现、TDD与一次独立评审。用户已要求继续交付，不重复询问例行选择。

**Goal:** 只读消费材料final、Runner发布输出和Core/Digest终态，重复生成两类真实台账。

**Architecture:** 复用已交付a4c01b7；新增三个显式版本化导入器和一个overview编排入口。覆盖台账不生成Agent分子；实验报告保留各自冻结集合。所有来源字节存入本任务独立D盘快照。

**Tech Stack:** Python3.11标准库、unittest。代码从最新main26b5725独立分支开始，仅复用本任务已完成的两个提交，不导入Runner分支代码。

**Spec:** 本轮用户要求及scoring/agent.fe19b62.md；具体输入合同为材料FORMAT、buildbench-runner-export-v1/schema及evident-final-official-terminal-observation-v1。

## Global Constraints

- 不运行Agent、模型、VM、构建或官网；不读或写费用账本、凭据；不写来源文件。
- final材料以handoff中的SHA核对catalog、CSV、验证报告；工作版不计正式发布。
- 源码、配置、依赖、路线接入、真实构建分列；材料和配置核验不等于执行资格。
- S只取同候选官方succeeded。官方DOM中嵌入的完整validator build-result可证明原始succeeded；保留producer success字段及日志不完整事实，不以全文日志为额外计分门槛。
- 官网使用已冻结上传清单、ZIP源码、Agent请求/交付回执核对候选；不以本地未知推翻已经确认的官网结果。本地L仍独立核验。
- 新Runner没有发布真实小批输出时只列待导入；示例和环境/历史重放不得计Agent成功。
- 重验build attempt与Agent round分别保存；追加导入保留旧快照，不改历史报告。

## Review Focus

- final handoff/catalog身份不一致或200个ID不唯一时不得自动接受。
- 同名Case、错候选、错freeze和历史对照不得填当前分子。
- DOM里的其他Case成功、日志中的任意succeeded字符串不得冒充本例官网终态。
- 同轮多个构建尝试不得制造新Agent轮次或从冲突中择优。
- 新缺证、更正或半写输入不得沿用受影响的旧成功；来源和输出不得重叠。

## Tasks

- [x] 1. 为final材料、Runner发布状态、同轮构建重验及官网截断日志补RED测试。
- [x] 2. 实现final_materials.py、runner_exports.py及official_terminal.py，只用明确版本与字段。
- [x] 3. 接入overview/overview-published入口、schema和中文报告，原始记录与哈希归档；同命令增量导入。
- [x] 4. 已导入coverage-v2 final，生成200例覆盖和独立实验报告，官网2/2与本地Q分别保留；未发布Runner批次列待导入。
- [x] 5. 一次独立评审、90项统计测试、重复生成与34份离线文件字节一致、1134份来源保全核验。
- [ ] 6. 重读后追加共享进度，提交并普通push，原子发布本任务scoring.json final。
