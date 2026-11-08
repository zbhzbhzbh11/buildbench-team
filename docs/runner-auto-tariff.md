# 固定200例的谷值票维护与输入接续

本功能只管理既有独立R1实验的运行入口。Agent、模型、ZIP、原config/freeze、Native75、200元共享期和原锁不变。它不上传官网，不扩大Agent轮数，也不重放已付阶段。

`tools/old_route_tariff_maintenance.py`保存单一维护owner、报价历史、元数据准备和启动意图。`tools/old_route_tariff_adapter.py maintain`采用原调度的PID/start_ticks/boot_id。原调度仍活跃时只观察和提前免费核价；只有全部原进程、claims、费用请求和锁闭合后，才封存后继入口并启动一个既有调度。启动意图不明时只对账，不重复启动。

报价来自官方公开页面。过期和真实峰值分别处理。网络失败退避等待；不支持的新价格保留证据并等待，不给Native75重定价，也不修改在途请求使用的原票。峰值时不创建新付费请求。当前原生费率只支持每百万缓存命中0.02元、未命中1元、输出4元。

后继计划采用`buildbench-old-route-maintenance-successor-plan-v1`，绑定生命周期授权、初始入口、固定实验身份、完整运行库和审查证据。每次交接保存绝对路径、字节数和SHA256。不要对运行中的冻结目录替换文件。

可选`preparation_overlay`只安装到新加载的原生准备实例。它校验DSC签名附件关系，允许原tar中的合法重复目录并保存元数据顺序；路径穿越、冲突文件、非法链接和候选身份保护继续生效。归档复用已提交的`old_route_sourcepack.py`，保留源码类型、权限和链接。

`prepared_input_recoveries`与`input_recovery_module`绑定`buildbench-old-route-prepared-input-recoveries-v1`。逐例证明原执行没有Agent和Native请求，保留旧错误和完整Native快照，分配新恢复目录。已有付费、未知身份、半成品或Agent意图不能借此重跑；合法在途兄弟只读观察。准备失败尚无task/request字段时按原形保存，不伪造身份，也不阻塞其他合法Case。

免费检查使用隔离模拟、临时账本和惯性子进程。维护CLI的`--once`仍可能在准入条件满足时派发真实调度，不能作为免费预检命令。免费预检请运行发布交接中绑定的测试入口。Linux源码解包验证不等于真实Agent修复或完整Case构建成功。

正式启动参数必须由已发布的launch、授权和successor-plan引用生成。维护owner也需要保留真实进程与原锁证据；仅提交代码或发布计划不表示自动接续已经启用。
