# WSL / 宿主校时与 A/B 准备结果

本轮 Windows 网络校时已恢复。WSL 与 Docker 的共享时钟仍未通过预先固定的稳定性观察。没有启动两次原树完整控制、DeepSeek 冒烟或 A/B。正式比赛 Agent 保持 0.4.5，正式代码和宿主验证器未改。演示 Agent 的结果不代表正式 Agent。

分支为 `feature/fullfile-evident-success-first`，起始提交为 `66dc8e545569fab22a71f4a537a1b1f308539fee`。当前正式 Agent 内容摘要与上一轮受测 `7f2d44c` 一致：`f37c2aaca5273d5e73ebbf496c60a4d6a2314de5e7174beeee3a5f630b1a2d12`。本轮只提交脱敏报告，不自动 push。

## 已完成

用户授权处理共享时钟，随后做两次原树完整控制，通过后启动 A/B。用户确认的新上限为：准备冒烟 6 HTTP / 3 元；A/B 合计 30 HTTP / 3 元；两个阶段的完整目标构建合计 4 次，其中原树 2 次、候选 2 次。旧账本不重置，两个构建账本不能重复授予 4 次额度。

40 秒修复前对照同时采样 Windows、Ubuntu 和目标 Docker 镜像。Windows 没有大于 0.1 秒的 wall/monotonic 阶跃，WSL 与 Docker 同时发生约 -132.617 / +133.869 秒跳变。它们共享 WSL 内核，计时异常可以直接影响原测试中的 `time.time()` 差值。CPU 配额没有改变，源码、原计时断言和测试目标没有改变。

初始 Windows W32Time 是 Manual / Stopped；启动管理员辅助脚本前另一次读取已为 Running。辅助脚本将启动类型改为 Automatic，保留原 `time.windows.com,0x9`，执行一次 resync。命令退出码为 0，但实际输出“没有可用的时间数据”，状态为未同步、层次 0、Local CMOS Clock。因此该尝试没有成功校时。原 JSON 中仅按退出码计算的 `success=true` 被单独诊断文件明确否定，原记录未覆盖。

用户提供的截图先显示 9 月 7 日后未再成功同步，随后显示 10 月 10 日 16:36:42 成功。该人工同步先于本轮时间源辅助脚本 16:37:20 的完成时间，不能把全部恢复归因于辅助脚本。

现有微软时间源的 3 个 stripchart 样本有 1 个成功、2 个超时；Ubuntu NTP 的 Windows 探测全部超时。阿里云 NTP 的固定 3 个样本全部成功，均显示宿主落后约 133.82 秒。使用受支持的 `w32tm /config` 将 Windows 时间源改为 `ntp.aliyun.com,0x8`，再同步一次。实际状态为 Leap 0、层次 3、源 `ntp.aliyun.com,0x8`、同步错误 0。之后固定 3 个独立 NTP 样本偏差为 0.91、2.22、3.15 毫秒。

Windows 的工具、客户端源端口与 stripchart 的差别依据 [Microsoft W32Time 文档](https://learn.microsoft.com/en-us/windows-server/networking/windows-time-service/windows-time-service-tools-and-settings)。不能以 stripchart 成功替代服务实际同步状态；本轮同时保存两者。

## 固定观察与全部方案结果

两个修复后观察都固定 120 秒。前 60 秒为预先声明的稳定窗口，后 60 秒评分，任一表面出现大于 0.1 秒的 wall/monotonic 阶跃即不通过。没有追加一次更好的采样替换失败。

| 方案 | 单项处理 | 实际结果 |
| --- | --- | --- |
| 1 | 恢复现有 Windows 时间服务，保持原服务器 | 服务启动类型恢复为 Automatic，实际仍无可用时间数据，未同步 |
| 2 | 暂时停止 Ubuntu systemd-timesyncd，不禁用、不重启 WSL/Docker | 120 秒内 WSL/Docker 仍出现约 -133 / +134 秒跳变；服务于 16:33:44 被重新启动，临时处理未维持 |
| 3 | 使用已经实测可达的 Windows NTP 源及客户端模式 | Windows 成功同步；评分窗口第 81 秒 WSL/Docker 仍同时发生 +0.734834 秒阶跃，稳定性不通过 |

方案 3 的整个 120 秒内，WSL/Docker 最大阶跃为 2.707474 秒，评分窗口仍有一次 0.734834 秒阶跃。Windows 在整个窗口没有大于 0.1 秒的阶跃。最后一次只读 NTP 状态已显示 Ubuntu 偏差约 5.7 毫秒，但这一瞬时读数不能替代固定窗口的失败结果。

另一个任务在部分观察期间运行 `fullfile-known-patch-control-20261010T162614`。未终止或修改该任务，其构建不计入本轮，也不借用它的历史补丁成功来凑原树控制。只读检查该任务脚本没有校时操作；不能据此认定它重启了 timesyncd。重新启动服务的发起方和剩余小阶跃的具体写入组件尚未确认。并发维护记录、服务 PID、服务日志与所有固定探针都已保留。

核对实际 Hyper-V 内核实现后，`timesync_implicit` 只处理 guest 落后 host 的隐式同步，不能充分解释本轮 guest 超前时的回拨。因此保持 `Y`，没有修改该参数，也没有解绑 Hyper-V 设备。依据为 [Microsoft WSL2 内核实现](https://raw.githubusercontent.com/microsoft/WSL2-Linux-Kernel/linux-msft-wsl-6.18.y/drivers/hv/hv_util.c)。

## 未完成与停止条件

`timing_root_cause_status=unresolved`、`initial_failure_reproduced_twice=false`、`local_case_tests_can_start=false`、`real_AB_status=not_run`。本轮没有新接口冻结、冒烟、包或 case-ready；上一轮成功的接口冒烟与包仍作为历史证据，不能授权本轮未通过的 Case 环境。

原四行 bare/pari、有/无观察器测试矩阵及可信原树控制脚本已在仓库外准备，但尚未执行。未修改原树、断言、数据集、目标 Case 或官方 Runner，未跳过测试、修改并发/配额、手工补文档或择优重跑原树。

本轮触发“三个计时修复方案无效”的停止条件：Windows 已恢复，但第三个方案仍未满足共享时钟门槛，不执行第四个环境方案或重复挑选成功窗口。该条件同时来自用户引用的 `文档/Schema纠错与cysignals计时稳定性-DeepSeek自动修复提示词.md` 和 [systematic-debugging 技能](C:/Users/hxy/.codex/plugins/cache/openai-curated-remote/superpowers/6.4.2/skills/systematic-debugging/SKILL.md) 的 “If ≥ 3: STOP and question the architecture”。

正式 Agent 官方 ready 本轮未重新检查。此前 rc.3 禁网、缺少受支持模型配置注入和 ready 退出 5 的独立限制未变，不能称正式包 ready。

## 预算与证据

本轮实际：HTTP 0，Token 0，费用 0 元，完整目标构建 0，原测试定向调用 0，环境方案 3/3。没有因为额度未用完继续运行。关联四轮历史仍为 25 HTTP、5 次完整构建、费用保守估算 0.434028 元；历史全部绑定文件的摘要核对未变，不是服务商账单。

新证据目录为仓库外 `测试结果/schema-cysignals-stability-20261010T161417/`。完整采样、截图、服务修改前后、失败诊断、账本、预算关联、摘要及 SHA-256 索引保存于该目录。辅助脚本位于 `tmp/clock-ab-20261010T161417/`，没有进入正式包。小摘要为 `docs/clock-recovery-AB-summary-20261010T161417.json`。

保留成功的 Windows NTP 配置：W32Time Automatic，peer `ntp.aliyun.com,0x8`。Ubuntu timesyncd 当前 active/enabled。未重启共享环境。恢复原 Windows 配置的管理员命令为 `w32tm /config /manualpeerlist:time.windows.com,0x9 /syncfromflags:manual /update` 和 `Set-Service W32Time -StartupType Manual`，没有自动执行回滚，也不回拨系统时间。

下一步需要约定没有并发校时的维护窗口与新的验证规则，区分网络校时后的收敛过程和持续同步冲突。旧失败与账本继续保留。只有新的稳定性证据与两份独立原树完整控制通过，才进入同 B 冒烟、生产 case-ready、A→B 和最多两次候选完整验证。
