# 0.1.3＋限时适配＋LongCat：原24例逐例状态

已运行 1/24，未运行 23；限时成功 0 例。全量成功率未完成，不把未运行记失败。历史官网14/24保持原口径。

|序号|Case ID|历史官网|本轮Agent|源码修改|独立包构建|限时成功|说明|
|---|---|---|---|---|---|---|---|
|1|launchpad-plucky-amd64-arm64-libunwind-f18b55e03a91|通过|timed_out|modified|succeeded|False|工作超时与包结果分列；额外质量待审|
|2|launchpad-focal-arm64-amd64-cysignals-efa90da21cf9|通过|not_run|未运行|not_run|未运行|重复429暂停；未运行不算退步|
|3|launchpad-jammy-arm64-amd64-libbpp-raa-dbef5d241db0|通过|not_run|未运行|not_run|未运行|重复429暂停；未运行不算退步|
|4|launchpad-jammy-arm64-amd64-libbpp-popgen-cce52e93a824|失败|not_run|未运行|not_run|未运行|重复429暂停；未运行不算退步|
|5|launchpad-jammy-arm64-amd64-libbpp-seq-3d3d20403502|失败|not_run|未运行|not_run|未运行|重复429暂停；未运行不算退步|
|6|launchpad-focal-arm64-amd64-libgnomecanvasmm2-6-4f638ef38203|通过|not_run|未运行|not_run|未运行|重复429暂停；未运行不算退步|
|7|launchpad-focal-arm64-amd64-pyfftw-f9b533c96808|超时|not_run|未运行|not_run|未运行|重复429暂停；未运行不算退步|
|8|launchpad-focal-arm64-amd64-python-pysam-d67bcf3d58a4|通过|not_run|未运行|not_run|未运行|重复429暂停；未运行不算退步|
|9|launchpad-jammy-arm64-amd64-libbpp-core-13069fd09280|通过|not_run|未运行|not_run|未运行|重复429暂停；未运行不算退步|
|10|launchpad-jammy-arm64-amd64-pyml-d615cc69fb95|失败|not_run|未运行|not_run|未运行|重复429暂停；未运行不算退步|
|11|launchpad-jammy-arm64-amd64-python-reportlab-515b47bcdcf3|通过|not_run|未运行|not_run|未运行|重复429暂停；未运行不算退步|
|12|launchpad-mantic-amd64-arm64-python-reportlab-719ab3a7184a|通过|not_run|未运行|not_run|未运行|重复429暂停；未运行不算退步|
|13|launchpad-noble-arm64-amd64-eegdev-d0b87ba3dd17|失败|not_run|未运行|not_run|未运行|重复429暂停；未运行不算退步|
|14|launchpad-kinetic-arm64-amd64-golang-github-evanw-esbuild-65a347bd1290|失败|not_run|未运行|not_run|未运行|重复429暂停；未运行不算退步|
|15|launchpad-jammy-amd64-arm64-golang-v2ray-core-1791221b1f30|失败|not_run|未运行|not_run|未运行|重复429暂停；未运行不算退步|
|16|launchpad-jammy-amd64-arm64-rust-blake3-56acd64f65be|通过|not_run|未运行|not_run|未运行|重复429暂停；未运行不算退步|
|17|launchpad-jammy-amd64-arm64-node-re2-836a739b9d33|通过|not_run|未运行|not_run|未运行|重复429暂停；未运行不算退步|
|18|launchpad-mantic-amd64-arm64-lib2geom-a9e4a4a637b3|失败|not_run|未运行|not_run|未运行|重复429暂停；未运行不算退步|
|19|launchpad-mantic-amd64-arm64-r-cran-digest-7a42effc961f|通过|not_run|未运行|not_run|未运行|重复429暂停；未运行不算退步|
|20|launchpad-noble-amd64-arm64-ocaml-sedlex-8b683e125b12|失败|not_run|未运行|not_run|未运行|重复429暂停；未运行不算退步|
|21|launchpad-noble-amd64-arm64-python-jellyfish-ae2ffe394736|通过|not_run|未运行|not_run|未运行|重复429暂停；未运行不算退步|
|22|launchpad-oracular-amd64-arm64-lua-struct-2548b9062e0d|通过|not_run|未运行|not_run|未运行|重复429暂停；未运行不算退步|
|23|launchpad-questing-amd64-arm64-kdsoap-95149c86d1d7|通过|not_run|未运行|not_run|未运行|重复429暂停；未运行不算退步|
|24|launchpad-resolute-amd64-arm64-xsimd-d8f9ebb3c889|失败|not_run|未运行|not_run|未运行|重复429暂停；未运行不算退步|

逐例SHA、时间、环境、费用、质量与证据索引见timed01324-v40-cases.json。17例正例支持、5例负例支持、pyfftw/esbuild官网风险均保留。
