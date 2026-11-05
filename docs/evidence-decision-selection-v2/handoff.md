# 第二阶段交接

本轮为免费离线实施。默认关闭，完成后停止。真实修复率未测。

## 固定身份

- 原开发对照：1d135d8c6f0187eee3aa26b5caaf28dc9715235b。
- 冻结首版：c990531532a3c3ad68ee278268fab1bb164bd1f8；首版报告3a4fb62ef08ff7ae7489ffc39fd657746c70c618。旧报告14份哈希未变，旧32组15/13/4原样复现。
- 本轮首阶段实现：bc3b05a246f89bdc2906b38aba8181daae539d90，已push并通过ls-remote读取确认。
- 最终代码提交：b5bfcd56db3f29cb2a2872ed3d7bc84f773eac9c，补齐JSON日志配对与离线五路工具，已push。其后的文档提交仅保存全部报告。最终完整SHA在仓库外D:/竞赛/build-bench/文档/证据管理改进第二阶段交接-20261105.md记录，避免本文引用自身提交SHA。
- 分支feature/evidence-decision-selection；工作树D:/竞赛/build-bench/tmp/evidence-decision-selection。仅正常提交push，不强推、不合并main。
- 0.5.9冻结分支及主目录仍为37c306b11f87071e0bafb63a1b6ec446865cbdb9。7份固定文件、两份主目录旧未跟踪报告、历史归档保留。
- 文件指纹和检查断言见identity.json、offline-comparison-v2.json及independent-verification.json。

## 配置与恢复

BB_AGENT_DECISION_EVIDENCE_SELECTION默认0，仅接受0/1。策略身份decision-evidence.2。开启时使用当前问题/继承来源/真实修改关联，最多4个同层假设；普通历史已读路径不构成重点。
相关原文份额最多1/3；不足共同展示两个不同原文单元则回退原顺序加准确去重。先选原文，索引仅用剩余空间，最多4条且不超过min(512,history预算/16,剩余空间)。没有模型评分、强制表单、新工具或编辑/finish门禁。
开启checkpoint必须匹配.2与相同配置；旧.1明确拒绝恢复。关闭仍保留原身份及选择行为，E72/72精确A。更换配置用新输出目录，保留旧审计。
C仅去重属于tools/decision_dedup_baseline.py的离线实验，没有新生产模式。

## 提示词迁移的实际路径与工作归属

本工作树实际提示词路径是agent/src/prompt_templates/的repair_system.txt、hosted_delivery_system.txt、knowledge_guidance.txt，加载器agent/src/prompt_loader.py。三个文件与旧运行时文本逐字节相同；缺失/空白资产会产生新依赖错误，打包需保留资产。具体核验见prompt-path-audit.md。
这批提示词迁移属于另一任务，开工时尚未提交。本任务没有恢复旧路径、覆盖文件或将其暂存。控制器只暂存传递probe_history的一个hunk；算法提交本身保留既有内联提示词，兼容实际工作树里的等价外置文本。
因此不能宣称工作树整体干净或提示词迁移已由本任务提交。真实试验前须另行冻结完整源码和所选提示词资产，不能直接把尚未提交工作树当实验版本。
原执行说明仍在D:/竞赛/build-bench/文档/证据管理改进执行提示词-基于1d135d8-20261105.md。

## 证据、开销与真实范围

最终受控检查272项：263通过、9明确跳过、0失败。包括4项共享工作树可选的提示词迁移检查；本轮独立导出源码的45项mock检查及后续34项纯协议/选择回归也通过。跳过项不计通过。
五路72组独立复跑一致、硬检查0失败。D相对C为24改善/48相同/0退步；相对B为8/53/11。原4组相对A的退步在固定夹具上不再出现，不代表所有输入均改善。
D平均索引10.458字节，独立审计11224.361字节；完整mock请求平均比C少56.167字节，个别多376字节。审计成本比B增加。
关键遗漏精确定位B25/62、D0/60，模型可见定位退步；审计文件中的路径不算模型见到。D相对B的11组字节覆盖退步完整保留。不得把测试通过写成语义收益全面提高。

```powershell
Set-Location 'D:/竞赛/build-bench/tmp/evidence-decision-selection'
python tools/run_decision_v2_checks.py
python tools/offline_decision_comparison_v2.py
```

首个脚本禁止网络/DNS及子进程；第二个只允许固定SHA的git show并限制写入新v2结果目录。原始首轮退步保存在interim-v2-rawmix.json/.md，未覆盖。

## 下一步及回退

值得另行申请小规模机制验证：先做三条旧轨迹离线回放，不能捏造旧模型没有记录的假设；再申请xsimd、gnome-shell、python-pyaudio各A-runtime/D-runtime一次，共6运行，模型研究支出建议硬上限5元。扩展3例需再授权，累计上限10元。历史费用只是量级，不是当前报价；资源/构建费用单列。
两臂使用同最终源码，A-runtime关闭、D-runtime开启，同模型/Provider/参数/轮数/时间/Token/质量门禁和原计分。C继续离线，0.5.9不混入主因果对照。试验提案及具体case/task身份见real-validation-proposal.md，配置experiment-disabled.json仍禁用。
关闭开关或继续用冻结0.5.9即可回退；不删除版本，不复活旧源码权限。
未调用真实模型（含免费与连通性），未启动真实修复、Case构建、官网/Smoke、定时任务，未动生产ZIP、费用账本或旧STOP。真实修复率和参赛就绪仍未测。本轮到此停止。
