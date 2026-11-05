# 交接：证据选择机制验证

日期：2026-11-05（北京时间）。代码已完成，默认关闭；真实实验未授权、未启动。

## 身份

- 固定开发基线：1d135d8c6f0187eee3aa26b5caaf28dc9715235b。
- 基线父提交：5d5e67712f4ed0734d8e342b79ba461b69bf15aa。
- 实现提交：c990531532a3c3ad68ee278268fab1bb164bd1f8，已正常推送。
- 分支：feature/evidence-decision-selection。未合并main、未强推。
- 工作树：D:/竞赛/build-bench/tmp/evidence-decision-selection。
- 冻结0.5.9：baseline/generic-0.5.9-20261103，37c306b11f87071e0bafb63a1b6ec446865cbdb9。主目录保留此提交。
- 只读参考工作树：tmp/generic-evidence-controller，仍为固定基线且干净。
- 完整代码文件SHA256及冻结产物前后身份：[identity-after.json](identity-after.json)、[identity-before.json](identity-before.json)。7份冻结文件和主目录两份旧未跟踪报告哈希未变。历史归档哈希也未变。
- 后续提交仅保存本文档、结果和本地证据；最终交付提交SHA记录在工作区外《证据管理改进交接-20261105.md》，避免文件引用自身提交SHA。

## 使用与恢复

BB_AGENT_DECISION_EVIDENCE_SELECTION=0为默认关闭，1为启用；仅接受0/1。
新策略只影响重建后的已观察证据选择、排列、有限省略索引。没有新增模型请求或修复门禁。
策略版本decision-evidence.1。启用后checkpoint绑定开关、版本、context_bytes；不兼容配置显式拒绝恢复，保留旧输出并用新目录。关闭时保留基线checkpoint身份与请求行为。
选择审计在runtime输出decision-selection.json、run-report和events中。每个请求区分projection_trials、最终请求字节、sent状态；一次请求可尝试多个容量。references.raw_visibility是原文出现，visibility是当前证据资格，historical材料不授予编辑权限。审计不能证明模型正确使用证据。

## 验证与复检

```powershell
Set-Location 'D:/竞赛/build-bench/tmp/evidence-decision-selection'
python tools/run_decision_selection_checks.py
python tools/offline_decision_comparison.py
```

均为标准库、合成源码/日志、mock Provider。首个脚本禁止网络、DNS和子进程；第二个只允许固定SHA的git show。不会启动真实修复或构建。
最终相关回归246项：237通过、9明确跳过、0失败。首次6项被子进程保护拦截的日志保留在regression-harness-blocked.txt，不算产品通过；跳过项范围见最终输出及test-evidence.md。
独立同预算32组：15改善、13相同、4退步；关闭32/32精确一致，硬检查0失败。支持/反对原文、日志、理由分别检查，不用新策略的分数定义成功。
完整mock请求平均+67.3125字节；索引平均763.625字节（计入原配额）；独立审计平均10471.375字节/次（在模型上下文外）。单次本机投影wall时间平均增加约0.290毫秒，不能当稳定性能结论。

## 局限与下一步

错误/无关假设和小预算可退步；无假设回退，超大证据不保证完整。历史真实轨迹仅支持研究动机，无法证明压缩导致失败。
工程检查材料支持进入另行授权的小规模真实验证。新开关继续默认关闭；先由用户授权真实请求、具体样本及预算，再保持同Provider、轮数、时限、计分规则开展。没有自动恢复队列或定时任务。
真实修复成功率、优于0.5.9、官网Smoke、bb ready及参赛资格均未测/未声明。

## 回退

关闭开关即可恢复原选择行为；配置不兼容时使用新运行输出目录，保留旧审计。也可继续使用冻结0.5.9提交。不删除任何工作树或版本，不覆盖生产ZIP、费用账本、STOP和其他对话工作。

本轮到此停止。
