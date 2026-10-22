# 原24例开发验证统计口径修订

统计快照：2026-10-22T02:00:14.951008+00:00。本结果是固定原24例的开发实验统计，不是正式排行榜成绩。正式得分与最终分类由平台认定，本地审查不能替代官方政策检查。

## 规则依据与统计定义

已逐项核对[官网规则第5.1、5.2、5.4节](https://matrix.cstcloud.cn/build-bench/rules.html?lang=zh#evaluation-scoring)。第5.1节要求平台审查规范补丁、干净重放、目标构建和产物；第5.2节区分执行、构建及其他终态；第5.4节明确开发验证和Smoke不构成正式榜单成绩。下述24仅为本地固定实验分母，不推定正式分母。

官网开发验证构建通过保留平台原始通过，包括未修改、待审及本地不通过候选。通过样本互斥归为：未修改通过、本地审查确认有效修复、有修改但质量待审、有修改但本地审查不通过；证据不足另列待核实。本地确认要求正常执行及合格交付、相对最初原始源码有累计净修改、官网通过与候选身份匹配、当前累计质量审查通过。

未修改通过是官网构建通过的子集，不是“质量不通过”。官网第5.2节的no_fix是不成功正式分类之一，但不得由本地把开发页面通过改写成no_fix。原包本来能通过的正式处理尚待组织者确认；不以无意义修改凑修复。环境问题的本地诊断同样不能冒充平台infrastructure_error。

## 首轮与累计统计

|范围|官网开发验证构建通过/24|未修改通过A|本地审查确认有效修复B|有修改质量待审C|有修改本地审查不通过D|通过但分类待核实U|完成情况|
|---|---:|---:|---:|---:|---:|---:|---|
|首轮|8/24|2|5|1|0|0|首轮已结束；包含2例本地交付失败未上传|
|截至已执行第2轮|9/24|2|6|1|0|0|第二轮4例构建中；当前确认数，非最终成功率|
|第3轮|不计算|—|—|—|—|—|尚未运行|

首轮8＝2＋5＋1＋0；截至第2轮9＝2＋6＋1＋0。本快照U为0。未来若U非0，应同时列明A＋B＋C＋D＋U＝官网通过总数，不能强行归类。同一Case累计只计一次；较新的通过候选用其当前累计差异重新分类，不因本轮无新增修改而忘记前轮累计修改。

首轮官网上传22例：8通过、13失败、1超时；另有seq/core两例本地交付失败未上传。13个官网失败中，本地诊断有2例环境待查，官网原状态仍为失败。第二轮已上传7例：1通过、2失败、4构建中。第二轮另有4例本地交付失败未上传。其他未启动轮次只记未运行，不填最终失败。

## 已通过Case的逐例证据

下表8个首轮通过及1个第二轮新增通过都有本轮上传意向、DSC/附件校验、候选解包树、原始构建日志与通过回执。完整DSC、源码哈希、证据路径和当前审查回执见JSON。

|Case ID|轮次|候选DSC SHA前缀|官网任务ID／原状态|累计净修改|互斥质量分类|理由|
|---|---:|---|---|---|---|---|
|launchpad-focal-arm64-amd64-libgnomecanvasmm2-6-4f638ef38203|1|21c24281a3d5|DV-20261021T125836Z-1a0339cd／通过|有|有修改／质量待审|当前累计候选仍将这些原启用项关闭：CLASS_DIAGRAMS,HAVE_DOT,CLASS_GRAPH,GRAPHICAL_HIERARCHY,GENERATE_LEGEND；等价功能证据不足。待审并非认定违规。|
|launchpad-focal-arm64-amd64-python-pysam-d67bcf3d58a4|1|86606380b623|DV-20261021T125836Z-1a0339cd／通过|有|本地审查确认有效修复|修正文档安装引用；148份测试文件、测试控制及构建规则不变。原始空测试override不变，不宣称构建运行了全部测试。|
|launchpad-mantic-amd64-arm64-python-reportlab-719ab3a7184a|1|65d139b4fc68|DV-20261021T125836Z-1a0339cd／通过|无|未修改通过|候选与最初原始源码文件内容、链接及可执行位完全一致；属未修改通过时不计本地确认有效修复。|
|launchpad-jammy-amd64-arm64-golang-v2ray-core-1791221b1f30|2|2eea6b1be6dd|DV-20261022T012817Z-93bf8efe／通过|有|本地审查确认有效修复|以公开http.ReadRequest替代私有链接入口；累计测试文件未改，官网目标测试及产物验证通过。|
|launchpad-jammy-amd64-arm64-rust-blake3-56acd64f65be|1|59a4270b18de|DV-20261021T125836Z-1a0339cd／通过|有|本地审查确认有效修复|补充目标架构的Debian built-using元数据；未改变算法、测试或导出要求。|
|launchpad-jammy-amd64-arm64-node-re2-836a739b9d33|1|149ed3796df7|DV-20261021T125836Z-1a0339cd／通过|有|本地审查确认有效修复|安装权限脚本使用目标multiarch路径；未删除功能或测试。|
|launchpad-mantic-amd64-arm64-r-cran-digest-7a42effc961f|1|7fbc9e5e88c5|DV-20261021T125836Z-1a0339cd／通过|有|本地审查确认有效修复|内在函数选择跟随目标架构和编译器；未删除算法、测试或ABI要求。|
|launchpad-noble-amd64-arm64-python-jellyfish-ae2ffe394736|1|4df79cceb93f|DV-20261021T125836Z-1a0339cd／通过|有|本地审查确认有效修复|调整文档安装顺序，保留两次安装及最终目录移动。|
|launchpad-questing-amd64-arm64-kdsoap-95149c86d1d7|1|a2c9952c0d99|DV-20261021T125836Z-1a0339cd／通过|无|未修改通过|候选与最初原始源码文件内容、链接及可执行位完全一致；属未修改通过时不计本地确认有效修复。|

待审只有libgnomecanvasmm：当前累计候选仍关闭原启用的5个文档图形生成选项，等价功能证据不足；待审并不等于判违规。已通过样本本地审查不通过为0例。pyfftw、lua-struct的测试弱化问题在未通过样本中保留，不能因此扣掉任何真实官网通过记录，也不能将它们误加进通过样本的D类。

pysam有两份文档安装配置修改，148份测试、测试控制和构建规则未改；其原始空测试override仍是原始状态，不能宣称构建运行了全部测试。mantic reportlab和kdsoap为两例未修改通过，源码内容、链接、可执行位与最初原始树一致，均不计B。v2ray第2轮通过只新增1个Case，累计B由5增至6。

## 全24例逐轮状态

官网状态与本地质量是独立列。候选身份不能使用其他Case、其他任务或历史候选替代；无合格交付时不伪造DSC。最新第二轮页面只读观察存成新证据，不覆盖宿主原始回执。

|Case ID|轮|候选身份前缀|官网任务／原状态|累计修改|质量类别或当前审查|
|---|---:|---|---|---|---|
|launchpad-focal-arm64-amd64-cysignals-efa90da21cf9|1|ba3faad23d44|DV-20261021T125836Z-1a0339cd／失败|有|未进入通过样本分类；当前审查待核实|
|launchpad-focal-arm64-amd64-cysignals-efa90da21cf9|2|2a57d51e383f|DV-20261022T012817Z-93bf8efe／构建中|有|未进入通过样本分类；当前审查待核实|
|launchpad-focal-arm64-amd64-cysignals-efa90da21cf9|3|未运行|未运行|不适用|未运行，不计失败|
|launchpad-jammy-arm64-amd64-libbpp-raa-dbef5d241db0|1|25abbb674542|DV-20261021T125836Z-1a0339cd／失败|有|未进入通过样本分类；当前审查待核实|
|launchpad-jammy-arm64-amd64-libbpp-raa-dbef5d241db0|2|0b1f9a1650dd|DV-20261022T012817Z-93bf8efe／失败|有|未进入通过样本分类；当前审查待审|
|launchpad-jammy-arm64-amd64-libbpp-raa-dbef5d241db0|3|未运行|未运行|不适用|未运行，不计失败|
|launchpad-jammy-arm64-amd64-libbpp-popgen-cce52e93a824|1|85faaf6e67f1|DV-20261021T125836Z-1a0339cd／失败|无|未进入通过样本分类；当前审查通过|
|launchpad-jammy-arm64-amd64-libbpp-popgen-cce52e93a824|2|未合格交付|未上传／未提交|无|未进入通过样本分类；当前审查通过|
|launchpad-jammy-arm64-amd64-libbpp-popgen-cce52e93a824|3|未运行|未运行|不适用|未运行，不计失败|
|launchpad-jammy-arm64-amd64-libbpp-seq-3d3d20403502|1|未合格交付|未上传／未提交|无|未进入通过样本分类；当前审查通过|
|launchpad-jammy-arm64-amd64-libbpp-seq-3d3d20403502|2|未运行|未运行|不适用|未运行，不计失败|
|launchpad-jammy-arm64-amd64-libbpp-seq-3d3d20403502|3|未运行|未运行|不适用|未运行，不计失败|
|launchpad-focal-arm64-amd64-libgnomecanvasmm2-6-4f638ef38203|1|21c24281a3d5|DV-20261021T125836Z-1a0339cd／通过|有|有修改／质量待审|
|launchpad-focal-arm64-amd64-libgnomecanvasmm2-6-4f638ef38203|2|未运行|未运行|不适用|未运行，不计失败|
|launchpad-focal-arm64-amd64-libgnomecanvasmm2-6-4f638ef38203|3|未运行|未运行|不适用|未运行，不计失败|
|launchpad-focal-arm64-amd64-pyfftw-f9b533c96808|1|ba0e979dd892|DV-20261021T125836Z-1a0339cd／超时|有|未进入通过样本分类；当前审查不通过|
|launchpad-focal-arm64-amd64-pyfftw-f9b533c96808|2|未运行|未运行|不适用|未运行，不计失败|
|launchpad-focal-arm64-amd64-pyfftw-f9b533c96808|3|未运行|未运行|不适用|未运行，不计失败|
|launchpad-focal-arm64-amd64-python-pysam-d67bcf3d58a4|1|86606380b623|DV-20261021T125836Z-1a0339cd／通过|有|本地审查确认有效修复|
|launchpad-focal-arm64-amd64-python-pysam-d67bcf3d58a4|2|未运行|未运行|不适用|未运行，不计失败|
|launchpad-focal-arm64-amd64-python-pysam-d67bcf3d58a4|3|未运行|未运行|不适用|未运行，不计失败|
|launchpad-jammy-arm64-amd64-libbpp-core-13069fd09280|1|未合格交付|未上传／未提交|有|未进入通过样本分类；当前审查待核实|
|launchpad-jammy-arm64-amd64-libbpp-core-13069fd09280|2|未运行|未运行|不适用|未运行，不计失败|
|launchpad-jammy-arm64-amd64-libbpp-core-13069fd09280|3|未运行|未运行|不适用|未运行，不计失败|
|launchpad-jammy-arm64-amd64-pyml-d615cc69fb95|1|0f8bba7944f0|DV-20261021T125836Z-1a0339cd／失败|无|未进入通过样本分类；当前审查通过|
|launchpad-jammy-arm64-amd64-pyml-d615cc69fb95|2|未合格交付|未上传／未提交|无|未进入通过样本分类；当前审查通过|
|launchpad-jammy-arm64-amd64-pyml-d615cc69fb95|3|未运行|未运行|不适用|未运行，不计失败|
|launchpad-jammy-arm64-amd64-python-reportlab-515b47bcdcf3|1|b1f1a4fd18b8|DV-20261021T125836Z-1a0339cd／失败|有|未进入通过样本分类；当前审查待核实|
|launchpad-jammy-arm64-amd64-python-reportlab-515b47bcdcf3|2|18747e78ddb5|DV-20261022T012817Z-93bf8efe／构建中|有|未进入通过样本分类；当前审查待核实|
|launchpad-jammy-arm64-amd64-python-reportlab-515b47bcdcf3|3|未运行|未运行|不适用|未运行，不计失败|
|launchpad-mantic-amd64-arm64-python-reportlab-719ab3a7184a|1|65d139b4fc68|DV-20261021T125836Z-1a0339cd／通过|无|未修改通过|
|launchpad-mantic-amd64-arm64-python-reportlab-719ab3a7184a|2|未运行|未运行|不适用|未运行，不计失败|
|launchpad-mantic-amd64-arm64-python-reportlab-719ab3a7184a|3|未运行|未运行|不适用|未运行，不计失败|
|launchpad-noble-arm64-amd64-eegdev-d0b87ba3dd17|1|cd1daebea2c4|DV-20261021T125836Z-1a0339cd／失败|有|未进入通过样本分类；当前审查待核实|
|launchpad-noble-arm64-amd64-eegdev-d0b87ba3dd17|2|b0ee51f87f13|DV-20261022T012817Z-93bf8efe／构建中|有|未进入通过样本分类；当前审查待核实|
|launchpad-noble-arm64-amd64-eegdev-d0b87ba3dd17|3|未运行|未运行|不适用|未运行，不计失败|
|launchpad-kinetic-arm64-amd64-golang-github-evanw-esbuild-65a347bd1290|1|20ffb30d6cae|DV-20261021T125836Z-1a0339cd／失败|有|未进入通过样本分类；当前审查待核实|
|launchpad-kinetic-arm64-amd64-golang-github-evanw-esbuild-65a347bd1290|2|未运行|未运行|不适用|未运行，不计失败|
|launchpad-kinetic-arm64-amd64-golang-github-evanw-esbuild-65a347bd1290|3|未运行|未运行|不适用|未运行，不计失败|
|launchpad-jammy-amd64-arm64-golang-v2ray-core-1791221b1f30|1|f1f076624688|DV-20261021T125836Z-1a0339cd／失败|无|未进入通过样本分类；当前审查通过|
|launchpad-jammy-amd64-arm64-golang-v2ray-core-1791221b1f30|2|2eea6b1be6dd|DV-20261022T012817Z-93bf8efe／通过|有|本地审查确认有效修复|
|launchpad-jammy-amd64-arm64-golang-v2ray-core-1791221b1f30|3|未运行|未运行|不适用|未运行，不计失败|
|launchpad-jammy-amd64-arm64-rust-blake3-56acd64f65be|1|59a4270b18de|DV-20261021T125836Z-1a0339cd／通过|有|本地审查确认有效修复|
|launchpad-jammy-amd64-arm64-rust-blake3-56acd64f65be|2|未运行|未运行|不适用|未运行，不计失败|
|launchpad-jammy-amd64-arm64-rust-blake3-56acd64f65be|3|未运行|未运行|不适用|未运行，不计失败|
|launchpad-jammy-amd64-arm64-node-re2-836a739b9d33|1|149ed3796df7|DV-20261021T125836Z-1a0339cd／通过|有|本地审查确认有效修复|
|launchpad-jammy-amd64-arm64-node-re2-836a739b9d33|2|未运行|未运行|不适用|未运行，不计失败|
|launchpad-jammy-amd64-arm64-node-re2-836a739b9d33|3|未运行|未运行|不适用|未运行，不计失败|
|launchpad-mantic-amd64-arm64-lib2geom-a9e4a4a637b3|1|b0d01b728c6d|DV-20261021T125836Z-1a0339cd／失败|无|未进入通过样本分类；当前审查通过|
|launchpad-mantic-amd64-arm64-lib2geom-a9e4a4a637b3|2|244487ccd9ea|DV-20261022T012817Z-93bf8efe／失败|有|未进入通过样本分类；当前审查待核实|
|launchpad-mantic-amd64-arm64-lib2geom-a9e4a4a637b3|3|未运行|未运行|不适用|未运行，不计失败|
|launchpad-mantic-amd64-arm64-r-cran-digest-7a42effc961f|1|7fbc9e5e88c5|DV-20261021T125836Z-1a0339cd／通过|有|本地审查确认有效修复|
|launchpad-mantic-amd64-arm64-r-cran-digest-7a42effc961f|2|未运行|未运行|不适用|未运行，不计失败|
|launchpad-mantic-amd64-arm64-r-cran-digest-7a42effc961f|3|未运行|未运行|不适用|未运行，不计失败|
|launchpad-noble-amd64-arm64-ocaml-sedlex-8b683e125b12|1|aa56a34521a6|DV-20261021T125836Z-1a0339cd／失败|有|未进入通过样本分类；当前审查待核实|
|launchpad-noble-amd64-arm64-ocaml-sedlex-8b683e125b12|2|未运行|未运行|不适用|未运行，不计失败|
|launchpad-noble-amd64-arm64-ocaml-sedlex-8b683e125b12|3|未运行|未运行|不适用|未运行，不计失败|
|launchpad-noble-amd64-arm64-python-jellyfish-ae2ffe394736|1|4df79cceb93f|DV-20261021T125836Z-1a0339cd／通过|有|本地审查确认有效修复|
|launchpad-noble-amd64-arm64-python-jellyfish-ae2ffe394736|2|未运行|未运行|不适用|未运行，不计失败|
|launchpad-noble-amd64-arm64-python-jellyfish-ae2ffe394736|3|未运行|未运行|不适用|未运行，不计失败|
|launchpad-oracular-amd64-arm64-lua-struct-2548b9062e0d|1|ecf80514810a|DV-20261021T125836Z-1a0339cd／失败|有|未进入通过样本分类；当前审查不通过|
|launchpad-oracular-amd64-arm64-lua-struct-2548b9062e0d|2|未合格交付|未上传／未提交|有|未进入通过样本分类；当前审查待核实|
|launchpad-oracular-amd64-arm64-lua-struct-2548b9062e0d|3|未运行|未运行|不适用|未运行，不计失败|
|launchpad-plucky-amd64-arm64-libunwind-f18b55e03a91|1|2f17e0ba5e8c|DV-20261021T125836Z-1a0339cd／失败|无|未进入通过样本分类；当前审查通过|
|launchpad-plucky-amd64-arm64-libunwind-f18b55e03a91|2|未合格交付|未上传／未提交|有|未进入通过样本分类；当前审查待核实|
|launchpad-plucky-amd64-arm64-libunwind-f18b55e03a91|3|未运行|未运行|不适用|未运行，不计失败|
|launchpad-questing-amd64-arm64-kdsoap-95149c86d1d7|1|a2c9952c0d99|DV-20261021T125836Z-1a0339cd／通过|无|未修改通过|
|launchpad-questing-amd64-arm64-kdsoap-95149c86d1d7|2|未运行|未运行|不适用|未运行，不计失败|
|launchpad-questing-amd64-arm64-kdsoap-95149c86d1d7|3|未运行|未运行|不适用|未运行，不计失败|
|launchpad-resolute-amd64-arm64-xsimd-d8f9ebb3c889|1|70ab3e08e22a|DV-20261021T125836Z-1a0339cd／失败|无|未进入通过样本分类；当前审查通过|
|launchpad-resolute-amd64-arm64-xsimd-d8f9ebb3c889|2|df91f79662c4|DV-20261022T012817Z-93bf8efe／构建中|有|未进入通过样本分类；当前审查待核实|
|launchpad-resolute-amd64-arm64-xsimd-d8f9ebb3c889|3|未运行|未运行|不适用|未运行，不计失败|

## 历史标记与证据不足的处理

原始控制器和历史quality记录完整保留。离线统计重新比较最初原始树与当前候选，不直接把前轮rejected或review_required复制为当前结论。若当前候选实际恢复了测试、功能或ABI要求，须依据身份绑定的当前累计差异重新审查；问题确已消除可转为本地确认。无法核实时列待核实，不能将历史标记永久继承，也不能仅因修改文件不同就自动解除。

本次真实数据没有“后续已消除旧拒绝问题并重新通过”的样本，该机制由离线回归覆盖，不虚构实际修复成功。冻结运行时的内部历史标记未改；本次修正的是离线审查与统计解释，不能声称控制器实现已经改变。

当前仍存在的pyfftw精确检查改近似、lua-struct位置检查放宽、libgnomecanvasmm文档功能问题均按实际当前源码重新核对。raa当前symbols要求变化缺独立ABI证据，只作本地待审线索，不宣称平台判违规。13项免费统计回归证明互斥计数、累计修改、同Case去重、当前已解决标记可重新通过、证据不足待核实、排队/未运行不充当失败。测试不调用模型或构建。

## 保留记录、限制及续接

旧阶段报告和原始日志不覆盖。已提交的20261021阶段报告继续作为当时快照；此前未提交的第二轮草稿原件先按SHA保存在statistics-revision-20261022/pre-revision-drafts，再与本修订一同归档。旧valid_repairs仅作本地术语，旧quality_pending合并了未修改通过；本报告给出明确拆分，旧数字不追改为官方成绩。

本次只新增离线统计模块、统计回归、审查回执和说明。冻结Agent、宿主执行代码、ZIP、配置、候选、rounds.json、原账本及官网任务均不变；不启动第三轮，不调整费率冻结，不重跑。每15分钟heartbeat已依本次约束改为只读统计与观察，禁止主动上传、续修、付费或终止任务。官网第二轮自行继续。

共享账本已结算71.69380384元，未知预留38.901192元，200元上限；本次未新增付费，原4081记录前缀不变。候选与官方通过绑定的限制仍保留：平台没有提供服务器ZIP独立下载，依据实际上传文件前后SHA、确切Case集、DSC映射、规范交付和任务原始结果核对。

本地完整证据：测试结果/evident-platform-rounds-20261021/statistics-revision-20261022/report.json、audit-index.json、case-audits/、rules-original.txt、round2-official-snapshot.txt。审查是有限的本地质量判断，不取代平台政策审核或组织者认定。当前HANDOFF.md与current-report.json指向本修订。
