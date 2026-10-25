# v32：0.2.11＋LongCat三例定向回归，按调用故障规则暂停

实际启动1/3例，libunwind模型阶段因HTTPError中断，已启动的免费最终源包验收完成；另外2例在准备源码前暂停，不计模型修复失败。没有重跑episode、恢复旧0.2.10的19例、调用官方模型、上传官网或运行Smoke。0.2.11仍为实验版本。

## 冻结与预检

Agent源码/宿主冻结`28b98eea9399beab70b632bce1416e50a652c93a`，ZIP `ac1a4033d1a71731aba3cd1101f71d666dcf582c9e8659bbbd100e48e16d9c6a`。18文件、提示词及工具协议与v31完全一致。v29逐例配置及镜像未变，三例DEB分别283/304/223项已核验，未重新下载大包。公开费率复核仍为输入2、缓存0.04、输出8元/百万token，来自[LongCat公开费率](https://longcat.chat/platform/docs/Pricing/LongCat-2.0.html)。服务账单仍是最终费用依据。
本地开发Runner实际使用WSL Python3.12.3，与v30相同；managed Python3.11为提交包声明且已在v31离线验证，不把离线3.11容器测试写成此次真实模型执行环境。全24清单和环境身份一次固定，当前授权仅3例；其余21例不授权启动。完整freeze保持不变时，今后可复用本次已执行1例，不宣称已有3例结果。
启动器第一次把ConvertFrom-SecureString的ASCII密文误按原始DPAPI数据处理，worker启动前本地失败、零请求。按原加载器格式修正，只在内存/子进程stdin传递凭据，没有修改密钥文件或全局FullFile配置。实际执行启动器身份保留在launcher-identity.json。

## 三版本逐例对照

|Case|0.1.3＋LongCat历史|0.2.10＋LongCat|0.2.11本轮|
|---|---|---|---|
|libunwind|28次HTTP；修改debian/rules，本地/官网构建通过|11次HTTP；未改，7轮后被迫finish，原树构建失败|31次HTTP/26轮成功响应；未改，HTTPError中断；最终包构建build_failed|
|cysignals|22次HTTP；修改脚本，本地/官网通过|10次HTTP；修改wrapper，包构建、实际包测试和质量通过|因Provider暂停未运行，原有成功能力是否保持未验证|
|libbpp-raa|11次HTTP；修改symbols，本地/官网构建通过|8次HTTP；未改，原树symbols失败|因Provider暂停未运行，无新包构建或ABI质量结论|

0.1.3三例官网记录来自`DV-20261015T105533Z-54379012`。不同版本产出的候选不同，这张表比较修复能力来源，不冒充同候选环境校准。历史raa修改symbols的构建成功不等于ABI质量已被证明，也不允许新版本靠删要求换成功。未运行不是失败；本轮无官网结果，不计算三例或24例通过率。

## libunwind调用与交付

- 初始源码hash与0.2.10相同，未加载历史补丁。模型26轮成功响应、17轮获得新证据，最大连续无进展2轮；无强制finish、无主动finish、未达到30轮上限。已证实本条轨迹不再被7轮未编辑规则截断，但没有证实能形成有效编辑。
- 31次HTTP中26次有可信响应用量，5次HTTPError，最后同一205466字节请求按冻结策略重试后耗尽。原Provider只保存异常类，没有状态码或响应正文，不能猜502/429、上下文限制或平台原因。离线工具ID配对检查完整且唯一，不能据此断定服务端接受了该请求。
- 模型阶段130.653秒后已停止，之后没有新增付费调用。实际免费最终验收继续安全收尾。最终源包来自未修改原树，是对照包，不是有效修复；DSC及附件、干净解包树、实际构建回执关联一致。
- DSC SHA `2f17e0ba5e8c8fe71ac721443e5cd9125b207401212e0ce8eee094b31981070f`，与0.2.10未修改原树的DSC字节相同。包构建结论与源码质量分列；未修改源树的generic clean不能当作有效修复。
- 当前实际首错证据：[{"line": 2257, "text": "[ 1416s] /bin/ld: .libs/Lperf-simple: hidden symbol `__aarch64_cas8_acq_rel' in /usr/lib/gcc/aarch64-linux-gnu/14/libgcc.a(cas_8_4.o) is referenced by DSO"}, {"line": 2258, "text": "[ 1416s] /bin/ld: final link failed: bad value"}, {"line": 2262, "text": "[ 1418s] /bin/ld: .libs/Gperf-trace: hidden symbol `__aarch64_cas8_acq_rel' in /usr/lib/gcc/aarch64-linux-gnu/14/libgcc.a(cas_8_4.o) is referenced by DSO"}]。完整日志与receipt均保存，不把准备阶段hostname警告当源码首错。
- Agent模型阶段与主机完整墙钟分开：完整episode约1561.346秒，包括模型、最终源包准备和构建。官网新DV的4小时含准备已由v29材料确认，旧任务沿保存预算；本地3600秒诊断guard/14400秒子设置和官网时钟不等价，原始回执不覆盖。

## 费用与停止条件

本轮结算0.16896792元，新增未知预留2.562736元；原预留5.781566元全部保留。累计结算44.82699152元、预留8.344302元、可用46.82870648元，仍为同一本100元账。原2460条记录未改变，新31条记录均属于libunwind，无其他Case或官方通道支出。
按照“共性运行故障暂停后续调用”的要求，已在模型HTTPError退出时暂停cysignals和raa，之后仅完成免费源包验收，不重启本例碰运气。未知用量不能清零，也不以另一请求成功去核销失败请求。

## 续接要求

先保留本次首次冻结结果和调用故障。下一步宜离线补充安全的HTTP状态码/阶段/大小诊断，再结合可核实信息决定调用恢复；任何Agent诊断代码变化都需新版本/新冻结，不能混算0.2.11结果。未取得进一步依据及用户明确恢复前不运行尚未执行2例，不自动重试libunwind。
0.2.11没有原24例完整回归或官网通过数，仍不满足0.1.3＋LongCat历史14/24官网包构建门槛；14个旧成功须逐例对照解释退步，功能/ABI独立审查，不能降低标准或替换正式基线。
逐例数据、调用及费用见[三例结果](longcat011-target3-v32-cases.json)、[原24例状态](longcat011-original24-v32-status.json)、[轨迹与费用核查](longcat011-trace-cost-v32.json)。原始源码包、完整请求/响应轨迹、日志、预算快照和冻结留在`/mnt/d/竞赛/build-bench/测试结果/evident-longcat011-v29-target3-20261017T134030Z`。

## 分支安排

依用户最新要求，0.2.11源码和本次结果保留在`experiment/evident-0.2.11-longcat-target3`。随后仅恢复`evident-baseline`的EvidenT Agent目录为历史0.1.3＋LongCat，其他环境工具和验收文档保留，普通push、保留历史。
已核验历史`agent-0.1.3.zip` SHA `e5c3533c39b2ee38a12fb5ebbe6b0e26bf87c66886084d77fecc506a1f1d2016`：15个提交文件全部等于源码提交`6df2b0acf0fd3a07c218797cb9ec05230818a5b8`。旧记录8056ca4是接入LongCat前的基底，不能作为完整LongCat源码身份；原始旧记录保留，本次追加澄清。恢复不代表新跑了24例或通过了当前ready。
当前报告先保留实验，基线恢复的验证结果及最终提交在后续独立回执记录。
