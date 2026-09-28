# 五项修复实现状态

本文件描述 next-development；继承的 implementation-status.md、existing-environment-validation.md 和 validation-evidence 是 0.4.3 的历史记录，不能当成本次新验收。

| 工作包 | 新实现 | 核查方式 |
|---|---|---|
| 真正失败与基线 | failure_signature.py、log_analyzer.py；同根因对象匹配，包装错误不能单独授权 | A01–A05 真实旧日志/负例 |
| 权限/哈希契约 | policy_guard.py 分类共用，prompts.py 与 read_file 同源说明 | A06–A09 策略/原 seq 证据 |
| 证据与分析记忆 | evidence.py、analysis_memory.py、context_builder.py，实际请求快照、知识命中和遗漏标识 | A10–A12、A19–A21 |
| 无候选补证继续 | diagnostic_contract.py、repair_controller.py、iteration_controller.py，独立周期/候选计数、只读补证、去重复和共享预算 | A13–A18 模拟流转 |
| 工具/协议/终态 | 分页、JSON 错误类别、read_tool_error、安全 checkpoint 和 active 生命周期 | A22–A24；原回归套件 |
| 冻结完整性 | baseline-manifest.json；旧实现、旧 ZIP、旧证据和原测试哈希 | A25 |

源码验证后才能复用历史 source/log 片段；源码/日志/环境变化后，分析标为 historical_needs_recheck。构建失败只记录实际观测，不声称每个局部修改或假设都已被否定。

新输出包括 rounds/<decision_cycle>/input-state.json、workspace/output/run-*/request-NNN.json、diagnosis.json；候选与实际构建分别按 candidate_round 编号。请求快照是“已准备的请求”，真正传输/返回另有事件，不能由快照存在推断调用成功。

完成门槛：Python 3.11.9 下原冻结 115 项测试、新版原 115 项测试和新增 25 项验收均通过；现有十例原始输入、镜像和模型配置预检通过。结果保存在工作区 文档/五项修复验收/结果-python311/ 和环境预检-final/。工作区代码与新 WSL 原生快照的实现哈希一致。

尚未完成：新版十例付费真实回归、ABI/功能人工复核、新正式版本号、提交 ZIP、bb ready。无修复率提升结论。

已知边界：失败签名/ignored 识别仍是有界启发式；上下文不足时允许合法补证但不保证模型一定产出安全补丁；长物理行仍只显示前 4096 字节并明确标记，本期没有新增长行字节续读工具。关键内容超限会显式缺失，不能假装完整。默认 3 周期包括补证周期，因此可能少于 3 次候选构建。
