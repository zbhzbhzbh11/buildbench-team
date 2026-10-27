# 2026-10-26 配置化 Runner 小批验收交接

## 已完成

接入并冻结 4 项配置，完成 4 次真实 Linux 源码准备。两例完整构建验收目标尚未完成：Rust 的完整构建已启动，终态未知；Qt 在资格检查阶段阻塞，未开始完整构建。SSH 超时，Hyper-V 只读查询被本机权限策略拒绝。没有提权、清锁、重启或换环境。

真实执行冻结 Runner 为 `64ffd0a509e3ed2b90eb5e13fb2b07be66f1b38c`，分支 `feature/runner-case-catalog`，目录 `D:/竞赛/build-bench/tmp/runner-case-catalog-20261026`。此目录和提交保留，四例冻结 SHA 为 `1957628fcd009ad25866da622e43012c8c8bca27c97ea908e84acce4aced2085`。后续离线修复位于 `feature/runner-case-recovery-finish` 的独立目录，没有热换该实验。

验收代码提交 `aa97619`、`61211cd`、`64ffd0a` 均已普通 push。补充修复提交、远端核对和最终产物摘要见独立输出目录的 `publication.json`。没有合并计分任务代码或修改其工作区。

| Case | 配置及源码准备 | 实际构建事实 | 当前条件 |
| --- | --- | --- | --- |
| libbpp-qt | batch-v3；53 节点；链接 0 | check rc=2；qualifier 报 Unexpected binfmt handler set；完整构建 0 | 原始独立诊断为 undetermined；保留原始回执。需恢复资格条件，不能当源码失败 |
| python-intbitset | batch-v3；68 节点；链接 0 | 未执行构建 | 使用相同 native qualifier；不能仅凭配置核验宣称路线已可用 |
| rust-subversion | batch-v3；73 节点；链接 0 | 原包完整构建启动 1 次；最后保存的非终态日志处于正常依赖安装 | 原 task `e9ca6ab087613b083724be25f81fdbf4`、候选 `3b1933e7…` 和活动声明保留；终态/退出码/产物未知 |
| libevtx | batch-v3；1271 节点；链接 0 | 未执行构建 | 明确离线 14400 秒，未替换成在线 3600 秒；native 路线尚未验收 |
| libmceliece | coverage-v1 final，238 文件引用/228 依赖核验；拟作第五项 | 本轮未准备源码、未建新冻结、未构建 | 仅材料核验；不计入已接入 4 项。等待原任务完成对账及资源恢复 |

四次准备均走 Runner 的原生 dpkg-source 和 POSIX 捕获/恢复核验。普通文件、链接图和模式摘要保真，Windows 仅持有归档和清单。Libmceliece 历史归档 2732 节点、2215 条链接复核通过；该证据是历史复用，不是本轮新增 VM 回传。

统一采用 `experiment_kind=environment_runner_acceptance`。每例实际 Agent 执行 false、Agent 轮次 0、模型权限 false。原包验收不计新修复成功。费用账本 SHA `473863b8…`、生产 ZIP SHA `bc95ed41…` 及 18 个生产成员复核不变。主工作区保留原分支和两份未提交文档。没有官网任务、QEMU/binfmt 修改、旧 WSL/Docker Desktop 操作或最终参赛包替换。

## 验证

| 检查 | 结果与边界 |
| --- | --- |
| 真实冻结 64ffd0a 的受保护免费回归 | 395 项，389 通过、6 条件跳过、0 失败 |
| 隔离恢复修复的受保护免费回归 | 402 项，396 通过、6 条件跳过、0 失败；与上行有重叠 |
| 恢复/身份针对性回归 | 56 项通过，与完整回归有重叠 |
| 200 条模拟配置 | 固定集合、串行管理和两条路线；模型和构建边界均模拟，不是 200 例环境验证 |
| 四例真实源码准备 | 全部完成 native 捕获/恢复身份核验；Qt 已完成准备直接复用，没有重复解包 |
| 原冻结版本只读恢复观察 | 没有新增构建或 Agent；两个原 task ID/尝试号不变；SSH 仍超时，Rust 活动声明保留 |
| 真实完整构建验收 | 启动 1，已取得完整终态 0，执行链通过 0；两例目标未完成 |
| 中断边界 | 构建前后、仍运行、未知、归档半成品、重复恢复、最终选包由离线故障注入覆盖；没有宣称真实 VM 中断恢复已通过 |
| 导出 schema | 部分 export、selection、diagnosis 通过独立 Draft 2020-12 校验；缺失终态保持待定 |

6 项跳过为 4 项 Debian/Linux 原生条件测试和 2 项严格离线套件禁止的实际 loopback TCP 测试。内存 RPC、模拟模型和临时账本检查仍执行。RED 回归日志保留，用于证明原 typed HostProbe、状态窗口和执行版本绑定问题已被测试复现；它们不是未报告的绿色回归失败。

| 旧行为/保留失败 | 新行为或独立诊断 | 证据及风险 |
| --- | --- | --- |
| typed HostProbe 被当字典，真实运行中恢复会 TypeError | 使用真实类型，核对身份、完整性及来源；共享锁内观察；不同活动任务时不联系 VM | 离线 typed/错误身份/不完整/并发锁测试；未部署到 Rust 任务 |
| build 调用阻塞期间 Case 仍显示 ready | 副作用前持久化 running / awaiting_bound_build_observation 和原请求 | 该状态表示等待绑定观察；不能单凭意向推断 VM 仍运行 |
| run 同时包含恢复和启动尚未执行 Case | recover 只读已有意向，不增加尝试，不归档复制，不消费重验授权 | 离线恢复两次任务数不变；真实终态重复恢复待补 |
| SSH 超时被 64ffd0a 通用错误分支附为 identity_failed | 新恢复返回 transfer_failed / runner_blocked，进程仍 unknown；另发独立诊断，原记录不覆盖 | 连接不可用不能证明 VM 停机、构建失败或具体根因 |
| 只检查配置引用的旧 Runner 文件 | 同时检查实际导入目录、文件摘要、Git SHA 和干净工作区 | 拒绝跨目录或跨版本复用旧冻结值；旧实验继续用原目录 |
| Intbitset 原包有 DSC 之外的固定历史差分 | 只对明确未运行 Agent 的原包，完整保留并校验所有原输入；Agent DSC 严格规则不变 | 旧准备预检失败已按原证据及新鲜锁内审计收束，退出码仍未知；后续准备另记尝试 |

历史 Ectrans 回传、HTML 旧解包/新路线、Libunwind 内部 QEMU 单元与普通测试、Pybigwig 非 PIC 等只读重分类继续复用前一阶段报告及 `测试结果/runner-catalog-20261026/history-reclassification.json`。没有按案例名称编造根因，也没有将免费回放记作新修复成功。

## 交接与保留阻塞

实际产物根目录：`D:/竞赛/build-bench/测试结果/runner-pilot-20261026`。

- `published-partial-v1/handoff.json`：原子封存的部分 `buildbench-runner-export-v1`、诊断和最终输入选择。文件封存完成不表示实验成功，Rust 在 pending_cases，Agent 交付 candidates 为空。
- `acceptance-scope-v1.json`：实际范围、四项环境身份、原始任务、不可变非终态观察和独立 transport 诊断。
- `frozen-reconciliation/observation-20261026T042546Z.json`：原版本恢复观察，启动数为 0，原活动声明保留。
- `latest-materials-readonly-v2.json`：后来的 final materials-v2 单独检查；35 个入口产物摘要、200 个不同 ID 和发布 schema 通过。旧完整目录 importer 对 v2 明确拒绝；这不是 200 例依赖/源码闭包重验或执行接入。
- `scorer-compatibility-v1/result.json`：使用已发布计分提交 `6b3fd73` 的本任务私有副本，禁止网络和子进程。JSON 可读，但旧消费者把输入槽当 Agent 轮次，两个已建槽 Case 保持 pending；未计算 Agent 成绩，未改其代码或输出。

共享 `runner.json` 应标 blocked，列明已有封存文件及待续事项。计分自动入口只消费 final，因此本次阻塞记录不进入已完成实验统计；消费者可先按已发布 schema 修复兼容性。其他任务入口及产物不修改。已冻结材料-v1/batch-v3 不随新的 coverage-v2 静默替换。

## 未完成与下一步

没有新增 Case 已具备完整的下一批付费试修资格。Rust 和 Libmceliece 可在免费执行链与环境恢复验收完成后再评估；三项 native 配置还需有效资格证据。不得只因材料齐备就启动模型。

恢复顺序：先在原目录/原版本、现有串行锁内取回 Rust 的同一 task 回执，核对候选、VM/Engine、进程、容器和账本请求状态；仍运行只观察，未知不重启。取得可信终态及空闲证明后，再准备 Libmceliece，并建立明确链接旧四例的独立冻结记录，仅执行它一次。不得更改旧集合、重跑 Rust、Core/Digest 或 Ectrans R2。累计两次完整 Case 调用后停止。

若原 VM/权限仍不可用，保持 claim、日志和部分归档，不清理未知费用预留；没有自动探测、定时任务或恢复后自动运行。

免费检查命令：

```powershell
python -X utf8 -B "D:/竞赛/build-bench/tmp/runner-case-recovery-finish-20261026/tools/runner_free_check.py"
```

它禁止真实网络和外部 Agent/VM/模型进程，使用模拟边界及临时账本。新实验的只读状态入口为 `case_acceptance status`，显式恢复入口为 `case_acceptance recover`；上述新入口不适用于旧 64ffd0a 冻结目录的热替换。

后续付费入口沿用 `case_batch_vm.execution_template` → `vm_freeze.create_run` → Batch VMRuntime。先建立新冻结，绑定 Case 子集、稳定 Agent/ZIP、原生源树和候选、Runner SHA、模型/账号/费率/预算、Smoke 及资源锁；当前默认关闭。使用说明见 [配置化 Runner](configurable-runner.md)。本轮不创建付费冻结、不调用模型、不自动运行 200 例。
