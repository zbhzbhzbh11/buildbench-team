# 官方十例固定 Agent 评估执行记录

> 执行者使用 superpowers:executing-plans，沿用现有 Runner 和计分工具。本用户请求已明确授权执行及普通实现选择，不再增加设计确认。

**Goal:** 测出固定十例的真实修复效果，保留历史与环境差异。
**Architecture:** 集成已提交 Runner、POSIX 回传、双口径统计；精确 Agent ZIP 不变。宿主只做配置和必要缺陷修复。
**Spec:** 本次用户九节授权，以及 agent.md（来源 fe19b62）。

## 固定约束

- N=10；Core、Rust-subversion、Ectrans、Libmceliece、Qt、Intbitset、Pybigwig、Libevtx、HTML、Libunwind。
- Agent 42b3326893e0652e641293b78d571880548af097；ZIP bc95ed4118513c4415fcbcc05d9e74934ba68dee5f04da151dfbf80f78a22769。
- 新增费用最多10元；同一共享账本累计200元，76项历史未知预留不动。
- VM串行，最多三外轮，每轮Agent1200秒；历史轮次不重放。
- 最早本地合格候选优先，否则最后合法净修改候选；无合法候选不补原包。
- 不确认最终参赛版本，不启动隐藏评测。

## Review Focus

预算跨冻结仍共享；构建与候选身份绑定；历史轮次不重放；POSIX链接与模式保真；未修改与环境阻塞不计成功。

## Tasks

- [ ] 1. 从最新main建立D盘独立工作树，集成aa97619、a4c01b7与fe19b62；运行保护免费检查；核验发布材料、ZIP、自身Smoke、历史回执、账户和共享锁。
- [ ] 2. 对五个首次Case建立可信配置，先验证首例调度回执，再逐例执行；Ectrans只从原R1候选和真实反馈接R2。仅修复有复现证据的宿主缺陷。
- [ ] 3. 独立完整构建候选，按冻结规则停止、续轮或阻塞；保存每次构建及阶段handoff。
- [ ] 4. 官网对账活动任务，提交最终合法候选，保存确切身份、任务ID、原始终态和可取得日志。
- [ ] 5. 现有双口径工具只读生成报告，更新外部中文进度，验证后提交普通push。

## 已做决定

- 主工作区有两份历史未跟踪文件。按本次明确授权保留它们，不切换他人工作树；新工作树从已fetch的origin/main 26b5725建立。
- 原生create_worktree接口没有D盘位置参数；使用git worktree add遵守用户D盘要求。
- aa97619已经包含8fa80e9的实际Runner/POSIX内容，不再重复合并8fa80e9。
