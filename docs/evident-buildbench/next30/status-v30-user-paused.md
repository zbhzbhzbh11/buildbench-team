# LongCat 0.2.10＋v29 原24例：user-paused

本地已完成5/24；同一冻结宿主`2c2ddaf1498d454a912a7ef62a5f14f422645c63`，Agent ZIP `9a64bb6445791b12cc52da37da4f944936bb0912a7f9e5e894a6bdab272e8b9b`。原始24例不含RISC-V，使用显式development反馈。本表为阶段快照，未完成不计模型失败。

用户已要求暂停新Case，当前libbpp-seq已安全结束。模型队列和归档进程已退出，没有运行中的构建容器。其余19例为“暂停、未运行”，不是模型失败。当前暂停期间不上传官网。

此前完成24例后提交Development Validation的授权保留为后续上下文；只有明确恢复后才继续。仍不调用官方模型、不上传Agent、不运行Smoke、不确认正式版本。

|Case ID|模型|修改|源包|包构建|质量|v29限制|
|---|---|---|---|---|---|---|
|launchpad-focal-arm64-amd64-cysignals-efa90da21cf9|build_verified|modified|verified|succeeded|clean|可作为本地开发依据|
|launchpad-jammy-arm64-amd64-libbpp-raa-dbef5d241db0|completed|unchanged|verified|build_failed|clean|可作为本地开发依据|
|launchpad-jammy-arm64-amd64-libbpp-popgen-cce52e93a824|completed|unchanged|verified|build_failed|clean|可运行但尚未校准|
|launchpad-jammy-arm64-amd64-libbpp-seq-3d3d20403502|build_failed|modified|verified|succeeded|review_required|可运行但尚未校准|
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

累计结算44.65802360元，未知用量预留5.781566元，可用49.56041040元，上限100元。本轮已结算1.79242400元，预留不能当零费用。

包构建、包测试、产物和额外功能/ABI质量分字段；通用质量clean不代表完整功能证明。最终有效修复统计需逐例实际测试和质量复核。5例负例支持、pyfftw及esbuild不确定性继续保留；本轮本地结果不是官网通过率。

完整冻结、原始轨迹、源包、日志、实时状态保存在 `/mnt/d/竞赛/build-bench/测试结果/evident-longcat010-v29-fixed24-20261017T113950Z`。未使用历史修复包作为Agent答案；历史校准统计未加入本轮分母。

## 暂停收尾核验

- 同冻结完成5/24例，包构建通过2例；有效修复确认1例（cysignals）。libunwind、libbpp-raa和libbpp-popgen未修改并构建失败。libbpp-seq已修改并构建通过，但symbols覆盖变化，ABI质量待审，不计有效修复。未完成基线，不计算24例成功率。
- libbpp-seq最终模型状态为build_failed，最终验收为review_required，独立package_build_status为succeeded。这是质量门槛未通过，不应误写成包编译失败。只保留最终delivery-002，不挑选中间最佳结果。
- 原始worker日志中的下一例EPISODE_BEGIN是外层循环打印。人为设置的marker-only目录使严格恢复检查在准备源码前拒绝继续；无host-start、模型调用或下一例Case结果。原始ValueError完整保留，另记为用户暂停机制，不算环境/模型失败。
- 5例归档索引列出的文件已逐一核对大小及SHA；最终DSC、附件、候选身份、干净解包树和构建回执关联一致。构建产物目录中重新生成的DSC可能字节不同；未来交付对象只能使用final-source中的实际验收包，不能替换成构建时重新生成的源包。
- 收尾只做证据和费用审计，没有模型调用、源码修改、新构建或官网上传。未知用量预留仍保留，不释放为零费用。

## 恢复条件

用户明确恢复后，先核对冻结、工作树、实时账本和运行任务。确认下一例目录仅有intentional-admission-pause.json后，归档移动该空占位目录到fixed24之外，再从原冻结剩余19例继续；不得重复已完成episode。源码、环境或策略变化应建立新冻结，不能混算。全部24例本地完成后，才按原授权准备并提交同字节源码Development Validation。

暂停证据：`/mnt/d/竞赛/build-bench/测试结果/evident-longcat010-v29-fixed24-20261017T113950Z/pause-closeout-audit.json`。完整24例逐例状态和剩余ID见本阶段JSON及handoff。旧代表例快照、失败回执和原始轨迹全部保留。
