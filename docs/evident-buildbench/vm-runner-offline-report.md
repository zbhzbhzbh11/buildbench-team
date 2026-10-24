# 新 VM Runner 免费适配交付

2026-10-25。分支 `feature/evident-vm-runner`，起点为最新 main `26b5725e8e04652ce8f78d9ce29bfcf862f29b82`。本报告对应独立修复，不是原三轮试验的补写结果。

## 已完成

main 没有正式 Runner。本分支从 `42b3326893e0652e641293b78d571880548af097` 原样引入 `tools/` 与 `agents/evident-buildbench/`，只适配宿主控制代码。正式 Agent 的 18 个 ZIP 成员逐字节等于原提交和原 ZIP；没有策略、提示词或生产成员修改。main 原有 `agent/` 与演示 Agent 未改。

| 文件 | 结果 |
| --- | --- |
| `vm_bridge.py` | 固定两例、两全镜像、ROOT、原脚本 SHA、VM/Engine 和 SSH ED25519 身份；传真实 DSC 及全部附件；本地来源不变；配置摘要、完整 route、持久 intent 与每份回执绑定。 |
| `vm_worker.py` | 同 VM 独立复制完整 Case，核完整清单，仅换 input；校验 DSC 声明附件、配置、原始/副本前后内容及模式；分别保存原始 stdout/stderr、真实构建日志、退出码、诊断和产物。 |
| `local_rounds.py` | 审查后的 factory allow-list；最多三轮及原 1200 秒 Agent 上限；明确失败反馈才推进；重复候选、环境/未知/超时不能推进。新增 `recover` 只收旧终态、不重建。 |
| `vm_authority.py` | 宿主 OS 锁及持久 active 身份；实时可信进程/容器探测和原终态共同解锁；已完成身份可幂等恢复。HostLedger 沿用原账本 `.lock`；GroupLedger 接入同一权威。 |
| `runner.py` / `platform_rounds.py` | 普通独立克隆与既有 worktree 的 Git 身份兼容；Windows/POSIX 实验写锁。 |
| `vm_offline_verify.py` | 明确列出的免费测试；禁网络、Docker/WSL/SSH/Agent 等外部进程；只允许合成锁子进程及临时 fixture 的 Git diff/apply。 |

Digest 使用 `/opt/buildbench-local/buildbench-local-rcran-v1/run.sh`，原文件 SHA `113c6356…`，镜像 `sha256:5d7c27e0ee1e62d90d88e5170f3fa6e6448ad295ef3b87c9f23a15f6393e2967`。命令是绝对路径脚本加 `--input <完整独立Case> --check`，以及 `--input <完整独立Case> --output <全新目录>`；jobs2、内部3600秒。

Core 使用已校准 `run-native-amd64-composite-build-v1.sh`，SHA `ff3da6ef…`，固定镜像 `sha256:593013328b8b8bfb1a399da4b1b0b68ad979fd289fe3373575cc578e06c9b641`，并核可变 tag 实际仍指向该完整 ID。命令加 `--case <CoreID> --input <完整独立Case>`，分别 `--check` 和 `--output <新目录>`；jobs2、包内14400秒，原官方3600秒分列。官网当前真实预算保留未知，不冒充本地预算。native proof、304 文件校验器和 boot 身份独立冻结。没有注册 handler 或改 QEMU/安全设置。

完整路线、原始证据引用及 Digest367/Core221 项 Case 文件清单在 `vm-route-audit.json`。`vm-runner.schema.json` 给出结构，代码还检查精确路线和摘要。`vm-runner-config.example.json` 可通过结构核验，但 `frozen=false`、`execution_enabled=false`、`paid_enabled=false`，SSH key_path 为空；它不是新实验授权或可运行冻结。

最终选择使用 `select` / `bundle-final`：最早合法完整本地通过优先，否则选最多三轮中的最后合法候选；没有合法候选不造包。`final-selection.json`、`final-upload-intent.json`、`final-upload-reconciliation.json` 和 `final-official-terminal/` 分开保存。本任务没有创建任何官网任务，代码也不自动上传。

## 离线验证

正式验证命令：`python -X utf8 -B -m tools.evident_eval.vm_offline_verify`。完整输出保存在同目录 `vm-runner-offline-tests.log`；按日志末尾计数。覆盖错镜像/VM/Engine、旧输出、附件缺失/变化、DSC 校验、原 Case/模式/配置变化、缺失真实日志、未知退出码/环境/超时、重复候选、host crash、guest terminal-only 恢复、完成后反馈写入中断、错误冻结与 intent、最终选择和源包复用、账本并发与未知历史保护。只有合成 fixture，没有真实 Case 重建或新的校准。

审查提出的四个重要问题均以 RED→GREEN 修复：缺失 Validator 日志；宿主完成 claim 后崩溃；来宾超时 claim 恢复；导入回执未绑定当前完整冻结。已完成 Agent 终态的免费归档先于新付费准入。外层 transport.log 会继续变化，不能作为已封存构建日志；接受证据是完整且哈希固定的 check/build stdout、stderr 和 Validator build.log。

原 Windows 默认文本编码导致旧 fixture 在中文 TEMP 下失败；受保护命令显式启用 UTF-8。旧全量目录发现也未通过，不能声称全仓测试全绿、`bb check` 或 `bb ready` 通过。

## 执行偏差

子任务曾错误运行旧目录全量发现：204 项，13失败、45错误、17跳过。该入口包含真实 Docker 镜像检查，越出了本任务仅假 fixture 的边界。它还尝试了合成源码导出；保留的三份异常证明分别因缺少 dpkg-source、未设置固定工具镜像而在实际导出之前停止。Docker 镜像检查失败后跳过容器阶段属于代码与输出位置支持的推断，原 stderr 未保留，不能把它写成完整实测结论。未重跑，也没有为清理或核查而再调用 Docker/WSL。

原输出被截断，保留13个失败和40个错误名称，另5个错误名无法恢复。原始可恢复输出及限制均在 `vm-worker-broad-discovery-incident.{log,json}`。后续使用明确列出的受保护套件，没有扩大到遗留运行时测试。本任务没有项目 Agent 进程、个人模型调用、Smoke、真实 Case 构建或官网操作；旧 Controller 工具函数曾被合成单元测试导入。

## 未完成与重新冻结条件

1. 这是离线适配，不是新 VM 实跑验收。未来须在单独授权范围确认 SSH key 路径、已准备的 guest job/serial 目录、原始文件身份、当前 VM/Engine/boot、空闲进程与容器；新 Runner SHA、依赖和完整配置一起冻结。
2. 原受控 Agent 进程仍要求 Linux，唯一账本权威固定在 Windows D 盘。当前不能用 Linux 相对 `D:` 路径或 VM 账本副本凑开测。宿主 HostLedger/锁接口已实现且接入 GroupLedger；实际宿主 HTTP/账本代理与新 VM Agent 的端到端接线仍需单独实现、审查和免费验证，付费仍阻塞。本任务没有启停旧 WSL/Desktop 或迁移凭据。
3. 真实账户余额和当前认证模型未知。后续只读查询禁重定向、禁重试；不落密钥。付费门禁要求新冻结、相同账户/凭据身份、真实原始 balance/models 回应及新鲜时间。当前没有这些材料，开关关闭。账户证据过期后拒绝新预留，不能用旧余额无限续跑。
4. 原账本仍为同一路径、5350记录、76未知预留，原 SHA `542ecc1e…59d6f6` 不变；前5350规范摘要 `5a859ad3…18c9323` 硬固定。禁止清未知、另建副本权威或账本迁移。
5. 中断但无完整原终态时，保留 active 并阻塞，必须另行只读审计；不能强制删锁重跑。`recover` 核原 request/receipt、真实 PID/start token/容器及两端持久 claim，不会重跑已完成 Case。
6. 新实验独立建目录；原试验报告及0轮记录保持。未确认最终版本，不能把本地成功当官网成功，也不扩其余22例。

身份与保留证明见 `vm-runner-identity.json`。仓库外证据目录为 `D:/竞赛/build-bench/测试结果/evident-vm-runner-offline-20261025/`。新提交 SHA 和普通 push 结果另存该目录 `delivery.json`。
