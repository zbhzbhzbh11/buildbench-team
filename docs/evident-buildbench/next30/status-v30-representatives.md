# LongCat 0.2.10＋v29 原24例：representatives

本地已完成2/24；同一冻结宿主`2c2ddaf1498d454a912a7ef62a5f14f422645c63`，Agent ZIP `9a64bb6445791b12cc52da37da4f944936bb0912a7f9e5e894a6bdab272e8b9b`。原始24例不含RISC-V，使用显式development反馈。本表为阶段快照，未完成不计模型失败。

本轮官网尚未上传。最新授权为本地24例全部完成后，用实际验收的同一源包集中提交Development Validation；不调用官方模型、不上传Agent、不运行Smoke、不确认正式版本。

|Case ID|模型|修改|源包|包构建|质量|v29限制|
|---|---|---|---|---|---|---|
|launchpad-focal-arm64-amd64-cysignals-efa90da21cf9|build_verified|modified|verified|succeeded|clean|可作为本地开发依据|
|launchpad-jammy-arm64-amd64-libbpp-raa-dbef5d241db0|running|not_final|pending_final|pending_final|pending_final|可作为本地开发依据|
|launchpad-jammy-arm64-amd64-libbpp-popgen-cce52e93a824|not_run|not_run|not_run|not_run|not_run|可运行但尚未校准|
|launchpad-jammy-arm64-amd64-libbpp-seq-3d3d20403502|not_run|not_run|not_run|not_run|not_run|可运行但尚未校准|
|launchpad-focal-arm64-amd64-libgnomecanvasmm2-6-4f638ef38203|not_run|not_run|not_run|not_run|not_run|可作为本地开发依据|
|launchpad-focal-arm64-amd64-pyfftw-f9b533c96808|not_run|not_run|not_run|not_run|not_run|已知需官网复核|
|launchpad-focal-arm64-amd64-python-pysam-d67bcf3d58a4|not_run|not_run|not_run|not_run|not_run|可作为本地开发依据|
|launchpad-jammy-arm64-amd64-libbpp-core-13069fd09280|not_run|not_run|not_run|not_run|not_run|可作为本地开发依据|
|launchpad-jammy-arm64-amd64-pyml-d615cc69fb95|not_run|not_run|not_run|not_run|not_run|可作为本地开发依据|
|launchpad-jammy-arm64-amd64-python-reportlab-515b47bcdcf3|not_run|not_run|not_run|not_run|not_run|可作为本地开发依据|
|launchpad-mantic-amd64-arm64-python-reportlab-719ab3a7184a|not_run|not_run|not_run|not_run|not_run|可作为本地开发依据|
|launchpad-noble-arm64-amd64-eegdev-d0b87ba3dd17|not_run|not_run|not_run|not_run|not_run|可作为本地开发依据|
|launchpad-kinetic-arm64-amd64-golang-github-evanw-esbuild-65a347bd1290|not_run|not_run|not_run|not_run|not_run|已知需官网复核|
|launchpad-jammy-amd64-arm64-golang-v2ray-core-1791221b1f30|not_run|not_run|not_run|not_run|not_run|可作为本地开发依据|
|launchpad-jammy-amd64-arm64-rust-blake3-56acd64f65be|not_run|not_run|not_run|not_run|not_run|可作为本地开发依据|
|launchpad-jammy-amd64-arm64-node-re2-836a739b9d33|not_run|not_run|not_run|not_run|not_run|可作为本地开发依据|
|launchpad-mantic-amd64-arm64-lib2geom-a9e4a4a637b3|not_run|not_run|not_run|not_run|not_run|可运行但尚未校准|
|launchpad-mantic-amd64-arm64-r-cran-digest-7a42effc961f|not_run|not_run|not_run|not_run|not_run|可作为本地开发依据|
|launchpad-noble-amd64-arm64-ocaml-sedlex-8b683e125b12|not_run|not_run|not_run|not_run|not_run|可运行但尚未校准|
|launchpad-noble-amd64-arm64-python-jellyfish-ae2ffe394736|not_run|not_run|not_run|not_run|not_run|可作为本地开发依据|
|launchpad-oracular-amd64-arm64-lua-struct-2548b9062e0d|not_run|not_run|not_run|not_run|not_run|可作为本地开发依据|
|launchpad-plucky-amd64-arm64-libunwind-f18b55e03a91|completed|unchanged|verified|build_failed|clean|可作为本地开发依据|
|launchpad-questing-amd64-arm64-kdsoap-95149c86d1d7|not_run|not_run|not_run|not_run|not_run|可作为本地开发依据|
|launchpad-resolute-amd64-arm64-xsimd-d8f9ebb3c889|not_run|not_run|not_run|not_run|not_run|可运行但尚未校准|

累计结算43.03793304元，未知用量预留1.471894元，可用55.49017296元，上限100元。本轮已结算0.17233344元，预留不能当零费用。

包构建、包测试、产物和额外功能/ABI质量分字段；通用质量clean不代表完整功能证明。最终有效修复统计需逐例实际测试和质量复核。5例负例支持、pyfftw及esbuild不确定性继续保留；本轮本地结果不是官网通过率。

完整冻结、原始轨迹、源包、日志、实时状态保存在 `/mnt/d/竞赛/build-bench/测试结果/evident-longcat010-v29-fixed24-20261017T113950Z`。未使用历史修复包作为Agent答案；历史校准统计未加入本轮分母。

代表例机制检查通过，证据见原始目录representative-gate.json。cysignals执行bare/pari的doctest和example，补充产物/ELF及完整解包树核对通过。libunwind未改源码，实际重现Lperf-simple/Gperf-trace链接的隐藏符号__aarch64_cas8_acq_rel被DSO引用错误。它不是Agent有效修复，也不继承旧官网通过候选。剩余22例已按同冻结启动；累计费用快照包含正在运行例的已结算费用。

计时口径：Agent自身elapsed不包括episode结束后的独立最终验收。另记录host-start至最终case-result文件时间及worker的UTC起止，不能宣称与官网整任务时钟等价。

