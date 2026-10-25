# 环境追加验收

旧环境RUN及handoff不覆盖、不改写。当前追加范围见`handoff-v2.json`，证据位于`evident-next30-20261016T091107Z`。

core现在允许locked-local定向Agent运行。10例补充包只把原manifest的timeout从3600覆盖为14400；恢复该值并按原格式序列化后，SHA严格匹配官网`0b30a5eac8c0005460e206bc3c444bd9c3e97e898df6ac921784429ae92d21f3`。实际入口先核原字节，再显式派生四小时执行manifest，不接受任意配置替代。

使用215个已验证DEB、当前effective runtime及原始DSC执行579秒。依赖预检通过，真实编译/测试/打包到达符号检查，`dh_makeshlibs`失败；与原日志消失的12个符号集合完全一致。这是环境复现通过、原树构建失败，不是修复通过。旧LongCat关闭符号检查的候选仍被审查拒绝。资源与官方未知项继续保留。官方24例现在放行2例，另22例阻塞。

digest的361项依赖内容没有改动。按arch、filename恢复顺序后，lock字节严格匹配当前官网`ab225254029b7b4884681442dd3cb30304516ca90d17df1a6196389314e272c4`。buildconfig仍不匹配；不使用旧runtime或依赖齐全结果代替该检查。

RISC-V三种发行版rootfs均从Ubuntu官方版本化发布取得，签名和SHA验证后实际执行：Jammy22.04.5、Noble24.04.5、Resolute26.04.1。Noble原生GCC已编译并运行微型程序，且微型DSC已走实际宿主解包、冻结镜像构建、DEB身份核验和目标执行。wlrctl原树在补齐CMake后复现`keyboard.c:93`同一`-Werror=type-limits`失败。首次缺CMake的回执保留，不算源码失败。

本地Noble镜像的三次物化逐项验证InRelease签名、索引未压缩SHA、139个新增DEB的SHA及最终226个已安装包闭包。rootfs、各层image ID、引导脚本及依赖记录可追溯。不过生产入口尚未强制这些本地profile，通用构建回执仍标exploratory；未据此放行RISC-V模型修复，也未宣称六例环境完成。其余五例继续准备。

Agent0.2.2离线增加明确三架构命名合同，执行平台与观测ABI分开；riscv/riscv32不自动提升为riscv64。真实新增ID含`x86_64`下划线，已修正入口，同时继续拒绝路径分隔符。65项Agent回归通过。

新增固定30例读取器校验冻结文件、两个数据集ZIP、Case身份、源输入摘要和原日志，保持24/6与12/12/6及原顺序。已用真实30例读取通过，防止六例误读官方24例ZIP。84项宿主回归通过。Runner接线及共享正式验证器路径仍未完成；当前分支不存在`tools/formal_case_validation.py`，没有宣称其已支持RISC-V。

正在进行的libunwind单例试跑冻结为旧0.2.1提交包、宿主2588cc5，不与后续0.2.2混成一轮。没有启动完整30例或新官网24例验证。

## 追加验收 v3：计时、digest与逐例范围

当前以`handoff-v3.json`为准，v1/v2及旧回执保留。官方24例仍只放行libunwind、libbpp-core两例，等级locked-local；RISC-V只追加wlrctl一例，等级verified-local-materialization，使用本地签名rootfs及冻结DEB闭包。合计3/30，其余22+5例不发模型。

官网当前明确新建Development任务每例四小时包含环境准备，旧任务沿用已保存预算。`timeout-scope-clarification-v1.json`追加关联旧回执SHA。当地OBS watchdog在子进程启动后计时，覆盖chroot引导与构建；宿主源身份、复制、前置依赖校验、后置产物检查不在其内。外层+120秒另计。RISC-V还排除一次性镜像物化。官方政策已知，但本地与官方整任务起止未证明一致，仍保留计时差异。新回执不再把官方范围写成未知。

digest旧配置SHA为`cbd6a5ef46c39977ee7c2e0411d88b68ab53e280eb8f1f52fe087e2501976b9b`，当前目录要求`2a8688047d25e0f545201e2aaf9573152df90ef54e50f0fde7328944952e7778`。已比较rcran-v1旧Mantic配置与development-v1现有Noble模板：bootstrap Order、Preinstall顺序、debianutils、t64库名、Required marker及Support行有实质内容差异。旧单例release亦说明额外引导marker和历史runtime。Noble模板不是当前Mantic原件，不能据此断言目标差异只是格式或具体某一配置。有限6144种格式/模板还原未命中；两个公开配置直链404。manifest及361包精确lock已匹配，当前缺口集中在buildconfig原件；无需重装这些依赖。

新增LocalDeliveryBuilder强制签名rootfs→镜像层→签名APT索引→每个DEB→实际安装闭包，再组合原树失败、微型源包和目标执行证据。真实离线夹具经from_run入口、Provider离线响应、局部编辑、最终DSC构建、RISC-V ELF/程序执行与同源Bundle通过。wlrctl实际30例输入及完整原树树摘要和DSC核对通过，未重复Case编译。候选成功还必须执行声明的CLI检查；完整Wayland会话未覆盖，实际补丁仍需语义复核。缓存复用仍校验源包、回执、产物和功能日志。构建失败保留已验证的本地环境反馈，不回退成探索环境。

asmixer原树复现GCC15 __float128错误；rust-hexyl原树868秒复现样例ELF的strip架构错误。两者尚未完成逐例物化审查和生产profile，不据此放行。Jammy三个Case复用474包、只补49包，523项均匹配签名索引；旧在线超时和tzdata交互中断记录保留，继续离线配置，不计Case修复或放行。

Runner已接入实际30例选择及双数据集，付费前拒绝未放行Case；冻结local profile/选择清单变化使运行失效。官网Bundle仍只容纳原24例，并要求30例终态齐全，六例不会混入官网上传。共享正式验证器本分支缺失，不宣称其他Agent路径获得支持。

宿主100项回归通过，含真实Docker交付，无跳过；Agent未变，沿用0.2.2的65项及实际Python3.11回归证据。新警告抑制或禁用Werror标需审查，不作为自动有效修复。bb check/package已通过；bb ready未执行。libunwind已有同条件本地修复证据，限制与费用见validation.md。尚无本轮新官网回执，完整30例及官网24例均未完成。

Jammy追加状态：非交互离线配置已结束，镜像43ca1edd已冻结。原树和逐例验收尚待执行。证据riscv-jammy-selected3-bootstrap-resume-receipt.json；不更改handoff-v3中三例未放行状态。

## 追加验收v4与wlrctl定向结果

最新`handoff-v4.json`：官方仍2/24，RISC-V现在3/6（wlrctl、asmixer、rust-hexyl），合计5/30。新增两例签名rootfs、294个新增DEB及366包最终闭包验证；实际源DSC/树与原树回执一致，微型源包及生产入口验收通过。不重复其原树编译。Jammy523包和611包安装闭包也验证，但其三例候选功能检查/profile尚未接入，仍不发模型。

asmixer原始Help约定退出1。功能profile显式固定expected_exit_code=1，退出0、2或缺少usage均拒绝；其他检查默认0。此约定只用于目标程序帮助测试，不改变源码构建或既有测试退出码判定。红绿回归通过，宿主101项通过。

wlrctl已在0.2.2提交包及宿主ac54a90完成3次真实调用，新增0.02953524元，一次构建/CLI检查通过。模型仅将is_ascii中的负char判断改为unsigned-char字节大于127。额外在同一RISC-V环境提取实际函数，signed/unsigned两种char模式均穷举65536个双字节输入通过；原树unsigned-char负对照失败，signed-char对照通过。候选编译保持-Werror。没有关闭警告/测试或删除检查。最终DSC SHA`459a81d9cd76951e7f8eaf2d3dc9c3ea5d9c501449be42a9e2be034dffa3cbd7`与构建和Bundle内相同；源包Bundle SHA`b4523678a2444afa956d354e706d51895ea466f8d78c393ee3fc1040b1fa2fe9`。完整Wayland会话仍未覆盖，结果不具有官方Case身份。

本轮共15次新付费调用；同一本账累计32.83534016元、预留0、剩余67.16465984元。费用、实际Provider类、解包包模块及源码对应关系保留；不将0.2.1 libunwind与0.2.2 wlrctl拼成同版本30例统计。两例局部成果均未新增官网确认。

## 追加验收v5：六例本地RISC-V放行

以`handoff-v5.json`为准：官方2/24为locked-local；新增本地RISC-V六例均完成签名物化、原树失败复现、实际输入入口及候选检查profile验收，等级verified-local-materialization。合计8/30，仍有22例官方环境阻塞。没有声称当前官网环境覆盖本地六例，也没有声称30例评估结束。共享正式Agent路径未变，本分支实际执行EvidenT独立Runner/Builder。

Jammy三例原树分别复现GTK Mono依赖配置错误、SIKE架构配置错误、R包SIMD/SERVER错误。liboqs并行任务的首个源目录由P434变P503，均来自同一共享config.h；R安装前缀多xvfb-run，保留为已知差异。611包闭包已核验，原先在线超时、tzdata交互中断和离线恢复均保留。

新增库检查仍先核候选ELF。Python/R解释器来自冻结目标镜像；只读候选产物挂载，断网、去cap、限额，独立64MiB tmpfs供R临时文件。此前只读根目录的R临时文件失败已定位，未关闭检查。真实微型DSC经离线Provider局部修改、导出、目标构建、Python ctypes与R .C调用、同源Bundle和缓存均通过。

三例未来候选分别必须通过：两种GTK库的目标加载和类型注册；liboqs的Kyber512与SIKE-p434密钥封装往返；RandomFieldsUtils目标加载、版本、2x2线性方程与排序检查。这些是新增验证，不替换或关闭原包测试；完整桌面/全部密码算法/所有数值方法仍不作保证。

另收紧微型证据复核：源DSC及附件、完整解包树、实际DEB、已执行程序字节均重新核对，ELF浮点ABI必须lp64d。六例已有产物读验通过，无源码构建重跑；后续候选也强制该ABI并记录e_flags。相同machine但错误浮点ABI、DEB字节变化、错误非零退出码均有红绿回归。宿主105项通过，无跳过；Agent仍为已打包验证的0.2.2。

asmixer定向修复7次调用、0.04638656元，一次构建及帮助命令检查通过。模型只改Makefile，去除伪造的__i386__并改用_DEFAULT_SOURCE；源码逻辑、测试及断言未变。最终DSC/构建/Bundle同一，ELF64/lp64d；完整X11/OSS音频会话未覆盖。证据asmixer-pilot-comparison.json。本轮新22次付费调用；同一累计账本32.88172672元，预留0，余67.11827328元，上限100元。新官网确认仍0例。

## 追加验收v6：popgen与元数据恢复

最新`handoff-v6.json`放行9/30：官方3例（libunwind、libbpp-core、libbpp-popgen）为locked-local；本地六例RISC-V为verified-local-materialization。其余21例官方环境不发模型。此版本逐例替换旧的“manifest/lock均缺失”标签：22/24 manifest、24/24 lock的原字节已按当前官网SHA恢复。另两份manifest仍未恢复，buildconfig当前只覆盖三例；digest的361包与精确manifest/lock均匹配，当前Mantic buildconfig仍不匹配，未重新装依赖或放行。

popgen与core使用同一SHA的公开buildconfig。仅补四个缺失DEB，均从主档案取得并核对当前官方SHA及包身份；219包齐全。原树OBS后端545秒复现同样的符号检查失败，消失的2个符号集合与初始日志完全一致。186条installing/keeping版本记录全部对应精确离线池，没有未知包版本。首次日志解析只统计installing漏掉一条keeping dpkg，旧解析保留并追加v2；未重跑构建。此处为完整安装版本日志取证，没有事后导出被清理的chroot文件，不将其称为独立的已安装payload快照。

实际RISC-V解释器从本任务运行进程读得QEMU10.2.3、SHA`3ddd4d6ec959cbf040176a335e33fd6c21d1097073d686b8fff02cd516e083b4`。WSL中解释器路径不可见，binfmt的POCF注册已记录；当前进程观察不回填过去的身份。本地/官网资源、仿真和精确计时起止差异继续保留。

rust-hexyl定向模型8次调用、0.06213328元，一次构建及3个目标程序检查通过。模型只为dh_strip排除Cargo源码注册表子树；原有四个跨架构二进制样例仍在最终开发包中，逐字节与原输入相同。实际hexyl程序仍参与strip和执行检查，未删测试或断言。最终DSC/构建/Bundle相同，详细见rust-hexyl-pilot-comparison.json。

本阶段仍在串行运行其他已放行Case。各Case冻结自己的包、宿主提交、材料和价格；本次提交只更新验收/报告，宿主执行代码仍与c316ef1逐字相同。不把这些分阶段结果当作同一冻结的完整30例测试。新官网确认仍0例。

## 追加验收v7：质量规则与已放行测试终态

放行范围仍为9/30，见`handoff-v7.json`。宿主质量规则v3新增：关闭请求功能、移除必要依赖要求、缩小symbols覆盖、减少C/C++测试断言均需审查；明确关闭CMake测试直接拒绝。五项回归先失败后通过，完整宿主110项通过。对既有七个候选只重新做静态质量审查，未重跑模型/构建：libunwind、wlrctl、asmixer、rust-hexyl和R包保持clean；libayatana转为review_required；liboqs本来构建失败，不获有效标签。旧回执不改。

libayatana原候选新增“缺Gtk#/Mono就set ENABLE_BINDINGS_MONO OFF”，也会覆盖用户显式ON；注释宣称可以强制开启，与行为不符。GTK2/GTK3目标库检查虽通过，这不足以证明配置修复正确。追加post-quality-v1，valid_repair=false；后续从该候选做受限模型修订，不由宿主写修复答案。

liboqs本轮24次调用、0.48457424元，两个新候选实际构建均失败。第一例引入-march=native而RV GCC拒绝；第二例仍缺SIKE通用后端的字段定义并触发-Werror。该Case保留build_failed终态，不将模型失败冒充环境未放行，也不关闭检查再试。原树对照计入控制器既有build计数，故max_builds=3包含已复用对照，实际新构建2次。

R包25次调用、0.76461964元后通过目标构建与声明的R检查。模型让非CPUID平台返回“不支持x86 SIMD”，使用既有通用路径，并把只适用x86的最低SSE检查放回CPUID条件；两份安装/源码头文件同步，其他数值断言和容差未改。额外在目标环境按固定种子检查1/2/7/64维正定矩阵求逆和交叉乘积及排序，求逆最大误差7.72e-16，小于新增检查1e-10。结果仍只支持所测数值路径，不代表所有算法或性能。最终DSC/构建/Bundle同一，见r-cran-randomfieldsutils-pilot-comparison.json。

当前七例模型试跑分属多个明确冻结：5例获本地构建修复证据、1例需审查、1例失败；这是分期定向结果，不是完整30例统一修复率。当前同一本账累计34.28096164元、预留0、剩余65.71903836元。新官网确认0例。

## 追加验收v8：源包协议与中断恢复

当前以`handoff-v8.json`逐例状态为准，放行仍为官方3/24 locked-local及本地RISC-V六例，合计9/30。其余21例不发模型；没有新官网确认。宿主新增五项真实Debian源包回归，先失败后通过，完整115项通过。日志另存test-evidence-archive-index-v3.json；既有Agent65项不重跑。

core和popgen首个候选后端均构建成功，但旧宿主误把`.changes`省略未变orig归档判为错误。Debian dpkg-genchanges默认-si或-sd允许此情形。现仅允许orig附件省略，仍核DSC全部附件字节、源格式和完整解包树（路径、类型、内容、执行位及链接）。非orig缺失、字节缺失、源码树不同均拒绝。core的Debian tar解压后字节完全相同，差异来自XZ编码。两例既有产物均重新读验，无Case构建重跑；旧回执不覆盖，证据见core-artifact-reclassification-v2和popgen-pre-resume-verification。

实际候选chroot各186包均来自精确池，dpkg --verify无差异。两例只改amd64 symbols文件，剩余4132/1356条要求均有导出；core相对冻结旧二进制的1068个强Bpp符号保留，149个公开头文件相同。冻结g++11、目标候选库上的模板/内联和动态API探针通过。但12个旧弱符号确实曾导出，重新编译的客户端不能证明历史二进制ABI。两例继续review_required，valid_repair=false；不以元数据修改构建成功直接放行质量。

popgen控制器在发现宿主误判后停住，必要构建及只读取证继续；构建结束后旧控制器终止，没有在旧验证器下继续付费，没有伪造finish。保留16次调用、轨迹和中断回执，随后在已提交修正上受限续跑。libayatana受限修订仍会把显式ON改OFF，继续不认可。core既有模型轮次保留为质量待审。

更正v7关于liboqs计数的解释：原树反馈只更新EvidenceState，不占client.builds。实际三个外层尝试分别为8/9/7轮，第一轮finish但未构建，后两轮各构建一次，故实际两次新构建。旧解释保留，追加liboqs-attempt-count-clarification.json。

官网四小时含环境准备的政策已知，本地计时边界仍未证明一致。digest仍缺当前Mantic精确buildconfig，不能当作格式差异；已匹配依赖不重复安装。全30统一评估、官网24新验证和bb ready均未执行。

## 追加验收v9：当前交接与协议变更

当前以handoff.json及handoff-v9.json为准，逐例scoped-status包含全部30个环境/模型状态，不是Runner终态文件。仍放行9/30，定向结果5认可、3待审、1失败；21官方Case未运行模型。popgen14次续跑无新构建，仍需审查；归档适配脚本错误仅追加离线修正。宿主115项及Agent65项既有日志保留。

官网环境目录和已有包说明未变；提交协议出现rc.4及官方注入模型/Hosted Smoke要求，但下载链接仍rc.2、当前模型指南404。新协议不冒称已实现。matrix-protocol-update-v2及status.md记录差异。全30统一评估、官网24新验证、Hosted Smoke和bb ready均未完成，新官网确认0。

## 追加验收v10：继续推进与材料可用性纠正

上次阶段报告后过早结束，继续后新增3628个精确DEB；官方24例4911个去重DEB和7339引用均经生产verify_materials通过，无安装/Case重编译。仍放行9/30，其余21缺精确buildconfig、两份manifest仍缺，逐例handoff-v10已删除过期DEB缺失标签而保留硬阻塞。

官网实际版本目录提供模型接入v0.1和rc.4，均已核SHA；旧直链404观察保留，可用性推断已纠正。EvidenT0.2.3托管Chat适配及错误非零退出完成，7项RED、8项协议/实际本地HTTP入口和完整73项Python3.11回归通过；rc.4 check/package及17文件一致性通过。新包没有Case成绩或官方模型调用，旧9例结果不迁移为新版成绩。详见status-v10与matrix-protocol-update-v3。
