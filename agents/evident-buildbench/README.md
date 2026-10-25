# EvidenT Build-Bench 0.1.10-layered.1

## 官方适配与调查诊断整合

保留官方 `task.json` 和显式 development 入口，复用单一 `AutoRepairClient` / feedback-v2 三轮循环。
续轮嵌套参数与直接调用共用严格校验，错误返回字段和纠正提示；纠正不增加轮次、不返还活动时间或调用额度。
用量事实单独记录 complete/partial/missing/invalid；收到响应、可执行性、已知用量和账本状态相互独立，重试策略不变。

同一 EvidenceState 持有 Investigation，保存证据引用、假设版本、事件、修复声明与失败迁移。
已有证据优先用 `read_diagnostics` 分页读取；连续阅读停滞时最多两次定向纠正提示，不强迫猜测性编辑。
development 宿主通过 `get_diagnostic_capabilities` / `request_diagnostic` 提供受控失败步骤诊断；正式入口明确不支持生成诊断。
宿主 profile 必须显式配置 `failure_capture` 的 `code_root`、`tools_root`、完整 `pins`，基线及候选构建分别导出现场。
宿主需已有固定 `EVIDENT_DIAGNOSTIC_IMAGE=sha256:...` 和冻结原生工具；缺少现场、描述符上下文、匹配架构或工具时返回 unavailable，不编造栈。
只有正式构建等待免计时，调查、预检、审查及纠正均计入活动预算；诊断不会自动重跑模型阶段。
候选先导出与干净重放，再做隔离 Automake 检查；未知条件只提示，确定输入不一致或明确脚本错误阻止提交。
构建通过与有效修复仍分别报告，独立功能/ABI/源架构验收要求不变。

## 三家本地模型统一配置

本地 Chat Completions 统一读取 `BB_MODEL_BASE_URL`、`BB_MODEL_NAME`、`BB_MODEL_TOKEN_FILE`。
额外显式设置 `BB_MODEL_PROVIDER=deepseek|longcat|novacode`，选择对应的参数、重试与计费策略。
没有这个选择时，BB 配置仍走官方模式；不会根据地址或残留的 `EVIDENT_PROVIDER` 猜测本地策略。
配置不完整或模型/地址不匹配会在请求前失败，不回退其它凭据。

| BB_MODEL_PROVIDER | BB_MODEL_BASE_URL | BB_MODEL_NAME | 默认计费 | 超时重试次数 |
| --- | --- | --- | --- | --- |
| deepseek | `https://api.deepseek.com/v1` | `deepseek-flash` | metered | 0 |
| longcat | `https://api.longcat.chat/openai/v1` | `LongCat-2.0` | metered | 0 |
| novacode | `https://ai.novacode.top/v1` | `gpt-5.6-luna` | usage_only | 2 |

`BB_MODEL_TOKEN_FILE` 指向外部 UTF-8 纯文本凭据文件，不可直接指向 LongCat 的加密 XML。
密钥不放入源码、模型 profile 或 Agent 包。旧供应商变量在新本地 Chat 模式下不参与配置。
DeepSeek/LongCat 使用 `max_tokens=16000`；DeepSeek 设置 `reasoning_effort=none`，
LongCat 设置 `thinking={"type":"disabled"}`。NovaCode 使用 `max_completion_tokens=16000`、
`reasoning_effort=none`，三家保持非流式、单结果与原生工具回执配对。

NovaCode 本次实测会忽略 Chat 的两种输出额度字段，原 Responses 的 max_output_tokens 也出现相同行为。
因此本地 Chat 适配器在按实际用量记账、通过原有完整性校验后，对完整且合法的超额回复仅记录
`model_output_limit_ignored` 告警，继续原工具执行与修复循环，不因 token 数超额提前结束或新增重试。
告警同步写入运行日志及当前 wire 目录的 `*-warning.json`，只含供应商档位和请求/实际 token 数，
不包含凭据或回复内容；告警文件写入失败不改变合法回复的处理。
真正截断（`finish_reason=length`）、拒答、内容过滤及非法回复格式继续按原策略失败，不执行部分工具。
服务端已生成的 token 仍会消耗用量，客户端无法保证服务端的生成额度；原时间监督、重试、
账本结算及金额未知状态保持，默认请求额度仍为 16000。

`BB_MODEL_BILLING_MODE` 保留原有选择：DeepSeek 支持 metered/usage_only，LongCat 保留 metered，
NovaCode 默认 usage_only，选 metered 时必须提供三个明确单价。单价变量为
`BB_MODEL_INPUT_CNY_PER_M`、`BB_MODEL_CACHED_INPUT_CNY_PER_M`、`BB_MODEL_OUTPUT_CNY_PER_M`；
DeepSeek/LongCat 默认值仍为 2/0.04/8 元每百万 token。缺失用量保留未结算预留，截断回复先按已知用量
结算再报错，不执行部分工具。usage_only 记录实际 token，金额未知，不冒充零成本。

NovaCode 继续支持 `BB_MODEL_TIMEOUT_RETRIES=0|1|2`（默认 2），只重试超时；
`BB_MODEL_HTTPS_PROXY` 对应原 NovaCode 显式 HTTP 代理配置。DeepSeek/LongCat 不开放新增重试或代理策略。
原有单次请求超时、活动预算、墙钟监督、账本额度和修复循环均继续生效。

### 批量启动器

新本地 `tools.evident_eval.official_suite` profile 显式增加 `model_protocol="chat_completions"`，
同时提供 `provider`、`base_url`、`model`、`billing_mode`、`key_file`；如需保留当前 DeepSeek 批次的
usage_only 策略，profile 继续写 `billing_mode="usage_only"`。`timeout_retries`、三个单价和
`https_proxy` 会随连接配置一起冻结，执行时生成对应 `BB_MODEL_*`，不继承其它供应商残留变量。
未配置本地 profile 的新批次仍默认官方模式；无新协议字段的历史冻结批次继续使用 Responses。
新批次默认生成 STOP，准备和检查不会执行模型或构建，已有冻结目录不原地改写。

LongCat 等本地 profile 也可用 `key_env="LONGCAT_API_KEY"` 代替 `key_file`。
Linux 启动器在执行期间创建权限 0600 的匿名内存文件，用 `/proc/父进程/fd/描述符` 将凭据提供给
受监督的 Agent 子进程；退出后关闭，批次仅保存来源名称。`--credential-stdin` 可读取
`{"key":"..."}` 到临时环境，调用结束恢复原环境；适合由 Windows 已有 SecureString XML 加载器
解密后通过管道传给 WSL，不在命令参数中填写明文密钥。

通用 `tools.evident_eval.runner` 的新 profile 使用
`provider={"name":"longcat","model":"LongCat-2.0","protocol":"chat_completions", ...}`，
`provider.base_url` 与 `provider.key_file` 指定连接和文件凭据；未提供 key_file 时读取同名供应商
API_KEY 环境变量，并在运行期间转换为匿名凭据文件。旧 Responses profile 和冻结记录保持兼容。

## 当前版本：官方 task.json 输入与安全启动诊断

支持官方 Runner 的 `input/task.json`（schema_version、case_id、worktree、initial_build_log），
固定逻辑路径映射到 `BB_WORKSPACE`，继续拒绝软链接和越界路径。官方输入未声明架构时记录
`unspecified`，由实际工作树、manifest 与日志提供依据；仅此格式补充通用包格式提示，
允许按证据处理 RPM `.spec`，不内置 hello 或其它案例的修复。

`input/case.json` 存在时优先沿用原有输入格式、架构规范化和 Debian 提示；旧输入损坏时
不会静默切换到 task.json。现有三轮宿主反馈、唯一修复循环、本地模型配置和时间限制保持。

启动异常在标准输出中记录阶段、异常类型和受控原因码；可安全写入时，在 `output/startup-error.json`
保存同样的诊断。阶段包括依赖加载、运行预算、输入加载、账本、模型、控制器初始化与结果写入。
不写入异常原文、凭据、模型地址或任意输入内容；失败继续非零退出，不伪造 completed。
诊断目录或文件为软链接、目标文件为硬链接时不写入诊断，保留标准输出。

前版 0.1.6-official.1 已上传并在 Hosted Smoke 的 Agent 阶段失败，离线复现发现 task.json
输入缺口。本版先做阻断网络的离线回归，再重新打包验证；官网实际结果以该版本的提交记录为准。

## 官方 Chat Completions 适配

新增独立的官方模型适配器，复用原有 `AutoRepairClient` 修复循环、全文/局部编辑工具、
证据记录、正式入口监督和 1200/1140/1190 秒时间限制。没有增加第二个修复循环。
离线 fixture 与本地打包验证不调用真实模型或构建，不能证明官方模型调用成功或修复有效。

### 官方配置与接口

平台注入以下三个变量时自动选择官方适配器；也可用 `EVIDENT_PROVIDER=official` 显式要求该模式：

| 变量 | 用途 |
| --- | --- |
| `BB_MODEL_BASE_URL` | 已包含 `/v1` 的基地址，适配器请求其 `/chat/completions` |
| `BB_MODEL_NAME` | 原样传递的官方模型别名 |
| `BB_MODEL_TOKEN_FILE` | 只读短期凭证文件路径，运行时读取，不写入包或日志 |

任意一个官方变量存在时，都必须提供完整有效的官方配置；配置缺失不会回退个人服务。
未显式指定 `BB_MODEL_PROVIDER` 时，官方配置优先于残留的本地供应商选择。
新的本地 Chat 实验按上表显式配置；旧本地 Responses 实验须清除残留的 `BB_MODEL_*`。
官方 HTTP 客户端禁用环境代理和全部HTTP重定向，凭证只发往注入的地址，不使用个人端点或个人代理。

官方模式使用非流式 Chat Completions，显式设置 `store=false`、`n=1`、
`parallel_tool_calls=false`、`max_completion_tokens=16000`。输出额度上限为32768，
请求体按实际UTF-8字节限制为16MiB。超限在记账和传输前报错，不静默截断证据。
工具声明、assistant工具调用和带原始ID的tool回执在适配层转换；控制器仍使用原来的内部表示。
只有完整结束且用量可确认的响应才会交给控制器；截断、拒答和失败响应不会执行部分工具。

官方模式没有自动重试，并拒绝同一个适配器上的并发模型请求。超时、断流、HTTP错误或响应/用量不完整后，
该通道停止新增调用，避免迟到传输与新请求重叠。现有单请求墙钟监督和剩余时间约束继续生效。
官方模型只记录真实token用量和未定价调用，不套用DeepSeek/LongCat单价，也不因旧金额账本余额不足而拒绝调用。

### 保留的本地模型配置

未提供官方变量时，原有默认DeepSeek、`EVIDENT_PROVIDER=longcat`、
`EVIDENT_PROVIDER=novacode`配置、端点、凭证读取、计价和重试策略保持不变。
默认DeepSeek/LongCat不自动重试；NovaCode沿用`NOVACODE_TIMEOUT_RETRIES`，默认两次。
这些本地设置不会用于官方模式。`src.local_eval`及feedback-v1/v2仍仅服务本地宿主，
正式`src.main`不依赖宿主反馈文件，也不会主动请求官方构建。

新增离线测试：`python -B -m unittest discover -s tests -p 'test_official*.py' -v`。
其中正式入口测试只替换外部HTTP响应，实际执行生产入口、控制器、编辑、账本与监督代码。

## 本地开发：三轮反馈协议 v2（沿用0.1.5）

新独立批次显式选择 `agent-feedback-v2`，仍由一个 `AutoRepairClient` 进程掌管最多三轮修复。
`repair_round`、唯一 `validation_id`、实际 `build_attempt` 分开记录；预检拒绝可在本轮剩余预算内纠正。
第二轮没有构建不妨碍合法进入第三轮，但续轮必须有具体可获取证据或可执行纠错动作，不能只说继续分析。

宿主先完成补丁/符号/受保护测试检查、干净重放和源码导出，再启动官方目标构建；构建结果、补丁审查、
独立功能/ABI/源架构回归及有效修复结论分别保留。构建通过但审查确定不合格时，反馈交回下一轮；
审查预算耗尽时可在下一轮仅完成审查，不重复构建同一候选。缺少必需验收仍记待验收。

普通查询、预检、审查和纠错继续消耗本轮活动预算，只有正式构建的明确起止阶段排除计时。
落盘后的结束事件会校正暂估等待；不可覆盖的 `runtime-rounds` 记录保证无构建轮次也可追溯。
源文件编辑仍同步执行，模型传输的迟到回复保留在私有队列；阻塞调用由宿主终止整个进程组，不冒险续轮。

`query_dependencies` 只查询当前案例锁定包的清单及哈希，不宣称实际安装；`read_diagnostics` 仅读取已有日志，
不重新执行诊断。competition 或旧宿主能力不可用时如实降级，不开放 shell 或 Docker Socket。
`continue_repair` 在普通交互中记录具体下一步，不增加工具轮数或模型调用预算。

DeepSeek 沿用供应商 `deepseek-flash` Responses 接口和原有重试策略；保留脱敏接口诊断。
旧 `agent-feedback-v1` 路径兼容保留，不迁移历史冻结批次。以下 `.6` 与 v1 内容为版本沿革，
其中“无新候选即结束”“构建成功即结束”的行为仅描述旧协议。

## 双对话整合（2026-10-22）

合并保留局部编辑、内部软链接读取、分析收敛与符号表策略，以及原生三轮官方反馈。
原生 `AutoRepairClient` 是唯一修复循环；宿主仅执行验证和监督。
第二轮及第三轮的强制结束原因按该轮起点判断是否有新修改，不把前轮保留的补丁误报成本轮新候选。
整批 `candidate_status=modified` 与本轮 `*_no_candidate` 可以同时出现：前者表示仍保留既有修改，
后者表示本轮没有新增修改。此时停止，不重复验证相同候选。

## 分析收敛与有依据的候选交付

第20轮常规工具交互后，本次尝试仍无净修改时，控制器发送一次收敛提醒：归纳当前错误、
日志/源码依据和具体缺口；已有可实施假设时转入最小编辑并交外部验证，缺证时只补读相关信息。
连续3次搜索没有命中时也会提醒收敛，每次尝试最多提醒一次；成功的完整读取或实际编辑会
中断这段空搜索计数。提醒不会关闭工具、强制胡改或扩大30轮/1200秒预算。

提示词明确允许提交有依据但尚未验证的候选，不能把缺少候选构建结果当成不动手的唯一理由。
允许基于符号差异和相关源码维护 Debian `.symbols` 元数据，继续执行 `dpkg-gensymbols`；
禁止盲删缺失项、全部改成可选、降低检查级别，或掩盖真实公开接口丢失。构建通过后，ABI
和下游功能仍待审查。该策略通用于案例，不内置公开案例补丁。

轨迹记录 `decision_guidance`，结果记录 `decision_policy_version=evidence-to-candidate-v1`。
被轮数上限或停滞强制结束时，`stop_reason` 区分 `tool_round_limit_no_candidate`、
`stagnation_no_candidate` 以及已保留候选的对应状态，避免全部写成主动 `model_finish`。

## 复用原生循环的官方反馈（2026-10-22）

新准备的官方十例批次冻结 `repair_protocol=agent-feedback-v1`、`repair_rounds=3`，按案例串行执行：
修复一次 → 官方验证 → 将新失败日志及修改历史交回 Agent → 第二轮 → 验证 → 必要时第三轮。
构建通过即停止，结果仍须审查功能、ABI、源架构回归和补丁语义。无新候选、重复候选、
环境故障或模型错误会单独记录并停止该案例，不盲目重复付费。

本地入口 `python -m src.local_eval` 只启动一个原有 `AutoRepairClient`，使用 development
循环及 `EvidenceState`，通过 `feedback_backend=FeedbackProxy` 请求外部验证。宿主的
`OfficialFeedbackBackend` 校验候选哈希、调用原官方工具并返回完整日志和制品证据；宿主
不决定修复轮次。新写的 `official_rounds.py` 外层三轮循环及重新启动Agent的路径已移除。

每轮 Agent 最多 1200 秒、30轮常规工具交互；每轮软限1140秒、硬限1190秒，保留收尾余量。
构建等待从Agent预算中排除，官方验证沿用冻结构建超时独立计时；下一修复轮重新计时。
宿主监督同一Agent进程的活动阶段，阻塞模型/工具仍会被硬停止，不通过扩大整段超时规避限制。
同一工作树、修改历史和模型用量账本跨轮保留。`native-agent/workspace/output/rounds/NNN`
保存每轮轨迹和状态，`native-agent/rounds/NNN` 保存验证时源码快照及官方结果。
Agent代理只发送候选标识，不获取Docker接口，不导入或执行官方验证器。

正式 `python -m src.main` 仍为competition单次交付；不把本地多轮评测当作赛事平台能力。
历史冻结批次不原地改变；缺少 `repair_rounds` 的旧批次仍按原单轮执行。旧外层三轮配置
禁止由新执行器直接继续，必须用新代码和新 ZIP 准备独立批次。此次没有启动真实案例或模型请求。

## 局部编辑接口 local-exact-v1

先用 `get_file_content_tool` 读取文件，工具返回实例内有效的短 `version_id`；再调用
`edit_file_tool`，只提交 `file_path`、`version_id` 和 `replacements` 数组。
每项包含 `old_text` 和 `new_text`，不需要模型抄写完整哈希或重传整份大文件。

例如：`{"file_path":"debian/rules","version_id":"使用读取返回的编号","replacements":[{"old_text":"完整旧片段","new_text":"新片段"}]}`。
旧片段必须在当前文件中精确出现一次，空格和换行也要匹配；多个片段全部按原始版本定位，
不得重叠。全部合法才原子保存，并返回实际 diff、前后哈希和新编号。无变化返回 `changed=false`，
不登记编辑进展。失败返回错误码与 `recovery`，可重读、补充上下文或如实结束。
版本编号只在当前工具实例内有效；同内容重复读取复用编号，写入或检测到变化后旧编号失效。

保留 UTF-8、CRLF、末尾换行、权限、路径边界、软硬链接写入、空文件和异常缩减保护。
旧 `modify_file_tool` 仍可使用，但必须提交完整文件和当前哈希。单文件多项修改全成或全不成，
不提供跨文件事务。每个案例必须保持单写入者；写前再检查可以发现已发生的变化，
不能保证阻止所有外部进程在检查与替换之间竞争写入。

`case-result.json` 记录 `edit_interface_version=local-exact-v1`；失败、无候选、构建通过及有效修复继续分别判断。

### 源码内部软链接的读取

读取、目录列举和搜索允许跟随真实目标仍在源码根目录内的软链接，支持文件及目录链接。
读取返回 `resolved_path`，搜索结果也使用真实的源码相对路径；需要修改时，用这个路径和
读取返回的版本编号编辑。通过链接别名写入仍会被拒绝，不修改链接本身。
越界链接、指向 `.git`/`.pc` 的链接、失效链接及循环链接不能读取；递归搜索跳过这些链接，
并对真实目标去重以避免循环。硬链接保护保持不变。每个案例仍要求单写入者；这些路径检查
不承诺抵抗其他进程在检查后立即替换目录的文件系统竞争。

## 官方十例的独立 DeepSeek 配置

宿主执行器 `tools.evident_eval.official_suite` 支持通过 `--model-profile` 为新批次选择
DeepSeek 官方 `deepseek-flash`，端点固定为 `https://api.deepseek.com/responses`。
新批次独立复制和冻结模型配置、Agent ZIP、宿主代码、源码及验证配置；不会修改旧 Luna 批次。
准备后保留 `STOP`。`--check-ready` 不调用模型或构建；`--preflight` 只核对冻结依赖，
不编译源码；真实案例执行必须另行明确启用。

DeepSeek 可通过 `DEEPSEEK_API_KEY_FILE` 读取私有凭据，或通过 `DEEPSEEK_API_KEY` 提供。
新批次显式设置 `DEEPSEEK_BILLING_MODE=usage_only`，只记录请求和 token，费用未知时不沿用
其他模型价格，也不使用旧金额账本。旧调用未设置该选项时保持原计费行为。
执行器只传递选定 Provider 的密钥文件路径，清除其他模型的环境覆盖；密钥不写入配置和 ZIP。
推理设置保持 `reasoning.effort=none`、输出上限 16000，DeepSeek 不自动重试。
可在独立配置中指定单例串行、2 CPU、CPU 集合和 8 GiB；官方原始材料保持只读。

## NovaCode gpt-5.6-luna

新增独立 Provider，保留 DeepSeek/LongCat 的选择方式和默认设置。选择方式：

```bash
export EVIDENT_PROVIDER=novacode
export NOVACODE_MODEL=gpt-5.6-luna
export NOVACODE_API_KEY_FILE=/home/wzy/.config/buildbench/novacode.key
export NOVACODE_BILLING_MODE=usage_only
python -m src.main
```

密钥也可由 `NOVACODE_API_KEY` 提供，优先于文件。模型及接口严格匹配
`gpt-5.6-luna`、`https://ai.novacode.top/v1/responses`，不自动改用其他模型或服务。
按照用户要求，NovaCode 默认只记录请求和 token 用量，不执行金额限制；账本记录
`status=unpriced`、`cost_cny=null`、`cost_complete=false`。已有 `spent_cny`
只表示已知费用，不代表此次请求免费。失败请求用量未知时同样保留记录。
旧 Provider 的金额预留和限制不变。

需要按金额计费时，显式设置 `NOVACODE_BILLING_MODE=metered`，并提供
`NOVACODE_INPUT_CNY_PER_M`、`NOVACODE_CACHED_INPUT_CNY_PER_M`、
`NOVACODE_OUTPUT_CNY_PER_M` 三项人民币每百万 token 单价；不会默认沿用旧单价。

WSL 可直接连接；如某次运行确需代理，可仅为该 Provider 设置
`NOVACODE_HTTPS_PROXY=http://可访问代理地址:端口`。不会修改系统代理或自动启动转发服务。
Responses 请求设置 `store=false`；NovaCode 沿用现有超时最多重试两次的策略，保留监督进程和时间预算。
本次验证为合成工具往返与离线回归，没有运行 libbpp-core、libunwind。

此版本在 `evident-baseline` 分支的 `31e7d00`（原 Agent 0.1.3）上增加运行时间限制。基于 zcyyc/EvidenT 上游提交 `5eb128f95159edd91aa86ec0c02c7828f03b70ac`，MIT 许可见 `src/LICENSE`。保留单一修复循环、四类证据状态和受保护的完整文件编辑。

## 启动与目录

使用 Python 3.11 标准库，正式入口为 `python -m src.main`。通过 `BB_WORKSPACE` 指定工作区，默认 `/workspace`；读取只读 `input/`，修改 `work/repo/`，结果和诊断写入 `output/`。正常完成写出 `agent-result.json`；构建是否成功仍依据独立验证，不能由 completed 推断。

## 时间限制

- 从入口模块加载开始统一计时，包含工作进程启动、初始化、模型请求、工具操作与收尾。
- 默认总预算 1200 秒；1140 秒停止新增工作，保留已应用的修改并写出结果，停止原因为 `time_budget_exhausted`，不再请求模型 finish。
- 1190 秒仍未结束时，由入口监督进程强制终止工作进程。Linux 同时终止该进程组；退出码 124，写出 `runtime-error.json`，不留下成功完成记录。强制终止可能无法保存完整轨迹。
- 单次模型请求默认最多 180 秒，并取剩余工作时间和 600 秒上限的较小值；墙钟等待覆盖完整响应，防止慢速持续收包绕过 socket 超时。官方模式及默认DeepSeek/LongCat超时或断流不自动重试；本地NovaCode保留其独立的超时重试配置。输出截断不自动再生成，未完成的工具调用不执行。
- 文件遍历和搜索定期检查截止时间，阻塞 I/O 由监督进程兜底。已完成的文件修改仍采用原子替换与哈希保护。
- `EVIDENT_RUN_SECONDS` 只允许将总预算缩短为正数，不允许超过 1200 秒或使用 NaN/无穷大。两个停止阈值等比例缩短，适合快速测试。
- 必须通过正式入口获得进程终止保障；直接调用内部 `AutoRepairClient.run()` 或 `run_worker()` 不会创建监督进程。历史宿主多案例运行器尚未迁移到监督入口，不作为本次时间限制验收路径，也不得把其整例构建耗时等同于 Agent 运行时间。

上述数值针对已确认的 Hosted Smoke 时间策略，正式评测设置以组织方公告为准。

## 模型与费用

本地模式沿用 baseline 模型接口：默认读取 `DEEPSEEK_API_KEY` 使用 DeepSeek Responses；设 `EVIDENT_PROVIDER=longcat` 时读取 `LONGCAT_API_KEY`，使用 LongCat-2.0 Responses。官方 Chat Completions 模式及其未定价用量记录见本文开头。当前离线验证不能作为 Hosted Smoke 通过证明。凭证仅在运行时提供，不写入提交包。

默认费用预算 30 元；`EVIDENT_LEDGER` 可指定共享账本。每次调用先预留费用，用量未知时保留全部预留，缓存费用只根据已验证用量结算。预算是保守估算，不是供应商账单。

## 修复与验证边界

完整文件替换拒绝清空非空文件，并拒绝对大文件进行缺失大半内容的可疑替换；这是片段防护，不是功能正确性证明。竞赛模式不启动 Docker，缺少外部验证时保持 unverified。开发模式使用绑定候选哈希的宿主构建回调；显式配置的宿主可执行受控诊断，诊断副本隔离，宿主不修改 Agent 源码工作区。

## 测试

在本 Agent 目录执行 `python -B -m unittest discover -s tests -q`。`tests/test_runtime.py` 覆盖累计超时、初始化共享预算、收尾保留修改、阻塞请求、禁止重试以及通过正式模块入口终止阻塞进程。

本地测试不调用真实模型、不运行真实软件包构建；官网 Hosted Smoke 结果单独记录，不与离线通过混同。提交 ZIP 仅包含 agent.yaml、requirements.lock、README.md 与 src，不含测试、凭证、费用账本和案例源码。

## 分层取证 0.1.10-layered.1

宿主配置 `failure_capture.trace_mode` 接受 `off`、`basic`、`failure_detail`，默认 `failure_detail`。该策略与规则哈希进入冻结身份；不接受环境变量覆盖，旧 `detailed` 连续详细策略明确拒绝。`basic` 与 `failure_detail` 的正式构建都只采集有限进程、命令、目录和退出事实；成功后不启动诊断。只有 `failure_detail` 的具名诊断入口允许对证明完整、冻结且隔离的失败现场执行既有模板，仍受两次诊断、活动时间、2GiB现场和既有输出预算限制。

正式目标退出/信号来自独立可信监督器；观察器、视图或收据故障单独记录。不同可信终态保留原始证据并阻断，不选择先到结果。官方原始构建日志由官方CLI管理，Agent使用单独只读派生视图；视图截断或不可读不代表原日志不存在。冻结现场不完整时只读材料和明确缺口，不猜测初始目录、根或完整进程树。

生产重放合同列表仍为空。已验证能力仅是测试中固定的原生AMD64合同；ARM目标语义对照与“无合同拒绝”不构成通用ARM重放支持。历史连续详细模式的超时和丢弃证据保留为未通过。版本戳不表示68项验收、最终完整回归、Hosted Smoke或真实修复已通过；最终同源验收结果由仓库外账本记录。
