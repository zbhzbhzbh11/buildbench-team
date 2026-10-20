# DeepSeek＋0.1.3限时适配：原24例本轮状态

终态4/24，限时成功2，包通过2。未完成全量不报完整成功率；额外测试/ABI审查另列。

|序号|Case ID|历史官网|本轮状态|Agent|包构建|限时成功|
|---|---|---|---|---|---|---|
|1|launchpad-plucky-amd64-arm64-libunwind-f18b55e03a91|通过|terminal|completed|build_failed|False|
|2|launchpad-focal-arm64-amd64-cysignals-efa90da21cf9|通过|terminal|build_verified|succeeded|True|
|3|launchpad-jammy-arm64-amd64-libbpp-raa-dbef5d241db0|通过|terminal|build_verified|succeeded|True|
|4|launchpad-jammy-arm64-amd64-libbpp-popgen-cce52e93a824|失败|terminal|model_error|build_failed|False|
|5|launchpad-jammy-arm64-amd64-libbpp-seq-3d3d20403502|失败|interrupted_without_terminal_result|not_terminal|not_terminal|未终态|
|6|launchpad-focal-arm64-amd64-libgnomecanvasmm2-6-4f638ef38203|通过|not_run|not_terminal|not_terminal|未终态|
|7|launchpad-focal-arm64-amd64-pyfftw-f9b533c96808|超时|not_run|not_terminal|not_terminal|未终态|
|8|launchpad-focal-arm64-amd64-python-pysam-d67bcf3d58a4|通过|not_run|not_terminal|not_terminal|未终态|
|9|launchpad-jammy-arm64-amd64-libbpp-core-13069fd09280|通过|not_run|not_terminal|not_terminal|未终态|
|10|launchpad-jammy-arm64-amd64-pyml-d615cc69fb95|失败|not_run|not_terminal|not_terminal|未终态|
|11|launchpad-jammy-arm64-amd64-python-reportlab-515b47bcdcf3|通过|not_run|not_terminal|not_terminal|未终态|
|12|launchpad-mantic-amd64-arm64-python-reportlab-719ab3a7184a|通过|not_run|not_terminal|not_terminal|未终态|
|13|launchpad-noble-arm64-amd64-eegdev-d0b87ba3dd17|失败|not_run|not_terminal|not_terminal|未终态|
|14|launchpad-kinetic-arm64-amd64-golang-github-evanw-esbuild-65a347bd1290|失败|not_run|not_terminal|not_terminal|未终态|
|15|launchpad-jammy-amd64-arm64-golang-v2ray-core-1791221b1f30|失败|not_run|not_terminal|not_terminal|未终态|
|16|launchpad-jammy-amd64-arm64-rust-blake3-56acd64f65be|通过|not_run|not_terminal|not_terminal|未终态|
|17|launchpad-jammy-amd64-arm64-node-re2-836a739b9d33|通过|not_run|not_terminal|not_terminal|未终态|
|18|launchpad-mantic-amd64-arm64-lib2geom-a9e4a4a637b3|失败|not_run|not_terminal|not_terminal|未终态|
|19|launchpad-mantic-amd64-arm64-r-cran-digest-7a42effc961f|通过|not_run|not_terminal|not_terminal|未终态|
|20|launchpad-noble-amd64-arm64-ocaml-sedlex-8b683e125b12|失败|not_run|not_terminal|not_terminal|未终态|
|21|launchpad-noble-amd64-arm64-python-jellyfish-ae2ffe394736|通过|not_run|not_terminal|not_terminal|未终态|
|22|launchpad-oracular-amd64-arm64-lua-struct-2548b9062e0d|通过|not_run|not_terminal|not_terminal|未终态|
|23|launchpad-questing-amd64-arm64-kdsoap-95149c86d1d7|通过|not_run|not_terminal|not_terminal|未终态|
|24|launchpad-resolute-amd64-arm64-xsimd-d8f9ebb3c889|失败|not_run|not_terminal|not_terminal|未终态|

完整身份、时间、费用、环境限制和证据路径见deepseek-timed01324-v44-cases.json。所有额外质量结论须以逐例审查为准，不能用包通过替代功能/ABI批准。
