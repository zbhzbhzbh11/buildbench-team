# 固定三例真实评估：冻结阶段硬停止

**expansion_decision：blocked。完成0/3，经验证修复成功0/3。三例均未启动模型，不能据此计算正式成功率或评价Agent修复能力。**

本轮新生产宿主冻结失败。没有执行真实DeepSeek准备冒烟、三例模型、候选构建、24例、bb ready、官方上传或新push。之前用户要求的旧提交push已完成，远端为572af2c9。

## 停止原因和修复

这是我在新宿主中引入的缺陷：freeze()独占保存冻结合同 `evidence/freeze.json` 后，run()又使用同名文件独占保存阶段回执。第二次写入FileExistsError，WSL退出1，Windows外层退出2、passed=false。冻结合同虽已产生，阶段未闭合，不能进入冻结后门禁或付费请求。

实际源码与栈已定位，离线集成RED重新执行完整run('freeze')，复现同一FileExistsError；最小修改只将冻结阶段回执改为 `freeze-phase.json`，冻结合同仍是原文件名，GREEN19项通过。该修复没有原地改旧冻结，也没有重试真实阶段。按本轮“生产宿主缺陷使结果不可信”的硬停止规则，评估结束；其余阶段不再启动。

不存在本轮Case结果被重试择优、人工帮助修改或混合Agent版本。正式Agent未改，Validator、100ms标准、构建配置和时钟服务未改。

## 固定版本与交付

- 分支：feature/fullfile-evident-success-first。
- 正式Agent：0.4.12；受测Agent提交：572af2c9e216b8c53479d2d823f92e991368ceca。
- 固定包：`D:/竞赛/build-bench/测试结果/fullfile-startup-acceptance-20261012/my-agent-0.4.12.zip`。
- 固定包SHA-256：301a202c73dde32b1ef116d92284f5b13a847d6be4c2743de3812f4959bd608f。
- 新宿主冻结提交：cb83408a6b0eb6fff51889b6485398bde4618df5。冻结失败后宿主回执修正只做离线验收；修正交付提交及包/代码核对见 `delivery-final-check.json`。修正版没有新的真实冻结或冒烟。
- Git archive、当前正式源码、固定ZIP和实际bb新包均61文件一致。ignored Python缓存单独列出，没有进入native快照或包。实际密钥、账本和实验材料没有提交或打包。

## 三例完整保留

| Case ID | 迁移方向 | 原始故障 | 模型终态 | 净修改 | 补丁审计/重放/源包 | 目标验证 | 产物 | HTTP | 已知Token | 未知usage预留Token/元 | 保守费用 | 模型时间 | 构建时间 | 计时门禁 | 证据 |
|---|---|---|---|---:|---|---|---|---:|---:|---|---:|---:|---:|---|---|
| launchpad-focal-arm64-amd64-cysignals-efa90da21cf9 | arm64→amd64 | help2man/dh_prep-indep | not_run_due_to_stop | 0 | not_run | not_run | not_run | 0 | 0 | 0/0 | 0元 | 0秒 | 0秒 | 生产未运行 | model-registry.json case1 |
| launchpad-jammy-arm64-amd64-libbpp-raa-dbef5d241db0 | arm64→amd64 | dpkg-gensymbols缺符号 | not_run_due_to_stop | 0 | not_run | not_run | not_run | 0 | 0 | 0/0 | 0元 | 0秒 | 0秒 | 生产未运行 | model-registry.json case2 |
| launchpad-mantic-amd64-arm64-r-cran-digest-7a42effc961f | amd64→arm64 | xmmintrin.h不适用于ARM编译 | not_run_due_to_stop | 0 | not_run | not_run | not_run | 0 | 0 | 0/0 | 0元 | 0秒 | 0秒 | 生产未运行 | model-registry.json case3 |

三个canonical零账本均按旧来源原字节登记，SHA24091639321cbec04fb33468f1cc584e2479c3cdab60dce719096f79db822886；status=not_started，CaseBudget尚未创建，600秒期限没有启动。完整逐例字段和路径见results.json。

## 实际执行和计时

以下是真实存在并执行过的宿主命令。前两段退出0，冻结段WSL退出1、Windows包装器退出2。没有执行任何真实生产模型命令。

```powershell
& D:/竞赛/build-bench/buildbench-team/tools/run_formal_threecase_phase.ps1 -ExperimentRoot D:/竞赛/build-bench/tmp/formal-threecase-eval-20261013-6bbfc5d0 -Phase prepare
pwsh -NoProfile -File D:/竞赛/build-bench/buildbench-team/tools/run_formal_threecase_phase.ps1 -ExperimentRoot D:/竞赛/build-bench/tmp/formal-threecase-eval-20261013-6bbfc5d0 -Phase pre-freeze
pwsh -NoProfile -File D:/竞赛/build-bench/buildbench-team/tools/run_formal_threecase_phase.ps1 -ExperimentRoot D:/竞赛/build-bench/tmp/formal-threecase-eval-20261013-6bbfc5d0 -Phase freeze
```

prepare首次在当前PowerShell直接调用同一脚本，其Windows回执保存了实际WSL完整argv；pre-freeze和freeze以独立pwsh执行。正式生产入口为python -B -m src.main，其真实子进程已在离线fixture执行并验证0HTTP预检及账本；不能将fixture写成真实Case执行。

| 生命周期 | Windows完整最大区间偏差 | WSL完整最大区间偏差 | 阶段结果 |
|---|---:|---:|---|
| prepare | 5.560ms | 0.096ms | 通过 |
| pre-freeze | 4.028ms | 0.516ms | 完整30秒门禁通过 |
| freeze | 4.847ms | 0.588ms | 数值计时通过；文件冲突导致阶段失败 |

全部首尾原始区间保留、100ms未变。本轮失败不是计时跳变；这些局部窗口也不能保证以后永远稳定。post-freeze、生产startup、准备smoke、依赖probe和模型/候选均未执行。旧成功冒烟只继承同Agent接口身份，新宿主必须另做最多一次≤6HTTP准备冒烟，本轮没有发送这次冒烟。

## RED/GREEN与完整离线验收

| 本轮实际命令/环境 | 结果 |
|---|---|
| Windows Python3.11.7，agent目录，python -X utf8 -B -m unittest discover -s src/tests -v | 379，skip4，exit0 |
| WSL Ubuntu24.04 Python3.12.3，agent目录，python3 -B -m unittest discover -s src/tests -v | 379，skip1，exit0 |
| Windows宿主整套，python -X utf8 -B -m unittest discover -s tools/tests -v | 冻结前180/skip3；修正后181/skip3，exit0 |
| WSL宿主整套，明确--cd /mnt/d/竞赛/build-bench/buildbench-team，python3 -B -m unittest discover -s tools/tests -v | 冻结前180/skip16；修正后181/skip16，exit0 |
| 新runtime真实main/账本/传输故障/600秒边界fixture | 24，Windows/WSL exit0 |
| 新候选验证/原树/镜像/时钟/产物fixture | 22，Windows/WSL exit0 |
| 新父宿主合同及实际冻结run回归 | 初版18；文件冲突RED19项1ERROR→GREEN19，exit0 |
| Windows包装器原生fixture | 18通过；WSL无pwsh跳过16，执行2 static |
| 实际./bb check --agent /home/han/formal-threecase-eval-20261013-6bbfc5d0-offline/agent | exit0 |
| 实际./bb package，同一Agent快照 | exit0，新包61文件与固定源码逐字节一致 |

Windows正式Agent4个skip为symlink权限/POSIX可执行位；WSL正式Agent1个为Windows junction行为。Windows宿主3个为Linux shell/实际采样fixture；WSL宿主16个为缺少pwsh的Windows包装器fixture，Windows已执行这些项。完整-v日志保留各项原因。

首次WSL宿主整套因继承Docker目录别名导致旧证据helper位置不存在，180项中2FAIL/11ERROR，日志保留；明确--cd后180通过。这是离线调用环境修正，未发HTTP或构建。旧Windows日志只读初查发现cysignals继承回执的日志仍属其原command目录，补实际继承回归后核验通过。旧576文件索引及三份原树真实源码、日志、镜像、工具链、资源和时钟均重新核验，未补跑原树。

完整命令、RED/GREEN、环境和退出码存 `tmp/formal-threecase-eval-20261013-6bbfc5d0`；check/package尝试和结果为bb-check/bb-package*.json及日志。所有原始失败都保留，没有用历史通过记录代替本轮重跑。

## 预算结算

| 范围 | HTTP | 已知Token | 未知预留 | 保守费用 | 完整构建 |
|---|---:|---:|---:|---:|---:|
| 最新历史 | 94 | 797917 | 原历史审计已闭合 | 1.769378元 | 12 |
| 本轮准备 | 0 | 0 | 0 | 0元 | 0 |
| 本轮三例 | 0 | 0 | 0 | 0元 | 0 |
| 当前累计 | 94 | 797917 | 无本轮新增 | 1.769378元 | 12 |

本轮新增真实HTTP=0，目标完整构建=0。费用是保守估计，不是服务商账单。

- 原共享准备循环仍4/60、0.076540/30元；余额56HTTP/29.923460元。本次独立冒烟封顶仍6HTTP/3元，不能使用全部余额突破封顶。
- 三例36HTTP/3元全未使用；各12HTTP/1元/80000Token/600秒，余额不转移。
- 原完整构建cap6，登记3原树，最多3候选尚余。没有把继承原树重复计入历史。
- 来源、canonical零账本和原树构建前缀均保留；没有清零、覆盖旧账本或删除attempt标记。

## 自主扩展决策与下一阶段

**blocked。** 没有真实生产Case观察，本轮无法判断是否值得扩大24例。阻断属于新宿主冻结生命周期，而不是已证实的Agent系统性诊断或修复问题。因此不应以0/3声称Agent成功率为零，也不能判go_24。没有24例预算，不启动24例。

解除条件：独立审查回执修正后的完整freeze生命周期；建立新宿主世代，明确继承现有canonical零账本和原3/6构建前缀，保留本次失败；重新核对包/Agent/宿主/原始输入，完成新冻结及两侧完整100ms门禁、0HTTP正式startup；再用原共享余额完成最多一次≤6HTTP准备冒烟。冒烟须实际读源码、合法诊断、committed编辑、独立finish、wire/usage/费及时钟闭合。全部通过后才启动同一固定Agent的三例，各一次，候选各最多一次，不增加预算。

本轮已硬停止，修正版宿主没有自动重启评估。恢复需要新的执行指示；不需要扩大三例预算。当前canonical账本、原树和模型未启动状态可供后续身份审计，不能通过换目录重新播种额度。完成三例后再依据真实证据自主判断扩展。

## 证据入口

- 报告目录results.json、expansion-decision.json、delivery-final-check.json。
- 新实验：D:/竞赛/build-bench/tmp/formal-threecase-eval-20261013-6bbfc5d0。
- 首次冻结失败：evidence/launch-freeze.stderr.log、windows-freeze.json、freeze.json、freeze-seal.json、完整原始时钟。
- 停止与预算：hard-stop.json、hard-stop-budget-audit.json、evaluation-result-final.json。
- 回归：freeze-receipt-collision-{RED,GREEN}.txt、host-full-{Windows,WSL}-after-collision-fix.txt及早期全部离线失败日志。
- 原始native工作区与零账本：/home/han/formal-threecase-eval-20261013-6bbfc5d0/cases/{1,2,3}/workspace。

本地离线修复、真实Case修复和官方资格是不同状态：本轮只完成宿主离线修正及部分准备；没有真实Case修复结果，没有官方ready资格结论。
