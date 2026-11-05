# 免费检查与失败证据

所有检查仅使用合成数据、脚本Provider、标准库和本地Git读取。没有真实模型请求、免费连通性探测、真实修复、Case构建、官网或定时任务。

## 先失败，再修正

- 焦点规划10项回归：旧实现7项失败，修正后10项全部通过。覆盖普通旧路径、当前显式问题、继承来源、真实修改、问题切换、多旧假设、错误焦点、状态中立和无假设。
- 原文优先索引5项首次运行，重复索引完整证据、无焦点仍优先及近期材料被耗尽等断言失败，新审计字段不存在也产生错误。完整初次输出保存为projection-red.txt。
- 控制器3项首次运行，本地/hosted两个子场景都没有传递probe_history；接入后相同配置恢复、旧.1版本拒绝和关闭身份全部通过。首次两个路由失败是数据传递缺口。
- 独立审阅确认两个协议形状缺口：JSON role:user源码回执仍在请求却未进入visible；hosted Chat工具组日志无法按call_id配对去重。加上联合容量回退测试共3项先失败（review-red.txt），修正后通过。
- 小预算联合容量测试曾使用过短源码，实际可同时放入源码和日志，不属于“仅一项可放”的前提；据真实观察方式改为较长、版本匹配的源码，验证有限容量回退。没有改离线实验的任何关键标签。
- 原单元压力夹具增加显式问题/探针来源，以对应.2的活动关联合同；实验原8夹具及金标准从冻结c990531读取，未跟随修改。原单引用顺序断言改为验证关注排名和原文真实可见，因为.2允许该情形回退，而不强制优先单项。

## 最终回归

工作树中执行python tools/run_decision_v2_checks.py：首次阶段检查271项，262通过、9明确跳过、0失败，297.825秒；该输出在stage1-regression-output.txt。补齐JSON日志配对后的最终检查272项，263通过、9明确跳过、0失败，291.251秒。完整输出regression-output.txt。4项是另一提示词迁移任务在工作树中存在时额外检查；新runner不依赖该任务尚未提交的文件。
9个跳过与上一阶段口径相同：6项既有子进程/平台检查因受控runner禁止子进程明确排除，3项为Windows/POSIX限制；不把跳过算通过。

为防止其他任务的未提交修改污染代码提交，还从3a4fb62导出源码，只叠加本轮9份文件及控制器probe_history单一hunk。这个快照没有prompt_loader、prompt_templates或提示词迁移测试。45项相关mock检查全部通过（50.757秒），见isolated-index-check-output.txt和isolated-index-check.json。
提交前逐字节确认暂存的10份代码文件与该已测快照相同；未把其他提示词改动暂存。静态compileall与暂存diff检查通过。

## 独立比较

五路72组：全部预算、原配额、原生组原样完整、版本、当前权限和索引/优先份额审计断言通过。E72/72精确A；B旧32非计时字段32/32精确复现，旧15/13/4保留。
独立第二次复跑summary完全一致。复跑原始结果放D:/竞赛/build-bench/测试结果/evidence-decision-selection-v2-20261105/verified-final-comparison-v2.json/.md，小型确认在independent-verification.json。
受控首轮在3个极小预算夹具退步，未覆盖：interim-v2-rawmix.json/.md。最终仍有D−B的11项退步及关键定位覆盖下降，详见findings.md和offline-comparison-v2.json。

## 仅mock复检

```powershell
python tools/run_decision_v2_checks.py
python tools/offline_decision_comparison_v2.py
```

前者禁止网络/DNS和子进程。后者只允许固定SHA文件的git show，输出限制在新v2目录，拒绝覆盖旧报告。C仅为离线策略。未测真实修复率、0.5.9真实优劣、bb ready、Smoke或参赛资格。

补充JSON日志动作/回执必须继承已知attempt日志身份的检查先失败，再修正D与离线C的对应边界。最终隔离快照中的34项纯选择/版本/协议回归也通过，见isolated-final-protocol-output.txt。
