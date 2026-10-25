# 原24例实用本地预检v28（执行中）

新选19份确切历史候选，复用v27五个Case。当前新增源码判定0例；环境启动失败2例；运行或排队17例。未完成的候选不能写已校准。本轮无模型、官网上传、Smoke或最终确认。

优先官网通过候选；缺正例的popgen、seq、lib2geom、xsimd只做负例。21份buildconfig、2份manifest缺失不再阻止独立本地替代实验；严格路径、期望SHA和旧模型门禁保持原样。

| Case ID | 当前本地 | 官网 | 实际源码构建 | 本轮/复用 |
|---|---|---|---|---|
| launchpad-focal-arm64-amd64-cysignals-efa90da21cf9 | environment_error | passed | 未完成 | 新重放 |
| launchpad-jammy-arm64-amd64-libbpp-raa-dbef5d241db0 | queued | passed | 未完成 | 新重放 |
| launchpad-jammy-arm64-amd64-libbpp-popgen-cce52e93a824 | queued | failed | 未完成 | 新重放 |
| launchpad-jammy-arm64-amd64-libbpp-seq-3d3d20403502 | queued | failed | 未完成 | 新重放 |
| launchpad-focal-arm64-amd64-libgnomecanvasmm2-6-4f638ef38203 | environment_error | passed | 未完成 | 新重放 |
| launchpad-focal-arm64-amd64-pyfftw-f9b533c96808 | succeeded | timeout | 已进入 | v27有效证据复用 |
| launchpad-focal-arm64-amd64-python-pysam-d67bcf3d58a4 | running | passed | 已进入 | 新重放 |
| launchpad-jammy-arm64-amd64-libbpp-core-13069fd09280 | queued | passed | 未完成 | 新重放 |
| launchpad-jammy-arm64-amd64-pyml-d615cc69fb95 | queued | passed | 未完成 | 新重放 |
| launchpad-jammy-arm64-amd64-python-reportlab-515b47bcdcf3 | queued | passed | 未完成 | 新重放 |
| launchpad-mantic-amd64-arm64-python-reportlab-719ab3a7184a | queued | passed | 未完成 | 新重放 |
| launchpad-noble-arm64-amd64-eegdev-d0b87ba3dd17 | succeeded | passed | 已进入 | v27有效证据复用 |
| launchpad-kinetic-arm64-amd64-golang-github-evanw-esbuild-65a347bd1290 | build_failed | failed | 已进入 | v27有效证据复用 |
| launchpad-jammy-amd64-arm64-golang-v2ray-core-1791221b1f30 | succeeded | passed | 已进入 | v27有效证据复用 |
| launchpad-jammy-amd64-arm64-rust-blake3-56acd64f65be | queued | passed | 未完成 | 新重放 |
| launchpad-jammy-amd64-arm64-node-re2-836a739b9d33 | running | passed | 已进入 | 新重放 |
| launchpad-mantic-amd64-arm64-lib2geom-a9e4a4a637b3 | queued | failed | 未完成 | 新重放 |
| launchpad-mantic-amd64-arm64-r-cran-digest-7a42effc961f | queued | passed | 未完成 | 新重放 |
| launchpad-noble-amd64-arm64-ocaml-sedlex-8b683e125b12 | build_failed | failed | 已进入 | v27有效证据复用 |
| launchpad-noble-amd64-arm64-python-jellyfish-ae2ffe394736 | queued | passed | 未完成 | 新重放 |
| launchpad-oracular-amd64-arm64-lua-struct-2548b9062e0d | queued | passed | 未完成 | 新重放 |
| launchpad-plucky-amd64-arm64-libunwind-f18b55e03a91 | queued | passed | 未完成 | 新重放 |
| launchpad-questing-amd64-arm64-kdsoap-95149c86d1d7 | queued | passed | 未完成 | 新重放 |
| launchpad-resolute-amd64-arm64-xsimd-d8f9ebb3c889 | queued | failed | 未完成 | 新重放 |

两份Focal启动失败已定位x11-common.postinst先调用update-rc.d，借用配置将init-system-helpers放在普通安装而非预装。2项回归中2个子例失败，最小配置调整后2项通过；完整Case重放仍待执行，不能凭此宣称已修好环境。

core历史官网通过候选新增dh_makeshlibs -c0，额外质量审查拒绝；raa修改symbols，仍需ABI审查。它们的构建结果单独记录，不修改历史候选。reportlab/pysam原有打包测试规则的执行限制也单列，构建通过不等于全面功能通过。

pyfftw：本地功能通过、官网超时风险未解决。esbuild：旧负例判定一致、新通过候选仍需复核；现有失败首错不同。两例本轮不无限追查或人为制造失败。

费用账SHA未变：累计42.86559960元、预留0、余额57.13440040元，上限100元。正式Agent仍0.2.10，Provider和策略未修改。

逐例源包/任务/树/冻结/回执见[预检记录](precheck24-cases-v28.json)，[汇总](precheck24-summary-v28.json)，[执行计划](precheck24-plan-v28.md)。活跃日志标为mutable，终态回执才进入判定。原始证据目录：`/mnt/d/竞赛/build-bench/测试结果/evident-precheck24-v28-20261017T070440Z`。

下一步继续19例队列并实际重放受启动顺序影响的例子，输出最终三类实用预检表。当前不是24例整体预测准确率。
