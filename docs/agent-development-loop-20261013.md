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
