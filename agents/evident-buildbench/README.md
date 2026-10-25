# EvidenT Build-Bench 0.1.5-official.2


## 官方模型接口适配

从 `evident-baseline-local-20261022` 的 `476e647f` 最小适配；选择性复用 `a43fb11` 的官方传输实现。
修复控制器、提示词文件、局部编辑、开发态三轮反馈、架构支持和运行时监督保持基线内容；不合入新版调查或分层取证功能。

入口检测 `BB_MODEL_BASE_URL`、`BB_MODEL_NAME`、`BB_MODEL_TOKEN_FILE`，任一出现即优先使用官方通道；
部分缺失或凭证不可读时明确失败，不回退个人模型。也可显式设 `EVIDENT_PROVIDER=official`。
SDK 未引入，继续使用标准库 HTTP，向含 `/v1` 的注入地址发送 Chat Completions。
保留内部工具/消息格式，在边界转换 Chat tool_calls 和 tool_call_id；官方参数 store=false、n=1、
parallel_tool_calls=false，无自动重试、无同 Case 并发。请求上限16MiB，输出保持原16000 tokens（官方最多32768）。
非流式响应完整校验 finish_reason、usage、拒答和工具格式后才交给原循环执行；失败后停止官方通道。
官方用量记为 unpriced，不使用私人供应商单价。wire 仅保存请求计数、输出上限、用量及安全错误元数据，
不保存提示词、源码、响应正文或凭证。原有 case-result/trajectory 仍记录 Agent 修复过程，按原方案存放在 output。

正式 `python -m src.main` 保持 competition 单次候选交付，不连接开发宿主构建接口。
修改应用到 `/workspace/work/repo`，退出后由平台独立验证。运行总预算1200秒、软停止1140秒、监督终止1190秒；
单次请求保持180秒保守默认，同时受600秒官方上限和剩余运行时间约束。

提交目录仅含 `agent.yaml`、`requirements.lock`、`README.md`、`src/`，不直接打包 tests/ 或仓库顶层 tools/。
本地模型模拟测试不代表 Hosted Smoke；官方模型调用成功与独立修复验证均通过后，才取得冒烟资格。
不含官方配置时，原有 DeepSeek、LongCat、NovaCode 配置、计费与重试行为保持不变。

## 官方输入兼容（0.1.5-official.2）

官网实测确认 Runner 提供 `input/task.json`，`work/repo` 包含 Case 外层目录。输入适配器保留原
`case.json` 优先级和架构规范化；不存在 case.json 时解析 schema_version=0.1 的 task.json，校验固定逻辑路径。
未提供架构时保留 unspecified，禁止猜测。官方 task 模式仅在模型适配边界补充工作区说明：
包源码和 recipe 位于 `input/`，按真实日志/文件识别 Debian、RPM 等格式，只修改 input/，
不套用旧 Debian-only 前提。task 模式对两个写工具均强制 input/ 边界，外层元数据仍可读取，旧模式不加此边界。没有硬编码 hello 修复、预制补丁或案例特定答案。

首个 0.1.5-official.1 ZIP 的真实冒烟在输入加载阶段失败，未调用模型；已保留失败证据。
本版本增加真实 task.json 格式的单元与正式入口测试，独立修复结果仍需平台验收。

## 保留能力：本地三轮反馈协议 v2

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

DeepSeek 沿用已配置的官方 `deepseek-flash` Responses 接口和原有重试策略；只增加脱敏接口诊断。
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
- 单次模型请求默认最多 180 秒，并取剩余工作时间和 600 秒上限的较小值；墙钟等待覆盖完整响应，防止慢速持续收包绕过 socket 超时。超时或断流不自动重试，输出截断也不自动再生成，未完成的工具调用不执行。
- 文件遍历和搜索定期检查截止时间，阻塞 I/O 由监督进程兜底。已完成的文件修改仍采用原子替换与哈希保护。
- `EVIDENT_RUN_SECONDS` 只允许将总预算缩短为正数，不允许超过 1200 秒或使用 NaN/无穷大。两个停止阈值等比例缩短，适合快速测试。
- 必须通过正式入口获得进程终止保障；直接调用内部 `AutoRepairClient.run()` 或 `run_worker()` 不会创建监督进程。历史宿主多案例运行器尚未迁移到监督入口，不作为本次时间限制验收路径，也不得把其整例构建耗时等同于 Agent 运行时间。

上述数值针对已确认的 Hosted Smoke 时间策略，正式评测设置以组织方公告为准。

## 模型与费用

沿用 baseline 模型接口：默认读取 `DEEPSEEK_API_KEY` 使用 DeepSeek Responses；设 `EVIDENT_PROVIDER=longcat` 时读取 `LONGCAT_API_KEY`，使用 LongCat-2.0 Responses。没有官方配置时仍使用原私人模型通道；官方 Chat Completions 适配见本文开头，真实 Hosted Smoke 状态以独立验收记录为准。凭证仅在运行时提供，不写入提交包。

默认费用预算 30 元；`EVIDENT_LEDGER` 可指定共享账本。每次调用先预留费用，用量未知时保留全部预留，缓存费用只根据已验证用量结算。预算是保守估算，不是供应商账单。

## 修复与验证边界

完整文件替换拒绝清空非空文件，并拒绝对大文件进行缺失大半内容的可疑替换；这是片段防护，不是功能正确性证明。竞赛模式不启动 Docker，缺少外部验证时保持 unverified。开发模式使用绑定候选哈希的宿主构建回调；宿主不负责诊断或修改源码。

## 测试

在本 Agent 目录执行 `python -B -m unittest discover -s tests -q`。`tests/test_runtime.py` 覆盖累计超时、初始化共享预算、收尾保留修改、阻塞请求、禁止重试以及通过正式模块入口终止阻塞进程。

本次测试不调用真实模型、不运行真实软件包构建；未上传官网或运行 Hosted Smoke、bb ready。提交 ZIP 仅包含 agent.yaml、requirements.lock、README.md 与 src，不含测试、凭证、费用账本和案例源码。
