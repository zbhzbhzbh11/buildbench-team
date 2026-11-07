# 同账户准入等待

`SharedAdmission` 保存共享准入状态。只有明确的同账户诊断进入该流程。余额与模型元数据GET由网关最多重试3次。认证失败、身份不匹配、真实余额不足及格式错误不作为暂态重试。

暂态查询耗尽后停止遍历名单。没有开始的Case不新增轮次或失败记录。共享等待按60、120、300秒退避，并尊重更长的服务端Retry-After。状态和每次等待事件原子保存，重启后继续遵守下一次查询时间。恢复仍使用真实余额、原预算权威、全部费用预留、谷值和费率门禁。

`journal.guard(runtime)` 包装原运行时。`SharedAdmissionPause` 必须穿过任务层交给唯一调度处理，不能改写成未知模型执行。准备后、首次派发前的暂停保留原task、request、R1和工作区。冻结输入、源码、模型或执行版本不匹配时拒绝恢复。

`RecoverPreparedUnstarted` 只恢复有完整准备证据且尚未派发的原R1。恢复先对账进程意向、原生stage和全部模型意向。任意已派发或不明状态只观察，不重发。旧阻塞回执及共享等待回执原样保存。恢复成功仍走正常候选归档与结果导出，不增加轮次。

网关替换通过独立的 `buildbench-gateway-connectivity-repair-v1` 引用绑定旧网关、新源码、Agent、模型、freeze、预算和原生writer。原200元增额凭据、账本身份和旧STOP不改。此凭据仅允许只读账户连接性修复，不授权并行、模型变更或新的费用上限。

使用仓库隔离测试可免费检查核心行为：

```powershell
python -B -m unittest tools.evident_eval.tests.test_shared_admission tools.evident_eval.tests.test_hosted_prepared_recovery tools.evident_eval.tests.test_hosted_gateway_recovery -v
```

生产入口使用另行发布且带SHA256的operator、runtime review与授权引用。测试通过本身不启动模型。固定200例的真实启动、候选和官网结果分别记录。
