# my-agent-offline-smoke 0.2.2-offline.1

这是从原版 my-agent 0.2.2 完整复制后制作的无模型测试副本，不是替换成官方示例的精简程序。原版目录不变。

## 改动

- 正式入口 src.main 使用 OfflineDemoProvider，不读取模型配置或请求模型。
- 开发和正式模型配置入口都明确拒绝启用；即使设置联网环境变量也不会启用模型。
- 新增 offline_demo.py：仅在 task.json 的 case_id 为 hello、日志包含官方演示失败信息、对应 spec 中存在唯一官方标记时，生成官方示例同样的候选替换。
- 候选仍通过原版 repair_controller、policy_guard、edit_tools：证据检查、整文件哈希、唯一匹配、修改范围、静态检查、事务应用和备份保持启用。
- 保留原版日志分析、Case 加载、证据收集、模型客户端源码及开发工具；模型客户端只用于保留的回环传输单元测试，两个运行入口均不启用它。
- 3 项针对旧在线正式入口的测试明确跳过，增加离线正式入口及失败保护测试。

## 用途与限制

仅用于公开 hello 的协议/冒烟流程验证：包结构、非交互启动、实际源码修改、补丁生成与平台目标构建。固定规则来源于官方 rc.2 example-agent，明确不作为通用修复能力。没有模型调用或推理，不能作为正式 LLM 参赛方案，不用于 Full Evaluation。其他 Case 保持不变并记录 blocked。

不需要模型地址、模型名称、密钥或 .env。入口为 python -m src.main，工作区由 BB_WORKSPACE 指定。修复只写 work/repo/input/buildbench-hello.spec。output/run-*/ 保存诊断、修改预览及备份，output/agent-result.json 保存协议结果。

可在原版 Starter Kit 中执行 ./bb ready --agent /absolute/path/to/my-agent-offline-smoke --json。托管结果以官网实际测试为准。
