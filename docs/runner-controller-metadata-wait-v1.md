# 中央控制层的原生锁等待

本文件对应独立的 `resilient_controller.py`。它由 hash-bound 外层入口显式 compile，继续导入已经冻结的 a12 Runner 包。不能将它写入或替换正在运行的冻结目录。原 Native、Gateway、Central、worker、parallel proof、Agent ZIP 和模型配置均不变。

Native lease 的单次进入仍按原 30 秒上限执行。只有完全相同的原生异常类型及两种明确锁忙消息，才保存等待事件并退避后重新进入 lease。此时父进程保留同一个 owner、coordinator 和 children。已 yield 的事务体不重跑，模型 POST、Case、IPC 收取或 claim 关闭均不重发。诊断在未持原生锁时保存。

实际原 Central.collect 的免费夹具覆盖：保存 receipt 并关闭 claim 后，最后一次 snapshot 入锁遇忙；同一栈帧等待成功后继续返回结果。已完成结果、原 sibling 和一次收取语义均保留。

若旧父已异常进入 multiprocessing 退出等待，不能凭 PID 存在认为它仍在调度，也不能凭 traceback 认定 Agent 已结束。必须先核对所有原 Agent 的真实 exit、进程组清理、native stage closed、完整已结算请求和 durable terminal。结束已异常的精确父进程后，还须观察 worker 实际退出，再调用原 `recover_owner` 收取原结果。原任务、claim 和费用记录不删除。

新的外层 run 配置使用原 `parallel_authorization` 和 `runtime_review`，并通过 `coordinator_directory` 指回旧 jobs/results。`controller_source` 另行绑定此文件的 hash 和提交。已完成恢复结果加入新 live 的 completed 投影；不会重新进入原 Case 或增加 Agent 轮次。

免费定向检查：

```powershell
python -B -m unittest tools.evident_eval.tests.test_resilient_controller -q
```
