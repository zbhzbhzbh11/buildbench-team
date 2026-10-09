# DeepSeek 上下文、预算与原生工具兼容性验证（2026-10-09）

**本轮新增已验证修复为0。** 0.4.3 已修复合法原生工具调用附带说明文字的兼容问题，新真实冒烟完成 read→edit→finish。固定 cysignals Case 的 A/B 各运行一次：A调用3次、B调用7次，均未形成修复候选，终止于下一请求保守预留不足。优化版可以在多次上下文压缩后继续取证，但尚未到达真实编辑；不能宣称构建成功率提高或总Token下降。

正式 Windows/Linux 回归、官方 `bb check` 和独立 `bb package` 通过。仍为**可打包、未 ready**。首次0.4.2冒烟失败、快照和账本原记录保留，后续由用户明确授权；没有用新结果覆盖旧失败。

## 冻结与执行范围

| 项目 | 实际记录 |
| --- | --- |
| 分支 | `feature/fullfile-evident-success-first`，继续用户指定的已有分支 |
| 集成交付基点 | `40268887b5531df6f94f266888b85f2db9ce9dca` |
| A：原正式0.4.1 | `c9f38acb07f74cd74495b3d0a1d8c64dc037ac04`，纯Agent独立快照 |
| 首次B：0.4.2 | `20b6c94497c8c7c72f9bac1f376364a78fa8b250`，首次冒烟失败后保留 |
| 新B：0.4.3 | `bc0d9a326ef73df7581ff671f811becded196d73`，新冻结受测代码 |
| 方法 | `fullfile-evident-context-budget.1`，正式入口 `python -m src.main` |
| Case | `launchpad-focal-arm64-amd64-cysignals-efa90da21cf9`，aarch64→x86_64，Ubuntu20.04 |
| 模型 | `deepseek-flash`，`https://api.deepseek.com`，Responses/native |
| 参数 | `reasoning.effort=none`，`stream=false`，RAG开启，原有6条原创知识 |
| 每真实运行 | 累计80000 Token、600秒、最多12次HTTP、配置输出上限4096 |
| 共享本轮上限 | 3元估算费用、30次HTTP；smoke累计6、A/B各12 |
| 完整构建 | 最多4次、并发1、每次1800秒以内 |

A/B 从同一可信原树和初始日志开始，使用同模型、参数、RAG和4096上限；B的上下文重建、阶段额度、日志排名和native正文兼容属于本轮变化。B未接收A历史、补丁或构建反馈。顺序为首次smoke失败→用户授权兼容修复→新冻结smoke→A→B。两真实运行各一次，冻结中未改代码。

真实模型运行均使用WSL Python3.12.3；官方Python3.11.9 Linux环境另做完整回归。现有WSL受控DeepSeek配置与专用key文件在进程内加载，不打印key，不写入包或Git。其他Provider仅离线测试。没有reportlab新请求/构建、24/200全量、官方上传、PR、main合并或强推。

新freeze要求旧失败和旧B哈希不变，固定原输入、源码、环境、知识、模型、预算、RAG与A哈希，只允许新B代码变化。每次后续入口要求已有普通累计账本及旧记录前缀一致；缺失或清空账本拒绝继续。新快照、工作树和结果放在独立 `compatibility-*` 路径，不覆盖第一次运行。详见 [freeze.json](deepseek-context-budget-followup-evidence-20261009/freeze.json)。

## 上下文与预算实现

```mermaid
flowchart TB
  I[迁移信息、初始日志、当前源码] --> C[单控制器]
  C --> A[完整审计：原始回执与助手对话]
  C --> E[已观察事实：版本、区间、诊断、候选]
  E --> X[重建本轮模型上下文]
  X --> P[完整请求体，最多三次预检]
  B[持久Ledger与CaseBudget] <--> P
  P --> L[冻结字节并原样发送]
  L --> C
  C --> T[版本化读取和事务编辑]
  T --> E
  C --> K[按知识缺口进行条件检索]
  K --> E
  C --> O[最终树与v0.1 completed]
  O --> V[退出后宿主：重放、源包、目标构建、产物]
```

| 模块 | 改动与保护 |
| --- | --- |
| `context_manager.py` | 完整审计与模型上下文分离；保留真实日志、当前假设、源码哈希/区间/原文、知识条件、候选和编辑回执。源码变化使旧片段和依赖它的诊断失效。 |
| `request_planner.py` | 最多三次本地预检：当前、压缩、进一步压缩并缩减输出。计入SYSTEM、schema、初始输入与完整序列化开销；预检未发送不计HTTP。 |
| `providers.py` | `prepare`冻结UTF-8正文，`complete_prepared`原样发送；允许合法native调用伴随assistant正文，正文只对话/审计，不解析命令、JSON动作或DSML。 |
| `budget.py` | 输入仍按字节加512保守预留，再加输出；已知usage结算，未知、超时、中断和重启保守计费。只撤销明确未发送预留，不修改旧付费记录。 |
| `controller.py` | 一个控制循环，按路径/版本/新增区间判断进展；记录请求、压缩、新证据、usage、剩余预算和准确停止原因。 |
| 既有编辑与事务 | 保持SHA、完整同版本读取覆盖、唯一局部匹配和恢复。摘要或历史覆盖不能代替本轮模型可见原文。非法参数、重复ID、截断、凭据反射继续拒绝。 |
| `tools/` | 宿主负责实验冻结、累计计量和独立验证，不进入正式包。构建上限持久降额为4，重开不能放宽。 |

取证通常分配2048，收尾通常1024，截断纠正在有界次数内增长；阶段范围512～4096，独立配置上限可为512～16000。没有改成bytes/4，也没有引入未验证tokenizer。最新窄源码、最新/诊断引用日志优先保留；省略区间明确要求重读。native调用/输出以完整组裁剪；严格JSON Provider兼容保持。重复大回执缩减，重叠新增读取和编辑后新版本仍合法。

三项上下文审查问题先用RED复现，再修复：旧诊断组失效、新日志压缩可见、窄读取不被旧小文件挤掉。另修正编译宏TRACEBACK误判及通用CLI元数据失败排名，规则无包名或修复答案。完整细节、旧预算诊断与初次包见 [第一次冻结报告](deepseek-context-budget-first-attempt-20261009.md)。

## 原生混合输出兼容验收

第一次0.4.2冒烟用了3次HTTP，前两次合法调用带正文被 `body_text_in_native_mode` 拒绝，最后finish无修改。用户随后明确要求合法调用带文字应允许执行，保留真正协议错误与累计账本。

0.4.3只从独立、已校验的native调用生成动作。Responses assistant message加入对话与完整审计，Chat/native沿用assistant content。正文中的JSON/DSML或“执行命令”不生成额外动作；只有正文、没有native调用仍不能执行工具。新增正/负例覆盖两种native协议，初始RED为8个行为subtest失败，无测试错误；Provider/runtime GREEN为66项通过。

新冻结冒烟3次HTTP，4.079秒，按读取→合法唯一局部编辑→finish完成。磁盘从 `before\n` 变为 `after\n`，候选为 `input/probe.txt`，仍标记unverified，未构建。**新接口工具往返通过**；它只是合成通信测试，不计真实修复。首次失败记录仍占累计3次，smoke累计6/6，无额外重跑。

## 固定真实Case的A/B结果

| 项目 | A：0.4.1 | B：0.4.3 |
| --- | ---: | ---: |
| HTTP | 3 | 7 |
| 执行工具 | 4 | 18 |
| 实际输入/输出Token | 37542 / 312 | 62089 / 1141 |
| 已知累计Token | 37854 | 63230 |
| 停止时剩余Token | 42146 | 16770 |
| 费用估算 | 0.077580元 | 0.133306元 |
| 耗时 | 3.305秒 | 9.556秒 |
| apply_edits调用 / 净修改 | 0 / 空 | 0 / 空 |
| 结果 | 下一请求预留不足 | 三层调整后仍预留不足 |
| 已验证修复 | 否 | 否 |

A首请求仍因旧版正文严格校验被拒绝，之后成功执行list/log读取。原报告代码写 `token_budget_exhausted`，离线重建明确它不是实际消耗8万：剩余42146，下一预检输入60663字节、输出4096、总预留65271；拟发送正文57406字节。报告保留旧代码原值，同时给出实际原因，未修改A账本。

B没有混合输出协议错误，读到故障wrapper、脚本、`debian/rules`、相关测试和日志。第三至第七次请求通过压缩继续发送，例第三轮正文从74766降到27717字节，第六轮从69934降到20320。预检与实际发送字节/哈希一致。

第八轮仅本地预检，没有HTTP：正文由72139压到19827字节，输出由2048降到512，总预留20851，仍大于剩余16770。因此准确终止为 `next_request_reservation_insufficient`，候选无修改。输出减少与压缩不能凭空增加硬预算。

B主要停留在取证：两次列表、三次日志、一次搜索和十二次源码读取；其中多次重读脚本或规则。没有调用 `record_diagnosis` 更新初始假设，也没有检索知识或提出编辑。上下文管理的工程缺陷改善了持续取证，但没有完成真实候选形成；本轮不能称为修复流程成功或总体成功率提高。阶段建议仍为evidence，下一步应使模型更早明确根因、缺失证据和局部编辑条件，不强迫证据不足时造补丁。

由于同时改动了上下文、序列化、阶段输出、日志排名和native正文兼容，单例一次A/B不能拆分各因素的贡献。B执行更多步骤、使用更多实际Token和费用，不能宣称整体效率胜出。详细逐请求与工具摘要见 [rounds.json](deepseek-context-budget-followup-evidence-20261009/rounds.json)，结果见 [outcome.json](deepseek-context-budget-followup-evidence-20261009/outcome.json)。

## 独立原树与候选验证

冻结前核对旧原树证据，因apt依赖未锁定，不能仅凭Case同名复用旧环境结论。新完整原树控制计量一次，97.852秒、退出2、build阶段失败，复现同一 `help2man` 无法取得 `cysignals-CSI --help` 的完整因果错误。只规范化源码根路径和空白，没有用宽泛错误前缀替代故障身份。

原树候选 `d3116caebeeeaed31f898411842ce09fcb0449c06769b834c41e0053771ece59`，输入 `eeb9dd5f5f7e1bc2ca27b59e589110a46a76683672d193ef226f011d61932392`。实际linux/amd64 Ubuntu20.04镜像Id为 `sha256:c664f8f86ed5a386b0a340d981b8f81714e21a8b9c73f658c4bea56aa179d54a`，候选、环境、日志和工具链均有绑定。新冻结复查同一控制，没有另建原树。

A/B均完成可信原树上的干净重放，字节和模式一致，净修改为空，状态 `no_candidate/unverified`。空候选不重打源包、不启动重复原树或候选构建；干净重放通过不写成修复通过。完整目标构建累计**1/4**，新增已验证修复为0。

## 测试、累计费用与交付包

| 环境 | 执行 | 通过 | 跳过 | 失败 |
| --- | ---: | ---: | ---: | ---: |
| 正式Agent Windows | 198 | 194 | 4 | 0 |
| 正式Agent官方Python3.11.9 Linux | 198 | 197 | 1 | 0 |
| 宿主Windows | 31 | 30 | 1 | 0 |
| 宿主Linux | 31 | 31 | 0 | 0 |

跳过原因为Windows POSIX模式/符号链接权限、Linux Windows junction、Windows宿主Linux shell fixture。未把跳过计为通过。正式和宿主最终独立复核均通过，原有预算、版本、事务、native/JSON和重启回归保持。0.4.2同条件脚本工程A/B曾由四步预留阻塞改善为七步合法编辑；该离线结果保留于第一次报告，不冒充0.4.3真实修复。

共享账本累计**16/30次HTTP**：首次失败smoke3、新smoke3、A3、B7。已知输入115089、输出2480，共117569 Token；两真实运行各自未超过80000，未知usage记录为0。估算费用**0.250018/3元**，按核查的高峰非缓存输入2元/百万、输出8元/百万保守计价，忽略缓存或低峰优惠，**不是账单**。[DeepSeek官方价格](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/)。旧3条付费记录前缀未变，没有丢弃失败、清账或隐藏重试。见 [累计模型账本](deepseek-context-budget-followup-evidence-20261009/model-ledger.json) 和 [构建账本](deepseek-context-budget-followup-evidence-20261009/build-meter.json)。

官方rc.3 CLI对新冻结B运行check/package，均退出0。ZIP **113842字节、39文件**，与受测 `bc0d9a3` 的Agent逐文件哈希完全一致；知识、配置样例、许可与资源完整，无宿主依赖、运行缓存或凭据。

包：`D:/竞赛/build-bench/测试结果/deepseek-context-budget-20261009T221525/compatibility-followup/fullfile-evident-0.4.3-deepseek-context-20261009T221525.zip`。

SHA-256：`edf0865bdcd9984d79b4f0cc20b452123c740ae6bc8b1992074258d6522f6521`。

实际DeepSeek key精确匹配扫描项目、本轮原始结果、离线实施结果与ZIP成员，结果为0命中；具体数量与范围见 [secret-audit.json](deepseek-context-budget-followup-evidence-20261009/secret-audit.json)。原始认证headers未记录，Git不含原始请求正文、完整数据集或大型构建产物。包核验见 [package-verification.json](deepseek-context-budget-followup-evidence-20261009/package-verification.json)。

## ready与五项能力边界

本轮未重复ready。rc.3本地Runner仍禁网且不注入本模型配置；公开资料未给出可用的本配置联网/凭据路径，规则将凭据机制另行说明。[比赛规则](https://aiops-lab-nku.github.io/BuildBench/rules.html)，[提交说明](https://aiops-lab-nku.github.io/BuildBench/submission.html)。上轮ready退出5仍有效，不能由接口通过或独立package覆盖。未改官方Runner、bb、模板或例题。

| 能力 | 本轮证据与实际限制 |
| --- | --- |
| 诊断 | 日志/源码/版本与假设可追溯，过期诊断失效；真实B未更新根因假设，未确认根因。 |
| 编排 | 单循环、混合输出合法执行、有限预检和独立宿主验证；正式运行中没有构建反馈，不具备已验证的真实多轮构建修复。 |
| 泛化 | 无包名策略，三Provider协议及架构/生态合同离线保持；未验证实际RPM/RISC-V或跨包修复能力。 |
| 效率 | 真实压缩可继续取证、正文记账一致；B用量更大且无编辑，尚无总体效率或成功率提升证据。 |
| 可信 | 当前版本/可见原文/唯一匹配/事务/累计预算保持，原树与冻结包绑定；无非空候选，修复状态保持unverified。 |

最优先的后续工作是取证到候选的转换：根据已取得的证据记录可修订根因、反证与缺失信息，减少重复大范围重读，保留局部编辑与收尾空间，并压缩仍占预算的固定元数据和日志。任何更准确tokenizer都需独立验证，不能直接放宽预留。另行冻结再测试，不能替换本次A/B。

随后核实官方支持的接入路径再做ready；真实候选闭环稳定后，单独验证有限开发反馈与不同故障小样本，再扩24/200、RAG消融和跨ISA/RPM。本轮不扩大实施或追加付费请求。

原始结果：`D:/竞赛/build-bench/测试结果/deepseek-context-budget-20261009T221525/`，新运行位于其 `compatibility-followup/`；首次元数据副本在 `first-attempt-preserved/`。纯Agent与工作树在WSL `/home/han/deepseek-context-budget-20261009T221525/`。索引见 [raw-index.json](deepseek-context-budget-followup-evidence-20261009/raw-index.json)。仓库外开发进度持续更新；报告、摘要与代码正常提交并推送用户指定分支。
