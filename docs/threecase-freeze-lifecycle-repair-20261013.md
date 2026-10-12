# 三例宿主冻结生命周期离线修复

本轮继续feature/fullfile-evident-success-first，起始HEAD为4e8f0c21a966a3b04fa3ade6c1b065d7118e49d8，工作树干净。用户要求开始修复；本轮完成宿主离线修复，未启动新真实冻结、准备冒烟或三例。

## 确认的根因

上一轮已经将冻结合同freeze.json与阶段回执freeze-phase.json分开，但完整生命周期仍有两类缺口。第一，时钟进入/退出、时钟文件重读和最终回执写入不在统一异常边界内，写入失败可能没有failure标记。真实旧失败就没有freeze.failure.json。入口又只检查native failure文件，遗漏显式hard-stop、失败Windows回执和未闭合attempt。

第二，completed_phase('freeze')只检查阶段身份和时钟，没有比较回执freeze_sha256、实际冻结合同及seal。在完整临时fixture中，即使回执SHA写成全零，后续阶段仍可执行。复审还复现同阶段Windows prelaunch失败后、尚无native attempt时重入的遗漏。

## 最小修改

- tools/formal_threecase_evaluation.py：统一阶段异常边界，包括时钟退出、重读、回执及输出；失败持久记录阶段和原始原因。保留原始或部分写入文件，不覆盖。
- 每个新阶段先验证此前Windows/native生命周期；显式hard-stop、失败回执或未闭合attempt阻断后续操作。当前阶段已有Windows回执也禁止重入；只有首次父级attempt仍可开始。
- 冻结回执、freeze.json和freeze-seal.json的SHA，以及宿主提交，必须一致。普通Case失败只要真实闭合，仍可继续下一例。
- 新增tools/tests/test_freeze_phase_lifecycle.py；原parent fixture补上真实流程必有的native attempt，没有删除或放宽断言。

正式Agent、SYSTEM、知识库、Provider、账本实现、Validator、构建配置和100ms标准未改。正式版本仍0.4.12，受测Agent提交572af2c9e216b8c53479d2d823f92e991368ceca。

## 本轮实际离线验证

新集成测试使用真实freeze/guard/run/completed_phase/post-freeze、真实Ledger和持久registry、实际文件写入。外部Git状态、凭据、镜像验证与时钟用隔离fixture，未替换受测freeze方法。正常链路确认三个零账本和原3/6构建前缀不变。Fixture计时不能代替真实100ms门禁。

| 检查 | 实际结果 |
|---|---|
| 第一组RED | 9项，8FAIL，退出1；回执/时钟失败未锁存、SHA未绑定等实际复现 |
| 第一组GREEN | 9项通过，退出0 |
| 现有parent与新集成 | 首次28项有1ERROR：旧正例fixture缺native attempt；补齐真实结构后28通过 |
| 同阶段Windows重入RED | 12项，2FAIL，退出1 |
| 最终定向GREEN | 31项，skip0，退出0；独立审查同样重跑通过 |
| Windows宿主，Python3.11.7 | 193项，skip3，退出0 |
| WSL Ubuntu24.04宿主，Python3.12.3 | 193项，skip16，退出0 |
| Windows正式Agent | 379项，skip4，退出0 |
| WSL正式Agent | 379项，skip1，退出0 |
| 实际bb check/package | 均退出0，61文件与Git/当前源码/原native快照/固定包一致 |
| 历史只读核验 | 旧576文件索引、失败实验111文件全部SHA/长度不变，三个canonical零账本与原3/6前缀不变 |

Windows Agent的4项skip为symlink权限/POSIX可执行位；WSL Agent的1项为Windows junction行为。Windows宿主3项为Linux shell/采样fixture；WSL宿主16项为缺pwsh的Windows包装器fixture，Windows已执行。每项原因和完整-v日志保留。

实际命令：仓库根python -X utf8 -B -m unittest discover -s tools/tests -v，agent目录同命令改src/tests。WSL使用wsl -d Ubuntu-24.04 -u han --cd /mnt/d/竞赛/build-bench/buildbench-team[或/agent] --exec python3 -B -m unittest discover。bb实际命令和工作目录保存在bb-check/bb-package.attempted.json，未执行bb ready。

完整RED/GREEN、退出码、check/package及账本审计位于仓库外tmp/threecase-freeze-offline-repair-20261013，主核验文件offline-acceptance.json。提交后源码与包核验见delivery-check.json。

## 预算和当前边界

本轮新增真实HTTP=0，目标完整构建=0；新增模型Token和费用均0。历史仍94HTTP、797917Token、保守1.769378元、12次完整构建，未重复计算继承原树。旧共享账本仍4/60，余额56HTTP/29.923460元；本次独立准备封顶6HTTP/3元未使用。三例36HTTP/3元未使用，各12HTTP/1元/80000Token/600秒；原完整构建3/6，最多3候选尚余。

旧失败世代保持硬停止，三个Case仍not_run_due_to_stop。没有删除attempt、重用失败冻结、移动或重新播种canonical账本。新修正只完成离线验收，不描述为真实冒烟通过、Case修复成功或官方ready。

后续恢复需建立明确继承现有账本的新宿主世代，完成新冻结及两侧完整100ms门禁、0HTTP启动预检，再做最多一次6HTTP准备冒烟；通过后才能固定三例各一次。当前CLI仍绑定旧失败实验目录，不能直接调用旧世代作为新验证；新世代接入和真实恢复未在本轮执行。预算不增加，不自动push/PR/合并/上传/24例。
