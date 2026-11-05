# 同预算离线原文对照

这是合成证据选择检查。真实修复成功率、0.5.9 对照、Smoke 和参赛资格均未测。

A 直接加载 `1d135d8c6f0187eee3aa26b5caaf28dc9715235b` 中的原始 EvidenceContext 文件；文件 SHA-256：`33cc785948765c66c5b8bdf47314cc0f07314282752e3a280e3d7285cd89431e`。
B-on 使用当前文件并开启选择器；B-off 关闭开关。依赖文件逐项与原提交比较，全部相同。

预标注夹具先于选择器执行冻结。覆盖统计只解析实际请求中的原始源码区间和完整日志行；不使用新策略自己的相关性分数、audit 或证据 ID 作为成功依据。

每个 A/B 使用相同观察、原文、候选理由和 history 预算。history 精确计算使用原有缩进 JSON 契约；完整 wire 使用真实 Provider.prepare、当前 direct SYSTEM、全部真实工具 schema 和固定 512 输出上限，仅在内存构造。它没有发送，也没有启动 controller。

history 预算不等于完整请求预算：完整 wire 还包含 system、model、tools 等固定字段，并使用紧凑 JSON。表内两者分别显示；本报告不声称二者相同，也未执行 controller 的最终整请求预算规划。

## 汇总

- 8 个预标注夹具，32 组同预算 A/B 比较。
- B-on 按关键原文字节覆盖：改善 15，相同 13，退步 4。这是夹具计数，不是修复成功率。
- B-off 与原 A 的完整 history/visible 字节一致：32/32。
- 完成原生配对、history 预算、原文版本及编辑权限检查：0 项失败。
- 完整 mock Provider 请求增量 B−A：最小 -523，最大 892 字节；平均 67.3 字节。

- B-on 的 decision 索引在 history 内的精确增量：0..1401 字节，平均 763.6。它已占用相同 history 配额。
- 独立序列化每次 decision_selection 审计：5557..41433 字节，平均 10471.4；32 次共 335084 字节。审计不放入模型请求；完整事件外壳不计入这个值。
- project 的 process_time CPU 读数合计：A 15.625 ms、B-on 15.625 ms。Windows 单次读数可能量化为 0；零值不表示没有 CPU 消耗，不能据此声称稳定速度。
- 补充 perf_counter 高精度 wall 计时（仅 project，不含导入、观察、评估器和 Provider.prepare）：A 合计 10.994 ms、B-on 合计 20.267 ms；平均 B−A 0.290 ms/次。单次测量可能受调度影响。

- 缺失/部分关键原文中，带精确省略 locator 的项：A 0/47，B-on 17/34。分母按每个夹具×预算重复计数；通用省略数量不算精确定位。

## 逐项结果

覆盖列为完整关键原文项数/总数；部分区间仍计入 JSON 的精确字节覆盖。Δraw 为 B−A 的关键原文字节。理由列仅统计原样保留的历史修改理由。

|夹具|history 预算|A history/wire|B history/wire|A→B 原文项|Δraw|共留组 A→B|重复原文字节 A→B|理由 A→B|
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
|recent_pressure|2048|1922/29987|1966/30031|0→1/3|+74|0→0|0→0|0→0|
|recent_pressure|4500|4419/32484|4220/32285|2→3/3|+224|0→2|0→0|0→0|
|recent_pressure|6500|6446/34511|6374/34439|1→3/3|+298|0→2|0→0|0→0|
|recent_pressure|10000|9770/37835|9247/37312|1→3/3|+427|0→2|0→0|0→0|
|shared_contradictory_hypotheses|2048|1922/29987|1966/30031|0→1/3|+74|0→0|0→0|0→0|
|shared_contradictory_hypotheses|4500|4419/32484|4220/32285|2→3/3|+224|0→2|0→0|0→0|
|shared_contradictory_hypotheses|6500|6446/34511|6374/34439|1→3/3|+298|0→2|0→0|0→0|
|shared_contradictory_hypotheses|10000|9770/37835|9247/37312|1→3/3|+427|0→2|0→0|0→0|
|no_hypotheses|2048|1922/29987|1922/29987|0→0/3|+0|0→0|0→0|0→0|
|no_hypotheses|4500|4419/32484|4419/32484|2→2/3|+0|0→0|0→0|0→0|
|no_hypotheses|6500|6446/34511|6446/34511|1→1/3|+0|0→0|0→0|0→0|
|no_hypotheses|10000|9770/37835|9770/37835|1→1/3|+0|0→0|0→0|0→0|
|wrong_irrelevant_hypothesis|2048|1967/30032|1967/30032|3→3/3|+0|2→2|0→0|0→0|
|wrong_irrelevant_hypothesis|4500|4347/32412|4471/32536|2→1/3|-224|1→0|0→0|0→0|
|wrong_irrelevant_hypothesis|6500|6418/34483|6292/34357|2→2/3|-150|1→0|0→0|0→0|
|wrong_irrelevant_hypothesis|10000|9846/37911|9867/37932|3→1/3|-427|2→0|0→0|0→0|
|oversized_unicode_and_groups|2048|2003/30068|2003/30068|1→1/3|+0|0→0|0→0|0→0|
|oversized_unicode_and_groups|4500|4405/32416|4322/32387|1→2/3|+710|0→0|0→0|0→0|
|oversized_unicode_and_groups|6500|5324/33335|6216/34227|2→2/3|+948|0→0|40→0|0→0|
|oversized_unicode_and_groups|10000|9391/37402|9946/37957|2→2/3|+1458|0→0|40→0|0→0|
|native_duplicate_raw|2048|2020/30085|1966/30031|1→1/3|+0|0→0|0→0|0→0|
|native_duplicate_raw|4500|4278/32289|4253/32318|2→3/3|+203|0→2|0→0|0→0|
|native_duplicate_raw|6500|6441/34452|5985/33996|2→3/3|+74|1→2|224→0|0→0|
|native_duplicate_raw|10000|6568/34579|6965/34976|3→3/3|+0|2→2|224→0|0→0|
|stale_hidden_and_truncated|2048|1999/30064|1944/30009|0→0/3|+0|0→0|0→0|0→0|
|stale_hidden_and_truncated|4500|4456/32467|4392/32457|1→1/3|+10|0→0|0→0|0→0|
|stale_hidden_and_truncated|6500|5130/33141|5961/33972|2→2/3|+0|0→0|0→0|0→0|
|stale_hidden_and_truncated|10000|5130/33141|5961/33972|2→2/3|+0|0→0|0→0|0→0|
|candidate_historical_reasons|2048|2014/30079|1968/30033|1→0/3|-203|0→0|0→0|0→0|
|candidate_historical_reasons|4500|4226/32291|4310/32375|1→3/3|+427|0→2|0→0|0→0|
|candidate_historical_reasons|6500|6444/34509|6329/34394|3→3/3|+0|2→2|0→0|0→0|
|candidate_historical_reasons|10000|7276/35341|8057/36122|3→3/3|+0|2→2|0→0|0→1|

## 退步与限制

- 错误或无关假设仍可能得到优先位置。supported 是模型判断；反证没有被刻意降权，但索引和无关原文会挤掉真正关键的近期证据。退步必须保留，不能据合成目标夹具宣称普遍更好。
- 很小的预算、长路径和超大组可能只保留部分内容，或因为索引放不下而回退。完整支持/反对组不是新门禁。超大原生调用和返回会整体省略；其余小项可以继续填充。
- 无假设时 B-on 应与 A 原样一致。共享引用是否去重由实际原文统计；原生返回也计入重复字节。
- 历史源码可能存在于保留的原生返回里。只有本次请求中原文版本匹配的当前源码，才进入内存编辑权限；过期源码、locator、ID 和历史理由不授予权限。
- 截断日志不算完整日志。曾隐藏但仍在已观察缓存内的原文，仅在这次请求实际重现后才重新获得可见性。
- omission 分别记录通用计数与缺失关键原文的精确 locator 标记；没有 locator 时不把通用计数冒充可重取定位。
- 原文重复采用同一路径/版本/字符偏移或同一完整日志行计算 UTF-8 字节；不统计 JSON 转义、schema、自然语言含义上的重复。候选理由单独统计，不能授权源码编辑。
- 夹具并非真实 attempt。没有验证模型是否使用证据、真实修复结果、Hosted 完整接口行为或收费预算；这些均不能由本表推出。

## 复检

```powershell
python tools/offline_decision_comparison.py --repo "D:/竞赛/build-bench/tmp/evidence-decision-selection" --output-json "D:/竞赛/build-bench/tmp/evidence-decision-selection/docs/evidence-decision-selection/offline-comparison.json" --output-md "D:/竞赛/build-bench/tmp/evidence-decision-selection/docs/evidence-decision-selection/offline-comparison.md" --budgets 2048 4500 6500 10000
```

脚本只允许读取固定 SHA 的 git show；audit hook 禁止所有 sockets、URL 请求和其他子进程。所有输出都限定 D 盘；无第三方依赖。JSON 保存预标注 manifest、摘要、每项覆盖、退步、缺失标记与权限检查。
