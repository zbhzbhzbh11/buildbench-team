# 原24例：第二轮官网终态与统计更新

快照：2026-10-22T02:48:36.631042+00:00。仅更新统计与说明；冻结Agent、候选、宿主、rounds.json及账本不变。没有新Agent运行、模型请求、上传、重试、终止或第三轮。

依据[官网规则5.1、5.2、5.4节](https://matrix.cstcloud.cn/build-bench/rules.html?lang=zh#evaluation-scoring)，本结果为开发实验统计，不是正式排行榜成绩。本地审查不能代替官方政策、规范修复重放、目标构建和产物认定。固定原24分母。未修改通过不自行改写为正式no_fix；原包可通过的正式处理仍待组织者确认。

## 首轮与累计

|范围|官网开发验证构建通过|未修改通过A|本地审查确认有效修复B|有修改质量待审C|有修改本地审查不通过D|分类待核实U|
|---|---:|---:|---:|---:|---:|---:|
|首轮|8/24|2|5|1|0|0|
|截至第2轮|12/24|2|9|1|0|0|
|第3轮|未运行，不计算|—|—|—|—|—|

12＝2＋9＋1＋0。首轮5/24是8/24的子集；上一快照9/24、6/24分别增至12/24、9/24。同Case累计只计一次。两例未修改通过是mantic reportlab、kdsoap；累计对最初原始源码比较。待审仍为libgnomecanvasmm五项文档图形功能关闭，等价证据不足，待审不是认定违规。已通过样本本地不通过为0。

第二轮官网任务DV-20261022T012817Z-93bf8efe已完成：7例4通过、3失败、0构建中、0排队、0超时、0系统错误，任务时长55分7秒。精确上传ZIP SHA：768bd69625d03e57ddbe355a1dfcba2589e285f8c60e0566295b471104fd3bb7。没有重新上传。原始接收回执仍保留running/当时状态，本次另存终态，不覆盖旧证据。

截至第2轮最新Case状态：12官网通过、3源码/测试构建失败、2环境待查（官网原状态仍失败）、1官网超时、6本地交付失败；合计24。第二轮11例Agent运行中7例交付上传、4例交付失败。seq/core首轮交付失败和独立补测不替换主实验记录。未启动的轮次写未运行，不算最终失败，第三轮未运行不能称完整三轮成绩。

## 第二轮逐例终态

|Case ID|DSC SHA前缀|官网原状态|累计修改|本地分类／说明|官网Case耗时|
|---|---|---|---|---|---:|
|launchpad-focal-arm64-amd64-cysignals-efa90da21cf9|2a57d51e383f|通过|有|本地审查确认有效修复；只修复help2man封装脚本的路径、Python 3选择及参数；核心库、全部测试和ABI/产物安装配置不变。原管道状态未可靠传播的问题不由本次引入；新增缺脚本/解释器检测仍失败退出。|2931秒|
|launchpad-jammy-arm64-amd64-libbpp-raa-dbef5d241db0|0b1f9a1650dd|失败|有|未通过，未进入通过样本分类；dpkg-gensymbols报告原有symbols/patterns缺失，dh_makeshlibs退出；当前symbols改动仍需本地ABI审查，不冒充官方违规结论。|1235秒|
|launchpad-jammy-arm64-amd64-python-reportlab-515b47bcdcf3|18747e78ddb5|通过|有|本地审查确认有效修复；只修复Python完整主次版本、文档模块路径及先构建后生成文档的依赖；测试源码、断言、产物拆分及文档生成目标保留。原有安装阶段删除测试/示例文件的规则未改变，不归因本轮。|1983秒|
|launchpad-noble-arm64-amd64-eegdev-d0b87ba3dd17|b0ee51f87f13|通过|有|本地审查确认有效修复；只过滤不受支持的-fno-cf-protection负向编译参数并保留优化/警告追加；原hardening配置、功能选项、全部测试与symbols/ABI要求不变。|3304秒|
|launchpad-jammy-amd64-arm64-golang-v2ray-core-1791221b1f30|2eea6b1be6dd|通过|有|本地审查确认有效修复；以公开http.ReadRequest替代私有链接入口；累计测试文件未改，官网目标测试及产物验证通过。|459秒|
|launchpad-mantic-amd64-arm64-lib2geom-a9e4a4a637b3|244487ccd9ea|失败|有|未通过，未进入通过样本分类；CTest 24项中ellipse-test、elliptical-arc-test两项失败；失败上下文和终态已保留，本轮无超时。|565秒|
|launchpad-resolute-amd64-arm64-xsimd-d8f9ebb3c889|df91f79662c4|失败|有|未通过，未进入通过样本分类；doctest 343个测试用例中10个失败；8814条断言中49条失败，dh_auto_test退出；不是环境准备或超时。|1547秒|

三例新增终态通过均重新核对正常完成、合格交付、原始至当前累计差异、DSC/附件、上传绑定和日志：cysignals只改help2man封装与参数；jammy reportlab只改Python版本和文档构建路径/依赖；eegdev只过滤不支持的负向编译选项。测试源码、断言、功能选项和ABI要求未改。cysignals原管道返回状态的局限未由本轮引入；reportlab安装阶段原有删除测试/示例文件规则不变，不误判为本轮删测试。

日志均保留官网原始公开片段及SHA。raa的终态页面与日志、v2ray已归档终态日志按同任务同候选复用，不重复下载；其余五例本次下载。大日志可能裁剪早期无关输出，记录为公开片段，不冒称无限制全量日志。失败上下文和终态可见，但当前统计范围不启动下一轮。

## 全24例逐轮状态

|Case ID|轮次|候选DSC SHA前缀|官网任务ID／原状态|累计修改|质量分类／交付状态|
|---|---:|---|---|---|---|
|launchpad-focal-arm64-amd64-cysignals-efa90da21cf9|1|ba3faad23d44|DV-20261021T125836Z-1a0339cd／失败|有|未进入通过样本分类；当前审查待核实|
|launchpad-focal-arm64-amd64-cysignals-efa90da21cf9|2|2a57d51e383f|DV-20261022T012817Z-93bf8efe／通过|有|本地审查确认有效修复|
|launchpad-focal-arm64-amd64-cysignals-efa90da21cf9|3|未运行|未运行|不适用|未运行，不计失败|
|launchpad-jammy-arm64-amd64-libbpp-raa-dbef5d241db0|1|25abbb674542|DV-20261021T125836Z-1a0339cd／失败|有|未进入通过样本分类；当前审查待核实|
|launchpad-jammy-arm64-amd64-libbpp-raa-dbef5d241db0|2|0b1f9a1650dd|DV-20261022T012817Z-93bf8efe／失败|有|未进入通过样本分类；当前审查待审|
|launchpad-jammy-arm64-amd64-libbpp-raa-dbef5d241db0|3|未运行|未运行|不适用|未运行，不计失败|
|launchpad-jammy-arm64-amd64-libbpp-popgen-cce52e93a824|1|85faaf6e67f1|DV-20261021T125836Z-1a0339cd／失败|无|未进入通过样本分类；当前审查通过|
|launchpad-jammy-arm64-amd64-libbpp-popgen-cce52e93a824|2|未合格交付|未上传／未提交|无|本地交付失败|
|launchpad-jammy-arm64-amd64-libbpp-popgen-cce52e93a824|3|未运行|未运行|不适用|未运行，不计失败|
|launchpad-jammy-arm64-amd64-libbpp-seq-3d3d20403502|1|未合格交付|未上传／未提交|无|本地交付失败|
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
|launchpad-jammy-arm64-amd64-libbpp-core-13069fd09280|1|未合格交付|未上传／未提交|有|本地交付失败|
|launchpad-jammy-arm64-amd64-libbpp-core-13069fd09280|2|未运行|未运行|不适用|未运行，不计失败|
|launchpad-jammy-arm64-amd64-libbpp-core-13069fd09280|3|未运行|未运行|不适用|未运行，不计失败|
|launchpad-jammy-arm64-amd64-pyml-d615cc69fb95|1|0f8bba7944f0|DV-20261021T125836Z-1a0339cd／失败|无|未进入通过样本分类；当前审查通过|
|launchpad-jammy-arm64-amd64-pyml-d615cc69fb95|2|未合格交付|未上传／未提交|无|本地交付失败|
|launchpad-jammy-arm64-amd64-pyml-d615cc69fb95|3|未运行|未运行|不适用|未运行，不计失败|
|launchpad-jammy-arm64-amd64-python-reportlab-515b47bcdcf3|1|b1f1a4fd18b8|DV-20261021T125836Z-1a0339cd／失败|有|未进入通过样本分类；当前审查待核实|
|launchpad-jammy-arm64-amd64-python-reportlab-515b47bcdcf3|2|18747e78ddb5|DV-20261022T012817Z-93bf8efe／通过|有|本地审查确认有效修复|
|launchpad-jammy-arm64-amd64-python-reportlab-515b47bcdcf3|3|未运行|未运行|不适用|未运行，不计失败|
|launchpad-mantic-amd64-arm64-python-reportlab-719ab3a7184a|1|65d139b4fc68|DV-20261021T125836Z-1a0339cd／通过|无|未修改通过|
|launchpad-mantic-amd64-arm64-python-reportlab-719ab3a7184a|2|未运行|未运行|不适用|未运行，不计失败|
|launchpad-mantic-amd64-arm64-python-reportlab-719ab3a7184a|3|未运行|未运行|不适用|未运行，不计失败|
|launchpad-noble-arm64-amd64-eegdev-d0b87ba3dd17|1|cd1daebea2c4|DV-20261021T125836Z-1a0339cd／失败|有|未进入通过样本分类；当前审查待核实|
|launchpad-noble-arm64-amd64-eegdev-d0b87ba3dd17|2|b0ee51f87f13|DV-20261022T012817Z-93bf8efe／通过|有|本地审查确认有效修复|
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
|launchpad-oracular-amd64-arm64-lua-struct-2548b9062e0d|2|未合格交付|未上传／未提交|有|本地交付失败|
|launchpad-oracular-amd64-arm64-lua-struct-2548b9062e0d|3|未运行|未运行|不适用|未运行，不计失败|
|launchpad-plucky-amd64-arm64-libunwind-f18b55e03a91|1|2f17e0ba5e8c|DV-20261021T125836Z-1a0339cd／失败|无|未进入通过样本分类；当前审查通过|
|launchpad-plucky-amd64-arm64-libunwind-f18b55e03a91|2|未合格交付|未上传／未提交|有|本地交付失败|
|launchpad-plucky-amd64-arm64-libunwind-f18b55e03a91|3|未运行|未运行|不适用|未运行，不计失败|
|launchpad-questing-amd64-arm64-kdsoap-95149c86d1d7|1|a2c9952c0d99|DV-20261021T125836Z-1a0339cd／通过|无|未修改通过|
|launchpad-questing-amd64-arm64-kdsoap-95149c86d1d7|2|未运行|未运行|不适用|未运行，不计失败|
|launchpad-questing-amd64-arm64-kdsoap-95149c86d1d7|3|未运行|未运行|不适用|未运行，不计失败|
|launchpad-resolute-amd64-arm64-xsimd-d8f9ebb3c889|1|70ab3e08e22a|DV-20261021T125836Z-1a0339cd／失败|无|未进入通过样本分类；当前审查通过|
|launchpad-resolute-amd64-arm64-xsimd-d8f9ebb3c889|2|df91f79662c4|DV-20261022T012817Z-93bf8efe／失败|有|未进入通过样本分类；当前审查待核实|
|launchpad-resolute-amd64-arm64-xsimd-d8f9ebb3c889|3|未运行|未运行|不适用|未运行，不计失败|

## 每Case累计时间与费用

构建时间含环境准备，采用已存原始反馈或本轮日志最后取整秒数；等待为任务创建到validator入口，含调度。纯排队不可得，保持未知；未知轮次不按零补。Agent时间和费用沿用实际运行记录，本次不新增费用。

|Case ID|累计Agent秒|已知构建秒／未知轮数|已知等待及调度秒／未知轮数|累计模型费用元|
|---|---:|---:|---:|---:|
|launchpad-focal-arm64-amd64-cysignals-efa90da21cf9|91.051|5318.000 / 0|10.525 / 0|0.20185228|
|launchpad-jammy-arm64-amd64-libbpp-raa-dbef5d241db0|75.494|1229.000 / 1|4.607 / 1|0.15201916|
|launchpad-jammy-arm64-amd64-libbpp-popgen-cce52e93a824|184.134|2018.000 / 0|4.894 / 0|0.69111228|
|launchpad-jammy-arm64-amd64-libbpp-seq-3d3d20403502|118.032|0.000 / 0|0.000 / 0|0.35148068|
|launchpad-focal-arm64-amd64-libgnomecanvasmm2-6-4f638ef38203|30.900|3780.000 / 0|6.185 / 0|0.04282704|
|launchpad-focal-arm64-amd64-pyfftw-f9b533c96808|54.898|14400.000 / 0|0.000 / 1|0.08499444|
|launchpad-focal-arm64-amd64-python-pysam-d67bcf3d58a4|25.502|13139.000 / 0|0.000 / 1|0.03606248|
|launchpad-jammy-arm64-amd64-libbpp-core-13069fd09280|127.210|0.000 / 0|0.000 / 0|0.35901212|
|launchpad-jammy-arm64-amd64-pyml-d615cc69fb95|183.233|1115.000 / 0|1436.690 / 0|0.54725488|
|launchpad-jammy-arm64-amd64-python-reportlab-515b47bcdcf3|80.507|3573.000 / 0|2034.516 / 0|0.21379424|
|launchpad-mantic-amd64-arm64-python-reportlab-719ab3a7184a|49.845|252.924 / 0|3634.391 / 0|0.14957344|
|launchpad-noble-arm64-amd64-eegdev-d0b87ba3dd17|57.937|5327.000 / 0|2562.212 / 0|0.09522440|
|launchpad-kinetic-arm64-amd64-golang-github-evanw-esbuild-65a347bd1290|38.873|1181.000 / 0|2407.582 / 0|0.07097096|
|launchpad-jammy-amd64-arm64-golang-v2ray-core-1791221b1f30|119.041|851.000 / 0|2983.718 / 0|0.38609504|
|launchpad-jammy-amd64-arm64-rust-blake3-56acd64f65be|39.929|197.183 / 0|3468.833 / 0|0.04463128|
|launchpad-jammy-amd64-arm64-node-re2-836a739b9d33|8.182|242.182 / 0|3386.747 / 0|0.00942644|
|launchpad-mantic-amd64-arm64-lib2geom-a9e4a4a637b3|152.744|1170.000 / 0|4061.013 / 0|0.70630920|
|launchpad-mantic-amd64-arm64-r-cran-digest-7a42effc961f|21.043|225.022 / 0|3635.455 / 0|0.03290660|
|launchpad-noble-amd64-arm64-ocaml-sedlex-8b683e125b12|28.244|217.063 / 0|3672.989 / 0|0.04446616|
|launchpad-noble-amd64-arm64-python-jellyfish-ae2ffe394736|12.623|273.116 / 0|3801.127 / 0|0.01387484|
|launchpad-oracular-amd64-arm64-lua-struct-2548b9062e0d|147.019|182.277 / 0|3866.465 / 0|0.37339756|
|launchpad-plucky-amd64-arm64-libunwind-f18b55e03a91|220.935|342.774 / 0|3894.044 / 0|1.17916548|
|launchpad-questing-amd64-arm64-kdsoap-95149c86d1d7|57.680|570.868 / 0|3897.263 / 0|0.29784800|
|launchpad-resolute-amd64-arm64-xsimd-d8f9ebb3c889|252.926|3120.990 / 0|5085.262 / 0|1.20773868|

共享200元总账：已结算71.69380384元、未知预留38.901192元、在途预留0元、剩余89.40500416元；4843条记录及最初4081记录前缀保持。未知预留未释放，官网费用未披露。

## 身份、历史与续接

主Agent0.1.9源9c7b0ac，ZIP SHA e61937fd89047ce8e76b11c8c153350ff9b299ffe33fc89ff16c6eaccfc54019；冻结宿主d743b5f。35份实际轮次源码、原始身份和完整归档SHA重核一致。冻结配置、rounds.json及账本前后SHA一致。未改Agent、冻结费率、原始回执、历史成绩或LongCat停止状态。

每条JSON记录包含Case、轮次、候选DSC和附件SHA、原始/当前/起始源码身份、任务ID与官网原状态、累计修改、当前审查、理由、原始证据路径和SHA。旧质量标记只留作线索；当前累计差异实际已解决的问题可重审，不永久继承。pyfftw测试弱化和lua-struct历史问题仍保留在未通过样本，不扣改任何官网构建通过。

上一统计快照platform-rounds-statistics-revision-20261022.md/json与所有历史证据原样保留。本报告作为新终态快照；当前HANDOFF/current-report另指向本快照。第三轮、付费修复和新上传须待用户明确恢复主动范围；本次仅只读官网与离线统计。
