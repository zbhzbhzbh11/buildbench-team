# 七例免费核验与两例修复试验

本批独立于原24例成绩。免费检查Rust、Ectrans、Libmceliece、Qt、Intbitset、Libevtx、Pybigwig，首批仅运行Ectrans、Pybigwig。Core/Digest归原Runner对话收尾；HTML只作环境回归，Libunwind暂缓。本批不操作官网。

## 冻结与范围

Agent源版本42b3326893e0652e641293b78d571880548af097，ZIP SHA256为bc95ed4118513c4415fcbcc05d9e74934ba68dee5f04da151dfbf80f78a22769。18个生产成员逐字节匹配，复用此ZIP自身三阶段Smoke，不重新Smoke。Agent策略未改。

Runner从81ca669153ae5bae82e59942a2cc8388f48dd03f引入。独立D盘checkout从最新main26b5725建立feature/vm-seven-pilot，保留其他工作区。仅增加宿主/Case接线和反馈分类。

两例固定593013328b8b8bfb1a399da4b1b0b68ad979fd289fe3373575cc578e06c9b641镜像、jobs=2、内部3600秒。每例最多三轮，Agent每轮1200秒，退出后再串行独立构建；外层4200秒只留初始化与收尾余量。官方源码、run.sh、配置、锁定依赖、正常测试和成功判定均不改。

使用唯一原始200元账本，保留全部历史及76项未知预留。本批spent+holds原子上限5元，包含并发和未知请求；共享额度和实时账户余额独立限制。只准备合法最终候选及身份清单，不上传、不确认最终参赛版本、不自动扩大到其余五例。

## 七例审计与首批选择

七例源包、配置、依赖锁及2275个DEB核验通过，直接复用归档原包结果，没有重建原包。七例均属有限诊断范围；缺官网正例不是环境故障，本地通过也不能计官网succeeded。

|Case|目标|原包Validator秒|归档首错|本批安排|
|---|---|---:|---|---|
|Ectrans|ARM64|1670|FIAT imported target包含不存在的头文件目录|首批1，原ARM64 run.sh，覆盖CMake配置错误|
|Pybigwig|x86_64|1266|libBigWig非PIC，PC32重定位链接共享对象失败|首批2，冻结native-x86，覆盖共享链接|
|Rust|ARM64|3371|104项实际编译错误|近1小时上限，后批|
|Libmceliece|ARM64|1718|BFD断言62项|链接类型已有首批覆盖，后批|
|Qt|x86_64|1484|symbols差异24行|与Core符号类型重叠，后批|
|Intbitset|x86_64|1497|Cython/build_sphinx文档错误|须保留文档功能，后批|
|Libevtx|x86_64|1269|message_handle测试139|合同本地上限4小时，后批|

选择依据是两种架构、不同错误类型和可控耗时，不以预期修复成功筛选。其余五例只核材料与执行条件，未声称Runner已接通。

首批精确ID：

- launchpad-noble-amd64-arm64-ectrans-50e45e72102d
- launchpad-resolute-arm64-amd64-pybigwig-56ac842288ce

## 接线与验收

严格只接受所选两例。Ectrans向原脚本传--case；Pybigwig保留同boot/VM/Engine/镜像的native证明，独立3600秒，不能继承Core的14400秒。VM只读复核645个所选材料文件、脚本、镜像与native证明；QEMU/binfmt/CPU均未改。

仅解包原始源码取证：Ectrans原树12cae3689d195428dba844c2881ea1f670762faf4d5e556fa01e554aa1d2585a；Pybigwig原树444d5d285f0ea54b7a450dfe80fc561d250b2aee9873f811d50b11ac85cc621a。

每次构建前核查宿主D盘20GiB/物理可用内存4GiB、来宾空间15GiB/MemAvailable2GiB最低余量，并保留真实进程/容器及串行锁门禁。资源不足停止，检查元数据入回执。

补充Runner原有分类漏识别的CMake/PC32，以及明确测试断言、正常测试失败和缺文件打包错误，仅对pilot生效。QEMU/磁盘/OOM优先暂停；模糊退出保留unclassified，不能认定环境故障。官方退出码、产物和构建判定不变。

最终离线显式166项：165通过、1个原有条件跳过。守卫禁止网络和非模拟外部命令；并发预算、结算、幂等、未知预留、Case/镜像/源码错配、构建调用和旧路线均有验证。独立只读审查发现分类问题，修复后无剩余Critical/Important。离线测试不计真实Case构建。

证据目录：D:/竞赛/build-bench/测试结果/evident-seven-pilot-20261025T065507Z。

- reports/seven-case-free-audit.json：全部精确ID、源包、真实初始日志、manifest/config/依赖锁/DEB身份及基线证据。
- receipts/source-tree-proof.json：原树取证，Agent/模型/原包构建均0。
- receipts/pilot-route-audit-result.json：真实VM的645材料及执行路线。
- receipts/static-admission.json：18成员、自身Smoke、宿主容量与官方费率观察。
- receipts/pilot-guarded-freeze-final.log：最终166项离线回归。

此时真实试验尚未开始。提交后刷新账户和共享账本，冻结新run再启动。运行时不热换Runner；逐轮结果及费用另归档。不宣称整体环境等价或官网成功。
