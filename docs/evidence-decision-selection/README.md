# 决策证据选择交付入口

本轮完成代码实现与免费离线机制验证。默认关闭，真实修复成功率未测。完成后停止；真实实验另行授权。

## 模型看到什么变化

仅在重建上下文且启用新策略时，优先将现有假设显式引用的错误日志、支持源码、反对源码放回同一请求，并在原候选配额中优先展示相关历史修改理由。
不额外读取源码，不生成摘要，不要求补表，不增加工具或轮次。省略项显示有限定位索引。索引、原文、原生组都计入既有预算。

开关是 `BB_AGENT_DECISION_EVIDENCE_SELECTION`，仅接受 `0/1`，默认 `0`。正式hosted、本地入口及开发CLI均已接通。直接Python接口为run(..., decision_evidence_selection=False)。
策略版本为decision-evidence.1。关闭后32组离线history/visible与原基线完全一致。

## 证据与限制

- [设计和执行计划](design-plan.md)：固定SHA、范围及选择规则。
- [真实运行路径与历史审计](history-audit.md)：31个独立历史attempt，5个发生投影；不把时序当因果。
- [同预算离线对照](offline-comparison.md)及[机器结果](offline-comparison.json)：32组，15改善、13相同、4退步。比较只计预标注原文，不用算法自己的分数作结论。
- [测试与失败证据](test-evidence.md)、[原始最终复检输出](regression-output.txt)、[首次被子进程保护拦截的输出](regression-harness-blocked.txt)。
- [审阅与边界](review-and-boundaries.md)：真实工具回执、历史/当前可见性和开发CLI修正及13项需求映射。
- [禁用实验配置](experiment-disabled.json)：不是可执行的真实评测队列，不含凭据。
- [交接与文件身份](handoff.md)：代码提交、复检命令、回退和后续授权范围。

错误/无关假设会挤占真正有用的近期材料。无假设不改善，小预算可能因索引退步；不能宣称普遍优于旧算法、优于0.5.9或修复成功率提高。
独立索引平均763.625字节，已占用同一history预算；完整mock请求平均增加67.3125字节，范围-523至892字节。独立审计平均10471.375字节/投影，不进入模型请求。详见对照报告的口径。

## 仅mock复检

从独立D盘工作树根目录执行：

```powershell
python tools/run_decision_selection_checks.py
python tools/offline_decision_comparison.py
```

首个脚本禁止网络/DNS及子进程；明确跳过既有依赖子进程和部分Windows/POSIX测试。第二个只允许读取固定SHA的git show，禁止模型调用及其他子进程。两个脚本均使用标准库和D盘文件。
这不是bb ready、Smoke或真实Case验收。

## 回退和下一步

关闭开关即恢复基线请求组装；旧启用checkpoint不允许静默换为关闭配置，需保留旧审计并使用新的运行输出目录。
也可继续使用已冻结0.5.9提交37c306b11f87071e0bafb63a1b6ec446865cbdb9，不删除或覆盖任何版本。
具备进入另行授权小规模真实验证的机制检查材料；默认继续关闭。真实验证需维持同Provider、同预算、同观察/Case及原评分规则，并把4个退步场景纳入关注。本轮没有启动该验证。
