# 决策证据选择第二阶段交付

默认关闭，仅免费离线验证。代码提交bc3b05a、b5bfcd5；完整SHA及最终交付见handoff.md。旧c990531实现、3a4fb62报告和0.5.9对照保留。

模型上下文变化：普通已读路径不再自动成为重点；可靠活动关联的支持/反对证据在有限份额内轮转，原顺序继续填充近期材料。先放原文，后用剩余空间提供少量缺失定位，不为索引驱逐已选原文。`.2`开启状态不能静默恢复旧`.1`checkpoint。

## 结果及局限

72组同预算中，D相对仅去重C为24改善/48相同/0退，相对上阶段B为8/53/11。原32组B的15/13/4完整保留，E72/72精确复现A。
关键遗漏的精确模型可见定位B25/62、D0/60，是明确代价；完整审计不等于模型见到定位。不能凭测试绿或少数夹具宣称普遍优于C/B或真实修复率提升。
全72组D平均索引10.458字节、独立审计11224.361字节，完整mock请求平均D−C为−56.167字节，但最大仍增加376字节。原配额/总预算没有扩大。

- [原4组原因、修正判断及全部取舍](findings.md)
- [逐夹具五路结果](offline-comparison-v2.md)与[机器结果](offline-comparison-v2.json)
- [仅去重的最小差异](dedup-baseline.diff)
- [测试及失败证据](test-evidence.md)
- [首次有退步的中间结果](interim-v2-rawmix.md)
- [提示词新路径只读核验](prompt-path-audit.md)：实际为agent/src/prompt_templates，三个文本逐字节相同；不计算法收益，不恢复旧位置。
- [禁用配置](experiment-disabled.json)
- [样本、对照与费用提案](real-validation-proposal.md)：首批3例×A/D=6运行，研究模型支出建议上限5元；仍需另行授权。
- [交接](handoff.md)

## 复检

在D:/竞赛/build-bench/tmp/evidence-decision-selection根目录执行：

```powershell
python tools/run_decision_v2_checks.py
python tools/offline_decision_comparison_v2.py
```

前者为mock回归，后者为固定观察序列选择器比较。均不启动真实模型或Case构建。C没有生产模式；不把旧31运行中5个触发投影外推成35/200例收益。

默认开关BB_AGENT_DECISION_EVIDENCE_SELECTION=0。关闭后使用原选择器；配置改变需新输出目录，保留旧审计。也可继续使用冻结0.5.9，不删除任何版本。完成后停止，真实实验另行授权。
