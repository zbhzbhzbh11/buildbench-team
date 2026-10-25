# 2026-10-26 Runner 配置化、批量恢复与诊断结果

## 已完成

从最新 main `26b5725` 建立独立分支 `feature/runner-case-catalog`。复用已提交 `8fa80e9` 的修复，不读取其他工作区未完成代码。先核实符号链接回传和 Ectrans 原 R1 恢复验收均已收尾，没有重复构建或调用 Agent。

新增 Case catalog、独立 policy、冻结快照、串行逐例状态机、最多三轮、独立构建尝试、候选归档和最终选择。两种通用脚本路线共用 worker。脚本、镜像及平台、CPU/QEMU/binfmt、参数、依赖、目标架构、时限和必需产物都绑定配置。缺料、未批准或不支持的输入明确阻塞，不靠删除旧白名单放行。

恢复使用原任务意向和 ID，对账进程、候选、回执和账本请求。终态不重放，运行中不重启，未知明确保留。后来结算另追加对账。归档中断保留半成品，只恢复本地复制。基础设施修好后显式重验同候选，构建尝试另编号，不增加 Agent 轮次。

诊断版本为 `buildbench-build-diagnosis-v1`，原 Validator 状态、退出码和日志原样保留。Runner 导出 `buildbench-runner-export-v1`，最终选择 `buildbench-final-selection-v1`。计分程序只读适配；本任务不计算新分数，不覆盖历史成绩。

## 验证

| 检查 | 结果 |
| --- | --- |
| 已提交基线受保护离线回归 | 261 项：257 通过，4 条件跳过 |
| 最终受保护免费回归 | 364 项：358 通过，6 条件跳过，0 失败 |
| JSON schema 和示例 | 3 份 schema、3 份示例通过 Draft 2020-12 校验 |
| 200 条模拟配置 | 两种路线、固定集合、200 Agent 阶段和 200 构建阶段均由隔离模拟边界提供；不是 200 例真实验证 |
| 恢复与选择 | 覆盖构建前后、传输后及归档复制中断，仍运行/未知不重启，费用后来结算，去重、无修改、三轮耗尽、同候选重验和最终身份复核 |
| POSIX | 复用最新严格归档、类型/模式/链接图校验；Windows 不重建源树链接。新 VM 传输由夹具替代，未启动 VM 操作 |

扩展套件首次纳入旧 Broker 测试时，两项实际 loopback TCP 测试被严格网络门禁拦截。保留首次失败日志；免费套件明确跳过这两项，没有放宽网络权限，内存 RPC 和临时账本测试仍执行。其余 4 项跳过是原平台条件。没有留下未报告的失败。

本轮全程真实模型请求 0、真实 Agent 启动 0、新 Case 构建 0、VM 操作 0、官网任务 0、新费用 0。正式 Agent `42b3326` 的 18 个生产成员和 ZIP `bc95ed41…` 与冻结包完全一致。演示 Agent 未改。共享账本 SHA `473863b8…`、76 条历史未知预留及已有历史证据保持原样。主工作区仍在 `feature/evident-platform-rounds`，保留原来的两份未提交文档。没有运行 `bb ready`，不宣称参赛包就绪。

## 历史样本只读重分类

| 样本与旧行为 | 新独立诊断 | 证据与误判边界 |
| --- | --- | --- |
| Ectrans 历史回传暂停 | runner_blocked | 原始归档及请求身份核对；Windows 符号链接回传失败，不是源码失败。后来的恢复另记。 |
| HTML 旧 infrastructure_error | environment_blocked | 结构化阶段在包构建前失败，日志为 bootstrap/解包异常；不自动断言全部根因都已归于 QEMU。 |
| HTML 新路线 succeeded | passed | 完整终态与产物字节核验；保留旧失败，不形成新修复成功。 |
| Libunwind 旧整包 timeout | undetermined | 超时不能单独证明仿真缺陷。 |
| Libunwind recipe 曾有普通目标段错误但最终 succeeded | passed | 最终有效回执与产物优先；不凭关键词改写正常配方结果。 |
| Libunwind 保留单元的 QEMU internal SIGSEGV | environment_blocked | 原始单元 stderr/返回码/摘要吻合；只能解释该独立诊断单元，不能外推整包全部失败。 |
| Pybigwig source_failure | source_failure | 依赖预检和真实完整构建阶段均有回执，PC32 非 PIC 链接失败可提供构建规则反馈；外部库与依赖语义根因仍保留不确定性。 |
| Ectrans 恢复后 source_failure | undetermined | 缺路径和 fiat 导出问题有日志，但现有证据不足以由新增规则自动断言源码根因或盲目续轮。 |

完整逐项路径、SHA、原始状态、理由、不确定性见独立 `history-reclassification.json`。Agent 新命令错误、普通断言、缺文件、普通段错误、原因不明超时、日志恢复后通过、回执截断/缺失/错绑等由隔离夹具补充覆盖，未按 Case 名硬编码分类。

## 接入范围与阻塞

复用已有 Core/Digest、Ectrans/Pybigwig 的 Runner 入口和兼容性测试。uhub 仍是此前已验收的独立历史开发路线；通用批量 adapter 不自动放行它或其他 RISC-V Case。本轮新增真实环境 Case 接入数为 0。HTML、Libunwind 历史回放也不算新接入。

材料任务的 `case-catalog.json` 当前发布状态为 `working`。已只读记录输入版本和 200 条 ID 的待定状态，哈希检查数为 0，Runner 执行准入为 0；没有把“材料齐全”标签当资格。最终材料未发布，故本轮未声称完成 200 条真实清单的最终路径/身份核验。导入器已支持材料任务 v1/1.0.0，`final` 后可单独免费检查。缺料、未选择明确材料版本、缺 native staging 和 route policy 的 Case 继续阻塞。

## 未完成与下一步

最终材料发布后的只读导入、逐例新配置资格、真实 VM 自动多轮/恢复/同候选重验，仍须另建记录验证。现有 Ectrans R1 及 fiat 反馈保持原样；本轮不把旧轮次伪装成新实验，也不为迁移重跑 R1。RISC-V 普通批量接线不在本轮被默认为可用。

免费命令、schema、材料导入和后续明确付费授权的 freeze/执行入口见 [使用说明](configurable-runner.md)。付费仍需要新的账号/余额/费率/预算/自身 Smoke/资源/串行门禁；本轮不自动开试、不运行 200 例、不替换稳定 Agent、不提交最终参赛版本。

本次代码由当前执行者复核，没有启动独立子 Agent。Runner 提交和普通 push 的实际 SHA 由本地独立证据目录 `测试结果/runner-catalog-20261026/publication.json` 记录。
