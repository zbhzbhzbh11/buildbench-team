# 历史轨迹只读审计

日期：2026-11-05。开发代码定位始终使用 `1d135d8c6f0187eee3aa26b5caaf28dc9715235b`，不以当前工作树修改后的行号代替基线。

本审计只读取本地文件和历史归档。没有请求模型，没有访问网络，没有启动修复 Agent、构建、官网操作或 Smoke。只新增本报告及同目录 `history-audit.json`。没有改写旧轨迹、费用账本、STOP、生产 ZIP 或进度文档。

## 结论及证据强度

现有历史材料足以确认：发生投影后，一些先前观察过的原始日志不再进入请求，随后工具再次返回相同原文；至少一例也出现早期源码被省略。材料不足以确认这些省略导致了修复失败，不能证明本次新策略提升真实修复成功率。

这批真实历史轨迹来自一个 0.5.9 历史冻结包，不能当作本轮 `1d135d8` 的真实运行。该包没有本轮基线中的新假设账本记录。因此，“有反对证据 ID、但原文被省略，继而错误编辑”的完整真实因果链仍未确认。支持、反对、修改理由联合保留的验证应使用预先标注的离线夹具。

## 材料身份与抽样范围

使用的完整归档为：

`D:/竞赛/build-bench/测试结果/generic059-pre-evidence-controller-baseline-20261103/execution/checkpoints/runtime-all35-candidates-complete-v1.tar.gz`

- 大小：107,848,635 bytes。
- SHA256：`c3f791d3d0657375ec6f73b784ff9e8073ec2e88f9e22d2973f6d0e3c9626513`。
- 只读流式读取 tar 成员，没有解压回旧目录。
- 归档内身份文件：`buildbench-generic059-experiment-20261103/freeze.json`。
- 身份文件声明 `source_commit=b18d5a2634ee6c07fefea9a10da7042fee25986c`、`dirty_source_included=true`。
- 历史 Agent ZIP SHA256：`14063ef0e4742cda0ce7eac83f03ebb65171f8e8bb290008094a3cda4826feee`。
- 各运行报告的 `agent_version=0.5.9`，`code_commit=unknown`。

所以本报告称其为“0.5.9 历史冻结包”，没有据版本号认定它等于干净提交 `37c306b11f87071e0bafb63a1b6ec446865cbdb9`。后者仍是后续真实实验的冻结对照，本轮没有重跑。

先使用 `rg --files` 定位工作区内历史文件，再检查近期实验的本地归档。没有把重复下载、快照副本或旧版本的 `trajectory.json` 混合累计。`generic060-directional-knowledge-pilot-20261104/results.json` 明确写着 synthetic Hosted responses 和 `network_requests=0`，故没有作为真实运行加入分母。

归档有 31 份完整 `runtime-state/run-report.json` 及对应 `events.jsonl`。本报告观察的是这 31 个独立 case/task 运行，不是全部 35 个所选 case。独立 attempt 定义为唯一 case/task 的运行；JSON 中的 `request.attempt` 是这个运行内的请求序号，二者不同。

## 重建次数的三个口径

| 口径 | 数量 | 解释 |
| --- | ---: | --- |
| 完整独立运行 | 31 | 逐份解析报告和事件文件 |
| 请求记录 | 363 | 其中 358 条标为 sent |
| 发生上下文投影的独立运行 | 5 | 其余 26 份报告为 rebuilds=0 |
| 报告累计 project 调用 | 59 | 含同一请求按不同容量重试组装；不是 59 次发送 |
| 最终投影请求 preflight | 21 | 原始事件中的 versioned_projection |
| 实际发送的投影请求 | 16 | 与代理原始请求及成功回执交叉核对 |
| 最终未发送的投影请求 | 5 | 每个相关运行最后一条均因 reservation insufficient 未发出 |

代理的 `agent-request.json`、`upstream-response.raw` 分别与 `receipt.json` 中的 SHA256 核对，并要求 `simulation_only=false`、HTTP 200。preflight 与代理请求使用规范化 JSON 结构相等来关联。代理原始 JSON 序列化与 Agent 的 `body_sha256` 字节表示不同，本审计没有把两者说成逐字节相同。16 个 sent 投影请求均找到对应证明；5 个未发送 preflight 没有算入“模型看到”。

| case | project 调用 | 最终投影请求序号 | sent 数 | 最后省略源码片段 / 日志行 |
| --- | ---: | --- | ---: | --- |
| gnome-shell，c7d8316b3552 | 12 | 17–20 | 3 | 0 / 362 |
| mlmmj，67f08081ad07 | 12 | 21–24 | 3 | 0 / 369 |
| kf6-frameworkintegration，6954dad015fc | 14 | 17–21 | 4 | 0 / 216 |
| gcc-9-cross，d6df5b73fd91 | 10 | 11–14 | 3 | 0 / 250 |
| xsimd，d8f9ebb3c889 | 11 | 20–23 | 3 | 4 / 331 |

表中“最后”来自最终未发送请求对应的报告统计，仅表示最后组装结果，不表示模型见过该结果。完整成员路径、事件行号、请求大小、sent 标志及哈希保存在 `history-audit.json`。

## 可核验的先后顺序

以下定位中的事件行号为归档成员 `events.jsonl` 的一基行号。每个成员共同前缀是 `buildbench-generic059-experiment-20261103/cases/`。

### gnome-shell：日志原文省略后重新返回

成员后缀：

`45d1d3a3701f8546/tasks/9e1ce1db0e49cd9813e46ab5f54ded0e/workspace/output/runtime-state/events.jsonl`

请求 1、2 已经读取错误附近日志。请求 17 的投影在事件第 56 行，保留 34 个源码片段，省略 283 个已记录日志行。随后事件第 58 行再次读取从日志 6180 开始的窗口，返回 88 个此前已观察、但请求 17 中不可见的同文日志行。第 59 行的另一个窗口又返回 21 个这种行。

请求 18 的投影是第 60 行。第 62 行再次返回 76 个请求中省略、以前观察过的日志行。请求 19 的投影在第 63 行；第 65、66 行分别再次返回 81、100 个这种行。

这说明“保留摘要或定位、原始日志不在当前请求、随后重取”的时序确实存在。它没有说明模型忘记了什么，也没有证明若保留这些行就会修改成功。此前已有静态编辑拒绝，不能把后续预算耗尽只归因于压缩。

### kf6-frameworkintegration：同一区域多次重取

成员后缀：

`4ec26b25e17d1a4a/tasks/0ec809950f1fc7aa79d5828e0cb1452b/workspace/output/runtime-state/events.jsonl`

请求 1 从 4555 开始读取过日志。请求 17 的投影在第 61 行，保留 4 个源码片段，省略 90 个日志行；第 64 行从 4585 重取，返回 35 个此前观察但该请求没有的同文行。请求 18 投影后，第 67 行从 4560 重取；请求 19 投影后，第 71 行从 4555 重取；请求 20 投影后，第 74 行再次从 4560 重取。这三次分别有 39、35、39 个同文原始行此前已观察、当次请求未包含。

相同区域的重复取证发生在投影之前和之后，不能把所有重复读取都算成投影新产生的负担。

### xsimd：早期 patch 离开请求，但版本更新重读属于合法行为

成员后缀：

`f6db756f271443f1/tasks/f16056c3480b96f529b523bbb90c8274/workspace/output/runtime-state/events.jsonl`

请求 1、2 读取了 `input/debian/patches/fix_arm64_PR1241.patch`，两页合计 4300 个字符，版本为 `cf3fe497…`。请求 19 在事件第 63 行提交对 `input/include/xsimd/arch/xsimd_neon64.hpp` 的编辑。该 header 由 `f4c04592…` 变为 `b22c53bb…`；patch 文件没有出现在修改路径中。

请求 20 的投影在第 64 行，仍保留 patch 的 4300 字符。随后读取了修改后 header 的新版本。请求 21 的投影在第 67 行，已不包含 patch 原文，`omitted_source_ranges=1`；新版本 header 仍在请求中。请求 22 保持这一省略。最后未发送的请求 23 省略片段增至 4。

这里存在重要混杂：整体请求从请求 20 的 78,999 bytes 降为请求 21 的 49,509 bytes，剩余 Token 也同时减少。不能单独归因为“新增近期源码挤走早期 patch”，更不能据此说被省略 patch 就是正确修复的关键证据。

请求 20 对修改后 header 的重读并不重复旧版本观察。旧版本不该继续授予当前编辑资格。请求 22 读取新 header 的更大区间有重叠，但它当时的既有新版本片段仍可见，也不能说是省略迫使重复源码读取。

请求 21、22 的工具回执确实分别重返 25、15 个当次请求省略的同文日志行，位置见事件第 69、74 行。它们支持日志保留动机，不建立修复成败因果关系。

### 全样本中重复日志的保守计数

在这 5 个投影运行中，17 个投影后工具回执返回了“此前观察过、当次发送请求没有、原文相同”的日志内容。排除截断行后，共 769 个行返回次数；按 case、行号、原文去重为 462 个。它们包括 `read_log_window` 和 `search_log`，不是 17 个新的独立 attempt，也不是 769 个不同错误。

这里只匹配原始、未截断同文行。没有把摘要、ID、定位或截断文本当成完整原文。这个数字不代表 769 次可以避免的行为，也不代表每行都对当前决策重要。

## 1d135d8 的真实调用路径与已有能力

以下代码位置均指固定 SHA 的 `git show SHA:agent/src/<file>`。历史 0.5.9 包缺少的功能，没有混入该代码基线描述。

1. `main.py:10,16,39–56` 直接导入并调用 `direct_controller.run`。正式入口不是旧 `controller.py` 或 `repair_controller.py`。hosted 使用 `HostedProvider`、`PlatformLedger` 和 `hosted_delivery.delivery_specs(specs())`；非 hosted 使用普通 `Provider` 和全量 `specs()`。
2. `main.py:47–54`：hosted 为 `direct_delivery=true`、`candidate_review_enabled=false`、`repair_guards_enabled=false`；非 hosted 相反。这不是取消源码权限、测试或路径保护。`hosted_delivery.py:8–26,30–37` 限定 read/edit/finish 等工具，保留可选假设工具，剥离 analysis/inquiry/basis 表单参数，没有新增编辑或 finish 表单门禁。正式模式没有 Agent 内构建、shell 或编译器。
3. `direct_controller.py:361–390` 创建 `InquiryState`、`HypothesisLedger`，把假设 packet 放入初始信息。`hypothesis_ledger.py:48–84` 用当前可见证据校验支持和反对引用，并保存 path、sha256、offset/end_offset 或日志行。`inquiry_state.py:157–169` 拒绝未知、stale、hidden 引用；`197–203` 根据实际可见原文同步可见性。
4. `direct_controller.py:798–815`：上下文已激活、请求超过 context_bytes，或 Token/金额预览出现压力时触发投影。依次尝试 `(1,2)、(.6,1)、(.3,0)` 的预算比例及近期工具组数。每次调用 `project()` 都会增加 rebuilds，因此不能直接把累计值当成发送次数。
5. `evidence_context.py:71–179` 已有确定性分页及配额：分析最多 8192 bytes、可用容量的 30%；候选最多 4096 bytes、可用容量的 20%；知识 packet 最多 6000 bytes 且不超过投影预算四分之一。近期原生调用和返回整组保留；初始日志按错误锚点固定保留，pin 配额为 `min(4096,max(512,limit/4))`。其后按最近观察过的路径逆序放源码，同一路径按最近焦点附近分片优先，最后回填其他日志。存在嵌套 JSON 的精确最终大小检查。
6. `hypothesis_ledger.py:120–141` 的 packet 保存短 claim、支持/反对 ID 和定位元数据。它与原文选择是两套机制：packet 保留一个 ID，并不保证对应原文一定由 `EvidenceContext` 选中。基线 `EvidenceContext.project()` 并未按支持/反对引用选择原文。这是可直接复现的结构性缺口，不是已证明的真实失败原因。
7. `hypothesis_ledger.py:150–177` 已有事务理由、显式 basis 和历史假设快照；路径重叠关联明确标为 `source_overlap_not_causal_proof`。`candidate_projection.py` 已有有限容量下的修改概览及完整 diff 单元选择。本次不能把保存修改理由包装成新能力。
8. `paged_findings.py:36–39,161` 已有跨页分析保留上限及选择；`analysis_cache.py:12–25` 已有按工具、参数和候选版本的缓存与失效。`knowledge_context.py:55–68` 的自动检索是本地诊断提示，不增加模型请求，也不是观察事实。`attempt_context.py:51–82` 检查历史与 source/log 身份绑定；`feedback_comparison.py:46–73` 只比较预测字面量是否在真实日志出现，不自动证明或推翻假设。
9. 投影后 `direct_controller.py:806–813` 会重建源码观察权限、同步 memory、清空旧 observed_versions/source pages、与实际可见日志取交集，再同步 inquiry。`evidence_context.py:196–206` 仅对版本与片段内容都匹配的当前源码恢复权限。历史 ID、摘要、候选 diff 或旧版本都不授予当前编辑资格。
10. `direct_controller.py:466–515` 校验 checkpoint 身份、输入/环境/候选/历史和状态摘要，保存 context、knowledge、hypotheses、analysis_cache 等。`EvidenceContext` schema 为 2，失败要求新输出目录并保留旧审计。新策略开关必须加入兼容身份，不能静默复用不同选择配置的 checkpoint。

对应已有测试包括 `test_058_context.py`、`test_060_hypotheses.py`、`test_060_candidate_projection.py`、`test_060_paged_findings*.py`、`test_060_analysis_cache.py`、`test_059_hosted_recovery.py`、`test_hosted_delivery.py`、`test_inquiry_state.py` 和 `test_attempt_context.py`。本审计没有启动这些测试或真实运行；测试结果由实现与独立离线对照报告给出。

## 未确认事项与下一步

- 未确认 `1d135d8` 真实运行中支持、反对证据原文被省略导致错误编辑；没有把旧版本轨迹作为此结论。
- 未确认大量近期源码在相同预算下独立导致关键依据被挤出；历史请求容量本身发生变化。
- 未确认保留更多早期日志会减少请求数、费用或失败。静态编辑拒绝、Token 预算耗尽、根因判断错误等因素都可能相关。
- 不从“失败发生在投影以后”推出“投影导致失败”。五例最后均预算耗尽，只是报告中的终止事实。
- 本轮合适的证据是：用相同观察序列、相同外部预算及预先标注的关键原文，比较旧选择器与新策略的覆盖、共同保留、显式省略、版本权限及请求大小。无假设和错误假设也必须验证回退。
- 真实修复成功率、对 0.5.9 的优劣、官网验收和参赛资格均保持“未测”。任何真实实验都需另行授权。

机器可读明细：`docs/evidence-decision-selection/history-audit.json`。该文件记录 31 个运行的独立成员身份、5 例全部最终投影、16 次发送的代理证明、17 次重复日志工具回执及逐行列表；不包含完整历史源码或日志拷贝。
