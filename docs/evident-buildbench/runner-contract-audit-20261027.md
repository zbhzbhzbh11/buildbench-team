# Runner 初始化与交付边界排查

## 已完成

用户在侧对话授权快速修复 Runner，并排查类似问题。主工作区两份未跟踪报告保留，在独立分支 feature/runner-contract-audit-20261027 中实施。
已 fetch origin/main，确认为 26b5725；在此基础上快进到既有 Runner 修订 5ab3d3e，复用已有修复。

### cysignals 的实际原因与当前状态

本次 cysignals 原执行约 0.7 秒，agent_error / ValueError，模型请求为 0，没有源包交付，也没有送官网。
原源码归档的同一 inventory 在 Agent 中按普通 JSON 计算哈希，在原 Runner 中按 compact JSON 计算哈希。
Agent 得到 1178a01bdde527f98ff455fc2d04dfc3f5e30c99a03db0b1ed63579d6cdb9b57，原 Runner 注入 5eddb2bb60969816f181d20af767fd446f16714047f2c723d28a1a505b1f7a7a。
两者不同，符合冻结 Agent 的 external_round_evidence_identity_mismatch 拒绝条件。原进程未保存具体异常堆栈；归因来自既有归档复算和初始化代码。

gcc-9-cross 同样在首次模型调用前发生初始化错误。这两个原记录不能作为模型修复失败或官网构建失败样本。

65797533 已修正此合同：保留 compact 原生证明身份，向 Agent 注入其普通 JSON 格式的哈希，并在 POSIX 回传侧分别核验两种身份。
原失败使用 f3c7d21；当前登记的 approved-vm-run-revision-2 使用 7c63de6，已经包含 65797533。实验当前人工暂停。
因此这里复用了已有修复，没有重复实施哈希算法改动，也没有补跑两个旧 Case。

### 同类问题与检查结果

| 边界 | 证据与结果 | 本次处理 |
| --- | --- | --- |
| Agent / Runner 哈希格式 | cysignals、gcc-9-cross 初始化误拒；已有 65797533 修复 | 核验现有配置和相关正负测试；保留原执行事实 |
| 原始符号链接目标 | gnome-shell 的 ../../shew/、../../ 被 Path.readlink().as_posix() 规范化后误判 | 复用 5ab3d3e 的 os.readlink 原文比较；目标变化及类型替换仍拒绝 |
| 初始化异常诊断 | controlled_runtime 原来只保留 ValueError，具体合同错误码丢失 | 本次新增最小修复，记录已知错误码及初始化/执行阶段 |
| 导出与验收的附件名合同 | 导出器允许 fixture_1:2.0.orig.tar.xz，但通用交付复核和 PracticalFinalBridge 仍用旧正则误拒 | 两处先离线复现，再统一调用现有 source.source_filename；非法路径仍拒绝 |
| 环境错误暂停的持久化 | 后续重启不能越过尚未解决的环境错误 | 既有修订与 SerialR1 测试覆盖；未改暂停或续跑授权 |
| 旧协调器的配置身份 | 旧进程不能在配置版本变化后消费下一例 | 既有 writer-lock 版本检查与回归覆盖 |
| POSIX 文件名与源码交付 | 合法 epoch 冒号名、链接/模式、源码附件、回执和独立证明需要分别核验 | Windows 相关测试及 Linux 原生快照链路通过 |
| 不确定任务恢复 | 未知请求、归档失败、既有 attempt 不能触发重复执行 | 既有测试覆盖；未清除历史、锁或未知预留 |

本次新增确认了诊断丢失及两处合法源包名误拒。哈希和链接误拒复用已有修复。该结论不等同于整个 Runner 没有其他问题。

### 本次代码修改

生产代码修改 tools/evident_eval/controlled_runtime.py 和 tools/evident_eval/practical_bridge.py。
controlled_runtime 增加 _execution_failure，并替换原异常结果构造。
model_status、stop_reason、build_status 保持原合同；新增 error_code 和 error_stage。
只接受精确匹配的九个已知 ValueError 错误码。未知错误、其他异常类型和带任意后缀的文本只产生 unclassified_execution_error。
不复制任意异常消息、路径、认证文本或堆栈。

两处附件名复核统一调用现有 source.source_filename，使已由导出器接纳的 epoch 名可进入后续身份核验。
原来对盘符、绝对路径、路径分隔符和上级目录的拒绝继续保留，非法名仍产生各自原错误码。
文件、DSC、附件大小、SHA、源码树、roundtrip 和退出证明的检查不变。独立桥接仍只在 Agent 退出后调用独立构建器。
正常编辑、Provider、预算、超时及导出路径没有新增行为。二进制产物及固定 uhub 专用入口保留原合同，本次未扩展其支持范围。

### 验证结果

- 新增 4 项离线测试，涵盖 13 个输入场景。修改前 13 个断言失败，修改后通过。测试在首次配置检查处注入异常，不读取凭据、调用模型或启动真实 Case。
- 两项交付文件名测试与两项独立桥接测试覆盖合法 epoch 名及非法路径。原代码分别出现 2 个和 1 个误拒断言失败，随后修复；构建器为离线桩，不执行包构建。
- 最终 Windows 相关测试执行 87 项：83 通过，4 项需要原生 POSIX 名称或链接的测试跳过。
- 最终 Linux 合同回归 48 项全部通过，没有跳过。包括本次两条文件名验收入口、初始化诊断、原生链接/模式、POSIX 快照与源码交付诊断。
- 另一次包含短时限子进程的扩展测试执行 46 项：40 通过，6 项短时限测试失败；这项扩展测试没有全绿。
- 将原始 5ab3d3e controlled_runtime.py 放回同一个独立 Linux 夹具，重跑这 6 项，失败/错误集合完全一致。
- 六项失败涉及 0.6–3 秒时限下的编辑与交付、首个请求观察、部分轨迹、watchdog、构建反馈前编辑、完整交付复用。当前观察支持测试初始化时延和短时限敏感；没有证明真实 1200 秒运行存在同等故障。
- 最终补丁版以 20 秒离线夹具验证正常路径：完成、净编辑、交付 verified、3 次模拟请求、1 次模拟反馈、最终源码字节、进程正常退出、退出后复用已交付源码共 8 项检查全部通过。复用时禁止调用重新导出函数。仅调整测试夹具时限，没有修改 Runner 或主实验时限。

## 未完成

全套测试没有全绿。更大的 Linux 测试组曾超时，且依赖工作区外冻结 ZIP 的测试在临时目录缺少材料；本地通用配置测试还依赖未跟踪的 fixed24.json。
本次不将这些问题隐藏为跳过后的全套通过，不把其视为本次补丁新增故障。

当前登记 Runner 仍是 7c63de6。5ab3d3e 及本次诊断补丁保存在独立分支，尚未切换主实验的冻结 Runner 身份。
cysignals 和 gcc-9-cross 未补跑。正式 Agent 0.1.16 ZIP、旧执行、候选、账本、预算、STOP 和官网任务没有改写。

## 下一步

主对话需要集成时，按冻结流程登记准确 Runner 版本并重新绑定材料；不能仅编辑旧 code_commit 字段冒充同一次执行。
是否补跑旧两例应由原任务的实际执行授权决定。本次只交付代码修复与排查结果，不恢复原队列。

本次证据目录：D:/竞赛/build-bench/测试结果/runner-contract-audit-20261027。
核心文件：diagnostics-red.log、filename-contract-red.log、bridge-filename-contract-red.log、final-windows-contracts.log、final-native-contracts.json、final-native-contracts.log、final-normal-path-20s.json、final-source-identity.json。
扩展测试与基线对照：native-focused-result.json、native-focused-tests.log、baseline-short-limits.json、baseline-short-limits.log。
原始归因证据：D:/竞赛/build-bench/测试结果/official200-r1-preflight-016-20261026/evidence/startup-hash-mismatch.json。
