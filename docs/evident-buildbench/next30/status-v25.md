# 实际重放v25（继续执行中）

本轮5个Case/9份冻结候选中，5份已形成有效完整构建判定，覆盖3个独立Case和5个已有官网观测。原7份本地通过、官网失败候选中，3份完成实际构建并同根因正确拦截，4份仍待完成。没有把探针、环境启动失败或运行中测试计成双方失败。v23历史58条/55候选/21Case、50/58完全不变，不能当当前准确率。

sedlex两份分别实际复现官网cma与cmxa对象格式错误；238项锁定DEB不变，源码无改动。eegdev负例复现锁定Ubuntu dpkg1.22.5产生-fno-cf-protection、GCC13.2拒绝的首错；旧本地dpkg1.22.6生成不同参数。相关官网正例在同一环境通过，6项包测试两边均PASS、无SKIP，5项交付产物通过。该正例未用于调整配置，已知答案不属于盲测。

v2ray官网通过的确切历史候选，使用锁定Go1.17.3/qtls-go1-17经过实际OBS direct dsc路径，完整构建与包测试通过，backend1636.1秒，两项all/arm64产物通过独立交付检查，源码未变。旧qtls-go1-18缺包误判已消除。先前debootstrap不完整根失败保留，不计候选失败；替代初始化仍不同于缺失的精确官网配置，不放行整个Case或新付费Agent修复。

esbuild obs-v3在借用Jammy模板额外libapparmor1预装要求处启动失败，仅24秒，未构建候选。Kinetic锁包、其apt2.5.0依赖和候选不要求该包；obs-v4仅去掉此模板额外项，另存冻结，现正在跑完整重放。4项配置回归3项RED、修复后4项GREEN，Noble/Jammy实际配置不变。还修正了冻结说明覆盖direct dsc条目的元数据问题；旧冻结保留。没有更改官网期望SHA、DEB或测试。

pyfftw首份候选已进入真实包测试，仍持续推进。现CPU可见数/affinity均32、Docker配额2CPU/8GiB，线程环境没有额外覆盖；主机可用约27.5GiB，无内存短缺迹象。此观测不证明官网资源相同。各阶段与具体测试日志持续保存；一小时诊断guard不等于官网4小时超时。esbuild最小Go探针未复现lfstack，地址探针QEMU内部崩溃也不是官网首错；不能当完整Case结果。

严格材料仍3/24齐备，Agent原放行仍官方3+本地RISC-V6，21份buildconfig与两manifest仍缺，DEB全齐。新实验为明确替代配置，不把“能跑”与“精确材料”或“已获同候选官网对照支持”混为一项。功能/ABI质量未另行重审，和包构建结果分开；没有新Agent能力评估。

| 候选（DSC前缀） | 历史本地 | 官网 | 当前重放 | 对照结论 |
|---|---|---|---|---|
| pyfftw-fb720ac1b6cb | success | timeout | running_package | unknown |
| esbuild-47d1c4226092 | success | failed | preparing | unknown |
| core-b7bbe4302ecd | build_failed | passed | succeeded | both_passed_test_scope_separate |
| sedlex-07b88e36c220 | success | failed | build_failed | same_effective_root_reproduced |
| pyfftw-f4cf099743df | success | timeout | not_run | unknown |
| eegdev-e10fa28ff359 | success | failed | build_failed | same_effective_root_reproduced |
| esbuild-1b9c13176910 | success | failed | not_run | unknown |
| sedlex-c2c5a80f32e8 | success | failed | build_failed | same_effective_root_reproduced |
| eegdev-cf30451d38f6 | success | passed | succeeded | both_passed_test_scope_separate |

逐候选完整Case ID、DSC/附件/树SHA、官网任务/日志、各次冻结/回执、当前状态见[重放表](replay-candidates-v25.json)；统计见[摘要](replay-summary-v25.json)。原始证据目录为`/mnt/d/竞赛/build-bench/测试结果/evident-replay-v24-20261017T042942Z`。正式Agent仍0.2.10，没有改动Provider或Agent策略，原生产模块与cd07c73冻结一致，沿用有效130项宿主回归。实验队列3项、配置4项另行通过。

当前费用账哈希与启动完全一致：2399条、累计42.86559960元、预留0、剩余57.13440040元，上限100元。本轮模型0调用、官网0上传/新任务/Smoke/确认。可选esbuild+pyfftw两样本包已准备，SHA为0d2c86ccc9967defb2940b15451d4511275f7ff81f05aa46c2ffc668ffb199be；不立即重复上传，只在旧任务不能提供所需新诊断、组织者能返回额外信息时考虑后续1个合并任务。

后续继续esbuild两份、pyfftw两份完整重放。v25是中途检查点，不是最终交接。
