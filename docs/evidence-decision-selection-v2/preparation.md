# v2 五路同预算离线对照

A：原 1d135d8。B：冻结 c990531 的 context 与 selector。C：原 A 加离线原文去重。D：当前 v2 开启。E：当前关闭。

原 8 个夹具及标注直接从冻结 c990531 脚本加载，不修改。新增夹具在运行前冻结。评分只来自请求里的准确原文字节、范围、日志与事务理由，不使用算法相关性分数。

C 的唯一变化是 include 入口的原文去重。原 source 顺序、日志固定保留、配额、候选理由顺序与原生组保持原样。全文差异保存在 dedup-baseline.diff；C 不是生产模式。

日志身份依据当前 attempt 的 immutable log SHA。配对的 search_log/read_log_window 原生返回可继承该身份；显式 SHA 冲突、无已知 attempt SHA 或任意提示不得继承。只有完全相同的 line/text/truncated 状态才能去重。源码只跳过同路径/版本、准确原文已经完整覆盖的片段；部分重叠不裁剪。

旧32组冻结 B 非计时字段重现：32/32；旧夹具摘要 `6a5e6b2473c4729d20c56f760f10e25eb6bee1275d5af5f8bf86d6b5fd55eb6c`。

检查失败：0。真实模型调用、Agent 运行和构建均为0；修复成功率未测。

history 与 full wire 分开精确统计。full wire 是真实 Provider.prepare 加冻结 SYSTEM 与完整工具 schema，仅在内存构造，未发送；history 预算不能被当成总 wire 配额。

- B_minus_A_frozen8：原文字节改善 15、相同 13、退步 4；wire 增量 -523..892，平均 67.3 字节。
- C_minus_A_all：原文字节改善 1、相同 70、退步 1；wire 增量 -420..0，平均 -20.0 字节。

## 原文与开销

以下总项按夹具×预算重复计数，不代表真实运行频率。审计字节为独立序列化 decision_selection，不含外层事件，不进入请求。

|选择器|平均索引 history 增量|平均审计字节|缺失关键项精确定位|共留组|完整历史理由|重复原文字节|project wall合计ms|
|---|---:|---:|---:|---:|---:|---:|---:|
|A|0.0|0.0|0/97|38|0|750|20.134|
|B|952.4|10261.4|25/62|77|1|0|43.602|
|C|0.0|0.0|0/97|39|0|0|20.656|

## 全部夹具

raw 为完整关键原文项数/总数；Δ为关键原文字节 D−A/B/C；索引为 D 在 history 中的精确增量。

|夹具|预算|A raw|B raw|C raw|D raw|ΔD−A/B/C|D history/wire|D索引|
|---|---:|---:|---:|---:|---:|---:|---:|---:|

## 风险与计量边界

- D 对 A/B/C 的所有原文字节退步均单独列在 JSON summary.regressions。错误当前焦点仍可能造成损失；不以旧假设降权就宣称正确。
- 同预算改善是合成夹具结果，不是修复成功率；也不能推出优于冻结0.5.9。
- 支持/反证共留、同版本原文重复（含原生返回）、准确缺失定位、候选历史理由、raw/index/wire字节均逐项保存在 JSON。ID、摘要和历史理由不算源码权限。
- CPU 单次读数在 Windows 可能量化为0；project 的 wall/CPU字段仅作观测，不作稳定性能结论。

## 复检

```powershell
python tools/offline_decision_comparison_v2.py --repo "D:/竞赛/build-bench/tmp/evidence-decision-selection" --prepare-only
```
