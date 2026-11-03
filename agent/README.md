# my-agent 0.5.9 — 有依据的编辑与独立上下文审查


## 0.5.9 当前行为（2026-10-23）

2026-10-24：官网注入 Hosted 模式采用 `reference_direct_delivery`，按 0.1.12 的读取→修改→检查实际候选→finish 流程交付，退出后由平台独立构建。只提供 11 个直接读取/编辑/结束工具，不再要求诊断表单、逐问题解释、作者/独立审查批准。停滞时只允许真实 finish；没有合法结束、响应/网络/用量错误及超时仍报失败。未读/旧版本、精确文本、路径/manifest、事务、测试与功能保护不变。没有恢复个人模型费用或新增调用硬限额。

以下完整诊断与双重复核用于非托管开发模式，方法标识 `evidence-guarded-repair.1`；原实现保留用于后续质量比较。两种模式均不运行 Shell、编译器或构建，也不额外连接其他模型服务。官网 completed 仅代表合法交付，不代表修复通过。

- 2026-10-24 对齐 0.1.12 的直接编辑方式：普通修改使用实际已读的当前版本、准确 `old_text/new_text` 和因果理由，不强制重复填写分析表单。`analysis` 为可选的假设、竞争解释、预测和源码/日志引用；一旦提供仍须准确，错误引用在写入前拒绝。未读/过期版本、路径限制、事务及测试保护保持。原文匹配不是根因证明。
- Hosted 完整且用量已确认的工具响应若仅参数错误，返回工具拒绝及纠正提示；不因此伪装成传输失败。未确认用量、截断、无效响应、重复调用 ID 或网络错误仍不可自动重试；所有后续模型纠正请求继续记账并受原预算约束。
- ready 自审携带 `source_claims` 与 `behavior_checks`，至少覆盖正常输入和失败/边界/兼容性输入。程序会拒绝声明中期望值与预测值不一致的反例，但不会把模型写出的相等值当作执行结果。
- 作者 ready 后，用同一 Provider 发起一次新的独立上下文审查，只提供实际补丁、原始日志窗口、环境和已观察的源码。审查不能编辑；不传作者结论。已拒绝、未完成审查或超出预算的候选不能以成功状态交付。每次审查与其他请求一样在原账本预留和结算；未确认用量不自动重发，未解决的审查意向禁止检查点恢复重发。
- 可选 `input/repair-history.json` 保留失败观察，绑定当前源码树、日志、Case 与架构。有历史时新编辑必须说明如何重新考虑旧判断。缺失或普通文件内容无效时忽略，依旧仅凭标准输入修复；输入符号链接继续拒绝，可选历史硬链接忽略。历史不授予源码观察/编辑权限，不含旧审批权限；官网无需提供该文件。
- `run-report.json` 增加 `edit_analyses`、`independent_reviews`、`attempt_context`、`repair_handoff`。审查成功仍是模型判断，`target_validation` 保持 `not_run`；只有退出后的独立构建与测试才能判断修复是否通过。失败回执为 `status: failed`，保留候选和完整审计供诊断。

低层 `direct_controller.run` 的 `direct_delivery=True` 启用官网直接交付流程；开发 CLI 保留完整审查。旧双重审查回环脚本不能代表新的 Hosted 路径，应使用本轮绑定冻结包的直接交付入口回环检查。旧冻结脚本不能仅改版本号就宣称已测试新机制。

本轮只做离线回归和本机 HTTP 替身验证，尚未证明能修复真实 Lua Case 或达到 80%。独立审查仍使用同一模型，两个上下文可能同时推理错误。0.5.8 基线保留，未按 Case 定制补丁。

## 0.5.8 历史实现

保留模型自主选择工具、源码版本校验、局部修改、多文件事务与恢复机制。正式入口仍只使用初始日志、元数据和当前源码，不运行构建、生成器、Shell，不接收本轮修改后的构建反馈。

### 0.5.8 运行集成补充（2026-10-20，版本不变）

当前方法标识 `initial-evidence-direct.4`。新增平台注入模型通道、缓存输入结算和清单 patch_policy 写入校验；宿主新增真正连接同一控制器的开发修复/构建/新日志循环、三架构固定环境配置与 ELF 产物检查。完整使用方法见仓库 `docs/Agent-0.5.8运行集成说明-2026-10-20.md`。

- 正式托管入口优先读取完整 `BB_MODEL_BASE_URL`、`BB_MODEL_NAME`、`BB_MODEL_TOKEN_FILE`，使用 Chat Completions、`store=false`、`n=1` 和 `max_completion_tokens`。配置不完整时失败，不回退个人密钥；不自动重试平台 HTTP 错误。用量写入 `platform-usage.json`，人民币费用为空，由平台管理。
- 托管默认总期限 1200 秒、单次响应期限 600 秒，可分别通过 `BB_AGENT_MAX_SECONDS`、`BB_AGENT_MODEL_TIMEOUT` 显式收紧；单次响应不超过归档接口的 600 秒。托管通道没有逐例人民币、固定累计 token 或 HTTP 次数的小默认门槛，仍可显式设置这些限制。Linux 绝对时限覆盖初始化、模型与工具；最终失败回执随后写出。
- 个人通道新增可选 `BB_AGENT_CACHED_INPUT_CNY_PER_M`。只按服务端有效缓存计数和显式价格结算；缺失/非法缓存字段按未缓存价格。预留继续采用未缓存上界，未知 usage 不退款，旧账目不重估。`BB_AGENT_LEDGER` 可指定跨 Case 共享人民币账本。2026-10-23 按用户要求，个人本地通道默认 `BB_AGENT_MAX_CNY=unlimited`，不设人民币上限，费用仍完整记账；显式正数仍可启用额度。从旧有限额账本切换时记录 `cost_limit_changes`，保留身份和全部费用。开发 CLI 的 `--budget-cny` 可省略或设为 `unlimited`。
- 有正式工作区 manifest 时，校验并执行 allowed_paths / forbidden_paths，禁止优先；策略和 manifest 身份绑定，元数据不能通过修改自身解除约束。
- 开发闭环属于 `tools.development_runner`，不放进正式 Agent 权限。每轮沿用原始源码快照及共同账本，新日志必须绑定当前失败候选。环境错误、超时、不完整产物、重复候选与无修改会停止；失败经验和修改历史送入下一轮，但不能代替重新读取当前源码。
- `.3` checkpoint 不自动迁移到 `.4`；保留旧审计，新批次使用新输出目录。版本号同为 0.5.8 不代表包内容相同，应以 ZIP SHA-256 和方法标识区分。

新增通道以离线协议合同验证为准；本次没有官网 Hosted Smoke 或真实模型修复率成绩。下方旧版本记录保留为历史，涉及旧入口配置和开发能力的描述以本节为准。

- 正式编辑工具使用按 `edit` / `replace` / `create` 区分的参数契约；字段错误有具体纠正提示，参数失败不计为修复方案被否定。
- 错误覆盖识别测试、链接、依赖和符号检查信号；无关长行不再导致整个候选复核被阻止。错误集合支持分页，不在第 128 条停止提取。仍不声称日志识别完备。
- `EvidenceContext` 在上下文变大或预检容量不足时，从实际观察重建模型上下文；完整原始审计仍保存。保持原生调用/结果成组，按当前源码版本合并重叠区间，大区间分片保留。被省略或过期的源码不再授予编辑权限，必要时必须重读。
- `read_lines` 按日志行号读取，保留 Unicode 偏移与 CRLF；`locate_source` 返回路径候选与歧义，不猜测唯一文件。原 `read_context` / `search_text` 继续提供函数或字面关联取证。
- `inspect_build` 分析 Debian/RPM 声明及常见构建文件、生成规则和测试命令，提示新增依赖、后端及链接/参数变化。依赖替代项、版本、架构和 profile 条件保留；包名存在不等于条件已满足。只有显式完整依赖清单才支持缺失判断，未读取文件明确报告缺口。
- `inspect_impact` 从实际差异寻找同类原子操作、SIMD、ABI、生成代码、边界类型及字面引用位置。结果是启发式线索，内部扫描不授予已读权限，也不是语义正确性证明。
- 保存候选、输入、环境、Provider、审计和状态完整性绑定的 `checkpoint.json`。恢复不重置费用和 token 账本；连接失败、未修改完成、有补丁未验证分别记录为真实生成状态。
- 本地条件过滤知识由 7 条增至 9 条，新增通用测试后端与 Cargo 生成代码来源核查；不含固定 Case 补丁或答案。
- `DevelopmentSession` 与 `run_development_loop` 供外部开发验证程序使用：校验候选/环境/日志/产物，区分同一失败、新失败和不完整验证。恢复时重新校验保存结果；回调执行和费用授权由外部程序负责。它们不是正式工具，不代表正式 Agent 已具备构建反馈权限。

### 运行配置与边界

| 变量 | 默认值 | 说明 |
|---|---:|---|
| `BB_AGENT_MAX_ATTEMPTS` | 120 | 显式 HTTP 总上限；移除隐藏的单阶段 24 次和服务商 30 次限制 |
| `BB_AGENT_MAX_SECONDS` | 600 | 可显式增大；不改变官方服务器的运行时限 |
| `BB_AGENT_TOKEN_LIMIT` | 480000 | 累计预算；不再受原 200 万校验上限限制，不是单次上下文长度 |
| `BB_AGENT_MAX_CNY` | unlimited | 个人本地通道不设金额上限；正数启用上限；始终记录估算费用和未知用量 |
| `BB_AGENT_MAX_OUTPUT` | 4096 | 单次输出，在现有 Provider 配置档的 512–16000 范围内；预算不足时尝试缩小输出预留 |
| `BB_AGENT_CONTEXT_BYTES` | 120000 | 模型历史的压缩目标；包含工具定义的实际请求仍做精确预检 |
| `BB_AGENT_TRANSPORT_RETRIES` | 0 | 个人本地通道默认不自动重发连接失败请求；未知用量仍保守记账 |
| `BB_AGENT_PROTOCOL_RETRIES` | 8 | 连续协议错误重试数；0 取消该提前停止条件，其他预算仍生效 |
| `BB_AGENT_REPEATED_ACTION_LIMIT` | 3 | 个人本地通道连续重复无进展的停止阈值；更换 inquiry 措辞或同类无效猜测不算进展，正常新页/新版本仍区别记录；0 取消提前停止 |
| `BB_AGENT_RESUME` | 1 | 从同一候选和账本恢复；不兼容或被篡改的检查点拒绝恢复 |
| `BB_AGENT_SOURCE_MAX_FILE_BYTES` | 1048576 | 源码文件资源配额，可在启动前显式调整；仍按页发送 |
| `BB_AGENT_SOURCE_MAX_TREE_BYTES` | 67108864 | 工作树资源配额，可在启动前显式调整 |
| `BB_AGENT_SOURCE_MAX_FILES` | 20000 | 文件资源配额，可在启动前显式调整 |

单页、单条接口响应、路径/链接检查及资源保护仍保留。大分析条目会明确标记 `entry_truncated`，按引用位置通过源码分页继续读取，不能把摘要当成完整约束。普通有限额配置不能放大既有账本的费用、调用数或时间/token 配额；显式 `unlimited` 是取消金额上限的配置，修改会留痕，仍保留旧账目。取消金额上限不重置时间/Token/HTTP限制。设置环境变量不等于获得模型调用或官方平台权限。无进展停止记为 `no_progress` 失败，不是构建环境故障或已验证修复。

内部报告 `generation_state` 区分 `analysis_incomplete`、`interrupted_with_candidate`、`no_change_unverified`、`candidate_unverified`。协议的 `status: completed` 只表示流程结束，不能解释为修复通过。冻结的旧批次脚本不能不加修改地复用为 0.5.8 运行器。

### 验证

在 Agent 目录运行 `python -m unittest discover -s src/tests -q`。新增测试使用临时工作区、脚本化 Provider 和真实工具/账本，覆盖参数纠错、跨语言定位、依赖条件、上下文省略、原生协议组、断点校验、预算与开发反馈；不调用模型或目标构建。实际成功率需要冻结新版本后独立验证，离线测试不等于 60% 修复率。

## 历史版本说明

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

历史 0.5.5 正式入口 `python -m src.main` 使用 `direct_controller.py`，当时方法标识为 `initial-evidence-direct.3`。根据初始日志和当前源码自主调用工具，不要求旧版 diagnosis/gap 表单。完整历史保存在审计中，模型请求使用版本化证据投影；省略、截断和未验证状态均显式记录。无法发送请求时保留候选并诚实结束，不额外调用模型生成协议完成文件。

### 0.5.8 取证闭环补充（2026-10-20，版本号不变）

`inquiry_state.py` 保存稳定的问题 ID、实际工具证据 ID、模型判断、辨别动作和修改依据。初始错误自动成为待解释问题；可通过 `open_issue` 或读取工具的 `inquiry: {question, purpose}` 创建问题，也可用 `{issue_id, purpose}` 指定已有目标。未指定时继承当前焦点或作为探索，独立批量读取使用批次开始时的焦点，避免互相误关联。

`update_issue` 的支持/反驳判断必须引用实际可见的源码或初始日志证据；定位、静态分析和外部知识仅是线索。程序检查出处、范围和版本，不验证语义推断。源码变化使依赖它的判断待复核；重新读取可以恢复证据，但不会自动恢复旧判断。`inspect_inquiry` 分页查看 issues/evidence/patches/probes/history，完整状态留在审计和 checkpoint 中。证据 ID 和历史摘要均不授予源码编辑权限。

`apply_edits` 可在同一次请求中附带 `basis: [{issue_id, evidence_ids, explanation}]`，不要求额外诊断回合。旧的编辑原因接口继续接受，候选自审必须补充每个问题的解释。`review_candidate` 的 `issue_reviews` 使用单个 `issue_id` 或显式的一组 `issue_ids`，给出 addressed/downstream/unrelated/unresolved、reason 和 evidence_ids。相同候选可通过非 ready 审查积累分页解释；有未解释或 unresolved 问题不能标记 ready。新问题或诊断变化会使旧自审失效。前序修改的证据仅作为明确标注的历史依据，不能冒充当前源码。候选仍可带未验证/证据不足状态诚实结束，不强迫修改。

`inspect_relations` 提供符号/文件名的词法定义、声明、引用、模板和生成规则线索，支持分页和文件版本。生成输出缺失时可转向输入、生成器规则和消费者；不运行生成器，不声称具备完整调用图。不可读文件、排除的非文本路径、歧义和扫描范围明确返回。

停滞状态按问题和实际证据覆盖范围统计，不把换一种表述或重复读取算成新增观察；返回更换辨别动作的建议，不增加每个问题或假设数量的小硬上限。参数/证据关联错误不会污染补丁拒绝记忆。新增正式工具均不执行 shell、构建或网络访问。

此补充修改了 checkpoint 方法标识，上一轮 `.2` 的 checkpoint 不自动迁移；新批次使用全新运行输出目录，保留旧审计。版本号仍是 0.5.8，发布目录/文件名区分两轮代码。真实修复率仍需后续独立构建测试。

**协议边界：**按参赛页面的 v0.1 / Starter Kit rc.3 说明，构建反馈是尚未提供的计划功能。Agent 不启动构建，不接收本轮修改后的构建日志，不依赖主机脚本、SSH、Docker Socket、编译器或安装包权限。`status: completed` 只表示尝试完成，绝不表示修复通过。旧版 `controller.py` 及开发反馈模块保留用于比较和回归，不是当前入口的执行路径。

**本地验证：**先从原始 Case 创建全新工作区，执行同一个正式入口；进程退出后，宿主测试程序提取实际差异、在干净源码上重放并执行目标架构构建。验证输出不得反馈给本次 Agent。不把跨代码版本的多次开发试跑累计成一次自主修复成功。正式成绩仍由赛事系统给出。

**能力与限制：**使用统一流程处理不同语言、包格式与目标架构，不按 Case ID/包名选择答案。支持文本局部修改、完整文件替换和新建；保留哈希/当前可见已读范围校验、事务恢复、防测试绕过检查及 Python 语法检查。其他语言不在 Agent 内执行编译检查。构建分析是声明级、关系分析是启发式；证据压缩及接口纠错不保证修复成功，0.5.8 的真实修复率尚未测定。

当前配置以本文件开头的 0.5.8 表格为准；下文旧版实验参数仅作为历史记录。`BB_AGENT_CHECKPOINT_ROUNDS`、`BB_AGENT_CONVERGENCE_FRACTION` 仅为旧流程配置。凭据只通过允许的运行环境注入，不能打包；本地支持某变量不证明官方平台会注入它。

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
