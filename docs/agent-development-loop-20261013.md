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
