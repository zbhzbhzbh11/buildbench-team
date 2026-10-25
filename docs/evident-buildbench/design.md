# 独立 EvidenT 比赛适配

原始实现为起点，保留分析、全文编辑、验证反馈、下一轮的唯一循环。四类证据是 feedback、history、findings、knowledge。原始 MCP/SDK/Drain/pandas/sklearn 由进程内标准库适配替代，减少比赛依赖；日志提炼保留原文行号可回读。参考知识首版允许无命中，历史修复库关闭。

原始代码多工具响应重复追加 assistant；改为一次 assistant + 各自工具回执。修改工具原写入即成功但不记录 history；改为 hash 守卫、原子全文替换、重读回执，成功后更新 history 并失效缓存。构建结果原为关键词推断；改为候选 hash 绑定、结构化状态和产物证据。重复读取不按参数拒绝，仅用有界无进展提示和合法结束控制。

agents/evident-buildbench 是独立可交付 Agent；tools/evident_eval 是宿主，仅准备、构建执行、打包、汇总，不诊断、不编写补丁。formal 与 development 模式复用一个 controller；没有新构建证据时保留 unverified。开发最多3轮完整构建、每轮30工具轮为原始参数起点，冒烟后冻结。只支持全文更新；不隐式增加局部编辑。
