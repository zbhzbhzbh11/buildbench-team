# EvidenT 局部编辑＋提示词澄清离线实验

日期：2026-10-22。分支：`feature/evident-repair-prompt-clarity`。
对照基线：`472d50e627bbad0d41fb5ef29adab138776720c9`，
分支 `feature/evident-safe-partial-edit` 保留，未修改其工作树或远端。
本分支从该提交继续，不能替代已安排的局部编辑版。

## 隔离与范围

已读取工作区 AGENTS.md、局部编辑报告、免费验证回执和外部开发进度。
局部编辑工作树干净，提交与回执一致。原三轮工作树存在未提交文件，保持原样。
原生工作树工具因当前聊天目录不是 Git 仓库失败，改用 Git 创建独立工作树。
在新工作树从 main 执行 `pull --ff-only origin main`，最新 main 仍是
`26b5725e8e04652ce8f78d9ce29bfcf862f29b82`，不包含 EvidenT。
随后从指定局部编辑提交建立本分支，保留全部已提交基线，不导入旧实验新工作。

生产文件仅修改 `agents/evident-buildbench/src/prompt.txt` 和
`agents/evident-buildbench/src/controller.py` 的提示词字符串。
没有修改循环、停滞、finish 条件、工具权限、局部替换或截断恢复。
controller AST 去掉字符串值后与基线一致；文件工具、Provider、预算、入口逐字节一致。
16000 输出、30 工具轮、1200 秒、外部轮数、费率与共享 200 元规则不变。
Agent 版本元数据仍为 0.1.10，以分支和提交区分此实验变体；没有生成新 ZIP。
没有修改旧实验或自动化。已有 heartbeat 保持暂停，绑定提交仍是原局部编辑版。

## 提示词前后差异及原因

### 1. 候选实施与成功验证分开

原开头：

> make minimal complete artifact edits, then consume fresh external build feedback before the next attempt.

新开头：

> implement minimal complete candidate edits supported by the failure log and source, and report validation status honestly.

避免把运行中取得构建反馈当作实施候选的前提。
交付后验收模式的实际系统提示词现在明确：

> Acceptance happens after delivery: the platform builds and validates the candidate after this Agent exits.
> Implement a minimal candidate when the failure log and source support a causal fix; the lack of a running build interface alone is not a reason to leave it unapplied.
> Until actual acceptance, report the candidate as unverified and do not claim success.

原无修改结束句是 `When no causal fix can be found, finish with the unresolved cause.`
现在是：

> When evidence is insufficient to support a causal fix, you may finish without editing; name the specific missing evidence.

这允许诚实的无编辑结束，没有新增必须编辑才能 finish 的条件。

原 controller 仅替换同步构建段的首句，仍残留
`Failed candidates and new full log references are retained for the next attempt.`
本次将精确替换范围扩大到完整模式段，清除交付后模式中的同步承诺。
同步反馈模式保留原流程，并准确说明只有配置的 builder 可用时才构建，否则 unverified。
候选完成句的原替换锚点保持不变。没有增加条件提醒或控制阶段。

### 2. 保留功能包括原有输出与安装内容

原说明：

> Preserve existing functionality, tests, assertions, components, binary package inventory and supported architectures.

新说明补充 `library functionality`、`documentation graphics`、`installed contents`，并明确：

> retaining HTML alone does not preserve class or inheritance diagrams.
> Prioritize the build-stopping causal chain without disabling features merely to clear other warnings or errors; passing after disabling a feature does not justify that change.

HTML 还存在不能证明原文档图形完整；关闭后构建通过也不能证明关闭合理。
保留测试、断言、组件、二进制包、架构及原有 symbols/ABI 说明。
同时允许受任务和 patch_policy 支持的构建配置修复，保留 manifest/config/dependency 冻结约束；
不要求修改权限外的环境依赖。生产提示词没有新增具体 Case、历史补丁或特定文档工具策略。

## 免费验证

证据目录：`D:/竞赛/build-bench/测试结果/evident-repair-prompt-clarity-20261022/`。

| 验证 | 实际数量 | 结果 |
| --- | --- | --- |
| 修改前 Agent 全套 | 141 tests | 141 通过，0 失败，0 跳过 |
| 新增定向测试 | 3 methods，7 个模拟子场景 | 最终通过，0 失败，0 跳过；包含在最终全套内 |
| 修改后 Agent 全套 | 144 tests | 144 通过，0 失败，0 跳过 |
| 完整系统提示词实际序列化捕获 | 4 个协议／模式组合 | 4 通过；独立脚本记录，不计入单元测试数量 |

新增测试使用真实 Controller、文件工具和 Provider，只替换外部传输。
捕获 Responses `input` 及 Hosted Chat `messages` 中的完整 system，
分别覆盖 after_delivery 与 synchronous_feedback。
同一模式两个协议发送的 system SHA 相同：

- after_delivery：4181 字节，`37b0aef8f535563dd97a63cebcf4c461c7563fc207502943b018afadc724ecab`。
- synchronous_feedback：4276 字节，`6f3eb824ad2f86103b5d341e7d17b7f657fd8d27fa0c81e4f26be52b6de952ff`。

完整 system 与实际序列化请求保存在 `prompt-capture/`，并检查模式残留及新增说明接入。
模拟路径包括正常整文件编辑、局部编辑、check 后继续编辑、合法 finish、
以及明确缺失证据时不修改。交付后模式均无运行中构建，结果保持 unverified。
脚本给定调用仅证明流程兼容，不断言模型必须编辑、必须选择某种补丁或会解决真实问题。
现有全套继续覆盖同步候选反馈、局部保护、截断恢复、轮数及停滞行为。

失败记录保留：首次新增测试有 3 个子场景失败，其中 2 个复现提示词残留，
另 1 个是同步测试只提供一次响应却保留多次尝试的夹具错误。
将该提示词接入夹具限制为一次尝试后，修改生产提示词之前仍有 2 个预期失败；
修改后通过。分别见 `prompt-wire-before.log`、
`prompt-wire-before-corrected-fixture.log`、`prompt-wire-after.log`。
全套日志为 `agent-baseline.log`、`agent-tests.log`；范围核验为 `scope-check.json`。
宿主没有改动，本轮没有重跑宿主或实际包构建，不复用旧测试数字冒称新结果。

独立审查未发现重要问题。审查者核对生产差异、测试、144 项日志和四份完整实际请求，
确认模式说明、功能保留边界及离线结论一致；没有把阅读日志说成重新执行测试。

复现单元回归（Linux Python，从本分支 `agents/evident-buildbench` 运行）：

```sh
python3 -m unittest discover -s tests -v
```

## 未完成与后续

本轮真实模型、官网上传、Smoke、付费测试均为 0，未触碰共享账本。
未运行 bb check 或 bb ready，不称 ready，不确认最终参赛版本。
离线结果仅证明提示词接入和流程兼容，不能证明真实修复率提高，也不能保证无退步。
后续真实评估需另行安排，保留局部编辑版与本提示词变体做同条件独立对照；
如上传本变体的新 ZIP，必须取得该确切 ZIP 自身的 Smoke 资格。
只普通 push 本分支，不合并、不替换稳定基线或已安排受测提交。
