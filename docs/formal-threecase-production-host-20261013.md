# 固定三例生产宿主

本宿主用于公平评估正式 Agent 0.4.12，受测 Agent 提交固定为 `572af2c9e216b8c53479d2d823f92e991368ceca`。Agent、SYSTEM、知识库、Provider 和账户不变。宿主提交与 Agent 提交分别记录。

## 正式入口与预算

生产执行实际 `python -B -m src.main`。宿主仅通过 sitecustomize 包装 urllib，保存实际请求、响应及传输错误，关联 Ledger 与 CaseBudget 记录。没有替换 Controller、工具、纠错、提示词、知识库或输出逻辑。生产 instruction=None。运行报告来自正式模块，进程退出0不等于修复成功。

每例从已登记的旧零账本按原字节迁移一次，来源SHA与唯一native路径持久登记。正式模块默认90次只能收紧已存在的12次账本。CaseBudget由正式模块第一次生产启动创建；0HTTP启动预检在临时副本运行同一正式模块，在reserve前保存实际normal/finish请求并停止，不启动生产600秒期限。账本缺失、路径移动、未完成迁移、重复attempt或计数不闭合均硬停止。模型进程实际截止600秒，之后单独保存清理及未知usage预留。

三例各12HTTP/1元/80000Token，总36HTTP/3元，每例只启动一次。未知usage保留费用与Token预留。构建账本继承3次原树，原cap6保持，至多3次候选且每例一次。没有重复原树。准备冒烟另使用现有共享60HTTP/30元账本的余额，只允许一次、最多6HTTP/3元，不能借用三例。

## 冻结与证据

Python与PowerShell均固定实验目录 `tmp/formal-threecase-eval-20261013-6bbfc5d0`。正式包SHA固定 `301a202c73dde32b1ef116d92284f5b13a847d6be4c2743de3812f4959bd608f`，包内61文件与Git/受测源码一致。仓库ignored Python缓存单列审计，不进入native快照和包。

新生产Workspace仅克隆可信input和原始work/repo。不可变输入与初始源树冻结；首次模型前再次核验，模型后记录源树，候选前拒绝外部变化。旧原树的实际validation/log/toolchain/image/config/resources以及Windows/WSL/Docker原始时钟重新核对。继承Windows回执的日志从其实际旧command来源读取，不伪造后来目录的日志。

新宿主入口不同，旧成功冒烟只作同Agent接口证据；本世代重新准备冒烟。必须实际读取、合法诊断、committed编辑、磁盘变化、独立finish，费用和wire闭合。生产无合成指令。冻结前后完整30秒Windows/WSL门禁、所有模型/依赖/候选生命周期、Docker/resource完整时钟标准始终100ms，没有删除首尾区间或改变服务。

## 串行流程与判定

实际CLI阶段：prepare、pre-freeze、freeze、post-freeze、startup、smoke，然后每例deps、model、candidate、close，最后report。外层入口为 `tools/run_formal_threecase_phase.ps1`，通过真实WSL参数执行Python宿主。每阶段attempt/日志/回执独占；Windows串行锁与原始计时覆盖启动、退出、清理和日志保存。

普通无候选、schema/模型错误、预算/超时、无效补丁或候选构建失败闭合后继续下一例。候选仅来自一次模型运行，不反馈验证结果。候选需要路径审计、干净重放、source_roundtrip、未修改的正式Validator、真实目标构建及产物。模型超时或错误即使候选构建成功，也保留两种状态，不算端到端成功。

计时超过100ms、身份漂移、账本不可信、基础设施/宿主缺陷或必须修改固定Agent则停止整个评估；所有三例保留，剩余标not_run_due_to_stop。最终扩展决策由Agent审阅逐例证据后另写，代码计数结果仅为provisional，不直接自动启动24例。

## 离线回归

本轮正式Agent Windows/WSL各379项通过，跳过4/1。冻结前宿主Windows/WSL各180项通过，跳过3/16；修正冻结回执后各181项通过，跳过3/16。WSL的16项为无pwsh而跳过的Windows原生包装器fixtures，Windows已实际执行这些项。新增runtime24、validation22、parent19、wrapper18。实际bb check/package退出0，新打包61文件与固定包文件逐字节一致。完整RED/GREEN和真实命令存新实验目录。

首次WSL整套宿主调用继承Docker目录别名，旧证据位置解析失败；日志保留，明确 `--cd /mnt/d/竞赛/build-bench/buildbench-team` 后重跑通过。首次只读旧Windows继承日志检查定位旧日志属于原command目录；修正并补回归。上述阶段未发真实HTTP、未做目标构建。真实准备和Case结果另行记录，不能把离线通过写成Case修复成功或官方ready。

## 本轮真实执行停止状态

prepare与冻结前完整30秒门禁通过；freeze阶段因宿主将冻结合同与阶段回执同写freeze.json而退出失败。100ms数值计时通过，阶段生命周期没有闭合。按用户生产宿主缺陷硬停止规则结束，未执行post-freeze、startup、smoke、三例或候选。冻结回执最小改为freeze-phase.json，实际run('freeze')离线RED19项1ERROR→GREEN19；没有原地改旧冻结或真实重试。

三个Case均not_run_due_to_stop，完成0/3，经验证成功0/3，不能算正式成功率。expansion_decision=blocked。新HTTP0、Token0、费用0、目标构建0；历史94HTTP/797917Token/1.769378元/12构建和原3/6构建前缀保持。结果及全部证据见仓库外 `测试结果/formal-threecase-evaluation-20261013-6bbfc5d0/report.md`。恢复须新指示、新宿主世代及重新冻结/门禁，明确继承现有canonical零账本，不增加预算或自动开24例。
