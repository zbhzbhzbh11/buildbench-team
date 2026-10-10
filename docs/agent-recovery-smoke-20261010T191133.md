# Agent 0.4.6 实际冒烟与停止记录

路径反馈、日志补证到候选编辑、实际上下文预留的改动已提交在 `feature/fullfile-evident-success-first`。受测代码为 `7fc9c709514e2826b26e5bf8bc2f68121086ad92`，正式版本0.4.6，Linux冻结 Agent 摘要 `c3c68411f2c38d5901c506ca350b7392cddfacc46e05c08a0f74774f88baef37`。后续文档提交不改变该受测快照。

四套新离线全量全部通过：Windows Agent261项/跳过4、宿主58项/跳过1；Linux Python3.11.9 Agent261项/跳过1、宿主58项/无跳过。旧回归未复用。Windows与POSIX路径排序使整树摘要不同；同一完整文件SHA映射可复现两者，原始摘要、命令、测试时HEAD和归一说明均保留。

生产接口完成新B冻结。原五文件 bare/pari × 有/无观察器的固定四行各执行一次，全部通过。实际 bb check/package 均退出0，ZIP为47文件，与冻结B每个文件字节相同，凭据扫描通过。官方ready此前未通过，本轮没有运行或冒称通过。

真实 DeepSeek 合成冒烟未通过。模型确实形成了有效候选计划并修改文件，但没有独立调用 finish。实际轨迹为：

| HTTP轮次 | 动作 | 结果 |
|---|---|---|
| 1 | read_file + read_log_window | 当前源码与日志读取成功 |
| 2 | record_diagnosis | 当前源码引用和 typed candidate plan 被接受 |
| 3 | 关联未登记gap的源码/日志读取 | 两调用均因 active_gap_required 拒绝 |
| 4 | 换gap ID再读取 | 同样拒绝，不刷新进展 |
| 5 | apply_edits携带diagnosis | 合法事务将 before 换成 after |
| 6 | 修改后源码读取 + 日志读取 | 前者通过、后者拒绝；没有finish |

最终 `disk_check=true`、`typed_diagnosis_observed=true`、`interface_passed=false`。终止原因是 `case_http_limit_exhausted`。6次响应均有已知usage，没有协议、传输、截断错误；最终还剩28693 Token和约587秒。本次不是时钟故障或下一请求字节预留失败。

可见的剩余问题包括：已经存在候选计划时，泛化gap恢复提示仍引导继续补证；编辑后失效诊断提示读取源码，最后一轮budget.phase=finalize而workflow仍为check并列出读取选项。下一步应先离线覆盖“合法候选已应用、旧诊断失效、只剩一次调用”的统一收尾回执，并使软followup同时考虑剩余调用数。需要源码刷新才能继续诊断或编辑，不应把它当作finish的前提。该建议尚未实现，不能把本次冒烟说成已修复。

按已有硬上限停止。本轮准备6HTTP额度已用完，不启动第二次冒烟，不借A/B额度、不增加上限。新原树完整控制0次，候选构建0次，生产case-ready和真实A/B均未启动。四行定向通过不能代替两次完整原树控制，也不能绕过同版本冒烟门禁。

本次增量为6HTTP、51307已知Token、保守费用0.114494元、4定向、0完整目标构建；未知usage为0。关联旧账本后累计47HTTP、7完整目标构建、0.886334元。准备6HTTP/3元、A/B30HTTP/3元、完整构建合计4（原树2/候选最多2）、定向12的硬上限保持。旧失败、旧余量和旧Case账本全部按SHA保留，没有重置或重跑旧Case。

原始证据位于外部 `测试结果/schema-cysignals-stability-20261010T191133/`，包括四套离线日志、旧账本关联、模型完整审计、smoke-1-diagnosis.json、stop-condition.json、计量账本、包验证和最终SHA索引。脱敏小摘要见 [同目录结果摘要](agent-recovery-smoke-20261010T191133-summary.json)。最终交付核验实际通过：冻结代码/包/索引/历史未变、没有新原树或A/B目录、无未结算请求和运行中的构建。本轮没有push或官方上传。
