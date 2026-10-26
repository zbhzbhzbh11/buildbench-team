# 无 Agent 的配置化 Runner 小批验收

此入口复用 `case_batch.Batch` 的冻结、串行循环、意向/回执对账和候选归档，以及原 pinned SSH transport、VM worker、共享 host/guest 串行锁、POSIX 归档及诊断。没有新增调度平台。

验收输入可为原包或身份明确的历史候选，不制作补丁，不伪造 Agent 完成回执。`experiment_kind=environment_runner_acceptance`、`agent_executed=false`、`agent_rounds_used=0`、`counts_as_new_Agent_success=false` 始终显式记录。`rounds[0].round=1` 是兼容格式的输入槽号，不是一次实际 Agent 轮次；其中 `agent.status=not_run`，回执为 null。

## 准备与冻结

先核对材料任务 v1/1.0.0 final handoff、catalog 和所选官方材料版本的路径、大小、SHA。禁止把描述目录当可运行环境，也不混用在线与离线补充版本。逐 Case 绑定官方 manifest、构建参数、完整依赖、脚本、镜像平台、目标架构、QEMU/CPU/binfmt 及预期产物。

`case_acceptance_vm.prepare_source(spec, vm, directory)` 是 Runner 的原生源码准备阶段。它在副作用前持久化请求，取得原有共享串行锁后，在已有新 VM 使用 dpkg-source 解包原始 DSC。它不启动 Agent、模型或软件包构建。完整源码在 Linux 捕获和恢复为 POSIX tar，核对普通文件、链接目标、所有模式和树摘要。Windows 只保存 tar、清单和原始日志。现有意向再次调用只恢复同一阶段，不重新解包。

准备证明和原始输入由 `candidate_from_preparation` 形成显式原包输入记录。随后通过 `AcceptanceBatch.create(run,catalog,policy,inputs,selected,runner_sha=...,material_snapshot=...)` 冻结 Case 集合；`case_acceptance_vm.configuration` 绑定同一批次、Runner 文件、原有 VM/Engine/SSH 身份与具体路线。

小批最多选两例真实执行，每例正常完整构建一次，最多额外一次有证据的基础设施重验，自动重试为 0。重验仍需原有 `buildbench-infrastructure-repair-v1`，同输入、同冻结环境和原任务对账；它增加构建尝试，不增加 Agent 轮次。原包正常源码错误结束本轮验收，不自动续修，不计 Agent 失败。

## 执行与恢复

```powershell
python -X utf8 -B -m tools.evident_eval.case_acceptance run D:/isolated/acceptance-batch --vm-config D:/isolated/acceptance-vm.json
python -X utf8 -B -m tools.evident_eval.case_acceptance recover D:/isolated/acceptance-batch --vm-config D:/isolated/acceptance-vm.json
python -X utf8 -B -m tools.evident_eval.case_acceptance status D:/isolated/acceptance-batch
python -X utf8 -B -m tools.evident_eval.case_acceptance publish D:/isolated/acceptance-batch --out D:/isolated/published
```

首条命令使用正常通用配置和独立完整 VM 构建。不存在跳过 Agent 的付费模式开关，验收 runtime 明确拒绝 Agent 阶段、Provider、费用账本和付费权限字段。生产 Agent ZIP 身份仍保留为版本元数据，没有执行它。

重复 `run` 从原意向读取并观察同一 VM 任务，保存终态后只对账；运行中不重复启动；缺回执或身份不明保持待查。中断注入测试不等于真实 VM 中断恢复验收。已归档输入但没有构建意向、归档半成品和未执行 Case 都不形成完成选包。

`recover` 只处理已经保存的任务意向。它不会启动尚未执行的 Case，不创建新构建尝试，不调用 Agent，不复制归档，也不消费基础设施重验授权。外部返回 `not_started` 仍保留待核对，不借恢复入口启动它。非终态观察另存为不可覆盖的摘要文件。连接超时标为 Runner 回传阻塞，底层进程状态仍为 unknown；不能把没有连上 VM 写成没有进程。

恢复观察在原共享 host 串行锁内执行。真实 transport 返回 typed `HostProbe`；只接受匹配身份、完整、来源为 host transport 的进程/容器观察。其他任务仍有活动声明时不联系 VM。没有终态回执、无可信进程证明时保持未知，不清锁。

执行准入还核对实际导入目录的 Runner 文件、Git SHA 和干净工作区。把新代码放到另一个目录、而配置仍引用旧文件，不能借旧文件哈希通过准入。旧冻结实验继续使用自己的原目录和提交；这次恢复修复没有部署到已有 Rust 任务。

`select_final` 输出 `buildbench-final-selection-v1`，`candidates` 为空。验收输入只放 `acceptance_inputs`，禁止原包或历史候选混入当前 Agent 修复交付。构建通过仍按官方完整配方、正常测试、产物及原有必要条件核验；失败保留原始 Validator 字段和独立 `buildbench-build-diagnosis-v1`。

## 只读发布

导出沿用 `buildbench-runner-export-v1`，所有数据先原子发布为带摘要的独立文件，最后原子发布 `buildbench-runner-acceptance-handoff-v1 / 1.0.0` 的 final handoff。消费者从 handoff 取得确切路径、大小和 SHA；未知格式、缺证或未执行保持待定，不回写 Runner。

统一入口为 `D:/竞赛/build-bench/交接/coverage-expansion-20261026/runner.json`。`coverage_handoff.publish_runner` 先在 Runner 输出目录写不可覆盖的版本记录，核对全部产物哈希，再原子替换本任务唯一入口。入口含 status、version、updated_at、code_commit、artifacts、completed_scope 和 pending_items。材料及计分入口不写入。

启动、依赖阶段和收尾检查统一入口。只有 `materials.json` 为 final 且所有声明产物哈希通过，才保存不可变 adopted snapshot 后进入新的材料依赖阶段。已冻结实验只读取采用版本的快照，不跟随后来的入口更新。working、半写、缺失或不匹配均阻塞依赖阶段；继续离线实现与验证，无独立工作时保存待续步骤。

Runner 不添加计分公式。计分程序尚未适配此 export 的无 Agent 验收标记时应明确待定。不能为适配计分器而虚构 Agent 请求/回执，不能把验收源码失败映射成 Agent 修复失败，也不能把原包或历史通过计入当前 Agent 成功。

真实记录和首批具体配置保存在 `D:/竞赛/build-bench/测试结果/runner-pilot-20261026/`，不放入生产包，不部署到旧冻结实验。Core/Digest 既有证据复用，不为本轮重复构建；Ectrans R2、额外 Case 和 200 例运行均未获此入口自动授权。

本批采用统一材料入口 `materials-20261026-v1` 的 `batch-v3`，schema 为 `buildbench.runner-material-batch.v1 / 1.0.0`，由独立只读 `runner_material_batch.load_batch` 校验，未知版本拒绝。四例配置为 Qt、Intbitset、Rust-subversion、Libevtx，初始选中 Qt 和 Rust。Qt 使用已有 native composite adapter，但真实检查拒绝当前完整 handler 集合，未开始完整构建；没有改 handler 或放宽 qualifier。Rust 使用未改的官方 ARM64 wrapper，完整构建已经启动，随后管理进程不再可见且 SSH 超时，终态尚未恢复。Libevtx 保留明确选择的离线 14400 秒配置，未执行。

原四例冻结不变。Libmceliece 仅完成已采用 final `coverage-v1` 的材料核验，作为第五项配置的待接入方案，尚未做本轮源码准备、新冻结或真实构建。已有 2215 条链接的历史归档可只读复核，不能算这轮新增回传。第二例完整构建、真实终态重复恢复和下一批付费资格均未完成。实际范围及待续步骤见 [小批验证记录](runner-pilot-validation-20261026.md)。

后来的 `materials-20261026-v2 / coverage-v2` 另建只读检查：35 个入口产物摘要、200 个不同 Case ID 和发布 schema 通过；现有完整目录 importer 只支持旧 v1，明确返回 `unknown_material_catalog_schema`。不将这 200 项标为执行准入，不回填本批旧冻结配置。首批 `batch-v3` 的四项已有独立适配，不受该未知完整目录格式影响。

原生目标仍可能使用 ARM64 工具镜像；这种路线额外冻结 `cpu.tool_emulator`。worker 在构建前后核对工具 QEMU 二进制、binfmt 文本及实际 interpreter 映射，不把“目标原生”误写成整个过程没有仿真。没有安装或升级 QEMU、修改 binfmt 或更换依赖。

原包目录可能同时保留 DSC 之外的历史差分。验收只在 `input_role=original`、没有执行 Agent、候选树为冻结原树、全部输入与原始清单逐字节一致时，使用 `verify_original_dsc`：DSC 声明的附件仍完整严格核验，其余固定辅助文件全部保留，并写入回执。Agent 交付继续使用原来的精确 DSC 附件集合，不能用本规则放行额外交付文件。

本次接线发现旧准备 helper 在 DSC 预检异常后没有写回执。旧请求、helper 和错误保留，退出码为未知。只有原生源码尚未开始、原始请求和 helper 哈希一致、目录没有源码/解包日志/准备 claim、拒绝栈吻合，并有共享锁内新鲜 VM/Engine/进程/容器/文件审计时，`recover_preparation_precheck` 才能收束这个准备 claim。它不接受普通构建请求，不启动解包或构建，不清理未知费用，不推断进程退出码。未来预检拒绝会保存显式 wrapper 回执；归档或源码阶段已产生数据的异常仍保持待查。
