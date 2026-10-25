# 24例本地—官网对照台账v23

详细逐候选记录见[145条JSON](calibration-pairs-v23.json)，[逐例JSON](calibration-cases-v23.json)与[CSV](calibration-cases-v23.csv)。完整上传包路径、SHA、DSC和附件、候选及原始源码摘要、实际构建收据、官网日志、Provider/版本来源均在JSON。服务器未公开输入SHA，能证明上传包与任务关联，不能声称独立核验服务器字节。

等级1：包、任务关联及实际本地候选绑定可核验；等级2：日志/摘要/包已归档，但缺直接绑定或没有本地构建；等级3：历史任务表线索，候选身份未恢复。等级1也必须有两边有效构建判定才进分母。未构建、系统错误、原树fallback、终止任务不算模型或源码构建失败。

|Case ID|精确材料|严格本地放行|可靠历史对照条数|双过/本过官失/本失官过/双失|等级1/2条数|当前严格路径官网支持|
|---|---|---|---:|---|---|---|
|launchpad-focal-arm64-amd64-cysignals-efa90da21cf9|缺精确配置|否|3|3/0/0/0|3/3|尚未校准|
|launchpad-jammy-arm64-amd64-libbpp-raa-dbef5d241db0|缺精确配置|否|2|2/0/0/0|2/4|尚未校准|
|launchpad-jammy-arm64-amd64-libbpp-popgen-cce52e93a824|齐|是|0|0/0/0/0|0/6|尚未校准|
|launchpad-jammy-arm64-amd64-libbpp-seq-3d3d20403502|缺精确配置|否|0|0/0/0/0|0/6|尚未校准|
|launchpad-focal-arm64-amd64-libgnomecanvasmm2-6-4f638ef38203|缺精确配置|否|4|4/0/0/0|4/2|尚未校准|
|launchpad-focal-arm64-amd64-pyfftw-f9b533c96808|缺精确配置|否|2|0/2/0/0|2/4|尚未校准|
|launchpad-focal-arm64-amd64-python-pysam-d67bcf3d58a4|缺精确配置|否|4|4/0/0/0|4/2|尚未校准|
|launchpad-jammy-arm64-amd64-libbpp-core-13069fd09280|齐|是|2|1/0/0/1|2/4|尚未校准|
|launchpad-jammy-arm64-amd64-pyml-d615cc69fb95|缺精确配置|否|2|2/0/0/0|2/4|尚未校准|
|launchpad-jammy-arm64-amd64-python-reportlab-515b47bcdcf3|缺精确配置|否|3|3/0/0/0|3/3|尚未校准|
|launchpad-mantic-amd64-arm64-python-reportlab-719ab3a7184a|缺精确配置|否|3|3/0/0/0|3/3|尚未校准|
|launchpad-noble-arm64-amd64-eegdev-d0b87ba3dd17|缺精确配置|否|3|2/1/0/0|3/3|尚未校准|
|launchpad-kinetic-arm64-amd64-golang-github-evanw-esbuild-65a347bd1290|缺精确配置|否|3|0/2/0/1|3/3|尚未校准|
|launchpad-jammy-amd64-arm64-golang-v2ray-core-1791221b1f30|缺精确配置|否|1|0/0/1/0|2/4|尚未校准|
|launchpad-jammy-amd64-arm64-rust-blake3-56acd64f65be|缺精确配置|否|3|3/0/0/0|3/3|尚未校准|
|launchpad-jammy-amd64-arm64-node-re2-836a739b9d33|缺精确配置|否|3|3/0/0/0|3/3|尚未校准|
|launchpad-mantic-amd64-arm64-lib2geom-a9e4a4a637b3|缺精确配置|否|2|0/0/0/2|2/4|尚未校准|
|launchpad-mantic-amd64-arm64-r-cran-digest-7a42effc961f|缺精确配置|否|3|3/0/0/0|3/3|尚未校准|
|launchpad-noble-amd64-arm64-ocaml-sedlex-8b683e125b12|缺精确配置|否|3|0/2/0/1|3/3|尚未校准|
|launchpad-noble-amd64-arm64-python-jellyfish-ae2ffe394736|缺精确配置|否|3|3/0/0/0|3/3|尚未校准|
|launchpad-oracular-amd64-arm64-lua-struct-2548b9062e0d|缺精确配置|否|3|3/0/0/0|3/3|尚未校准|
|launchpad-plucky-amd64-arm64-libunwind-f18b55e03a91|齐|是|3|3/0/0/0|3/4|021同源包正例，测试范围有差异|
|launchpad-questing-amd64-arm64-kdsoap-95149c86d1d7|缺精确配置|否|3|3/0/0/0|3/3|尚未校准|
|launchpad-resolute-amd64-arm64-xsimd-d8f9ebb3c889|缺精确配置|否|0|0/0/0/0|0/6|尚未校准|

覆盖5批已终态完整24例，共120条；libunwind单例1条；已终止批24条，共145条Case记录。另[4条早期单例任务表线索](calibration-unbound-history-v23.json)为等级3，无法绑定候选，不进入以上Case对照分母。

严格本地放行仍为官方3例加本地RISC-V6例。历史同候选对照覆盖21/24，不会据此扩大付费修复放行。RISC-V6例没有官网Case身份，均不进入24例官网一致率。
