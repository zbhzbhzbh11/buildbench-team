# 独立审阅及边界说明

审阅基线为1d135d8c6f0187eee3aa26b5caaf28dc9715235b。开发审阅使用独立上下文；没有把多Agent机制加入修复Agent。

## 已修正的审阅发现

1. P1：真实read_file/read_lines回执可不含end_offset。原生工具组进入投影时，新范围审计曾因此KeyError。先用真实SourceTools回执复现4个有/无假设场景，再仅在新策略内部规范为offset+len(content)。保留模型所见原生调用与返回原样、完整。
2. P2：历史原文仍可能存在于基线已保留的原生组中。新增审计曾把“不能作为当前证据”混写成“原文没出现”。先复现，再区分raw_visibility与visibility。前者记录原文，后者记录当前证据资格；historical标记与既有权限检查共同保留。历史原文出现不授权编辑。
3. P2：开发CLI曾漏传新配置。先运行完全mock的CLI启动测试得到RED。启用时只增加decision_evidence_selection=True；关闭时保持既有run_options字典，避免改变旧开发会话身份。

独立边界检查另发现原生日志重复及旧理由优先顺序问题。修正后，原生组中的完整相同日志不再重复添加；历史理由按最高关注层的假设和路径在原配额内排序。

## 边界与已知限制

- 没有假设或没有可用原文引用时使用原逻辑。索引放不下时也回退。启用后的checkpoint绑定开关、策略版本、context_bytes；旧配置不静默升级。
- 关注规则确定：当前问题已有引用/继承焦点关系优先，其次与已观察路径或已修改路径重叠，其余按现存假设稳定顺序。支持和反对逐项轮转，再按原片段轮转。supported不加可信度分。
- 关联分为explicit_reference、inherited_focus、path_overlap、controller_rule_stable_order。关联和可见性均不证明解释正确，也不证明模型使用了证据。
- 最多8条定位索引进入模型请求；完整关联、缺口、原文选择/省略身份及重建尝试留审计。大证据可只保留部分，未将证据组完整性变成编辑/finish门禁。
- 原分析配额30%且最多8192字节、候选配额20%且最多4096字节、日志固定保留和精确嵌套JSON检查沿用基线。索引计入原预算，未增加上下文、轮数、时限、Token或金额预算。
- 当前焦点可能本来就是错的。离线对照有退步；默认关闭有实际必要。无假设场景不改善，超大原文无法完整保留。索引可能挤占小预算下的原文。
- 本次未重新实现分页、事务理由、知识审计、编辑保护、构建流程、Provider或评分。版本号沿用基线。

## 需求与验证对应

|要求|验证|
|---|---|
|早期关键证据、支持和反对共同机会|test_decision_evidence_selection压力测试及独立recent_pressure夹具|
|多假设共享去重、错误假设反证|shared_evidence测试、shared_contradictory_hypotheses与wrong_irrelevant_hypothesis|
|无假设和关闭原行为|精确A/B-off对照32组、无假设与真实原生回执回退|
|stale/hidden/截断/历史、编辑后旧权限|边界测试使用真实SourceTools；独立stale_hidden_and_truncated|
|预算、长路径、多字节、转义|1200至32000字节范围检查及独立4档同预算比较|
|超大组、省略线索、剩余容量利用|large_support测试、oversized_unicode_and_groups及定位覆盖统计|
|原生配对|完整组测试、真实源码回执及controller mock请求逐项核对|
|hosted/local边界、配置|配置与controller脚本测试；开发CLI完全mock启动|
|恢复确定性、不重复编辑|export/restore精确投影、checkpoint恢复及配置变更拒绝|

真实修复成功率未测；不据此宣称优于0.5.9或取得Smoke/参赛资格。
