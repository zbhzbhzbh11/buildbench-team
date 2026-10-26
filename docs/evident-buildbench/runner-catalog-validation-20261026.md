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
| 通用 Case 短路径追加回归 | 51 项：50 通过，1 条件跳过，0 失败；与上行有重叠，不合并为独立测试总数 |
| JSON schema 和示例 | 3 份 schema、3 份示例通过 Draft 2020-12 校验 |
| 200 条模拟配置 | 两种路线、固定集合、200 Agent 阶段和 200 构建阶段均由隔离模拟边界提供；不是 200 例真实验证 |
| 恢复与选择 | 覆盖构建前后、传输后及归档复制中断，仍运行/未知不重启，费用后来结算，去重、无修改、三轮耗尽、同候选重验和最终身份复核 |
| POSIX | 复用最新严格归档、类型/模式/链接图校验；Windows 不重建源树链接。新 VM 传输由夹具替代，未启动 VM 操作 |

扩展套件首次纳入旧 Broker 测试时，两项实际 loopback TCP 测试被严格网络门禁拦截。保留首次失败日志；免费套件明确跳过这两项，没有放宽网络权限，内存 RPC 和临时账本测试仍执行。其余 4 项跳过是原平台条件。没有留下未报告的失败。

追加修复了通用 Case ID 过长导致 Windows 输出路径超过限制的问题。新 catalog 使用配置身份派生的稳定短目录，完整 Case 身份仍保存在意向、请求、回执和冻结记录中。旧路线目录保持兼容。首次追加回归暴露旧测试夹具没有 config 属性，修复后上述 51 项通过；首次失败日志保留。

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

先保留 `working` 版的待定导入记录。材料任务随后发布 `final`，本轮已对其 v1/1.0.0 清单另建只读检查记录：200 例源码归档和 DSC 均核验，24,465 个文件或引用核对哈希，0 例身份未验证。又以已冻结公开 ZIP `94372a28…` 独立交叉核对全部 200 个 Case 元数据、705 个源码文件和初始日志，未仅信任材料清单自报摘要。

10 例达到材料引用核验状态：Core、libbpp-qt、python-intbitset、libevtx、Pybigwig、Ectrans、libmceliece、Libunwind、rust-subversion、HTML。这些仍缺明确版本选择或受信 Runner policy、原生源树 staging 等执行资格，执行准入为 0。其余 190 例列为 `blocked_materials`，原因包括缺官方 manifest、buildconfig、依赖锁、构建命令、产物规则或未选定材料版本。最终清单已列依赖的本地缺文件数为 0；不能将这 190 例概括成缺 DEB。Digest 的离线补充材料存在，但未显式选定版本，不自动混用在线缺失字段，因此仍阻塞。

最终输入 SHA 为 `205b485b30aae0be5daa7cec44372d56ef714ed91f7b60fba6dd36cb6330ab3d`。导入结果见独立 `materials-final-import.json`，公开 ZIP 交叉检查见 `trusted-public-source-crosscheck.json`。200 条模拟批量验证、200 条真实材料只读核验与真实环境执行资格分别记录；本轮新增真实资格和真实构建均为 0。

## 未完成与下一步

逐例明确材料版本和新配置资格、真实 VM 自动多轮/恢复/同候选重验，仍须另建记录验证。现有 Ectrans R1 及 fiat 反馈保持原样；本轮不把旧轮次伪装成新实验，也不为迁移重跑 R1。RISC-V 普通批量接线不在本轮被默认为可用。

免费命令、schema、材料导入和后续明确付费授权的 freeze/执行入口见 [使用说明](configurable-runner.md)。付费仍需要新的账号/余额/费率/预算/自身 Smoke/资源/串行门禁；本轮不自动开试、不运行 200 例、不替换稳定 Agent、不提交最终参赛版本。

本次代码由当前执行者复核，没有启动独立子 Agent。Runner 提交和普通 push 的实际 SHA 由本地独立证据目录 `测试结果/runner-catalog-20261026/publication.json` 记录。
