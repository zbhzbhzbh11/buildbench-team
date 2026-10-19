# my-agent 0.5.7 — 基于初始证据的 v0.1 修复 Agent

0.5.7 加入 `read_context`（精确文本定位函数/声明）、`inspect_errors`（初始错误与实际源码核对）和可选 `record_reasoning`（有源码引用的运行内假设记忆）。Python边界使用AST，其余支持语言采用显式标注的启发式；未知语法返回行窗口，截断不会授权未展示源码。缺失生成代码时应追踪生成器、构建规则和辅助函数，不执行生成器。原有按偏移读取仍可用于分页。

失败记忆复用0.4.10 `RepairWorkflow.edit_key/rejection_key` 的归一化思路：理由改写不算新修改，同一问题被拒绝两次后需改变实际修改或取得相关文件的新证据。记录中的 supported/contradicted 是模型判断，不是根因证明；引用必须为实际读过的当前版本，修改后记录标为过期。没有跨Case自动学习。

错误覆盖从初始日志提取有界义务，`#MISSING`符号与实际模板核对，可阻止遗漏未变必需条目时的ready自评。修改条目仍需要ABI审查；修改源代码或构建规则可能恢复符号，因此不会把这类情况静态断言为失败。未知错误保持待语义审查，不因为diff出现某个词就判定成功。检测不完备时显式标记。所有新工具沿用同一账本，没有新的构建或网络权限；完整审计保留，没有未经验证的历史摘要。

新版本尚需真实模型、干净目标构建和官方协议验证，离线测试不等于60%修复率。网页的Development Validation接收修复后的工作树包（manifest.json及各Case工作树），与Agent源码包不同，必须先运行冻结版本产生工作树。

0.5.6：同文件离散编辑只校验真实修改区间，保留未修改间隙；测试保护结合原始构建注册与源码。正式入口启用绑定候选哈希的源码自评复核，同一 Provider、HTTP/Token/费用账本和初始日志，不执行候选或获取新构建反馈。`ready` 只表示模型自评，不表示修复通过；预算不足时保留未复核状态。相同版本相同页面重读省略已显示文本，原历史仍保留。测试与注册文件的保护偏保守，不能证明任意语义安全。

0.5.5 将通用累计 Token 默认值设为 480000，可用 `BB_AGENT_TOKEN_LIMIT` 配置到 2000000（不是单次模型上下文长度）。费用、时间、请求次数仍分别检查。重启旧工作区不能提高原账本额度；新额度应使用全新尝试并保留旧证据。

正式流程默认每次读源码 4096 字符、每次源码搜索返回 20 条，支持 `offset`／`next_offset` 分页；未返回的结果不会授予已读权限。编辑失败会提供当前版本、已读范围和读取位置提示，模型仍须实际读取并提交精确修改。保留完整历史和按请求字节数的保守预留，不使用未经验证的固定字节／Token 换算。新请求审计记录预留依据及单次预检所需累计额度；增大预算不保证修复成功。

0.5.5 的回归和新 Case 测试另行记录；下文 0.5.4 的已验证结果不代表本版本验证完成。

0.5.4 在每次请求的预算状态中展示完整请求所需的保守 Token 预留和继续取证的容量风险。最多三次本地序列化使提示数值与实际请求一致；无法稳定时明确标为下界，最终预检仍按实际发送字节计算。容量提示只帮助模型安排取证与编辑，不授权未读修改、不强制提交补丁、不删除历史，也不提高预算上限；后续请求能否发送仍取决于新工具结果和剩余额度。

0.5.3 允许源码中经过校验的内部相对符号链接作为只读元数据存在，快照和重放保留链接文本；不跟随目录链接扫描，不允许创建、删除、改变链接或通过别名写入。读取别名会提示单独读取真实的内部路径，不能借此获得源码已读权限。普通无链接仓库的文件清单和哈希格式保持不变。此变更不添加包名分支、预设补丁或修改后构建反馈。

开发验收先覆盖当前五例，再扩大到24例及更大样本。公开开发例的通过率与未用于调试的样本结果分别报告；离线回归、模型独立生成、构建证据复用和新完整构建也分别记录。

0.5.2 新增只搜索初始日志的 `search_log`，支持字面匹配、行号、上下文、有界分页和截断标记，减少猜测日志行号带来的重复取证。已读行去重只覆盖完整返回的内容。新增工具不提供修改后的构建反馈；此前通过的公开用例也纳入冻结版本回归。

0.5.1 修正工具错误反馈：保留缺失字段等结构化拒绝原因，为混批、截断和正文代替工具调用提供相应纠正提示。提示词增加对版本表达式、路径展开和多个构建目录共存的检查要求；这是通用推理指导，不保证模型每次生成正确补丁。真实修复结果以退出后的独立验证为准。

当前正式入口 `python -m src.main` 使用 `direct_controller.py`，方法标识为 `initial-evidence-direct.1`。它根据初始日志和当前源码调用模型，通过读取、检索和受保护的编辑工具生成最终工作树。不要求模型填写旧版 diagnosis/gap/checkpoint 表单。每轮保留完整工具历史；请求放不进预算时诚实停止，不悄悄删除已读证据，也不额外花一次模型调用来生成协议完成文件。

**协议边界：**按参赛页面的 v0.1 / Starter Kit rc.3 说明，构建反馈是尚未提供的计划功能。Agent 不启动构建，不接收本轮修改后的构建日志，不依赖主机脚本、SSH、Docker Socket、编译器或安装包权限。`status: completed` 只表示尝试完成，绝不表示修复通过。旧版 `controller.py` 及开发反馈模块保留用于比较和回归，不是当前入口的执行路径。

**本地验证：**先从原始 Case 创建全新工作区，执行同一个正式入口；进程退出后，宿主测试程序提取实际差异、在干净源码上重放并执行目标架构构建。验证输出不得反馈给本次 Agent。不把跨代码版本的多次开发试跑累计成一次自主修复成功。正式成绩仍由赛事系统给出。

**能力与限制：**使用统一流程处理不同语言、包格式与目标架构，不按 Case ID/包名选择答案。当前支持文本局部修改、完整文件替换和新建；保留哈希/已读范围校验、事务恢复、防测试绕过检查及 Python 语法检查。其他语言没有在 Agent 内执行编译检查。大源码完整历史可能耗尽预算，当前尚无证明多 Case 泛化成功的真实结果。

配置仍使用下文的提供商绑定与预算变量；默认 480000 累计 token，可显式设为最高 2000000，600 秒、24 次 HTTP，默认估算费用上限 1 元，默认单次输出 4096。`BB_AGENT_CHECKPOINT_ROUNDS`、`BB_AGENT_CONVERGENCE_FRACTION` 仅为旧流程配置，不影响新入口。凭据只通过允许的运行环境注入，不能打包。赛事方的实际网络/模型凭据注入政策必须另行确认；本地传入环境变量不证明平台也支持相同注入方式。

以下为 0.4.x 历史实现说明，涉及复杂工作流、压缩、诊断字段的段落仅适用于保留的旧控制器。

正式入口为 `python -m src.main`。使用 Python 3.11 标准库；知识资源随 `src/knowledge/` 打包。正式输出采用比赛 v0.1，修复实际写入 `BB_WORKSPACE/work/repo/input/`。正常结束、静态检查、候选净修改和目标构建状态分别记录。未构建候选为 `unverified`。

0.4.10 修复有效候选计划到编辑的交接，以及诊断字段纠错后的重复读取。纠错回执说明本地schema要求的字段类型与约束；已有事实仍完整可见时拒绝无意义的源码/日志重读。当前候选有有效诊断、版本与可见原文、没有open gap时，实际请求只提供`apply_edits`、`record_diagnosis`和`finish`；待办纠错且已有观察全部仍可见时也使用该子集。计划字段映射到编辑字段，替换文本仍由模型提出，不自动生成或执行编辑。

工具范围在每次实际上下文重建后重算。缺失/过期原文、已登记补证、编辑恢复和必要检查保留读取；确有新问题时可先独立提交带准确open gap的诊断，再在下一请求补证。子集请求仍检查真实正常请求与finish联合容量；最后一次或容量不足时仅finish优先。非法参数、调用ID、事务与保护规则保持。真实冒烟和固定三例结果以本轮冻结实测报告为准，离线通过不表示目标构建已修复。

0.4.9 修复首次源码读取、诊断纠错和提前收尾。已有合法枚举路径但尚未观察源码时，重复完成页和当前仍可见的重复日志给出有界读取提示；路径提示不登记gap、不充当原文。未登记ID不生成gap观察，同名gap换目标会清除旧观察。被压缩省略的日志/源码仍可在原窗口内重展示，不计新证据或刷新额度。

非法诊断继续拒绝，回执增加准确gap下标、必填字段和合同枚举；待办纠错保留到真正合法的诊断提交，不自动填值或注册gap。规划器从当前证据序列化正常请求与真实finish子集，实际检查Token和费用容量；容量不足时提前只公布并允许finish，连finish也不满足则不发送。阶段、预期动作与正文同步，未知usage预留不退。收尾保留过期诊断、未解决schema纠错与unverified限制；没有目标构建成功声明。新真实三例结果以对应冻结实测报告为准。

0.4.8 修复重复补证和收尾。补证拒绝给出当前可执行动作与已登记目标；已有候选且无 open gap 时提示单独编辑或 finish。同一实际目标与问题的纠错计数不受 ID 和说明文字影响。等价引用和已回答 gap 的重排、复制不刷新读取窗口。最后一次请求只公布并允许 finish，所有压缩层都保留过期诊断与未验证限制；未来预算不再预留不存在的调用，当前正文仍按实测字节计入。工具解析、版本、可见原文、事务和 unverified 门禁保持。0.4.7 在实际冻结前发现已回答 gap 重复计进展的边界，未启动真实冒烟。

0.4.6 修复路径、诊断恢复和上下文预留。路径拒绝给出准确字段、允许前缀和默认 `list_files` 入口，不自动改写路径。诊断/读取混批仍拒绝，回执说明独立提交。只有已观察日志时，可用 `fill_gap` 激活一次最多两轮的源码定位窗口；不计有效诊断或收敛进展，换 ID/文字/目标不恢复额度。`list_files` 支持显式补证目标。候选仍要求当前源码哈希、可见原文和真实事务。

工具 schema 仅删除冗余类型和空 required，保留参数约束；新增枚举补证后实际总合同比0.4.5略大。规划器按真实序列化请求提前做软压缩，减少重复审计状态，并按实际剩余字节保留必要候选原文和日志。软规划不能拒绝原本可发送的请求，未知 usage 和80k/600秒/4096输出等硬限制保持。

0.4.5 统一八个故障 stage 的工具 schema 和运行时枚举。非法参数提供配对的字段纠错回执，压缩上下文仍保留提示。同补丁先做纯验证，再按实际拒绝原因限制重复；每补丁最多四次尝试，修改说明或 ID 不恢复额度。源码和诊断只在合法事务成功后记录应用，策略、版本和原文覆盖保护保持。

0.4.4 增加 `repair_workflow.py`。流程阶段与故障阶段、目标验证状态分开。默认两轮成功只读取证后安排诊断检查点，35%已知Token用量或实际精简payload规划不足时提前收敛；这些参数是可调整的起点，不强制两轮后编辑。配置为 `BB_AGENT_CHECKPOINT_ROUNDS`（1～30，默认2）和 `BB_AGENT_CONVERGENCE_FRACTION`（0.1～0.8，默认0.35）。

`record_diagnosis`兼容旧字段，可增加`hypothesis_status`、`next_action`、最多3个`gaps`和`candidate_plan`。补证关联具体工具/路径/区间、问题和判别条件，读取参数可携带`evidence`。计划记录不改源码；`apply_edits`可携带结构化`diagnosis`，也保留有版本依据的简单旧式编辑。当前模型不可见的日志/源码引用和候选原文被拒绝；引用正确不等于根因确认。反证、缺口解决和真实编辑的进展独立于新文件/新字符；改写判断或更换gap ID不刷进度。重复可见原文返回短缓存回执，被压缩省略的必要原文可rehydration。正式方法为`fullfile-evident-repair-workflow.1`，报告增加`workflow`、首个有效模型诊断/计划/编辑事件和逐轮收敛指标。

RequestPlanner按显式流程阶段分配输出，并从真实最小请求体估算后续编辑/收尾的软规划空间。估算不是实际usage，不提前写收费记录；最终请求仍经过原有三层硬预检并发送同一冻结字节。该改造尚不能单靠离线通过证明真实修复成功。

`controller.py` 组织一个 Provider、一个 CaseBudget 和持久 Ledger。Provider 接收统一工具注册表；Luna/NovaCode 与 DeepSeek 使用 Responses/native，LongCat 使用 Chat Completions/严格单 JSON。所有 native 调用 ID 都配对回执，读取与写入混用拒绝，finish 独占。网络重试与格式纠正均计入同一账本。

0.4.3 允许合法 Responses/native 或 Chat Completions/native 调用附带普通助手文字。正文仅保留为对话和审计，不从正文、JSON 文本或 DSML 标签恢复命令。只执行独立的、已校验 native 调用；非法参数、重复 ID、截断、凭据反射仍拒绝执行。只有正文而没有 native 调用仍是协议错误。LongCat 严格 JSON 模式保持原合同。

`context_manager.py` 将完整审计和模型上下文分开。完整工具调用和原始回执写入 `history.json`；旧运行的审计也保留。每轮从已观察事实重建当前日志、假设、源码哈希与区间、精确片段、条件知识、候选与编辑回执。已完成 native 组整体保留或删除。过期源码与依赖旧版本的假设失效。省略的源码要求重新读取；局部编辑必须在本轮模型收到的精确原文中，全文替换必须在本轮收到完整当前文件。控制器的版本、全文覆盖和事务保护同时保留。

`request_planner.py` 对含系统约束、初始信息、工具 schema 和所有序列化开销的实际请求体最多做三次本地预检：当前上下文、压缩上下文、进一步压缩并降低输出。Provider 冻结完整 UTF-8 字节后原样发送，预检未发送不计 HTTP。输入继续按字节加 512 保守预留；已知 usage 结算，未知 usage、超时、中断和跨进程恢复不退款。每轮记录请求体积、哈希、输出、调整、实际用量、剩余额度与未发送原因。

取证默认输出 2048；有编辑依据时按片段需求调整，接近收尾时通常为 1024。截断纠正可增长到 4096，保持原有格式纠正次数上限。当前阶段分配为 512～4096；独立配置上限 `BB_AGENT_MAX_OUTPUT` 可为 512～16000，默认 4096，本控制策略仍限制单次分配不超过 4096。硬预算始终为最多 80000 Token、600 秒。源码进展按路径、版本与新增字符区间计算；日志按输入哈希与新增行计算；搜索按查询、实际范围与源码版本计算。重复大回复缩为缓存回执，重叠新增区间和编辑后的新版本仍可读取。停滞不会强迫生成补丁。

`source_tools.py` 和 `candidate.py` 提供版本化读取、全文覆盖保护、唯一片段编辑、新文本文件、保留模式、多文件暂存/事务日志/恢复、候选净差异和干净重放。事务不是跨文件的文件系统原子操作；进程恢复时回滚未完成发布。测试兼容修改允许保留断言与覆盖，绕过操作拒绝。当前仅支持 UTF-8 文本，不支持二进制修改、删除或重命名。

`environment_profile.py` 规范化 x86_64/aarch64/riscv64 和 Debian/RPM 元数据；未知源架构保持 unknown。`diagnosis.py` 保存日志位置、源码版本、假设与待确认信息。`retrieval.py` 先过滤适用条件再进行关键词排序，可返回空结果。`feedback.py` 只消费开发模式下绑定候选/环境/目标的反馈，不启动构建；正式工具表没有 shell、Docker、Validator 或构建动作。

正式运行必须显式设置 `BB_AGENT_ALLOW_NETWORK=1`、`BB_AGENT_PROVIDER=openai|deepseek|longcat`，并提供对应 `LUNA_API_KEY`、`DEEPSEEK_API_KEY` 或 `LONGCAT_API_KEY`。还需设置正数 `BB_AGENT_INPUT_CNY_PER_M`、`BB_AGENT_OUTPUT_CNY_PER_M` 与 `BB_AGENT_PRICING_BASIS`。不读取通用 API_KEY 或旧 BB_DEV_MODEL_API_KEY，不将某域名的 key 转发到其他端点。配置样例位于 `src/config/`，不含凭据。第三方许可说明位于 `src/THIRD_PARTY_NOTICES.md`。Luna 端点是 NovaCode 第三方兼容服务，不是 OpenAI 官方端点。

默认单 Case 600 秒、480000 累计 token、12 次 HTTP、每次输出 4096 token；可在硬范围内调整 `BB_AGENT_MAX_SECONDS`、`BB_AGENT_TOKEN_LIMIT`、`BB_AGENT_MAX_ATTEMPTS`、`BB_AGENT_MAX_OUTPUT`。全局 Ledger 默认上限 10 元/90 次 HTTP，分模型最多 30 次，正式入口将账本放在自身 output。宿主实验使用一个共享账本串行跑三个模型，换 Case/进程不重置。用量未知时保留保守估算，已知用量替换预留；这不是供应商账单。设置 `BB_AGENT_RAG=0` 可关闭检索。

状态保存在 `output/runtime-state/`。重新启动同一工作区保留原始源码和预算；未完成事务在任何模型请求前恢复。遇到遗留预算锁会拒绝运行，需要先确认没有其他写进程再处理，不能自动抢锁。该进程级路径检查不替代操作系统隔离，也不抵御恶意并发文件系统写入。

0.4.1 使用单调时钟计算运行中的时间预算，避免系统时间调整使正常运行提前终止。重启仍校验持久化的原始截止时间；若重启时墙钟已回拨到已记录时间之前，拒绝恢复，不自动延长预算。

输出包含 `agent-result.json`（官方协议）、`run-report.json`、`run-manifest.json`、`events.jsonl`、完整 `history.json`、最后请求的 `model-context.json`、`candidate.json` 和事务审计数据（内部诊断）。报告的 `requests`、`progress`、`evidence_state`、`workflow`提供预检/请求、取证与收敛进展、当前事实和流程。`events.jsonl`保存每次冻结请求的脱敏内容与响应历史，后续压缩不会改写旧记录。正式模式没有目标构建反馈，因此 finish 不代表修复成功。开发环境可在退出后通过干净重放、源包核对、目标构建及实际产物验证。

```mermaid
flowchart TB
  I[Case 初始日志与源码] --> M[main v0.1 入口]
  M --> C[controller 单循环]
  C --> E[已观察事实与完整审计]
  E --> X[重建当前模型上下文]
  X --> Y[完整请求体有限预检]
  Y --> P[三种显式 Provider]
  P --> C
  B[持久 Ledger 与 CaseBudget] <--> Y
  C --> D[日志窗口与版本化诊断]
  C --> F[读取与版本化事务]
  F --> K[候选哈希与静态检查 unverified]
  K --> C
  C --> R[按需检索 可关闭]
  Q[包内原创知识] --> R
  R --> D
  C --> O[最终工作树与 completed]
  O --> V[仅开发：退出后干净重放与构建后端]
  V -.-> A[开发反馈消费者 接口已实现]
  A -.-> C
  H[官方运行中构建反馈 未启用]
```

运行离线测试：`python -m unittest discover -s src/tests -v`。在 Linux 额外覆盖权限、链接和进程中断。当前 rc.3 Runner 禁网且不注入此模型配置；本地 `ready` 以实际命令结果为准，不能通过演示模型或 Hello 特判绕过。来源与验证报告见仓库 `docs/fullfile-evident-*`。

下面保留原 0.3.0 开发原型说明，仅适用于 `src.dev_driver`，不属于新的正式控制循环。

---

这是开发原型，尚不是合格的正式比赛提交包。使用 Python 3.11 标准库，无需安装第三方依赖；实现和自测均位于 `src/`。仓库中的 `examples/hello-agent/` 保存已通过官方 Hosted Smoke Test 的 rc.3 快速开始示例，仅作为协议回归基准，不参与本 Agent 的通用修复决策。

## 架构与实现范围

- `case_loader.py`：复制已解压公开源码和失败证据，记录文件摘要与模式，拒绝已有目录或重叠路径。
- `log_analyzer.py`、`evidence.py`：限制日志扫描量，排序根因候选，提取带行号的日志与源码证据，按需搜索和读取文件。
- `llm_client.py`、`prompts.py`：调用可配置的 HTTPS Chat Completions 兼容接口，解析 JSON，校验本地结构，并限制重试、时间、调用次数及 Token 预算。
- `repair_controller.py`、`policy_guard.py`、`edit_tools.py`：统一诊断、预览与事务应用；检查已读取源码、文件摘要、唯一替换、路径和测试保护，最多修改 3 个文件、150 行；事务失败时回滚。
- `dev_driver.py`：开发命令入口；`main.py`：比赛协议入口。

仅进行 L0 策略检查及 Python AST 语法检查，不执行软件包代码。模型提供方、地址和名称均在运行时指定，未设置默认已验证模型。Prompt 版本为 `repair-dev.0.2.0`；每次运行记录 Prompt 摘要、模型标识、请求 ID 和接口报告的 Token 用量。生成结果可能不确定，不使用推理缓存或预置 Case 修复答案。

## 运行环境

在 Linux/WSL 中进入本仓库的 `agent/` 目录，推荐使用 Python 3.11。此前离线准备和证据分析也在 WSL Python 3.10.12 上验证，完整自测在 Python 3.11.9 镜像中验证。

准备和后续运行必须使用相同的绝对路径与文件系统视图。工作区标记绑定准备时的路径，不能在容器内以 `/workspace` 准备后换用另一宿主路径继续运行。

## 准备独立工作区

源码必须提前解压；当前版本不支持源码归档的解压与重新打包。请将示例路径替换为实际绝对路径。

```bash
python3 -m src.dev_driver --phase prepare \
  --source /absolute/path/to/public-case/baseline \
  --log /absolute/path/to/public-case/inputs/target-failure.log \
  --case-json /absolute/path/to/public-case/inputs/case.json \
  --workspace /absolute/path/to/new-dev-workspace

python3 -m src.dev_driver --phase evidence --workspace /absolute/path/to/new-dev-workspace
```

`evidence` 完全离线。每次调用创建独立的 `output/run-...` 目录。修改应用后如需再次尝试，应准备新工作区；加载时会拒绝偏离基线的源码。

## 配置在线模型

```bash
export BB_DEV_ALLOW_NETWORK=1
export BB_DEV_MODEL_PROVIDER=openai-compatible
export BB_DEV_MODEL_BASE_URL='https://你的模型服务地址/v1'
export BB_DEV_MODEL_NAME='你的模型标识'
read -r -s -p 'Model API key: ' BB_DEV_MODEL_API_KEY
export BB_DEV_MODEL_API_KEY
printf '\n'
```

基础地址通常以 `/v1` 结尾，不要重复添加 `/chat/completions`。使用你获准访问的服务；公开 Case 的证据和相关源码片段会发送到该接口。密钥只通过进程环境提供，不写入命令参数、源码、README、项目 `.env` 或提交包。

| 环境变量 | 默认值 | 说明 |
| --- | --- | --- |
| `BB_DEV_MODEL_TIMEOUT_S` | 60 | 每次请求超时，范围 1–180 秒 |
| `BB_DEV_MODEL_MAX_OUTPUT` | 4000 | 输出预算，范围 128–16000 Token |
| `BB_DEV_MODEL_TOKEN_FIELD` | `max_completion_tokens` | 仅在服务要求时改为 `max_tokens` |
| `BB_DEV_MODEL_JSON_MODE` | 1 | 服务不支持 `response_format` 时设为 0；仍执行本地结构校验 |

不自动切换付费模型。拒绝重定向；HTTP 仅允许用于回环地址开发测试。接口未返回用量时保持空值，预算使用保守的 UTF-8 字节数、输出限额和额外开销进行预留，可能与实际账单不同。凭证及传输错误响应正文不记录到日志。

## 开发流程

```bash
python3 -m src.dev_driver --phase ping --workspace /absolute/path/to/new-dev-workspace
python3 -m src.dev_driver --phase diagnose --workspace /absolute/path/to/new-dev-workspace
python3 -m src.dev_driver --phase edit --dry-run --workspace /absolute/path/to/new-dev-workspace
python3 -m src.dev_driver --phase repair --workspace /absolute/path/to/new-dev-workspace
```

1. `ping`：不发送 Case 内容，仅验证连通性及最小 JSON 响应。
2. `diagnose`：允许只读分析源码和日志，生成有证据支撑的诊断。
3. `edit`：预览经过校验的候选修改，不修改源码。
4. `repair`：在副本中应用一次通过检查的事务；被拒绝的方案最多修正三次，接受候选后停止。

`repair` 会重新请求模型，无法保证与此前预览产生相同补丁。

输出包括 `evidence.json`、`history.json`、`diagnosis.json`、`events.jsonl` 和 `agent-result.json`；编辑阶段另有 `edit-plan.json` 和 `candidate.diff`，应用时在 `backups/` 保存原始字节。它们均为 Agent 包外的运行产物。变更路径由实际文件摘要与模式计算。

退出码 0 表示开发阶段完成，2 表示配置、预算、策略或提供方阻塞，1 表示意外内部错误。`candidate_unverified` 表示未执行功能测试或目标构建。

## 验证与已知限制

```bash
python3 -m unittest discover -s src/tests -v
```

此前 42 项自测及官方 rc.3 结构检查通过。测试使用合成临时 Case 和本地 HTTP 模拟服务，不证明在线模型可用性或真实修复效果。公开 lua-struct Case 已完成离线分析，不属于保留集评估，源码不含参考修复。

尚未实现 L1 可执行测试、隔离构建工作器、目标架构完整重建、持久化恢复、归档与补丁文件编辑、任意文件增删、非 UTF-8 文件处理、全仓语义分析及构建反馈迭代。Agent 不执行软件包命令，不访问 Docker Socket，不调用官方 Validator。静态绕过检查是启发式策略，不能证明语义正确；路径检查假定没有恶意并发写入，不能替代操作系统或容器隔离。

## 比赛协议入口

`python -m src.main` 读取 `BB_WORKSPACE`，遵循 v0.1 输出结构，并在显式提供完整 `BB_DEV_*` 配置时执行通用 `repair` 流程。未配置 Provider 时会记录阻塞和无修改结果后正常退出；不会回退到 Hello 固定答案。`BB_DEV_*` 只用于本地开发，当前 Hosted Runner 不会注入这些变量且禁用网络。正式参赛前仍须按组委会公布的接口接入允许的模型提供方，再重新运行协议检查和干净目标构建验证。

实现时参考的接口文档：[Chat Completions](https://developers.openai.com/api/reference/resources/chat)、[结构化输出与 JSON 模式](https://developers.openai.com/api/docs/guides/structured-outputs)。JSON 模式本身不保证结构有效，Agent 会在本地继续校验。
