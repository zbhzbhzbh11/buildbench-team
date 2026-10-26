# 配置化 Runner 无 Agent 小批验收计划

使用 executing-plans 在当前隔离工作区实施；用户禁止启动新 Agent，本任务由当前执行者实现和复核。

目标是接入 3 例配置、串行完成 2 例真实完整构建，检验通用执行链。全部输入明确为原包或历史候选验收，不计当前 Agent 修复成功。沿用 7c7ebac；已 fetch，origin/main 仍为 26b5725，原分支干净。主工作区不切换、不修改。

约束：不调用模型、启动 Agent、操作官网、修改共享费用账本，不改生产 Agent/提示词/ZIP、官方脚本、依赖、正常测试和产物规则。真实 VM 共用现有 host 与 guest 串行锁。大文件只在 D 盘或已确认 D 盘的 VM 磁盘。两例终态后停止。

## 实现

- [ ] 核对材料 final handoff 和每例显式 offline 版本、路径、大小、哈希；复用已提交历史证据。读取当前 VM/Engine、进程、容器、锁、资源和磁盘身份。
- [ ] 新增 build-only 验收入口，复用 Batch 的冻结、串行循环、task 意向/回执对账、归档和诊断；共用原 vm_worker 与 pinned SshTransport。独立记录 experiment_kind、input_role、agent_executed=false；不伪造 Agent 回执。
- [ ] 原生源码准备使用 Linux dpkg-source，复用 POSIX capture/validate/source_inventory；Windows 只存 tar 和清单。源码类型、链接目标、权限和树摘要往返核验。
- [ ] 离线测试先覆盖终态重复恢复、运行中/未知不重启、归档半成品、原包失败不算 Agent 失败、无 Agent 最终选包边界、身份漂移、最多两例、预算、原子导出。
- [ ] 冻结 3 例配置和其中 2 例执行集合，保留材料版本、Runner SHA、脚本/镜像/CPU/QEMU/binfmt/依赖和构建预算。预选 Libmceliece、Rust-subversion 真实执行；HTML 仅配置。已有 Core/Digest 不重跑。若预选出现明确阻断，先保存证据并重评，不能机械重复。
- [ ] 先提交并普通 push 验收代码，再冻结新真实实验。通过新入口完成准备、身份校验、独立 VM 构建、完整日志/产物归档和最终导出；不从外部命令结果伪造 Runner 成功。
- [ ] 两例终态后重新加载并恢复两次，核对 task ID 和 VM 构建次数未变；真实中断不制造，相关能力只报告离线结果。
- [ ] 发布 buildbench-runner-export-v1、独立诊断和原子 v1 handoff。核对已发布计分接口，必要时另提供只含执行事实的事件适配，不加入计分公式、不改计分工作区。
- [ ] 串行追加开发进度、提交结果文档、普通 push。报告区分配置数、真实构建数、离线接续边界和后续付费条件；保留所有旧实验。

## 复核重点

无 Agent 的原包和历史候选不能进入修复成功选包；记录 round 槽号不等于 Agent 轮次。终态保存后不重启，未知 claim 不清理。首轮源码错误只结束验收，不自动续修。官方配方允许的 SKIP 不新增失败。原子导出前缺失或身份不符的证据明确待定。任何拟重验须有独立基础设施修复依据和尝试号。

实施补记：用户新增统一文件入口规则后，已采用 materials-20261026-v1 的 batch-v3 final（9859e6f0），读取后保存不可变快照。实际小批为 Qt、Intbitset、Rust-subversion、Libevtx 四例；因此替换预选集合，真实执行选 Qt＋Rust，另两例只配置。Libevtx 明确保留离线 14400 秒版。四例共 3017 个材料引用核对，关键文件与 VM 现存材料一致。原生组合 proof/boot 和 binfmt interpreter 映射均复核，不改环境。

代码 aa97619 已普通 push；随后补充新小批 schema 的只读适配、原生目标的工具镜像 QEMU 身份校验，以及 Rust 错误码和符号表契约的有上下文诊断。新增 39 项针对性测试通过；第二次完整受保护回归 390 项，384 通过、6 条件跳过、0 失败。接续的真实阶段尚待执行，不将上述离线结果记作 VM 中断验收。

## 2026-10-26 小批阶段结果

- [x] 四例正式材料配置准入和原生源码准备；原配置/脚本/依赖保真，原冻结 Runner 64ffd0a 不变。
- [x] Qt 真实资格检查拒绝完整 handler 集合，保留回执，未开始完整构建。Rust 原包通过通用 Runner 启动一次完整构建。
- [x] 管理进程不再可见，SSH 超时，Hyper-V 只读查询遭权限拒绝。原版本锁内只读恢复没有新 task/尝试，原活动声明保留。
- [x] 新隔离目录/分支修复 typed HostProbe、运行状态持久化、共享锁观察、只恢复不启动入口及实际执行版本绑定。没有热换 Rust。
- [x] 原版本 395 项（389 通过/6 跳过），隔离修复 402 项（396 通过/6 跳过），均受保护免费回归。
- [x] 原子封存部分 export/selection/diagnosis，未完成字段保持未知；独立计分工具私有副本只读兼容检查保存 pending。
- [x] 后来的 final materials-v2 独立 schema/入口摘要检查；完整 v2 执行 importer 不支持，明确阻塞，不修改旧冻结。
- [ ] 恢复 Rust 同一真实终态、完整日志/产物，完成真实重复恢复；当前 SSH/权限阻塞。
- [ ] Libmceliece 第五项本轮源码准备、独立新冻结和第二次完整构建；仅完成 final coverage-v1 材料核验。
- [ ] 两例完整执行链验收和下一批新增 Case 付费资格；当前尚未完成，不宣称通过。

最终事实和可执行待续步骤见 `docs/evident-buildbench/runner-pilot-validation-20261026.md`，证据在独立 `测试结果/runner-pilot-20261026`。共享入口按 blocked 收尾，禁止自动清锁、重跑、付费、Ectrans R2 或 200 例运行。
