# 原24例实用本地预检v29

当前验证链有24/24个Case的完整源码判定，28份独立候选、35个既有官网观测。本轮新重放19份，复用v27五例/九候选，不重跑全部58条。

这是用已知官网结果选样的校准集。没有盲测准确率，也不能把同Case重复观测当成独立Case。没有新官网确认、模型调用、上传、Smoke或最终参赛确认。

|实用预检类别|Case数量|
|---|---:|
|可作为本地开发依据|17|
|可运行但尚未校准|5|
|已知需官网复核|2|

“可作为本地开发依据”仅支持已核验的同候选构建、当前环境和已观察测试机制；不担保任意未来修复。构建成功、包测试、交付、ABI/功能质量分开。core质量拒绝、raa ABI待审、libunwind测试差异不会被官网构建通过覆盖。

| Case ID | 候选 | 本地/官网 | 类别 | 测试与限制 |
|---|---|---|---|---|
|launchpad-focal-arm64-amd64-cysignals-efa90da21cf9|cysignals-1d850c1b9cf7|succeeded / passed|可作为本地开发依据|两边执行bare/pari的check-doctest（各4个文件）和check-example，包构建与6项交付通过；不把FROZEN回显误当执行的dh_auto_test。|
|launchpad-jammy-arm64-amd64-libbpp-raa-dbef5d241db0|libbpp-raa-c93d8ebbbb60|succeeded / passed|可作为本地开发依据|两边dh_auto_test无测试执行输出，包构建及交付一致；symbols变更需ABI审查。当前安装集观察器137/空stdout，原因未知，不能宣称已采集安装集。|
|launchpad-jammy-arm64-amd64-libbpp-popgen-cce52e93a824|libbpp-popgen-85faaf6e67f1|build_failed / failed|可运行但尚未校准|两边dh_auto_test无测试执行输出，后续dpkg-gensymbols缺失导出符号失败；无官网正例，不能推及修复后的接受能力。|
|launchpad-jammy-arm64-amd64-libbpp-seq-3d3d20403502|libbpp-seq-a7de8fde3458|build_failed / failed|可运行但尚未校准|两边7项CTest通过，后续dpkg-gensymbols缺失导出符号失败；无官网正例。|
|launchpad-focal-arm64-amd64-libgnomecanvasmm2-6-4f638ef38203|libgnomecanvasmm2.6-0c2a97c67e7f|succeeded / passed|可作为本地开发依据|两边CDBS包构建及交付通过；可用日志未观察到测试执行。两边文档生成缺dot警告非致命，不能按error字样误拒绝。|
|launchpad-focal-arm64-amd64-pyfftw-f9b533c96808|pyfftw-fb720ac1b6cb|succeeded / timeout|已知需官网复核|本地Python3.8/3.7各1337项通过；官网超时风险未解决。|
|launchpad-focal-arm64-amd64-python-pysam-d67bcf3d58a4|python-pysam-35a1024234df|succeeded / passed|可作为本地开发依据|包构建及交付一致通过；两边无测试执行证据。原树空override_dh_auto_test已保留，不将其算作功能测试通过。|
|launchpad-jammy-arm64-amd64-libbpp-core-13069fd09280|libbpp-core-27dfa04ad81b|succeeded / passed|可作为本地开发依据|两边19项CTest通过，构建及交付一致；候选新增dh_makeshlibs -c0，额外质量审查拒绝。|
|launchpad-jammy-arm64-amd64-pyml-d615cc69fb95|pyml-c5b51d3a2010|succeeded / passed|可作为本地开发依据|两边执行dune runtest -p pyml（含numpy_tests），使用锁定OCaml/Python3.10；完整包构建及交付通过。|
|launchpad-jammy-arm64-amd64-python-reportlab-515b47bcdcf3|python-reportlab-247126d954b3|succeeded / passed|可作为本地开发依据|两边使用手写debian/rules构建/打包，未观察到测试执行；不同于Mantic例的not yet running the tests回显。构建和交付一致通过，功能测试未放行。|
|launchpad-mantic-amd64-arm64-python-reportlab-719ab3a7184a|python-reportlab-b6d70715a9dc|succeeded / passed|可作为本地开发依据|两边原规则输出not yet running the tests，未执行包测试；构建和交付一致不等于功能测试通过。|
|launchpad-noble-arm64-amd64-eegdev-d0b87ba3dd17|eegdev-cf30451d38f6|succeeded / passed|可作为本地开发依据|正例6项通过；负例自然复现-fno-cf-protection。|
|launchpad-kinetic-arm64-amd64-golang-github-evanw-esbuild-65a347bd1290|esbuild-47d1c4226092|build_failed / failed|已知需官网复核|旧负例判定一致、新通过候选仍需复核；本地Wasm与官网lfstack首错不同。|
|launchpad-jammy-amd64-arm64-golang-v2ray-core-1791221b1f30|core-b7bbe4302ecd|succeeded / passed|可作为本地开发依据|v2ray正例完整构建/包测试通过；锁定Go1.17/qtls17消除旧缺包误拦。|
|launchpad-jammy-amd64-arm64-rust-blake3-56acd64f65be|rust-blake3-596cc32d0985|succeeded / passed|可作为本地开发依据|两边dh_auto_test实际调用cargo build --target aarch64-unknown-linux-gnu，非cargo test；包构建一致，不称运行测试通过。|
|launchpad-jammy-amd64-arm64-node-re2-836a739b9d33|node-re2-0dd38584d585|succeeded / passed|可作为本地开发依据|两边81个测试函数/567项通过。|
|launchpad-mantic-amd64-arm64-lib2geom-a9e4a4a637b3|lib2geom-06eed86b67cf|build_failed / failed|可运行但尚未校准|两边24项CTest均23通过/1失败；ellipse-test.cpp:231的EllipseTest.EllipseIntersection失败，实际测试首错一致。JPEG准备冲突解除，但缺官网正例。|
|launchpad-mantic-amd64-arm64-r-cran-digest-7a42effc961f|r-cran-digest-27024132cd4a|succeeded / passed|可作为本地开发依据|两边R4.3.1完成临时/最终位置加载和安装路径检查，包构建及交付通过；dh_auto_test无套件输出，均有tinytest Suggests不可得警告，未见tinytest执行。|
|launchpad-noble-amd64-arm64-ocaml-sedlex-8b683e125b12|sedlex-07b88e36c220|build_failed / failed|可运行但尚未校准|两份负例完整构建自然复现cma/cmxa格式错误；缺官网正例。|
|launchpad-noble-amd64-arm64-python-jellyfish-ae2ffe394736|python-jellyfish-83ae726cbb78|succeeded / passed|可作为本地开发依据|两边Python3.12/3.11分别329项通过。|
|launchpad-oracular-amd64-arm64-lua-struct-2548b9062e0d|lua-struct-e446c1cb600b|succeeded / passed|可作为本地开发依据|两边运行Lua5.1/5.2/5.3/5.4动态和静态teststruct.lua检查；包构建及3项交付通过。|
|launchpad-plucky-amd64-arm64-libunwind-f18b55e03a91|libunwind-e9f290348328|succeeded / passed|可作为本地开发依据|包构建及交付均通过；39项中本地PASS31/SKIP5/XFAIL2/FAIL1，官网PASS33/SKIP2/XFAIL2/FAIL2。原树与候选继承make check忽略退出；测试不等价，额外功能质量仍未知。|
|launchpad-questing-amd64-arm64-kdsoap-95149c86d1d7|kdsoap-b4fa0f68d5ce|succeeded / passed|可作为本地开发依据|两边Qt6/KF6包构建及交付通过；dh_auto_test后无测试执行输出。原规则的EXAMPLES=OFF保持原样，不把包通过写成运行测试通过；精确manifest仍缺。|
|launchpad-resolute-amd64-arm64-xsimd-d8f9ebb3c889|xsimd-f8500642f49b|build_failed / failed|可运行但尚未校准|本地完整编译失败，首个报错在xsimd_neon.hpp:9（detail未声明）；官网262144字节截断日志首错未知。共享common_memory.hpp:308直接加载断言和NEON诊断，本地另见i8mm实例，不能以同为失败认定首错或CPU条件相同；未到运行测试，缺官网正例和精确manifest。|

当前候选矩阵分母为独立候选，重复官网观测另计：

|组合|独立候选数|
|---|---:|
|local_pass_official_pass|17|
|local_pass_official_fail|2|
|local_fail_official_pass|0|
|local_fail_official_fail|9|

同为失败仍按首错区分；esbuild两份不同根因。pyfftw两份本地通过/官网超时仍是已知漏检风险，不从分母删除。没有完整源码判定的准备失败或诊断上限不算源码失败。

本轮修正独立替代环境的三类问题：x11-common所需init-system-helpers预装顺序、ncurses及JPEG实包/虚包显式选择、借用Support中的过时libsub-override-perl及额外bash-completion。完整受影响Case结果见逐例回执；七项离线回归保留RED/GREEN。安装集审计原先遇到退出137/空输出崩溃，现保留未知且继续处理有效观察；一项真实证据回归RED/GREEN。未按Case名或官网结果硬编码判定。

精确材料仍为3份buildconfig/22份manifest；21份buildconfig和kdsoap/xsimd两份manifest仍缺，锁定DEB全部已核验。实际运行另列：core/popgen精确配置只改为直接DSC准备路径，libunwind配置未改；其余独立替代路径的来源与差异见环境表。不修改官方期望SHA或严格路径。缺manifest两例采用单独派生规则，未知官网完整产物规则不能据此宣称等价。

每份新候选均核验实际历史上传ZIP与任务关联、DSC和所有附件、原始源码固定清单、完整干净解包树；真实build-case/OBS入口构建最终源包，源码和锁包前后核对。成功产物经过控制字段和只读ELF/声明目标包补检。官网未公开服务器SHA，证明的是上传包和任务关联，未独立核验服务器字节。

每例2CPU/8GiB/PIDs2048/networknone；起初两路，后续有独立容量冻结支持最多三路，组间共享调度可能影响时间。子时限14400秒、本地3600秒诊断guard不等于官网时限。官方新任务4小时包含准备已知；本地与官网时钟/CPU/仿真等价仍未建立，v27一份外层总计时缺口保留。

费用账未变：累计42.86559960元、预留0、余额57.13440040元，上限100元。本轮费用0。后续新增本地Agent评估统一LongCat；运行前核对实际接口/模型ID/费率及有效预算并冻结，历史DeepSeek与其他版本分开，当前没有执行LongCat修复或改动Provider。

[逐例证据](precheck24-cases-v29.json) · [全部候选](precheck24-candidates-v29.json) · [环境维度](precheck24-environments-v29.json) · [汇总](precheck24-summary-v29.json) · [最小后续校准](precheck24-calibration-minimum-v29.md) · [handoff](handoff-v29.json)

原始实验目录：`/mnt/d/竞赛/build-bench/测试结果/evident-precheck24-v28-20261017T070440Z`。正式Agent0.2.10及生产验证器未改，旧0.2.9统一9例2有效/0.2.10定向2例1有效单独保留；本轮不是Agent修复能力评估。

9份均失败中：6份同根因、2份不同根因（esbuild）、1份官网首错未知（xsimd截断日志）。当前没有独立盲测留出样本，不给出24例总体准确率。

新增重放产物补检59个DEB/DDEB、167个ELF头，未见错误ISA或缺声明目标包。18份安装集观察中17份可用、1份RAA退出137未知；PyML没有捕获独立观察，有单独安装日志。不得把未捕获或失败的观察算作成功。

提交前已核验287项文件身份、原始/候选源码树、DSC附件、执行回执、脚本快照、费用账、逐例状态和历史门禁；7项配置回归与1项证据审计回归的RED/GREEN保留。[核验索引](precheck24-verification-v29.json)。全部本轮工作进程已结束。
