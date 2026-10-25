# 本地 Runner 配置、批量、恢复与错误分流

本轮从 main `26b5725` 开始，复用已提交 `8fa80e9` 的 Runner、POSIX 回传和冻结 Agent 依赖。Agent 生产成员与 `bc95ed41…` ZIP 字节保持不变。新代码不部署到旧实验，不改旧 book、STOP、回执、日志或账本。`agent.md` 采用已提交 `origin/feature/local-success-scoring` 的双口径规范；这里不实现计分。

## 免费入口

可从任意目录运行：

```powershell
python -X utf8 -B "D:\竞赛\build-bench\tmp\runner-case-catalog-20261026\tools\runner_free_check.py"
```

此命令只跑明确列出的离线测试。网络连接和未列入夹具允许范围的进程被拒绝，不 discover 可能启动旧 Docker 的历史测试。200 条配置测试使用模拟模型边界、临时账本与目录，没有 200 例真实环境验证，也没有启动真实 Agent。

以下模块命令在本工作区根目录运行：

```powershell
python -X utf8 -B -m tools.evident_eval.case_batch check catalog.json --policy reviewed-policy.json
python -X utf8 -B -m tools.evident_eval.case_batch freeze catalog.json --policy reviewed-policy.json --out D:/isolated/new-batch
python -X utf8 -B -m tools.evident_eval.case_batch status D:/isolated/new-batch
python -X utf8 -B -m tools.evident_eval.case_batch select D:/isolated/new-batch
```

`check` 不启动任务。`freeze` 只创建新本地记录，已有目录拒绝覆盖。`status`、`select` 只读状态及证据；选包会复核 Agent 回执、DSC、附件、构建回执与产物。`select` 返回候选归档引用，不创建上传、官网任务或新的生产 ZIP。

## 输入协议

- [catalog schema](case-catalog.schema.json)：`buildbench-case-catalog-v1`。每例绑定源码归档、原始树身份、manifest、依赖锁、允许路径、脚本哈希、镜像 ID、架构、CPU/QEMU、jobs、内外超时、参数与预期产物。
- [policy schema](case-policy.schema.json)：`buildbench-case-policy-v1`。独立受信文件指定允许的本地材料根和逐 Case 配置摘要。摘要为完整 Case 条目的 canonical JSON SHA256，使用 `case_catalog.digest`。不能把待验证材料标记或自动计算摘要当成审批。
- `dependencies` 引用 `buildbench-dependency-lock-v1`：`case_id`、`architecture`、`files`，每个文件有绝对 `path`、`bytes`、`sha256`。已有官方锁不改写；可另建指向原锁及精确 DEB 的规范化索引，将原锁放入 `materials` 并保留其哈希。
- 绝对路径必须位于受信根；拒绝 `..`、符号链接父目录和 Windows reparse。归档内部由 POSIX 图校验文件类型、链接目标和模式。Windows 留归档、清单和受控平铺源包，完整源树在 Linux 处理。
- `allowed_paths` 是精确文件或以 `/` 结尾的目录前缀，不是通配白名单。来源字段、配置或身份缺失会阻塞，不能自动猜架构、CPU、镜像、依赖或补齐官方配置。

两种通用执行路线是 `vm-script-single-v1` 和 `vm-script-case-v1`。它们共用一个 worker，仅 argv 是否包含 `--case` 有区别。路线的 `vm_route` 仍固定 guest 根、脚本和其哈希、完整 Case/后端清单、全局锁，以及所需资格证明。QEMU 二进制和 binfmt 当前文本摘要必须与冻结值相同；native-x86 仍须原生资格及 verifier 证明。没有移除旧路线的硬白名单。旧 Core/Digest、Ectrans/Pybigwig 冻结配置继续走旧验证分支。

`image_platform` 与目标 `architecture` 分开填写。例如工具镜像为 arm64、目标为 x86_64 的原生组合路线必须明确写出两者。worker 前后检查镜像实际平台，不能从目标架构推测 Docker 平台。

`riscv-uhub-v1` 仅描述已有独立 uhub 开发路线。它不是通用 RISC-V 放行项；普通批量 VM adapter 明确拒绝该类型。既有 uhub builder 及其精确材料边界保留。公开 200 例材料与历史 RISC-V 附录也不能混为一组。

## 状态与恢复

每批保存 `identity.json`、完整 `freeze.json` 和固定 Case 集合。Case 分目录保存 `state.json`、每阶段不可变 `request.json`/`receipt.json`、追加的 `reconciliations/` 与候选归档。任务 ID 包含批次身份、Case、Agent 轮次、阶段及独立构建尝试号。不同 catalog 无法覆盖已有冻结快照。

副作用前先 fsync 意向。恢复先对账原任务 ID、PID/start token、候选、回执和账本请求。终态只消费原证据；仍运行则等待；无终态或证据矛盾标 `undetermined`，不将“进程消失”当失败后重跑。只有严格证明没有启动过的意向才可首次执行。已保存终态即使外部记录消失也不重放。未知费用预留原样保留；之后结算另追加对账，不覆盖原回执。

候选必须有允许范围内的净修改、完整交付、干净重放和身份绑定。归档用新 `.partial-*` 目录，拷贝校验后 rename。中断半成品保留，恢复只完成本地归档，不重复 Agent 或构建。去重按每个 Case 的候选树摘要。没有净修改、无合法交付、明确策略拒绝、重复候选分别记录。最多 3 轮，每轮 Agent 1200 秒；完整构建在 Agent 退出后独立计时。

最早完整合格通过的合法候选停止本地修复，待官网验收；没有通过时保留最后合法候选作失败对照，不用原包替补。活动/未对账任务不形成最终选包。已有通过证据内出现被恢复的错误、配方允许的 SKIP 或额外 ABI 未知不会自动否定通过。

环境或 Runner 修好后，用 `buildbench-infrastructure-repair-v1` 说明同一批次、Case、候选与冻结环境身份已恢复。先对账旧任务，再显式重验同候选：

```powershell
python -X utf8 -B -m tools.evident_eval.case_batch retry-build D:/isolated/new-batch --case CASE_ID --evidence D:/isolated/repair.json
```

新增 `builds[].attempt`，保留旧构建失败及所有 Agent 轮次。worker 只在精确旧回执、同候选、旧进程结束且明确基础设施修复授权时允许重验；已知源码失败或已通过候选仍不能借重验绕过去重。未解决的进程/费用不因一份 repair note 被清除。

## 独立诊断与计分接口

[数据 schema](runner-data.schema.json) 和 [示例](runner-data.example.json) 面向只读消费者。主导出 `buildbench-runner-export-v1` 包含固定 Case ID、freeze 摘要、原始逐例状态、Agent 轮次与独立构建尝试。每次构建保留原始 Validator 状态、退出码、完整日志、请求/回执及环境身份。诊断 `buildbench-build-diagnosis-v1` 增加阶段、类别、证据位置、理由、不确定性、可信反馈与建议动作。

| 诊断 | 自动调度 |
| --- | --- |
| passed | 停止本地修复；待官网验收 |
| source_failure 且可信可行动 | 合法候选、剩余轮次与预算允许时续轮 |
| environment_blocked | 暂停该例；保留同候选，其他可执行例继续 |
| runner_blocked | 对账传输、归档、身份或回执；不交给 Agent 改源码 |
| undetermined | 暂停自动续轮，保留待查事项 |

Agent 进程异常使用独立 `agent_error`，不混成源码构建错误。超时、普通段错误、缺头文件、命令不存在和“原包同错”本身不证明根因。最终有效成功优先于日志里的历史关键词。依赖预检通过也不能证明依赖语义完全正确。

计分程序适配上述版本，只读消费；未知 schema、缺证据或身份不符标待定，不回写 Runner。`source_failure` 是某一次构建诊断，不自动等于 Case 最终失败。这里不计算第二套分数。历史记录由 `history_replay` 另建兼容视图，不改原字段或旧成绩。

## 材料任务只读导入

```powershell
python -X utf8 -B -m tools.evident_eval.material_catalog_import D:/竞赛/build-bench/环境材料盘点/200cases-20261026T001931/case-catalog.json --workspace D:/竞赛/build-bench --out D:/isolated/material-import.json
```

支持材料任务的 `buildbench.material-case-catalog.v1 / 1.0.0`。`working` 保持待定，不作为冻结基线。`final` 才核对路径、文件摘要、源码 tar 成员、DSC 附件、Case 身份、依赖索引及 present 文件；独立统计缺料。冒号文件名留在源 tar，Windows 不解包重命名。官方在线与离线补充版本必须显式选择，不混用。即使材料标“齐全”，缺 native staging、CPU/QEMU、可信 policy 与 Runner 资格时也不会执行。

## 后续付费入口（本轮不运行）

先提交当前 Runner。按同一 catalog/policy 生成新的原始树只解包证明 `buildbench-original-source-proof-v1`（`Agent_started=false`、`model_calls=0`、`Case_builds=0`，逐例 `source_inventory`/`original_tree_hash` 及只解包标记）。

使用 `vm_freeze.create_run(..., catalog_batch=批次目录, selected_case_ids=明确集合, pricing_window=当前已核对费率与窗口, catalog_batch_budget=明确授权的批次额度, ...)` 创建全新 VM freeze。它复用现有 typed account observation、生产 ZIP/自身 Smoke、完整日志、价格时窗、原 200 元共享账本及历史未知预留门禁；不复用旧付费授权文件。`execution_template` 始终禁用执行和付费，不是付费开关。一个 VM freeze 使用一个明确的源码 ZIP；不同归档另冻执行子集。

native staging 仍通过现有 VMLink 的 pinned SSH、逐文件 SHA/readback 和原共享串行锁，记录 `vm-staging.json`。待公共准入、材料/镜像/脚本/CPU资格、余额、费率、授权额度、资源及空闲门禁全部满足，再在明确付费授权下运行：

```powershell
python -X utf8 -B -m tools.evident_eval.case_batch run D:/isolated/new-batch --vm-experiment D:/isolated/new-vm-freeze
```

恢复使用同一命令，消费原任务，不开启新会话重放。Runner 不创建官网任务，不自动运行 200 例、不替换稳定 Agent，也不确认最终参赛版本。新增通道本轮只完成离线集成；真实自动多轮、重验及恢复仍须用单独授权的新实验验收，不能把本轮模拟结果当成实测成功。
