# 唯一账本与中断合同

本文件是免费修复任务的预算接入设计。`HostLedger` 和两端串行状态机已有合成验收；宿主 HTTP 代理与来宾 Agent 的端到端服务尚未实现，不能据此打开付费门禁。

## 写入权威

唯一账本固定为 Windows 上 `D:/竞赛/build-bench/测试结果/evident-buildbench-20261014T075107Z/model-ledger.json`。`HostLedger` 不初始化缺失账本；每次读取核原始5350记录前缀、200元上限及76未知。既有 `.lock` 的 Windows byte0 锁继续使用，不能用另一把锁或来宾 POSIX flock 宣称跨系统互斥。Linux 上的相对 `D:` 路径明确拒绝。

`controlled_runtime.shared_ledger()` 给 VM 配置选择 HostLedger，GroupLedger 在同一 raw.lock 内检查总预算、实验组预算、账户快照额度和追加新预留。settle 使用相同锁，不能结算历史冻结前缀或释放未知。账户证据超过300秒后拒绝新预留；已经发生的同票结算可以完成，以免制造额外未知。原 Agent 生产文件不修改。

未来代理须在原宿主运行。来宾不得持有账本副本、直接写入路径、账本锁或模型凭据。代理入口只接受冻结 session、Case/轮次、request SHA、单调请求序号及单次 HTTP attempt ID。宿主同时记录请求身份、票号和不可变状态；同一 idempotency key 改请求 SHA 拒绝。

每次实际 Provider HTTP 尝试前，在原账本锁内检查额度并追加 unsettled；代理崩溃或发送结果未知时保留预留。只有同一票号的真实 usage 和回应身份才能 settle。通信中断后只能查旧请求状态；不能因超时、空锁或未收到回执重发 Provider 请求。已完整回应按原身份重放缓存；未知请求暂停。原 Provider 的有限重试若被保留，每个实际 HTTP 尝试都有独立预留，不能免费重试或重复扣同一票。

真实余额与认证模型只读查询禁重定向和重试，记录非密钥身份及原始回应 SHA，不记录密钥。新冻结绑定 Runner SHA、完整配置、授权前缀、账户/凭据身份和当前原始 balance/models 证据。缺任何一项都不能启动新 Agent 轮次。不能以历史账本剩余代替账户余额。

## 串行与恢复

宿主全局路径为 `environment/official-validator-vm-20261023/runner-serial.(lock,json)`。进程 OS 锁用于互斥，JSON active 保存 attempt/Case/轮次/候选及管理进程身份。进程死亡会释放 OS 锁，但不会清 active。

来宾持有新 worker 锁和已有 `/opt/buildbench-results/source-build-validation-20261023T153915Z/.serial-experiment.lock`；Core 原校准器继承其 FD。active 保存 VM/Engine、原 PID/start token、request SHA 和独立 job 目录。正常终态先 fsync 回执，再将对应 claim 记 completed 并固定回执 SHA，防止 claim 完成但没有终态证据。

SSH 启动脱离连接，忽略 SIGHUP。宿主断线后 `local_rounds recover` 只取原 job：核当前完整冻结与原 intent，核全部回执/文件，调用来宾 `--recover`，再以新的只读真实进程/容器探测核宿主 claim。已完成 claim 的同一回执可以幂等核验；不同回执不能替换。来宾核原 PID/start token 已不存在或被复用，不能只相信 `.lock` 空闲。没有完整终态、状态未知、仍有进程/容器或身份不符时保留占用，不删除锁、不重建、不凭空补回执。

已有完成 Case 不重跑。新候选另用 UUID job、新 output；历史候选/attempt 在持久记录中去重。全量 check/build 日志、退出码与原始诊断保留；环境、仿真、依赖或未知超时只暂停，不能变成可行动的源码失败。

## 开测前尚须满足

实现并免费验收宿主代理和来宾通信、中断/重复请求/过期证据/并发的全链路行为；确认其他旧写入者已停且无法绕过唯一权威。不得为此启停旧 WSL/Desktop、迁移凭据或重置账本。然后在新的实验目录重新冻结。当前示例所有执行开关关闭，不会自动开始任何模型或构建。
