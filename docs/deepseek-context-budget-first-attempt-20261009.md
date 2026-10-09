# DeepSeek 上下文与预算优化：第一次冻结记录（2026-10-09）

这是0.4.2的首次冻结与失败记录。用户随后明确授权修复“合法原生工具调用附带说明文字”的兼容问题，再冻结并重新冒烟，共用累计账本。此记录和旧快照保留；后续结果另行报告，不覆盖本次失败。

本轮新增已验证修复为 **0**。正式 Agent 已完成 0.4.2 上下文与预算改造，离线回归和官方结构检查、独立打包通过。真实 DeepSeek 合成接口冒烟未完成 read→edit→finish，依照执行提示词停止依赖它的付费 A/B。因此本轮没有真实 Case 候选，也没有真实修复率或真实 A/B 效果结论。状态为**可打包、未 ready**。

## 受测代码与范围

| 项目 | 冻结值 |
| --- | --- |
| 开发分支 | `feature/fullfile-evident-success-first`，按用户最新指示继续原分支 |
| 分支原交付基点 | `40268887b5531df6f94f266888b85f2db9ce9dca` |
| A：原正式 0.4.1 | `c9f38acb07f74cd74495b3d0a1d8c64dc037ac04`，独立纯 Agent 快照 |
| B：新正式 0.4.2 | `20b6c94497c8c7c72f9bac1f376364a78fa8b250`，独立纯 Agent 快照 |
| 正式方法 | `fullfile-evident-context-budget.1` |
| 固定真实 Case | `launchpad-focal-arm64-amd64-cysignals-efa90da21cf9` |
| 迁移 | aarch64→x86_64，Ubuntu 20.04，Debian 源包 |
| 模型 | `deepseek-flash`，`https://api.deepseek.com`，Responses/native |
| 参数 | `reasoning.effort=none`，`stream=false`，RAG 开启，原有 6 条原创知识 |
| 每真实运行 | 最多 12 次 HTTP、80000 Token、600 秒、输出配置上限 4096 |
| 新共享上限 | 3 元估算费用、30 次 HTTP；smoke≤6、A≤12、B≤12 |
| 构建上限 | 完整目标构建≤4，并发1，每次≤1800秒 |

运行顺序预先冻结为 smoke→A→B。A/B 准备自同一干净原树和初始日志，知识库和配置相同；B 不接收 A 的模型历史、补丁或构建反馈。正式初始日志模式保持。此次没有运行其他模型、reportlab、24/200 全量、官方 Hello 重复构建、平台上传或 PR。

最初按工作区通用指令更新 main 后建立过临时分支；用户明确指定继续原分支后，移植计划提交为 `3dcb2a1`，保留已有工作。临时分支不再开发或推送。当前实现、报告与推送均属于指定分支。

## 改造前问题核查

上轮两个 DeepSeek Case 已知累计使用分别为 35246 和 35791 Token，停止时剩余 44754、44209。依据保存的最终历史重建，下一请求需保守预留 66100、68846，其中最大输出均为 16000。这是下一请求预留不足，不是实际累计达到 80000。

初始消息分别占 25619、13294 字节；工具 schema 序列化增量约 4001 字节，系统约束约 1107 字节。读源码、搜索、诊断历史长期固定后继续增长。旧最终历史已经压缩，无法精确重建每次中间请求的内容；账本保留各次输入预留和实际 usage。新报告保留这项重建限制，不改旧账本和旧结果。

旧真实运行的输出上限为 16000，不能直接作为新策略 4096 上限的公平 A/B。新真实 A/B 已统一配置，但因本轮冒烟失败没有启动。详细诊断见 [historical-diagnosis.json](deepseek-context-budget-evidence-20261009/historical-diagnosis.json)。

## 架构与保护

```mermaid
flowchart TB
  I[初始日志、迁移信息、源码] --> C[统一控制器]
  C --> E[已观察事实：版本、区间、诊断、候选]
  C --> A[完整审计：原始调用与回执]
  E --> X[重建本轮模型上下文]
  X --> P[完整请求体预检，最多三次]
  B[持久 Ledger 与 CaseBudget] <--> P
  P --> L[冻结字节并发送给 Provider]
  L --> C
  C --> T[版本化读取与编辑事务]
  T --> E
  C --> K[按需条件知识检索]
  K --> E
  C --> O[最终树与 v0.1 completed]
  O --> V[宿主：重放、源包、目标构建、产物]
```

| 模块 | 本轮职责与边界 |
| --- | --- |
| `context_manager.py` | 从真实回执保留日志哈希与区间、当前诊断、源码哈希与精确片段、条件知识、候选和编辑回执。完整审计不因模型压缩删除。 |
| `request_planner.py` | 最多三个本地预检：当前上下文、压缩、进一步压缩并调整输出；完整系统提示、工具 schema、初始信息及序列化开销都计入。 |
| `providers.py` | `prepare` 生成真正的 UTF-8 请求字节，`complete_prepared` 原样发送；预检和发送不再分别序列化不同正文。 |
| `budget.py` | 新增只读预检与明确未发送预留的撤销；仍按输入字节加512、再加输出预留。已知 usage 结算；未知、超时、中断和重启保守计费。 |
| `controller.py` | 维持一个循环；按实际新增源码覆盖、日志行和版本范围判断进展，记录逐请求预检、usage、停止原因和候选净修改。 |
| `source_tools.py` 等既有模块 | 保持 SHA、同版本完整覆盖、唯一局部匹配、事务恢复、候选哈希和测试保护。正式工具无 shell、Docker 或 Validator。 |
| `tools/` | 独立宿主冻结、计量与候选验证，不进入正式包、不成为正式入口依赖。构建账本支持持久降额到4，重开不能放宽。 |

默认取证输出2048；编辑按当前片段和下一步估计，收尾通常1024，阶段范围512～4096。独立配置上限仍可设512～16000，本策略阶段上限取配置与4096的较小值。截断纠正有次数上限。没有引入未经验证 tokenizer，也没有改成 bytes/4。

native 历史按完整调用/输出组裁剪，call_id 不留孤立项。JSON Provider 离线兼容保持。编辑后旧源码和依赖它的诊断失效；模型当前不可见的原片段不能授权编辑，已观察覆盖或摘要不能冒充全文。最近窄源码、最新或诊断引用日志获得上下文空间，省略与裁剪明确标识，允许重读。重复范围不会注入相同大回复；包含新增区间的重叠读取和编辑后新版本仍合法。

独立审查先发现三个重要问题：旧诊断组未失效、新日志窗口在压缩后丢失、旧小文件挤掉最新窄读取。修复均有 RED→GREEN，最终复核通过。通用日志排名同时修正编译宏中的 TRACEBACK 误判，并识别 CLI `--help`/`--version` 信息获取失败；规则不含包名、help2man 名称或 Case 答案。

## 离线工程 A/B 与测试

同一合成源码、日志、七步脚本、硬配置下，Provider 只进行脚本化解析/回执并阻断真实 HTTP。旧版使用 `4026888` 的只读快照；`git diff c9f38ac 4026888 -- agent` 为空，证明与固定 A 的 Agent 文件一致。

| 工程结果 | A：0.4.1 | B：0.4.2 |
| --- | ---: | ---: |
| 已执行脚本请求 | 4 | 7 |
| 到达并应用局部编辑 | 否 | 是 |
| 收尾 | 下一请求预留阻塞 | finish |
| 第五轮实际/拟发送正文 | 82679字节，未发送 | 71843字节，已发送 |
| 第五轮预检字节 | 86048 | 71843，与实际正文一致 |
| A停止时剩余 / 所需预留 | 79800 / 90656 Token | — |
| 完整审计 | 77590字节 | 104295字节 |

B 完成更多动作，总请求字节也更多（337899 对 103979），不能宣称总 Token 或总成本下降。该合成测试证明长读取后可以继续合法编辑，不证明真实模型修复。详见 [engineering-AB.json](deepseek-context-budget-evidence-20261009/engineering-AB.json)。

| 验证环境 | 执行 | 通过 | 跳过 | 失败 |
| --- | ---: | ---: | ---: | ---: |
| 正式 Agent，Windows | 193 | 189 | 4 | 0 |
| 正式 Agent，官方 Python3.11.9 Linux 镜像 | 193 | 192 | 1 | 0 |
| 宿主工具，Windows | 27 | 26 | 1 | 0 |
| 宿主工具，WSL Linux | 27 | 27 | 0 | 0 |

Windows Agent 跳过 POSIX 模式或符号链接权限相关测试，Linux Agent 跳过 Windows junction；Windows 宿主跳过 Linux shell fixture。跳过没有计为通过。覆盖包括大 schema、可调整与零HTTP退出、冻结正文一致、native/JSON组、未知用量与中断、跨进程预算、过期证据、重叠读取、省略后重读、全文替换、截断、合法事务与候选保留。原始 RED/GREEN、两平台完整输出在仓库外；索引见 [offline-tests.json](deepseek-context-budget-evidence-20261009/offline-tests.json) 和 [raw-index.json](deepseek-context-budget-evidence-20261009/raw-index.json)。

## 真实 DeepSeek 冒烟与停止

仅使用现有受控 WSL DeepSeek 配置和专用 key 文件在进程内加载，未打印凭据。合成小文件起始为 `before`，目标为 `after`，提示明确标注通信验证、禁止宣称构建通过。此提示没有真实 Case 修复方案。

| 请求 | 实际正文字节 | 输出上限 | 实际输入/输出 Token | 结果 |
| --- | ---: | ---: | ---: | --- |
| 1 | 8264 | 2048 | 2220 / 98 | read_file 与 read_log_window 组因 `body_text_in_native_mode` 被拒绝，工具未执行 |
| 2 | 9286 | 2048 | 2434 / 270 | finish 同样因正文被拒绝，工具未执行 |
| 3 | 10237 | 2048 | 2632 / 172 | 合法 finish，说明没有观察到源码，未修改文件 |

三次 HTTP 均有 usage，预检字节/哈希与实际 request.data 完全一致，超时≤60秒，无未知用量预留。磁盘仍为 `before`，候选与基线哈希相等，净修改为空；**接口冒烟失败**，不能用 `model_finished` 或 v0.1 completed 写成工具往返通过。

离线检查确认 Provider 对 native 响应中的非空普通正文拒绝整组，这是已有严格协议行为。前两次错误来自模型响应校验，不是 read_file 的文件系统异常；回执令模型理解为工具不可用并收尾。此次保存的响应审计保留解析后调用、错误和 usage，未保存完整原始 assistant 正文，因此不能从现有证据进一步判断正文语义。没有改变协议或模型、追加诊断收费请求或重跑冒烟。

| 计划阶段 | 实际状态 | HTTP |
| --- | --- | ---: |
| smoke | 工具通信未通过，保留一次尝试 | 3 |
| 真实 Case A | 未运行：依赖的冒烟失败 | 0 |
| 真实 Case B | 未运行：依赖的冒烟失败 | 0 |
| 真实候选重放/源包/构建 | 未运行：没有真实 Case 候选 | 0 |

这不是“两版真实修复均失败”的实验，也不能判断优化后是否改善真实取证、预留终止或构建成功率。脱敏逐轮信息见 [smoke-rounds.json](deepseek-context-budget-evidence-20261009/smoke-rounds.json)，停止状态见 [outcome.json](deepseek-context-budget-evidence-20261009/outcome.json)。

## 原树控制与预算

旧原树的源码、输入、配置和工具链逐项核查，但 apt 依赖未锁定，无法证明新环境仍完全相同；不直接复用旧失败作新验证。新原树完整构建计量一次，实际 linux/amd64、Ubuntu20.04，97.852秒、退出2、`build_failed`，在 build 阶段复现同一错误：

```text
help2man: can't get `--help' info from <SOURCE>/debian/adhoc/wrappers/cysignals-CSI
```

故障签名只规范化源码根路径和空白，保留完整失败命令；恢复过的早期诊断不作为最终故障签名。原树候选哈希 `d3116caebeeeaed31f898411842ce09fcb0449c06769b834c41e0053771ece59`，输入和环境、日志、实际镜像和工具链均绑定于冻结记录。实际选中镜像 Id 为 `sha256:c664f8f86ed5a386b0a340d981b8f81714e21a8b9c73f658c4bea56aa179d54a`。详细证据见 [original-binding.json](deepseek-context-budget-evidence-20261009/original-binding.json)。

本轮合计 **3/30 次 HTTP、1/4 次完整构建**。已知输入7286、输出540，共7826 Token；未知使用预留为0。按核查的 DeepSeek 高峰非缓存输入2元/百万、输出8元/百万保守估算，费用 **0.018892/3元**，不是供应商账单；忽略缓存和低峰优惠。[官方价格资料](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/)。新账本独立于上轮，未丢弃或重置，失败纠正请求也计入。见 [model-ledger.json](deepseek-context-budget-evidence-20261009/model-ledger.json) 和 [build-meter.json](deepseek-context-budget-evidence-20261009/build-meter.json)。

## 官方检查、包与 ready

当前 Starter Kit 为 `0.1.0-rc.3`。在其实际 CLI 上对冻结 B 执行 `./bb check --agent <snapshot>`、`./bb package --agent <snapshot> --output <zip>`，均退出0。ZIP **112093字节、39文件**，与受测 B 逐文件哈希完全一致，包含知识、配置样例、许可和资源；不包含宿主工具、凭据、运行缓存或仓库外运行依赖。

包路径：`D:/竞赛/build-bench/测试结果/deepseek-context-budget-20261009T221525/fullfile-evident-0.4.2-deepseek-context-20261009T221525.zip`。

SHA-256：`8a632efcaa87938895e5255a85c0e8391d85a5935a9902b0aa775153f3bed8b1`。

本轮不重复 ready：本地 `runner/run-agent-case.sh:119` 仍 `--network none`，仅注入 HOME、PYTHONDONTWRITEBYTECODE、BB_WORKSPACE、PYTHONPATH，没有此模型 profile/key 的支持路径。公开规则说明凭据由独立机制提供，但当前资料未给出本配置的可用注入接口。[比赛规则](https://aiops-lab-nku.github.io/BuildBench/rules.html)，[提交说明](https://aiops-lab-nku.github.io/BuildBench/submission.html)。上轮 ready 退出5仍保留，不能由本轮 package 覆盖为通过。未修改官方 Runner、bb、模板或例题。

具体访问依据与文件哈希见 [official-access-evidence.json](deepseek-context-budget-evidence-20261009/official-access-evidence.json)，包逐文件摘要见 [package-verification.json](deepseek-context-budget-evidence-20261009/package-verification.json)。实际 DeepSeek key 的精确匹配扫描覆盖项目、本轮证据和ZIP解压成员，结果见 `secret-audit.json`；不打印 key。

## 五项能力与下一步

| 能力 | 本轮证据 | 成熟度与限制 |
| --- | --- | --- |
| 诊断 | 当前日志窗口、源码版本、诊断失效与通用故障排名有回归 | 结构基础已实现；尚无本轮真实模型根因确认 |
| 编排 | 单循环、有限预检、显式阶段输出、smoke失败门槛和宿主验证 | 正式运行中仍无真实构建反馈，不宣称多轮构建修复 |
| 泛化 | 无包名策略，三Provider协议和既有架构/生态合同离线保持 | 一例原树控制不能证明跨包、RPM或RISC-V实际构建能力 |
| 效率 | 同条件脚本A/B由预留阻塞改善到合法编辑，正文计量准确 | 真实A/B未运行，不能宣称总Token/成本下降 |
| 可信 | 版本/覆盖/事务保持，输入/原树/镜像绑定、严格未验证状态、冻结包一致 | 无真实非空候选，不能宣称已验证修复 |

下一轮首先离线复现 native 正文纠正路径，明确告知模型“响应正文不合合同、工具尚未执行”，检查是否需要更准确的协议兼容策略，同时保留 call_id、参数、版本和事务保护。另行冻结后，先验收真实小文件往返，再执行原计划同条件真实 A/B；不得把下一轮重跑替换本次失败。

其次取得官方支持的联网/模型配置接口，再进行正式 ready。真实闭环稳定后才增加不同故障小样本，单独验证有限开发构建反馈，随后考虑24/200、RAG消融及跨ISA/RPM。此次不扩大实施。

原始结果：`D:/竞赛/build-bench/测试结果/deepseek-context-budget-20261009T221525/`；离线实施证据：`D:/竞赛/build-bench/测试结果/deepseek-context-budget-20261009-implementation/`；WSL独立快照和工作树：`/home/han/deepseek-context-budget-20261009T221525/`。Git只保存代码、报告、脱敏摘要和元数据索引，不上传原始请求正文、完整源码数据集、认证信息或大型构建产物。本地开发进度在仓库外更新。
