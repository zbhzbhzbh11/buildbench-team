# 固定三例真实评估终态（2026-10-13）

完成3/3，经验证修复成功0/3，自主决定`no_go_24`。环境、100ms完整计时和账本可信，三例均为正常独立finish但`no_candidate/no_fix`，没有候选构建和产物。不是基础设施blocked，也不代表200例正式成功率。

正式Agent固定0.4.12，受测提交`572af2c9e216b8c53479d2d823f92e991368ceca`，包SHA`301a202c73dde32b1ef116d92284f5b13a847d6be4c2743de3812f4959bd608f`。新生产宿主受测提交`1beeabd3999e4abc83600e20c48b4ede6a44df92`。三例之间正式Agent、SYSTEM/RAG、Provider、账户和预算未变，instruction=None；每例实际`python -B -m src.main`仅一次，不注入人工补丁或验证反馈。

| Case | 正式终态 | 净修改/候选 | HTTP | 已知Token | 保守费用元 | 模型秒 | 新完整构建 |
|---|---|---|---:|---:|---:|---:|---:|
| cysignals，ARM64→AMD64 | model_finished，Token容量收尾 | 0 / no_candidate | 6 | 60704 | 0.138700 | 19.926 | 0 |
| libbpp-raa，ARM64→AMD64 | model_finished，Token容量收尾 | 0 / no_candidate | 7 | 62636 | 0.141172 | 20.743 | 0 |
| r-cran-digest，AMD64→ARM64 | model_finished，Token容量收尾 | 0 / no_candidate | 5 | 48101 | 0.107056 | 13.432 | 0 |

准备冒烟实际通过：6HTTP、50017Token、0.116006元，真实诊断、committed编辑、磁盘before→after、独立原生finish、账本和时钟闭合。本烟未触发非法schema，负向纠错路径由离线回归覆盖。冻结前后各完整30秒观察通过，本轮全部Windows/WSL/Docker/资源最大偏差36.810ms，100ms标准保持，不作永久稳定保证。

本轮共24HTTP、221458Token、0.502934元、0目标完整构建，均known/settled，无未知预留。累计118HTTP、1019375Token、保守2.272312元、12完整构建。共享准备10/60HTTP，当前唯一6HTTP冒烟额度已耗尽；三例余18HTTP/2.613072元，但本轮已闭合、余额不转移或用于补跑。原构建3/6前缀保留，余3候选，没有重复原树。

系统性失败证据：level2只留排序前15路径，丢失symbols/rules等故障相关路径；日志只保留范围而丢正文。随后首次源码与diagnose/gap注册转换不顺，模型用未注册gap重复读被正确拒绝。上下文与finish合计预留不足后收束，模型还会尝试不允许工具或纯正文，最后才合法finish。Case2接受了suspected/fill_gap诊断，但三例均未形成有效候选计划或编辑。不是旧schema拒绝新增pending_recovery缺陷复发。

按收益排序的后续工作：保留level2相关路径/新增日志并测实际wire；修首次源码/gap纠正可达性；降低重复schema/context开销且保留编辑/finish容量；验证简短原生finish。先0HTTP离线、新版本回归和check/package，另获新版本真实小样本授权、新冻结和计时门禁后再评估。不开24例，不改历史结果、不增本轮预算，不重跑择优。

本轮实际Agent完整Windows/WSL各379项通过，skip4/1；宿主各237项通过，skip3/16，全部exit0。实际bb check/package61文件一致，新包SHA同固定包。详细离线命令/RED/GREEN见`docs/threecase-resumed-host-20261013.md`。

完整16字段逐例表、精确Case ID/输入SHA、实际生产命令、模型回执、所有失败及成功冒烟、账本和SHA索引见仓库外：

`D:/竞赛/build-bench/测试结果/formal-threecase-evaluation-resume-20261013-01/report.md`

新原始证据：`D:/竞赛/build-bench/tmp/formal-threecase-eval-resume-20261013-01`及同名WSL home目录。旧失败111和更早历史576文件SHA/bytes重算不变，没有重做或覆盖旧材料。

本地启动验收通过，真实Case修复0/3，官方bb ready和资格未验证。新宿主与报告只本地提交，不push、PR、main合并或官方上传。Agent受测提交与宿主受测提交分别记录；文档提交不改变受测代码。
