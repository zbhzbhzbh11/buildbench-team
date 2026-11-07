# 中央两槽 Runner：实现边界与接口

此版本仍待跨组件审查和免费集成验证。没有部署，也没有开始真实并行。原串行任务、Agent ZIP、固定 200 例、已有账本和已登记 cap 不由本模块修改。

## 调度接口

`CentralCoordinator(directory, collection_ref, parallel_authorization, allowed_roots, native_transaction, worker, *, journal, process_resolver=process_identity, multiprocessing_context=None, cleanup=None)`。

- `owner()`：整个调度生命周期持有原 collection 的 `single_dispatcher_lock`。同进程另一个 Coordinator 也会被拒绝。worker 不继承该锁，不再持整批 writer 锁。
- `start(batch, case_id, options=None)`：只接受固定合集中的未开始 R1。已有 round、stage intent 或本调度历史记录时返回 `observe_only`。槽满返回 `slots_full`。有待收集的子进程消息时返回 `results_pending`，调用方先 `collect`，不能继续遍历名单。
- `collect({batch_root: batch}, runtimes=None)`：收取独立子进程结果。核对 task/request 后保存正常 receipt；提供 `runtimes` 时，只在尚未选取 receipt 的短 writer 锁内调用原 `_step(..., allow_new_agent=False)` 完成结果选取。不会触发新 Agent 轮次。然后由原 native 权威核对 stage closed、全部请求已结算等条件，确认后释放槽。
- `recover_owner(batches, runtimes=None, response_receipts=None)`：只在原 parallel proof 的 `owner_recovery_allowed=true` 时，基于原 native 登记摘要、旧新 scheduler 指纹、当前源引用、原 dispatcher 锁及真实 terminal refs 生成独立接管 proof，交给原权威验证。旧 owner / worker 仍活时仅观察且原账本不变。全部旧 claim 均有已闭合 stage 和已结算请求后，才登记新 owner epoch。保留旧 claim 与 scheduler history，收取 terminal 一次后可以继续队列；未知则保持阻塞。

`native_transaction()` 必须返回一个短原生 authority lease 的 context manager。其对象使用统一的 `bind_parallel_claims`、`claim_runner_stage`、`close_runner_stage` 接口。它不是新的账本。函数内部不能获取余额、发送 HTTP、等待模型或等待 Case。

worker 是可从审查文件按 qualname 解析的模块级函数：`worker(job) -> 标准 Agent result`。它在独立进程中运行。中央不 pickle 该回调，child 只收到文件 ref / qualname，GO 后复核 hash 并 compile 已审查源码；外部动态模块名不必在 spawn 中可导入。`job` 包含固定 `request`、`task_directory`、`batch_root`、已登记的 `claim_ref` 和 `scheduler`，以及 `options`、源码绑定、simulation、terminal 路径。生产 worker 通过 `options.runtime_review` / `options.authorization` 接收两个标准 hash ref，在 child 中重新建立 sealed loader，再把 claim / scheduler 放进授权信封的 `parallel_claim` / `parallel_scheduler` 字段，构造自己的 runtime、workspace 和网关实例。每例会话独立，模型请求在该例内继续串行。worker 源文件与函数名由 proof 的 `worker_module` / `worker_callable` 绑定，父进程和 child 放行前均复核。

启动顺序：先只读 native account wait；短 writer 锁内生成固定计划；启动等待握手的空闲 worker；在短 native lease 内登记 worker claim；短 writer 锁内复核原 row/freeze/STOP 并封存唯一 R1 intent；最后才通过 pipe 放行 worker。native 拒绝时不会先为 Case 增加 round。若等待与 claim 竞争，必须原权威确认无 claim / 模型 intent、Case 无 round / intent、空闲 worker 已结束且没有 GO，才封存独立的 `verified_not_started` 尝试并在账户恢复后重试原请求；不满足任一条件则保留未知及槽。全部尝试留档，不删除旧证据。

Linux 指纹为 `pid`、`/proc/<pid>/stat` 的 `proc_start_ticks`、`boot_id`。PID 单独相同、墙上时间经过或 TTL 到期均不能重派。Agent 的实际 1200 秒限时继续由原 executor / gateway 执行，不能从 worker 启动、输入准备或余额查询开始扣。中央仅有最后保护用的外层 worker watchdog，默认 2400 秒；proof 可通过 `worker_timeout_seconds` 显式绑定一个大于 1200、至多 3600 秒的值。这个上限包含输入准备和收尾，不扩大 Agent 时限、模型请求次数或费用授权。外层超时保留 Runner 未知及槽，原因是 `runner_worker_outer_timeout`，不会声称 Agent 已运行满 1200 秒。普通故障、未知和 native close 拒绝也不自动释放槽。重启先观察，只能通过明确允许的原权威终态接管协议继续，没有自动重发任务的路径。

生产必须提供 `cleanup(job, worker_identity)`，由 proof 的 `cleanup_callable` 绑定到同一个 `worker_module` 源文件。外层超时或异常退出时，先调用该回调按本 Case 的 process-start / PGID / proc 指纹证据清理其 Agent 组，再结束已核实身份的 worker 自己的组。cleanup 不能终止共享 scheduler 或另一例。它的 JSON 结果原样存入调度审计；未明状态不猜，也不还槽。中央默认不会把 worker PGID 当成 Agent PGID。

worker 先自行落盘标准 terminal result，再发送 IPC 并继续活着等待父进程的 finish ACK，不再执行 Case 代码。父进程在短 native 事务核对 stage closed、全部请求已结算并关闭 claim 后才 ACK 退出。这样另一个槽不会在“worker 已退出、claim 还未收尾”的间隙误判为失联 owner。父进程意外退出则 worker 保留真实 terminal 后退出，原 claim 和资金仍保留待明确恢复。新父不能因为 PID 死就重发，只能依据原权威检查的真实终态收尾。

普通 worker 异常另存 append-only、按内容 hash 命名的 error sidecar，绑定 task/request/claim 和源码 ref，保留完整 `traceback.format_exc()`。不序列化 job、局部变量或环境；IPC 与调度 outcome 保留已核验 error ref。侧录失败仍为 unknown。共享等待继续使用原结构诊断流程。

共享账户等待以原 native epoch 为权威，中央保存 hash-bound journal 和 Case/task/request 上下文。每次 `start` 即使还没有本地 journal，也在任何计划 / round / intent 写入前读取 native wait。`refresh_account_projection()` 只读原 snapshot：只有本地 gate 已通过精确 ref 绑定 native account epoch、明确 native fresh resume、账号/model/epoch 和 scheduler 一致，才投影清除它；预算耗尽、STOP、未知、未绑定本地新暂停或更高 epoch 都不能借账户 ready 清除。中央不发余额 GET，也不调用 native resume。已在运行的另一例仍可按原结算规则完成；不会因一例失败而取消另一例或释放其资金。

## Runner 并行预算门

`ParallelAdmission(config, authorization, period)` 读取 `authorization.parallel_admission`。proof 必须使用 `buildbench-runner-parallel-admission-v1`、`two_case_same_native_authority`、`max_slots=2` 和显式人工授权。它绑定原 authority/period/lock/successor/native authorization、原 cap amendment 引用、`effective_combined_cap_cny='200'`、model、Agent SHA、完整 `collection` / `freeze_set`、scheduler/gateway/native writer 源码、授权证据和审查证据。

`IncrementalRequestGate(..., parallel_admission=policy)` 只接受真实的上述实例，并复核 config digest 及授权 ref。gateway transaction 提供 `parallel_claim` 标准文件引用。`policy.check_snapshot(snapshot, stage_request, claim_ref)` 核对 native 登记、claim 内容及文件哈希、槽/Case/task/request 唯一性、实际 worker/scheduler 启动身份和全部 intent 分类。

各 Case 的材料根保持冻结。只有 proof.freeze_set 逐项等于 collection.partitions.freeze 的精确 `freeze.json` 元数据引用，才可使用其已授权 parent 目录单独读取及重核。该 allowance 不授权其他分区的 input、源码或普通 evidence；未列出的 freeze 和外部 review 仍拒绝。中央的控制路径范围不能写回 worker 的冻结 `config.allowed_roots`。

原 `halted`、所有 held 金额及未知隔离回执保持原事实。只有 native 的 `parallel_dispatch_allowed=true`、空阻塞原因，以及独立重算一致的合法活跃请求集合，才能豁免另一槽的 `reserved/sending`。同 stage 的未完成请求依旧阻塞。unowned、unknown、STOP、无效来源或死进程均不能借并行分支放行。

并行 gateway 必须在进入短事务前完成只读余额观测。事务内从原账本重新读取全部承诺、检查 cap 与现金、原子预留、落盘 sending marker；随后退出事务，才执行 `send_once()`。结算或 unknown 记录仍进入原 native 短事务。串行默认分支保留原有协议。历史隔离 source lineage 由根代理的独立修复保留，不能用新 runtime 源码覆盖历史注册身份。

## 免费验证

目标测试覆盖真实两个 spawned worker 同时等待、第三例不进入、跨进程原 dispatcher 锁互斥、重复 Case 与未知重启只观察、外层超时与 Agent 时限分离且只伤本例、共享等待保留名单、未知和 close 拒绝不还槽、source/claim/freeze/model/cap 错配拒绝、other inflight 放行但同 stage 仍挡、模型 transport 在事务外，以及串行兼容。

全部 worker、余额和模型 transport 都是临时 fixture。Linux 生命周期测试实际执行父进程 `os._exit`、孤儿 worker 继续运行、`/proc` 指纹验证与接管后继续队列；没有真实模型或生产账本。native 原文件锁的现金竞争及 gateway 模型等待期间锁可用的跨组件测试仍须在集成版本完成后运行。这里不宣称并行已可生产使用。

## 生产接线与隔离

`central_production.operate(run, action='preflight')` 只校验原固定 200 例、81/119 冻结分区、来源和授权。`action='run'` 必须由外部 hash-bound 入口明确调用；没有默认运行、自动上传、自动 R2 或本地构建。原配置的 `max_rounds=3` 保留，中央仅允许没有任何 round / intent 的首个 R1；不会把冻结上限改成 1。

生产 worker 的实际 Agent 执行限时固定 1200 秒。`ParallelHostedExecutor` 使用独立进程组、Linux 启动指纹和未回收的 leader 身份锚点，仅清理本例子进程；无法核实则保留 unknown。双 worker 不等于双 Agent：正式重叠证据须同时核实两份真实 process-start、当前 PID 指纹和非 zombie 状态。

原 spirv 隔离回执原样保留。新增隔离目标必须逐项匹配单独 source proof 的 `explicit_unknown_isolation_targets`，包括 Case、task、intent、freeze、request 五个身份。`isolate_runner_unknown(..., parallel_authorization=ref)` 仅提供受验证的 source lineage 和短管理事务上下文，不登记 scheduler、claim 或允许模型请求。隔离仍核全阶段闭合、原始进程终态及 before-state CAS，保留 unknown 的全额费用。新旧 writer 只能按精确来源链读取历史回执，不能混配 gateway。

`drain_only` 是受限的原权威 lease，仅允许已有请求结算、取消未发送预留、标记 unknown、关闭可信终态 claim。它保留 STOP 和 worker / scheduler 身份检查；不能 reserve、mark-sending、claim、注册 owner、增额或新增隔离。实际假 HTTP 组合测试覆盖 POST 期间出现 STOP：成功响应结算一次，失败响应保留全额 unknown，后续新请求拒绝。

账户 GET 暂态失败由原 native epoch 和 due-time 控制，中央保持存活并读取独立诊断，不消耗下一个 Case 的轮次。未知、证据不明、身份错误或非暂态账户错误均保留现场。当前没有对新并行 claim 内未知费用自动腾槽的协议；出现时暂停新派发、收取另一例已有结果并等待明确对账，不能用超时自动释放。

免费命令（在本 checkout 执行，测试账本、传输和进程均隔离）：

```powershell
python -B -m unittest tools.tests.test_parallel_composition tools.evident_eval.tests.test_parallel_hosted_executor tools.evident_eval.tests.test_production_parallel_worker tools.evident_eval.tests.test_central_production -q
```

Linux 指纹和进程组测试须在 Linux 原 Python 运行；Windows 上相应项目明确跳过。生产实验状态、运行时源码绑定、隔离及实际重叠证据由版本化外部 handoff 发布，不改旧冻结目录代码。Qt 已执行后的 preflight400 和三个部分准备记录不适用本模块的新派发入口，保留待查。

## 已领取但零派发的恢复

首次两槽接线曾因 1 秒 native 锁等待耗尽而退出。两 worker 仅有原始 intent 和准入错误，没有准备、Agent 进程、native stage 或模型请求。旧终态恢复接口需要真实 stage closed，不能为零派发任务伪造该证据。

`recover_parallel_sources(ref)` 只在显式 reconcile lease、原全局锁和三个 writer 锁内执行。审批绑定 old/new source proof、before-state SHA、旧新 scheduler 指纹、两份原 claim、Case state、intent 和 worker 错误。它重新核实旧进程及组已结束、任务只有 intent、没有任何准备或模型意图；目前仅支持已验证的锁忙和 `parallel_native_dispatch_blocked` 两种准入错误。

成功后完整保留旧登记、claim、错误及 before-state，写正式 source-recovery receipt。旧任务归入 `retired_unstarted`，原 Case、R1 和 intent 不改，不重新派发，也不变更费用或释放 unknown。其他 Case 可继续。receipt 历史前缀、当前 source 授权和末尾 anchor 必须一致，退休 Case 仍参与去重。这两例后续接续需要独立协议，不能把退休记录当已执行或已修复。

审批按内容 hash 保存，入口指针原子更新。审批已落盘但尚未 native commit 时，新父生成自己的新审批，旧审批不覆盖。native commit 后本地镜像中断时，新父取回原正式 receipt，只读幂等，不把旧审批的 scheduler 改成自己。镜像、正式 receipt 和 native source history 均核验。

已验证 immutable source refs / 派生 policy 仅在单次原生 lease 内缓存。文件及祖先身份变化会失效；退出 lease 清空。账本、账户、claim、进程活性和 STOP 每次重新读取。网关及中央对明确锁忙使用最多 30 秒的单调时钟等待，仍计入原 Agent 时限；其他错误不重试，不重发模型 POST。竞争诊断在释放锁后保存。
