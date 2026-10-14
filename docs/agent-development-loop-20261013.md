# 正式 Agent 开发改进循环

本轮继续 `feature/fullfile-evident-success-first`。起始提交为 `c011dabdca23e936ceef49a891aebec0fb31a185`，工作树干净。0.4.12 的原三例评估完整闭合，0/3 无候选。本轮不付费重跑该版本，也不继承旧剩余额度。

## 固定门槛与预算

同一版本、同一轮三例完整闭合，至少 2/3 真实模型候选经补丁审计、干净重放、源包检查、原目标构建及产物核验通过，且无系统阻断，才能判 `go_24`。三例是开发集，不代表无偏泛化成功率。不得运行24例、官方上传、`bb ready` 或自动 push。

新循环唯一持久总账本位于仓库外 `tmp/agent-development-loop-20261013-01/total-budget.json`，授权与唯一初始化 intent 同目录。上限为60真实 HTTP、保守30元、6次候选完整构建。轮次和Case分区分别保留6/3准备、36/3三例、每例12/1/80k/600秒/最大输出4096。未知usage保留全额预留。失败、超时、版本或目录变化均不能恢复额度。

最新历史基线重新核对了1222个封存文件及交付索引，为118 HTTP、1019375已知Token、保守2.272312元、12次完整构建。原树只按原源码、镜像、依赖、工具链、配置和完整100ms时钟合同继承，不重建原树。

## 0.4.13 通用修复

- level2按实际失败日志、诊断/gap和当前候选保留路径，保留关键日志正文、行号和当前必要原文/hash，不把范围元数据当正文可见。39/97路径、重排和改名均有回归，无Case名称白名单。
- 已发现路径提供一次受限首次源码入口，不注册猜测gap。首读须独立调用，多调用整批拒绝，普通独立只读批次保持旧契约。
- 紧凑原生finish使用实际level2上下文及512输出预留，默认SYSTEM可缩成短收尾指令；外部指令保留。实际wire每次重算请求和finish预留，不放宽80k或费用限制。
- 容量足够时保留最近小原生失败整组及配对ID；紧预算整组省略仍保留结构化纠错提示。旧hash、必要补读、事务锁存和诊断/schema严格拒绝保护继续回归。
- 新版本生产宿主复用既有阶段、正式 `python -B -m src.main`、Provider、SYSTEM和知识库，增加显式轮次合同、fresh原始Workspace、全循环模型/候选账本和冻结身份。旧closed Case/账本保持只读。报告先为临时结论，完整父/子时钟和独立审查后才写canonical结果并关闭轮次。

## 本轮离线验收

Python Windows3.11.7 / Ubuntu-24.04 WSL3.12.3。当前代码实际运行：

|命令（相应根目录）|Windows|Linux|
|---|---|---|
|`python -B -m unittest discover -s src/tests -v`（agent）|413，退出0，跳过4|413，退出0，跳过1|
|`python -B -m unittest discover -s tools/tests -v`（仓库）|287，退出0，跳过3|287，退出0，跳过23|

平台跳过包括Windows缺少POSIX行为、Linux缺少Windows junction/PowerShell/D盘路径能力。详细原因保留在实际日志。自然容量测试不mock controller、observe、rebuild、planner、Provider解析和wire；部分定向fixture明确强制level2或注入事务故障，仅证明对应分支，不冒充自然压缩证据。

完整回归第一次发现最近小失败组被紧凑收尾丢失，已保存RED、修复并重跑。两项旧容量测试原先要求保留大读取schema和尝试全部三个压缩级别；改为检查真实finish工具范围、完整schema反事实字节、精确预留以及强制schema超限的零请求拒绝，保护目标保留。

实际 `./bb check` 退出0，65文件；首次package将输出选在容器未挂载的报告目录，退出2并保留证据。按正式Starter已挂载的dist输出重新package，退出0；Windows复制到交付目录并核对SHA。包内65文件与受测源码逐字节一致，无缓存、密钥、账本或历史实验产物。

初次包：`测试结果/agent-development-loop-20261013-01/my-agent-0.4.13.zip`（仓库外），SHA256为`53db64adbb05c213e64cce508bf3603121f146efbe3877edbcf20ecf138dd830`，与初次提交`133b212`一致。新增context测试文件CRLF在提交时被Git标为空白，检查未阻止该次提交。仅该测试统一LF，无语义差异；再次完整重跑Agent双平台各413项、实际check/package退出0。

当前交付包：`测试结果/agent-development-loop-20261013-01/my-agent-0.4.13-final.zip`，SHA256：`ebfb725172270a18148988e3289c2901ce0c05eef9d145f61f39bd10d1cad38e`。旧包、旧日志和失败保留，不覆盖。

RED/GREEN、四份完整回归、打包失败及通过日志、历史审计、初始化总账本均位于仓库外 `tmp/agent-development-loop-20261013-01/`。截至离线验收：新增真实HTTP=0，目标候选完整构建=0；真实冒烟、三例修复和官方资格尚未证明。

## 下一阶段

首个round-0001合同在prepare前的身份核对发现宿主误拒绝：核验器扫描manifest全部version字段，把Agent的0.4.13与protocol的0.1混合比较。完整manifest离线RED复现，最小改为限定Agent映射并规范CRLF读取；受影响宿主Windows/Linux各287项重新通过，实际65文件包与Agent受测提交`d3beb016959a4a41ed5702d1c99ca47e5e113cb2`再次一致。正式Agent及包不变，旧合同和失败保留。该世代无生产请求、无账本round注册、无完整构建。接下来建立round-0002，宿主修复提交与Agent受测提交分别记录，不改COMMIT常量绕过旧限制。

round-0002的prepare因宿主只读`input/task.json`而失败；可信正式原树使用`input/case.json`。新增原生main、host.prepare、case覆盖task以及冻结输入SHA负面RED/GREEN，不给参测Case造文件；host/runtime共用正式`Workspace.load(development=False)`的元数据行为。正式Agent和包不变。完整宿主双平台各294项重跑退出0（Windows跳过3、Linux跳过23）。旧阶段、原树和失败目录保留；该次新增真实HTTP=0、候选构建=0、总账本未注册round。原始全部相邻时钟记录最大偏差Windows4.7668ms、WSL0.0022ms，阶段因输入检查失败，尚不代表冻结30秒门禁通过。新建round-0003重新推进冻结，不重试旧phase。

本地提交后核对Git archive、当前源码和包，创建唯一round合同，执行冻结前后完整100ms门禁、新真实DeepSeek冒烟和固定三例。任何超100ms、身份或账本不可信等硬停止按授权报告blocked，不将离线通过写成真实修复成功。

## 0.4.13：round-0003 真实三例已闭合

冻结 Agent 提交 d3beb016959a4a41ed5702d1c99ca47e5e113cb2，宿主提交 d905d5a47203ccf676122ae158e8eea84f733041。
正式包 SHA-256 ebfb725172270a18148988e3289c2901ce0c05eef9d145f61f39bd10d1cad38e。包内 65 文件与受测代码、Git archive 一致。

|固定 Case|模型终态|候选|HTTP|已知 Token|保守费用/元|模型秒|候选完整构建|经验证修复|
|---|---|---|---:|---:|---:|---:|---:|---|
|launchpad-focal-arm64-amd64-cysignals-efa90da21cf9|原生 finish|无|5|46607|0.105940|25.0748|0|否|
|launchpad-jammy-arm64-amd64-libbpp-raa-dbef5d241db0|原生 finish|无|5|47313|0.110970|25.1732|0|否|
|launchpad-mantic-amd64-arm64-r-cran-digest-7a42effc961f|原生 finish|无|5|44490|0.101172|24.4520|0|否|

准备冒烟：6 HTTP、42338 Token、0.102010 元，实际编辑和独立原生 finish 验收通过。
本循环合计：21 HTTP、180748 已知 Token、0.420092 元、0 候选完整构建。未知 usage 为 0，所有请求已结算。剩余 39 HTTP、29.579908 元、6 次候选构建。
历史加新循环：139 HTTP、1200123 Token、2.692404 元、12 次完整构建。旧原树只严格继承，没有重复构建或计数。

独立审核覆盖所有阶段回执与实际 raw samples，完整计时最大相邻区间偏差 28.151398ms。冻结前后完整门禁通过，标准仍为 100ms。Windows/Linux 正式 Agent 重跑 413/413，跳过 4/1；受影响宿主重跑 294/294，跳过 3/23；实际 check/package 通过。

结论 no_go_24：三例全部闭合，成功 0/3，均无净修改。真实完整读取源码与后续实际 wire 丢失正文的差异说明通用问题尚未消除。合法 gap 仍携带全部 schema，而 normal 加保守 finish 超过剩余 Token；选定 finish 还比 residual probe 增长约 7k 字节。第三例非法 gap 缺 status 仍被严格拒绝，未注册猜测 gap，未编辑源码。

所有实际生产命令均通过 tools/run_formal_threecase_phase.ps1 的 -RoundContractPath 参数进入同一正式入口 python -B -m src.main，instruction=None。没有注入人工 Case 答案或前一轮候选。

证据根目录：D:/竞赛/build-bench/tmp/agent-development-loop-20261013-01/rounds/round-0003。canonical round-result.json 已独立审阅并用真实 SHA 闭合总账本，旧回执只读。offline-analysis/ 中保存原生请求的实际长度/SHA/可见性与保守容量分析。
下一步：新版本 0.4.14 最小通用修复，先 RED/GREEN 和完整离线回归，再建立新 round。开发集不构成无偏泛化评估，未执行 24 例或官方 ready/上传/push。


## 0.4.14 离线验收与 HTTP 授权修订

用户明确取消本循环、准备轮次、三例和单例的 HTTP 次数封顶。实际 HTTP 仍逐次登记；总费用 30 元、准备每轮 3 元、三例每轮 3 元、每例 1 元及 80k Token/600 秒/4096 输出/6 候选构建/100ms 门禁保留。历史授权和 closed 分区不重开。

0.4.14 用实际可付空间保留单份必要源码和日志，合并批读取目标并按真实直接路径引用选相关文件。有效 gap 的工具范围来自已接受、当前版本的精确目标，保留 record_diagnosis/finish；虚构 gap、非法诊断和旧 hash 继续拒绝。纯工具范围拒绝不新增源码恢复，真正事务失败锁存不清除。普通请求与独立 finish 按实际 wire 反复重算；选定 finish 不再扣除未发送请求的容量。

无限 HTTP 使用显式 null。默认有限 Ledger 保持原契约；有限旧账本重启不能自动放宽。宿主通过不可变修订绑定原授权 SHA、同一账本 nonce、激活前总账本 SHA、记录数和完整前缀 SHA，旧请求及费用不能删除或退款。新轮合同/冻结绑定修订；费用、Token、时间、原生 finish 和安全事务仍独立阻断。

定向 RED/GREEN 保存于仓库外 offline/round4-context、round4-gap-scope、round4-planner、http-amendment-agent、http-amendment-planner、http-amendment-host。宿主审查发现合法金额 1.0 被字符串比较误拒；真实正式入口 RED 与非法政策引用共 4 项失败，最小改为严格有限 Decimal 等值、其他 limits shape 不变，GREEN 4/4。此前失效的 fixture、失败输出和错误模块调用也原样保留，不冒充通过。

最终当前代码四套实际回归（Python Windows 3.11.7 / WSL Ubuntu-24.04 3.12.3）：

|命令（相应根目录）|Windows|Linux|
|---|---|---|
|`python -B -m unittest discover -s src/tests -v`（agent）|455，退出0，跳过4|455，退出0，跳过1|
|`python -B -m unittest discover -s tools/tests -v`（仓库）|311，退出0，跳过3|311，退出0，跳过25|

真实命令、起止时间、输出及跳过原因均在 acceptance-0414-http-final-*.{attempted.json,result.json,log}。前后受测源码 SHA 相同；跳过仅为平台能力，Windows junction 与 Linux symlink/模式分别由另一平台覆盖，Linux 无 PowerShell/D盘 wrapper，Windows 无 Linux shell/时钟接口。

实际 bb check/package 均退出 0，包内 70 文件与源码和 native 受测快照逐字节一致，无缓存、密钥、运行账本或历史产物。交付 my-agent-0.4.14.zip，SHA-256 6f00ea7bf36beeb7d558c5e912476ce675d97124f07eade96f033b92217dacb9。提交后再核对 Git archive。

截至本次离线验收仍为 21 实际 HTTP、180748 已知 Token、0.420092 元、0 候选构建；未知 usage/未结算均 0。费用剩 29.579908 元、6 构建。最新 HTTP 政策待新冻结绑定，不复制或恢复额度。真实 0.4.14 冒烟与 Case 尚未验证，不能据此判 go_24 或官方 ready。

## 0.4.14：round-0004 真实三例已闭合

受测 Agent 和宿主提交为 `cbed5a889f4aaa029d39592bb4fa7c4caf0dc1ce`，包 SHA 保持上述 `6f00ea7b…`。不可变 HTTP 授权修订已绑定原授权、同一持久总账本和旧记录完整前缀。新轮实际请求计数，不再封顶 HTTP；费用、Token、时限、构建和 100ms 标准未变。

冻结前后门禁、新原生 DeepSeek 冒烟及三例生产启动预检通过。冒烟 7 HTTP、53739 Token、0.121038 元，实际编辑及独立原生 finish 均有回执和磁盘证据。不能以此代替真实 Case 修复。

|固定 Case|模型终态|净修改|HTTP|已知 Token|保守费用/元|模型秒|候选完整构建|经验证修复|
|---|---|---|---:|---:|---:|---:|---:|---|
|launchpad-focal-arm64-amd64-cysignals-efa90da21cf9|原生 finish|无|5|48164|0.108442|39.303583|0|否|
|launchpad-jammy-arm64-amd64-libbpp-raa-dbef5d241db0|原生 finish|无|5|50949|0.114618|33.910661|0|否|
|launchpad-mantic-amd64-arm64-r-cran-digest-7a42effc961f|原生 finish|无|5|45582|0.103422|43.197999|0|否|

本轮准备与三例合计 22 HTTP、198434 Token、0.447520 元、0 候选完整构建。完整计时独立审核覆盖所有原始样本、阶段间宿主链和清理，最大区间偏差 40.890827ms。所有请求结算、未知 usage 为 0、三例全部闭合；canonical round-result.json 以真实 SHA 写入原总账本，结论 `no_go_24`，0/3。

本开发循环累计 43 HTTP、379182 已知 Token、0.867612 元、0 候选完整构建。费用剩 29.132388 元、候选构建剩 6 次；HTTP 无次数上限。历史加本循环累计 161 HTTP、1398557 Token、3.139924 元、12 次完整构建。旧原树严格继承，未重复构建或计数。

逐例原生证据核实：第一例四份源码正文在第三请求各出现一次，但后续压缩丢失较长关键文件。第二例读取了完整符号文件的前缀和尾部，后续仅保留尾部，并因最后添加窗口为非致命警告而丢失先前差异正文；已接受新诊断重置读取窗口，没有新 gap 锁死。第三例完整头文件实际可见，诊断显式行号也可见，仅 narrative 引用的一条相邻日志被压掉；拒绝却误指 diagnosis.log_lines。目录字面 pattern 在前两例匹配 0 个文件，实际库存包含子文件。普通请求加真实独立 finish 超出剩余 Token，费用不是阻断原因。

上述证据支持新版本的通用因果日志保留、必要源码/状态去重、紧凑诚实收尾、准确拒绝字段及已知目录匹配。禁止将模型自称“未读源码”当作事实，不增加预算或放宽引用/事务检查来掩盖问题。先离线 RED/GREEN、完整回归和新版本冻结，再以唯一新 round 重新实测；不盲目重复旧版本。

原始与最终失败证据：仓库外 `tmp/agent-development-loop-20261013-01/rounds/round-0004/` 和 `offline-analysis/round4-case{1,2,3}/`；交付报告 `测试结果/agent-development-loop-20261013-01/round-0004-report.md`。0.4.15 正在离线修复，尚未证明真实 Case 成功；未执行 24 例或官方 ready、上传、push。

## 0.4.15 离线修复与当前验收

全部已观察窗口中的因果链、差异及编译引用优先保留。公开诊断、gaps 和成功回执统一为一份实际状态，内部 guard 和完整审计不删。相邻源码页按同一 hash 合并；真正空间不足时仍诚实省略，并允许必要补读。缓存的完整重读必须在下一请求保留准确全文，不能因为上一请求可见就删除本轮全文。finish 保留有关源码的 hash/观察范围及空正文、未解决问题、真实事务锁存、失败计数和 unverified 候选，清空模型原文可见性。

搜索支持可信库存中的已知目录、原 glob 和精确文件；源码工具、novelty、gap 观察及版本检查共同使用同一个路径 matcher，gap 原始 target 不改。日志拒绝精确报告缺失引用的字段和有限行号，沿用原 parser，不接受非法诊断或注册猜测 gap。审查另发现真实 pending_recovery 未进入公开 state，已用原生事务中断、引用拒绝、新合法诊断和最后请求 finish 做 RED，再最小投影真实集合，生命周期、事务锁存和重试上限不改。

证据：`offline-analysis/round5-context/` 保存原缺陷 RED/GREEN、缓存全文失败和历史精确 wire 重建；`offline-analysis/round5-feedback/` 保存 11 项双协议反馈回归；`offline/round5-directory/` 保存 12 项目录 RED/GREEN 和 39/97 改名库存；`offline/round5-recovery-projection/` 保存真实状态投影 RED 1 项失败、GREEN 11 项。首次完整回归的失败原样保留。canonical 表示测试仍核对完整 gaps 和内部状态；全文替换仍要求唯一准确原文，不把范围元数据当正文。原 4500 Token 边界现在确实可付，补充真实可付/不可付两侧测试，实际预算和零发送保护不变。

本轮实际重新运行的四套正式回归如下。环境为 Windows Python 3.11.7、WSL Ubuntu-24.04 Python 3.12.3。

|正式回归|Windows|Linux|
|---|---|---|
|`python -B -m unittest discover -s src/tests -v`（agent）|486，退出0，跳过5|486，退出0，跳过1|
|`python -B -m unittest discover -s tools/tests -v`（仓库）|311，退出0，跳过3|311，退出0，跳过25|

真实命令、输出、环境和跳过原因见 `acceptance-0.4.15-final-*.{attempted.json,result.json,log}`。提交前发现一个新测试文件多余 EOF 空行，整理后重跑 Agent 双平台各486项，见 `acceptance-0.4.15-delivery-*`；测试内容、正式实现和11宿主文件未变，宿主沿用同次实际311/311结果，精确差异证明见 `precommit-format-0.4.15.json`。最终前后 73 Agent 文件与 11 宿主文件、环境和 HEAD 完全一致。独立审查最终无 Critical/Important，另执行 Linux 72 项和 Windows 8 项全链定向保护，均通过；这些重叠测试不累计成额外唯一测试数量。

实际 `bb check/package` 退出0；首次包 `my-agent-0.4.15.zip`（`bef39c3f…`）及格式检查记录保留。最终再次实际 check/package 退出0，交付 `my-agent-0.4.15-delivery.zip`，SHA-256 `4c7c0db2db34cac94f2e765c3552c3c6fcac9b94a25a024fa841ddd9bffd65be`。包内 73 文件与最终本轮受测代码、原生快照逐字节一致，没有缓存、密钥、账本或历史产物。提交后继续核对 Git archive，不 push。

历史 prefix 的 6 个 selected 和 3 个 normal 请求 SHA 全部精确复现；新 Context 的离线反事实不能冒充真实模型结果。第三例同原合法 D2 在保留因果行后可接受且三工具读取范围可付；第二例同旧动作仍超剩余容量，恢复完整 8270 字符也不可付；第一例旧 prefix 仍省略较长规则正文。这些限制保留在分析中，不能声称所有上下文容量问题已解决。通用目录搜索和早期证据保留需由新版本真实轮次测量实际行为。

截至此次离线验收，循环仍为 43 实际 HTTP、379182 已知 Token、0.867612 元、0 候选构建；剩余 29.132388 元、6 构建，HTTP 次数无上限。0.4.15 真实冒烟和三例尚未执行，修复成功数及 go_24 没有改变。下一步新 round 冻结及完整100ms门禁、真实冒烟，再固定三例一次串行评估；原树严格继承、预算不重置。

## 0.4.15：依赖故障后的受限环境恢复

round-0005 的新真实冒烟通过，消耗 5 HTTP、42590 Token、0.099232 元，实际编辑及独立原生 finish 均验收通过。随后第一例的依赖安装因 `libwww-perl 6.43-1` TLS 连接提前关闭而停止。三个正式 Case 都未启动，不计为三个模型失败。旧世代已按实际 canonical SHA 关闭为 blocked，旧失败及所有费用记录保留。

用户更新代理节点后，使用相同原镜像、源码、资源和原构建脚本的依赖前缀进行一次独立恢复预检。没有目标构建或模型调用，未改变 apt 镜像及原重试参数。libwww-perl 已实际下载、解包和配置；依赖阶段 91.042 秒。五份完整原始计时重新核算，最大偏移 9.589863ms。源码、工具链、资源、镜像、构建配置与原树 A 相同，容器清理确认。证据位于循环目录 `proxy-recovery-20261013T132148Z` 和 `offline/proxy-recovery-review`。

原宿主注册规则要求每个新轮的 Agent 版本和提交都变化，错误地阻断了正式 Case 尚未运行的同版本环境恢复。本次仅增加带不可变证据的恢复分支。正常改版门禁继续保留；缺少证明、前轮未关闭或已有正式请求/构建、身份或账本变化均拒绝。恢复证明绑定旧关闭结果、真实依赖失败、新恢复预检、所有原始计时及完整费用记录前缀。读取、注册及冻结持续核验，不能清零、重开旧 Case 或复用尝试标记。

正式 Agent 保持 0.4.15，受测提交 `361d9692fc3e57b3a68a63c513ec37a6c059ba00`。包仍为 73 文件，SHA-256 `4c7c0db2db34cac94f2e765c3552c3c6fcac9b94a25a024fa841ddd9bffd65be`。本次实际再次执行 `bb check/package` 均退出0，生成包逐字节相同；Windows/Linux 正式 Agent 回归各486项通过，平台跳过5/1项，真实输出为 `acceptance-0.4.15-proxy-resume-*`。宿主版本单独提交和冻结，不将其冒充为 Agent 算法改版。

本次依赖恢复及离线修复新增真实 HTTP=0、目标完整构建=0。开发循环累计48 HTTP、421772 Token、0.966844元、0候选构建；剩余29.033156元、6候选构建，HTTP次数不封顶。历史加循环累计166 HTTP、1441147 Token、3.239156元、12完整构建。

新 round-0006 仍须完成当前宿主全回归、本地提交、新冻结、冻结前后完整100ms门禁、三例启动预检和新真实冒烟，然后才按固定顺序执行三例。依赖恢复及离线通过不代表 Case 修复成功，也不代表 go_24 或官方 bb ready。

本次宿主完整回归已实际重跑：Windows 351项，退出0，跳过3项；Linux 351项，退出0，跳过25项。源码前后73 Agent文件及12宿主文件完全一致。恢复证明守卫26项双平台通过；预算守卫13项、相关45项通过；合同拒绝新增未验证字段的RED四个子场景失败，GREEN合同7项通过。独立审查中“无关父进程时钟/命令被接受”的RED已保留，最终相同变异被正确拒绝，合法证明仍接受。所有日志、命令、平台跳过原因位于 `offline/environment-resume*` 和 `acceptance-0.4.15-proxy-resume-*`。

## round-0006 闭合与 0.4.16 离线修复

0.4.15 的固定三例已完整闭合，首次源码读取和原生 finish 均成功，但均无候选，经验证修复 0/3，结论 no_go_24。原树严格继承，未消耗候选构建。本轮准备 6 HTTP、45393 Token、0.107064 元；三例 14 HTTP、135846 Token、0.302052 元。完整结果在仓库外 `测试结果/agent-development-loop-20261013-01/round-0006-report.md`。全部失败、原生动作、旧冻结和关闭账本保留，不再付费重跑该版本择优。

真实证据显示诊断检查点继续暴露无法执行的读取，关键已观察原文在压缩后不可见，提交后的 finish 缺少真实事务事实。宿主单次规划还反复完整读取预算证明，造成大量非 HTTP 耗时。0.4.16 仅修复这些通用机制，不加入 Case 文件名白名单或历史补丁。

完整且当前可见的诊断源码使用既有 record_diagnosis/apply_edits/finish；部分源码允许受限 read_file。已接受 gap、旧 hash、真实恢复和事务锁存继续保护。已观察但被省略的当前原文可按精确范围补读，不能读取未知尾部或绕过 open gap。故障引用保留有界物理源码行，只识别 CRLF/LF/CR，不把 Unicode 分隔符当编译器换行。finish 保留当前候选 SHA 绑定的已提交事务，失败回执标明实际工具。日志窗口 schema 与既有 100 行运行边界一致。

预算 planning_view 仅在一次规划内缓存经过完整验证的只读估算快照，退出立即失效。真实登记、发送、结算和 summary 仍重新完整核验；没有提高 Token、费用或 finish 容量。历史原生第三例的离线 wire 重建由原 42143 大于可用 41826，降至 30168+8947=39115；这只证明容量改善，不是实际模型修复成功。

原缺陷 RED、GREEN 和独立反例均在仓库外 `offline/round7-agent-red`、`offline/round7-planning-view`、`offline/round7-independent-review`。实际原生 Provider、Controller、workflow、level 2 压缩、规划和序列化均被覆盖。首次完整回归三个失败保留：冗余描述超出固定 wire 体积、缓存测试已到检查点、不可见测试的原文恰在应保留故障行。仅删冗余描述和恢复两个测试真实前提，原断言和安全边界不变，独立补审通过。

最终同一代码的四套当前完整回归均实际执行，Windows Python 3.11.7，WSL Ubuntu-24.04 Python 3.12.3：

|命令（相应根目录）|Windows|Linux|
|---|---|---|
|`python -B -m unittest discover -s src/tests -v`（agent）|496，退出0，跳过5|496，退出0，跳过1|
|`python -B -m unittest discover -s tools/tests -v`（仓库）|366，退出0，跳过3|366，退出0，跳过25|

全部真实命令、环境、跳过原因和输出在 `acceptance-0.4.16-verified-*`。前后 76 Agent 文件、12 宿主文件及全部宿主测试 SHA 完全一致；跳过为平台专属能力，不能把重叠定向测试累计为更多唯一测试。

实际 bb check/package 均退出0。交付 `测试结果/agent-development-loop-20261013-01/my-agent-0.4.16-verified.zip`，SHA-256 `873a2f1d94100da8e9327376f24452afddfbb73acad17f642b3b188726ae9d6b`，包内76文件与受测代码和快照一致，不含密钥、缓存、账本或历史运行产物。本地提交后再核对提交、源码、包和宿主，不 push。

此次离线阶段新增真实 HTTP=0、目标完整构建=0。循环累计 68 HTTP、603011 Token、1.375960 元、0 候选构建，未知预留和未结算均0；剩 28.624040 元、6 候选构建。历史加循环 186 HTTP、1622386 Token、3.648272 元、12 完整构建。HTTP 次数上限已按授权取消，费用、每例 Token/时间、构建与完整相邻100ms门禁不变。0.4.16 仍须新世代冻结、前后计时门禁、新真实冒烟和固定三例；离线通过不是 Case 修复或 go_24。

提交前 whitespace 检查发现三个新增测试文件末尾空行。只整理末尾换行，精确差异在 `precommit-format-0.4.16.json`；原包与证据不覆盖。最终再次实际执行四套完整回归，Agent Windows/Linux各496项通过、跳过5/1；宿主各366项通过、跳过3/25。输出和稳定源码映射为 `acceptance-0.4.16-delivery-*`。再次实际 check/package 通过，最终交付 `my-agent-0.4.16-delivery.zip`，SHA-256 `0428616e4beb0dea7d7c188ff58f27f1f46dafc5cb691a82e8c500299e2e927c`。以此最终包、完整回归和提交绑定新世代，不能混用之前包 SHA。

## round-0007 闭合与 0.4.17 通用修复

0.4.16 受测提交74c7b6821f212059ad3af3c3243cde4c1d4fa8f3，最终包SHA为0428616e4beb0dea7d7c188ff58f27f1f46dafc5cb691a82e8c500299e2e927c。第七轮准备冒烟真实编辑和独立原生finish通过，8 HTTP、55002 Token、0.129780元。固定三例分别8/5/5 HTTP、57651/51829/48148 Token、0.129828/0.118838/0.108968元，全部闭合、全部无候选，经验证修复0/3。没有候选完整构建，结论no_go_24。十九阶段和49份完整计时的最大相邻偏移26.425485ms。逐例原生行为、旧冻结、原树、失败和账本保持只读，不能把冒烟或正常finish作为修复成功。

0.4.17针对实际失败链修复通用机制：诊断引用拒绝准确指出source_evidence的下标和path/hash/range，纯路径错误提示实际当前可见引用，不增加错误恢复；真旧hash、原文缺失和事务失败保留恢复及独立锁存。已接受gap的实际读取窗口耗尽后，wire收束到合法诊断、内嵌编辑或finish；一次新读取已满足全部精确源码目标、当前引用和日志可见性时同样允许判断，不自动回答gap或生成补丁。未知ID、未读目标、旧版本、必要原文遗漏和真实恢复仍允许合法必要取证并保持拒绝保护。

level2只压缩公开说明和重复元数据。完整missing_information、候选计划及old_text、必要源码正文/hash/范围、编号日志和真实gap观察保留；说明投影有原文SHA和遗漏量，不当证据。完整内部诊断和审计不变。正式SYSTEM和内置finish说明精简，自定义SYSTEM不裁剪，schema及原生解析不放宽。所有压缩和工具范围变更后重新核算实际wire、费用和独立finish。仅普通已读完整gap判断阶段在三工具联合finish容量不足时可保留record_diagnosis/finish；schema纠错三工具、last-call finish最高优先和真实恢复保护不变。对应拒绝回执也必须只推荐实际可用工具。

容量回归使用临时账本和通用离线原生fixture，经过Provider解析、Controller、Workflow、level2、Planner及实际wire。固定48977已用、31023剩余，39/97路径、反序、重命名、长ID和上下边界保留8763必要原文与全部必要编号日志。初始7项全部RED、101.690秒。第一个修订6/7通过，完整三源citation的候选仍超限，被正确收尾；失败保留。精确本地候选只依赖真实声明及已读取tail时，应完成临时磁盘编辑和独立finish；完整全文引用的相同候选则必须继续验证预算不足、finish-only和不编辑。不能用修改容量预期、伪造可见性或自动补丁使测试通过。

旧提前finish测试的26581余额在较短当前wire下已能容纳normal+finish，旧4500余额也能容纳合法finish。原20项失败实际保留，测试仅用副本的实际wire重建真实压力及区间两侧，107条原断言AST不变。20项双平台再次通过。gap和真实保护96项双平台通过；source纠错和真实恢复81项双平台通过。这些是定向回归，不能代替当前版本完整验收。

外部新轮合同核验器改为绑定实际当前四套结果、完整源码图、包核验及postcommit身份；可选补件必须真实SHA链，空补件只有当前完整审查已绑定时才允许。新轮假设显式传入，旧持久总账、授权、nonce、HTTP修订及关闭状态不重建。独审发现producer三失败flag未直接校验，先RED后加check_exit/package_exit/source_equal直接验证，5方法29变体双平台GREEN。此核验器不修改正式Agent、不消费预算、不自动创建轮次。

此次离线修改新增真实HTTP=0、目标完整构建=0。循环累计94 HTTP、815641已知Token、保守1.863374元、0候选构建，未知及未结算均0；剩28.136626元、6候选构建。历史加循环212 HTTP、1835016 Token、4.135686元、12完整构建，原树不重复计数。正式版本0.4.17的完整回归、check/package、提交绑定、新冻结、前后完整100ms、真实冒烟和固定三例仍需本轮实际执行；不得据定向通过宣称go_24或官方ready。

独立审查继续复现level2重入压缩缺陷：保留完整原生失败组时第二次压缩丢掉已生成的target_ref，并把非零omitted计数归零。正式双平台RED保留，最小修复仅保留当前完整gap及私有真实观察共同绑定的精确引用，遗漏计数累加本次实际新遗漏，discovered路径使用完整库存总量避免重复累加。已覆盖真实候选编辑及独立finish后answered gap遗漏计数的重入保护。

旧sync及finish的stale分支还会整体替换missing_information，丢掉两个独立合法未决限制。完整原生读取、接受诊断、实际事务、sync stale及独立finish已实际RED，源码新hash和不可见性保护通过；修复仅保留全部旧限制并去重追加同一stale指导，旧引用仍失效、source-dependent决策仍需新证据、finish不强迫补读。新的3方法及原compact和提前收尾回归必须由最终完整当前套件重新验收。

0.4.17首次四套完整重跑已保存为delivery标签。宿主双平台各366项通过；Agent双平台各533项、8失败断言和1脚本错误（其中4断言来自同一finish指导方法）。源码前后83 Agent文件、12宿主及全部宿主测试完全一致，无并发改动。失败不是忽略：finish指导重新明确native finish、禁止削弱测试及candidate/target unverified；未实际完成注册读取的首次gap继续保留原路径提示，只有精确当前私有读回执绑定后才去除重复发现数组。原字段和安全断言不改。

其余旧容量前提按当前真实wire修正。level1已能容纳原预算时，测试基于独立roomy normal+finish总预留构造真正level2压力，并保留完整原生失败调用/回执、精确body和原保护断言。unpaid测试保留29512总量、1512未知预留和28000余额，用非指令的临时可信元数据增加实际正常wire；正常26311可容、联合finish30028不可容，证明未发送的请求不能阻止或收费给合法finish。选定finish残余天花板测试在真实上下侧重建压力，HTTP不封顶的费用测试只调整临时测试账本使其处于真实可承担finish但无法承担normal+finish的费用区间。两模块15项及上下侧证据双平台通过，所有原安全断言保留。路径/正文可见模块14项双平台通过。后续verified标签必须重新完成四套完整验收，不用这些定向通过或先前宿主通过冒充最终版本完整验收。

0.4.17最终verified四套完整回归均已实际通过。Windows Python3.11.7正式Agent533项，跳过5、退出0；Linux Ubuntu-24.04 Python3.12.3正式Agent533项，跳过1、退出0。宿主两平台各366项，跳过3/25、退出0，平台能力及可选集成跳过原因逐条保存在当前result.json。实际命令是相应agent/仓库根目录的python -B -m unittest discover -s src/tests或tools/tests -v；包装器run_current_acceptance.py保留完整命令、环境、耗时、原输出和退出码，label verified。source-before/source-after的83 Agent文件、12宿主文件及全部宿主测试图完全一致；定向重叠测试不累计成更多独立方法。

实际再次bb check/package均退出0。最终ZIP为测试结果/agent-development-loop-20261013-01/my-agent-0.4.17-verified.zip，SHA-256 6c6a6d8b2480774faceaf24f3faf81114c5d418a3e9c575fad4aa8bd2a6f0c0a。83包内文件与当前受测源码及独立本地快照逐字节相同，不含缓存、密钥、运行账本或历史运行产物。本地提交后还须再次绑定Git archive、宿主和交付包；不push。当前仅离线修复通过，新版真实冒烟及三例未开始，官方资格不变。旧失败、首轮完整失败和原所有账本继续保留；新增真实HTTP=0、目标完整构建=0。

## 第八轮闭合与0.4.18通用修复

0.4.17实际提交b60f53f3f1d2a78b07a87a6437067002326b39a0与83文件交付包再次一致。round-0008新冻结、前后完整100ms门禁及真实冒烟通过；实际before到after编辑和独立原生finish均有物理/合同证据。准备9 HTTP、59311 Token、保守0.143018元。固定三例按同版本正式入口、instruction=None串行各一次，全部闭合3/3、0/3候选、0/3经验证修复；没有候选完整构建。三例26 HTTP、185265 Token、0.451884元。十九阶段/49份完整时钟独立核验，最大14.555359ms；没有放宽判据。报告为仓库外测试结果/agent-development-loop-20261013-01/round-0008-report.md，canonical结果SHA6801ed341ae0494d67ed575509d3efb021085a7aa34d7b0861506925dbc55f25，已闭合no_go_24，自动改进循环继续。

cysignals合法取证、gap观察及支持的候选计划均已发生，但单独计划不编辑。后续最小正常请求28863与独立finish5272=34135超过剩余28692，正确收束无候选。原未发送正常体经封存源码纯副本重建，精确SHA3f3048998c547fc502bfe74f83826abae06b5d79fd3a21046251319127c2f000，27839字节。紧凑JSON无白字余量；仅删record工具省3484仍不足且丢失合法fill_gap入口，不实施两工具特化、裁必要7335原文、放宽预算或假可见性。该容量缺口仍保留为未解决限制，不靠说明文字宣称修好。

libbpp-raa成功读到1200..3400的2200原文，但open gap尚未回答，level2未保护超过2000的最近片段，下一真实wire丢掉正文，引发重复补读。r-cran-digest原文完整可见，先非法诊断JSON，再candidate缺计划，正确拒绝、旧诊断/Gap/恢复状态不清除。两例最后均因原生finish截断而协议失败；Case2先普通文本报告后截断原生调用，Case3三次均实际原生finish参数截断。不能把最后一次调用或退出0当finish成功。

0.4.18最小修复仅改ContextManager、Provider和RequestPlanner。私有已接受活动诊断的open/still_open read_file gap须精确目标、当前hash、实际观察/回执一致，保护范围只取真实片段交集；不从元数据或宿主缓存造正文，不自动回答Gap。finish-only在各原生API用指定finish工具；普通Provider选择配置不变，严格参数/ID/截断拒绝保留。输出截断后保留512→1024→2048增长，受配置/4096及真实Token/费用/时间约束，最后调用仍仅finish；未发送估算不再覆盖选定请求输出历史。默认finish短说明微调为373字节，自定义SYSTEM、全部安全限制及长合法消息仍保留。

指定函数格式依据[官方原生函数调用契约](https://developers.openai.com/api/docs/guides/function-calling?strict-mode=disabled)。这是格式依据，不是当前DeepSeek代理兼容证明；必须由新冻结真实冒烟验证。

新finish回归14方法双平台GREEN，原RED和fixture纠正保留；相关124方法双平台通过但绑定首字母修整前快照，不冒称最终完整验收。当前最终14及既有DevelopmentPlannerFinish8方法双平台GREEN。原FinishReservation8方法实际RED有3失败，因旧auto和固定1024期待与明确新契约冲突；更新为精确named finish、普通auto/Profile不变及最后调用受4096和完整真实预留约束，原strict schema、registry和预算断言保留，Windows8实际GREEN。不是删除断言或关闭原生解析。

新open-gap原生集成5方法有效RED双平台6failure、0error；1999/2000控制通过、2001/2200及UTF8真实正文丢失重现。修复后双平台GREEN，使用39/97路径、反序、重命名、假Gap、错目标、旧hash、缺实际正文、恢复/事务锁和预算收尾控制。原受影响50方法双平台只有旧12k“压缩必丢”前提失效；保留其必要补读安全断言，用实际私有原文/历史缓存丢失注入重现只剩prefix32，实际registered reread和rehydration仍通过。另增12k当前原文完整保留、三工具wire/上下文/gate一致和拒绝重复读对照。最终56方法双平台GREEN，无跳过。外层编码错误与早期失败原输出独立保留，不作为产品失败或通过。

此离线修复新增真实HTTP=0、目标完整构建=0。唯一循环总账仍129 HTTP、1060217已知Token、保守2.458276元、0候选构建，未知及未结算0，剩27.541724元和6候选构建。加历史247 HTTP、2079592 Token、保守4.730588元、12完整构建；原树不重复计数。HTTP不限，但80k/600秒/每例1元、轮次费用及串行条件仍保留。新版本需要四套当前完整回归、check/package、交付一致性、本地提交、新冻结/前后100ms、真实冒烟及固定三例；本段定向结果不代表Case修复或go_24，官方资格不变，不push。

0.4.18最终verified四套完整回归已实际重跑并全部通过：Windows正式Agent553项/跳过5/退出0/317.157秒，Linux553项/跳过1/退出0/212.765秒；Windows宿主366项/跳过3/退出0/145.844秒，Linux366项/跳过25/退出0/70.406秒。Windows Python3.11.7及Ubuntu-24.04 Python3.12.3；完整命令、环境、原始日志、逐条平台/可选集成跳过原因和SHA保存在acceptance-0.4.18-verified各result/log文件。85 Agent文件、12宿主及全部宿主测试source-before/source-after完全一致，无源码并行修改。这些计数不把定向重叠方法重复相加。

实际bb check/package退出均0，85包内文件等于本次完整受测源码及新原生打包快照。包为测试结果/agent-development-loop-20261013-01/my-agent-0.4.18-verified.zip，SHA-256 b80cc6e9b822b1923e8eab50fe6e9cfadeda221e975b97ab48249d8add860192，不含缓存、密钥、运行账本或历史产物。提交前已做独立组件审查并更新仓库外进度；提交后还须核对Git archive/包/源码/宿主绑定。当前是离线修复通过，0.4.18真实新冒烟和Case修复未验证，未执行官方ready。

## 第九轮真实闭合与0.4.19通用修复

0.4.18 / 4d86f07af64531e0a9bf68ea626babb17c6aab9e 的 round-0009 已完整闭合3/3，经验证修复1/3。cysignals、libbpp-raa无候选；r-cran-digest的真实模型候选经过独立原生finish、允许路径审计、干净重放、source_roundtrip、原Validator真实ARM64完整构建和产物验证。构建292.773秒，r-cran-digest_0.6.32-1_arm64.deb为181758字节、SHA c999fbfcdc5a8d111471d32475e0626c0bdae7f884e1ee688ccc9440d7e43d58。仅本目标经验证，不声称MSVC或其他Case通过。该轮1/3未达到固定go_24门槛，旧失败、原生请求、候选和账本保留，自动循环继续，不跨轮拼成绩。完整报告与实际成功补丁/源包/构建日志/产物在仓库外测试结果/agent-development-loop-20261013-01/round-0009-report.md及round-0009-r-cran-digest-verified。

19阶段、52完整时钟独立核验通过，最大31.566763ms，100ms及首尾额外门禁未放宽。准备6HTTP/43155Token/0.101358元；三例20HTTP/171104Token/0.392254元；全轮26HTTP/214259Token/0.493612元/1候选完整构建。循环累计155HTTP、1274476已知Token、保守2.951888元、1候选构建，未知usage/未结算0；剩27.048112元、5候选构建，HTTP不限。加封存历史为273HTTP、2293851Token、保守5.224200元、13完整构建；原树严格继承未重计。Canonical11b82c941f515855d5325992a7f93feaba037838a6c951f661c6f7fa42e6e226已闭合no_go_24；独审1079f510691ad546dbd10df826c28e47f3caa96e086de32ad1c8ab2300f05feb。

本轮三例均真实执行named Responses finish，证明当前配置代理接受该格式；真实截断重试增长与Chat尚未在该轮触发。cysignals合法Gap取证窗口被soft future45716>remaining43005抢占为diagnose，与同wire合法Gap读取矛盾；模型选择重复诊断10061Token，不能声称唯一由文案造成。后续两份新源码只保留在未发送normal副本，normal22591+finish5913超过25313余额3191，安全收束而模型未实际收到新正文。libbpp-raa首次诊断前已读8192+78正文，在level1丢[7922,8192]270字符，完整引用被正确拒绝；level2再丢先前正文，该轮尚无accepted gap，不是已修open-gap分支回归。r-cran-digest曾错误声称实际可用read不可用，随后合法编辑成功；non-inline legacy新诊断又丢独立config限制，缺陷与真实目标成功分别保留。

0.4.19最小修复仅涉及ContextManager、Controller和RequestPlanner。首次模型诊断前，首个成功源码路径的真实回执、摘要、当前版本和现存观察正文共同确定必要范围；大首读/小尾部覆盖不被机械裁断，不能由元数据、未读范围、旧hash或缺失缓存造正文。合法模型诊断或committed后退休初读检查点。当前真正gap_evidence窗口不被软未来估计切回diagnose，硬当前请求+独立finish/费用/时间/最后请求保护不变。非内嵌编辑从最新实际accepted诊断保留missing_information，避免stale派生51条误入原50条schema；独立candidate unresolved以私有已接受限制保留到stale/压缩/finish，不塞进2k missing、不缩窄原4k合法范围、不复制旧source引用或计划修改。schema/preflight/事务失败不更新该状态，真实恢复和独立事务锁存不清除。无SYSTEM、知识库、模型、账户、Validator或Case答案变更。

三个新增原生集成模块使用临时fixture/账本并经过Provider解析、Controller、Workflow、压缩、Planner及实际wire。初读4方法双平台有效RED7处失败，修复后各4方法GREEN（Windows29.943秒/Linux18.116秒）；39/97改名反序、8192附近变体、UTF8、多片段、真假缺原文、旧hash、非法Gap和退休条件实际覆盖。早期fixture错误与中间GREEN2失败输出保留，校正facts与独立native尾段的可见范围联合，未伪造body。soft预测8方法双平台RED4个失败子项、修复后8GREEN；受影响73方法双平台通过（18.880/14.614秒），估算、三工具纠错、真实恢复、事务锁存及finish容量未变。限制7方法使用同一最终fixture在独立原4d86 archive（85原文件SHA不变）双平台RED6failure/0error；当前7方法双平台GREEN（3.037/1.948秒），包括50条missing、4000字符unresolved和实际重读后第二合法事务，不新增合法候选拒绝。

相关旧回归137方法各4失败、64方法各3失败的真实输出保存。重叠合计5个旧夹具原本假设压缩必丢首次原文，与新保留契约不一致；不是删除安全断言。先双平台85方法RED各5failure，再只为对应夹具注入真实private片段/cache丢失，并将模型历史中的对应正文投成诚实omitted元数据。源码磁盘、原回执/audit、调用ID、hash与observed ranges保持；实际wire证明正文确实缺失，原生必要补读恢复且new_source_chars=0。152限定方法的全部原断言表达式和次数经AST核对保留；新缺失/恢复前提断言另加。中间定向剩1分类不匹配时，保留实际前128原文而只丢后部来恢复原range分类前提，旧预期未改。最终85方法双平台GREEN（42.260/27.760秒），没有为旧夹具修改产品实现。

这些定向结果不替代完整当前版本验收。三个实现已独审精确SHA，未发现安全/协议门禁绕过；Planner作者身份与Root独审分开记录。0.4.19仍须四套Windows/Linux正式Agent/宿主全量重跑、实际check/package、当前受测源码/包/本地提交一致性、新世代冻结、前后完整100ms、一次真实冒烟与同版本三例。当前新增真实HTTP=0、目标完整构建=0（仅本段离线修复）；不push，不官方上传或bb ready，不启动24例。

0.4.19首次完整验收（verified）已保留：Agent双平台各572项、4失败，宿主双平台各366项通过，源码前后完全相同。另外三个旧夹具仍假定压缩必丢首读正文；只建立真实缓存/模型历史正文丢失，原必要补读、0新增覆盖和安全断言保留。第四夹具手动设置已接受候选，却未经过合法接受回调；改为原生参数解析、当前可见引用、Diagnosis.record、Workflow和Context.observe实际接受，不直接置标志。6500字节上限未改，实际历史3602字节，完整替换仍拒绝。66方法双平台RED各4失败→GREEN66/66（14.488/10.650秒）；104限定方法的原断言表达式和次数全部保留。原失败与证据目录初始化错误均保留；三个正式实现和新测试不为旧预期改动。

最终verified2四套均重新实际运行。Windows Python3.11.7 / Linux Ubuntu-24.04 Python3.12.3，正式Agent各572项、跳过5/1、退出0（353.156/237.078秒）；宿主各366项、跳过3/25、退出0（147.156/70.750秒）。实际命令为对应根目录的`python -B -m unittest discover -s src/tests -v`或`tools/tests -v`，包装器记录完整命令、环境、跳过原因、耗时及退出码。88份Agent、12份宿主和23份宿主测试的before/after源码图完全一致，先前失败未覆盖，定向重叠测试不累计成更多独立方法。

实际bb check/package均退出0，交付`my-agent-0.4.19-verified2.zip`，SHA-256 `dc74c5f2176f0d2424c8c97650bf2bef2c9d4457374389eab0b198dc1ccbe468`。88个包内文件与当前受测源码及原生打包快照逐字节一致，无缓存、密钥、运行账本和历史实验产物。当前仅离线验收通过，本地提交后仍须Git归档/包/受测源码一致性、独立交付审查、新round-0010冻结、前后完整100ms门禁、新真实冒烟与固定三例。离线阶段新增真实HTTP=0、目标完整构建=0；循环仍155HTTP/1274476Token/2.951888元/1候选构建，剩27.048112元和5候选构建，HTTP不限。不push，不执行24例或官方ready。


## 第10轮闭合与0.4.20离线修复（2026-10-14）

### 已完成
- 0.4.19 / 25c38db83899b87c2bc1beb2da1638faab06a8e1 的第10轮完整闭合3/3，经验证修复1/3。cysignals的真实模型候选经过独立finish、净差异审计、干净重放、源包回打、原Validator完整AMD64目标构建和7份产物核验；另两例无候选。结论no_go_24，不能与0.4.18的成功拼接成绩。
- 独立核验19个阶段、52份完整计时证据，最大28.093939ms；100ms门禁未放宽。原树没有重复构建或重复计数。
- 第10轮准备5HTTP/36275Token/0.082546元，三例22HTTP/169631Token/0.404488元；全轮27HTTP/205906Token/0.487034元、1候选完整构建。
- 循环累计182HTTP、1480382已知Token、保守3.438922元、2次候选构建，未知usage和未结算0；剩26.561078元和4次候选构建，HTTP不限。历史加循环300HTTP、2499757Token、保守5.711234元、14次完整构建。
- 全三例报告及真实成功补丁、构建日志、源包和产物保存在测试结果/agent-development-loop-20261013-01/round-0010-report.md和round-0010-cysignals-verified。旧失败、冻结及账本只读保留。
- 两项最小通用修复已有真实RED/GREEN：严格拒绝未知诊断字段并准确反馈合法字段，双平台相关96项通过；已取证完整且当前可见的open gap不再把schema纠错请求扩为8工具，双平台相关74项通过。原生解析、实际wire、合法临时编辑和独立finish均覆盖。两组有重叠，不相加成唯一测试数。

### 进行中
- 准备0.4.20完整当前版本验收。三工具范围恢复并不自动证明历史容量缺口解决；精确重建真实请求后再记录结论。
- 未接受参数投影在真实最小level2请求中节省0字节，方案否定，不作为修复、不引入无效产品修改。

### 未完成
- 0.4.20完整Windows/Linux正式Agent与宿主回归、check/package、提交绑定、新冻结、计时门禁、真实冒烟和新轮固定三例尚未完成。
- 本轮libbpp-raa原生输出真实截断；r-cran-digest诊断带宿主只读字段被严格拒绝，随后工具范围与容量问题导致收尾。模型finish的复述不代替实际可见正文证据。
- go_24尚未达标。开发集多轮调试不是无偏成功率，官方资格和24例未验证。不push、PR、官方上传或bb ready。

### 下一步
- 完成独立审查和当前完整离线验收，本地提交后新冻结、前后完整100ms、新真实冒烟、同版本固定三例串行一次。沿用同一总账本，不恢复额度。
- 本段离线修复新增真实HTTP=0，目标完整构建=0。


## 0.4.20最终离线验收与本次push（2026-10-14）

### 已完成
- 准确定位严格拒绝的未知诊断字段，保留已取证gap的三工具纠错范围；独审发现的未引用原文丢失加预算压力边界已补修，不再把pending纠错降为两工具。非法参数、真旧hash、必要补读、真实事务恢复和独立finish保护保留。
- 原生双平台RED/GREEN及中间失败全部保留。首次完整594项虽通过，不能替代新增边界；最终以verified2当前完整重跑为准。
- Windows/Linux正式Agent分别597/597项，跳过5/1；宿主分别366/366项，跳过3/25，四套退出均0。90份Agent、12份宿主、23份宿主测试前后完全一致。每条真实命令、环境和跳过原因在对应result/log中。
- 实际bb check/package退出均0，包内文件逐SHA等于本次受测源码。交付my-agent-0.4.20-verified2.zip，SHA-256 39333a113763d3cb94494b066f105ff7376ce1c471a16f31d0c21009b2a222fb，无缓存、密钥、运行账本和历史产物。

### 进行中
- 在原feature/fullfile-evident-success-first本地提交并核对提交、源码、包和宿主。用户本次明确授权push当前最新Agent；核验通过后执行普通快进push，不强推。

### 未完成
- 0.4.20新冻结、前后完整100ms门禁、新真实冒烟与固定三例未执行。离线修复通过不是Case修复或go_24；0.4.19最近真实轮为1/3，经验证成绩不跨版本拼接。
- 历史拒绝回执加当前Planner的只读容量重放仍超出1507，既有安全压缩只省330仍不足。不是完整0.4.20 Provider链路，不声称容量缺口全解决。未接受参数投影无收益，未加入产品。
- 24例、官方资格、bb ready及官方上传均未执行。

### 下一步
- 提交后核对交付身份，独立审核通过后按用户授权push当前分支；随后原定同账本自动改进循环继续，新版本新冻结、冒烟和固定三例串行一次。
- 本段新增真实HTTP=0，目标完整构建=0。循环仍182HTTP/1480382已知Token/保守3.438922元/2候选构建，未知及未结算0；剩26.561078元、4次候选构建。历史加循环300HTTP/2499757Token/5.711234元/14完整构建。HTTP不限，费用/Token/时间/输出/构建/100ms门禁不变。
