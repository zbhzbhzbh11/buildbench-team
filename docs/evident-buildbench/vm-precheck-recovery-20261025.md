# 真实 R1 后的前置验收恢复

`4ce7dee` 已完成真实宿主模型 HTTP、原共享账本和 VM Agent 接线。Digest R1 原 Agent 退出 0，用时 45.3366 秒；12 次模型请求全部结算，没有新增未知预留。实际响应 `model` 为 `deepseek-flash`。候选只有一项源码修改，自动质量检查 clean，DSC 回放通过。原 Agent、ZIP、Case 源码基线及旧 0 轮报告均未改变。

首次独立验收派发后在 check/build 之前拒绝。只读复现发现，进程清单把执行当前 worker 的 `/usr/bin/sudo -n ... worker.py` 父进程视为竞争任务。原任务只含输入、请求、worker 和拒绝 receipt；Case/output 目录均未创建。另有宿主预置的格式化 request JSON 与来宾紧凑 JSON 字节不同，导致回收拒绝。原失败现场保留，不计作源码失败、构建通过或第二轮。

修复只排除通过完整 argv、PPID 链、进程启动 token 与复读一致性验证的自身 sudo 祖先。其他 worker、相同命令的兄弟 sudo、构建与 QEMU 仍会阻塞。真实 VM 的同形 sudo 只读 probe 已验证空闲，原 12 个停止容器保持。

未来请求从源头统一为紧凑字节。旧任务只接受确切的旧预置格式、相同解析请求和原始 SHA；先保留旧字节和审计，再补取来宾原始请求。其他文件漂移继续拒绝。没有重新执行原任务、Agent、模型或 Case。

前置拒绝使用独立回收接口。原 receipt 的退出码保留 null。只有精确请求/任务身份、原始三文件 SHA、新鲜固定 SSH 探针、VM/Engine 匹配、无竞争进程/容器且 Case/output 不存在，才可记录 `precheck_refused_no_execution` 并关闭宿主 claim。已经开始 check/build 的失败不适用。

修复提交后必须新冻结，不能改 `4ce7dee` 执行记录。继承 manifest 钉住旧配置、轮次账本、原 Agent 请求/结果和前置回收证据；同一个 R1 原结果重新取回新宿主目录，不重跑 Agent。新冻结保留 Digest 已用 1 轮、Core 已用 0 轮，总上限各 3。随后同候选执行第一次真正的 Case check/build。只有可行动的源码失败才允许 R2。旧 workspace 反馈只在冻结 manifest 精确授权的独立 SSH scope 内安装，不放宽新会话目录边界。

官网已重新登录，但当前 Computer Use 因无法可靠确认 URL 停止本轮 UI 操作。尚无官网新任务；本地恢复继续。最终官网状态须单独报告，不能以本地结果代替。

提交前最终显式 16 模块共 168 项全部通过。受保护旧套件共 117 项，116 通过、1 项因 Windows 缺 Debian 源码工具跳过。新增恢复测试曾发现两项手工构造旧 fixture 缺失初始化/返回值拆包问题，已修 fixture 并保留失败日志；不改判历史全量测试的 13 失败、45 错误、17 跳过。
