# 当前缺失材料与公开协议差异

这是待取得材料清单，不是环境放行证明。当前仅原24中的3例已放行。不会为本清单自动联系组织者。

需取得与当前environment.json发布SHA完全一致的Case buildconfig；表中另列尚缺manifest和DEB数量。完整锁文件及现有精确依赖保留，禁止用滚动APT代替。

| Case | buildconfig期望SHA256 | manifest | 缺精确DEB |
|---|---|---|---|
| launchpad-focal-arm64-amd64-cysignals-efa90da21cf9 | 04667e3e435df446821627646e7f71e325d5c6d9f6000ffd1e06d421810a45b9 | verified | 302 |
| launchpad-jammy-arm64-amd64-libbpp-raa-dbef5d241db0 | 2e44de490d455900210959447e130e7877b6cb80a2227c8592655c0cf57474b5 | verified | 6 |
| launchpad-jammy-arm64-amd64-libbpp-seq-3d3d20403502 | 37b1486448cf6cab07b4fe1b4d5ce6dea40d1284cfcfb9f41eb41c95c1385902 | verified | 44 |
| launchpad-focal-arm64-amd64-libgnomecanvasmm2-6-4f638ef38203 | 0b71302069208c25d6f94572813deb47d04a94126c51aec9a217c1af1e51d92f | verified | 420 |
| launchpad-focal-arm64-amd64-pyfftw-f9b533c96808 | 84f175aedc0aa29bff29bedd4bca878f65c47c18e135ef10b133a463575309ea | verified | 267 |
| launchpad-focal-arm64-amd64-python-pysam-d67bcf3d58a4 | 4b264865ff30e0005b14f9d86ba053e8e419392c8792dbddbf8411be65d19939 | verified | 309 |
| launchpad-jammy-arm64-amd64-pyml-d615cc69fb95 | afc352987641a9133ed8e237232fb42c1d80d1ee6a6755ee8d447de2153385f7 | verified | 147 |
| launchpad-jammy-arm64-amd64-python-reportlab-515b47bcdcf3 | 013de02e8a511dbef533dfdd8737141ba887601f75ac7129373890c6794bdc8a | verified | 234 |
| launchpad-mantic-amd64-arm64-python-reportlab-719ab3a7184a | 906803d81f527530393d82ba2e1623b47f53e8e959a8385aeea43745280b468e | verified | 61 |
| launchpad-noble-arm64-amd64-eegdev-d0b87ba3dd17 | 7ccd3feafb3d81c91847212dd91efc3ea1ab390a70a98816ae965d5837c8454e | verified | 173 |
| launchpad-kinetic-arm64-amd64-golang-github-evanw-esbuild-65a347bd1290 | ec1addcadadca86e663de696f90693db6b55fdfa0cc7d7ec1569bc92f8984dc6 | verified | 320 |
| launchpad-jammy-amd64-arm64-golang-v2ray-core-1791221b1f30 | 707ca93b33c71c246919f92b9f5fd6fd6f4c9bf788bb0c7ef92ec433a70a4691 | verified | 272 |
| launchpad-jammy-amd64-arm64-rust-blake3-56acd64f65be | 229dfff2c7cfa94df681930507f5175db4661605260a7078fc04345e12789cf5 | verified | 212 |
| launchpad-jammy-amd64-arm64-node-re2-836a739b9d33 | 8e53d1928e230702cd0ad24e2b10f7f8635d3b4e50ef240f25b30ffa964ef835 | verified | 273 |
| launchpad-mantic-amd64-arm64-lib2geom-a9e4a4a637b3 | fe7559725d17abd5db8d9037955fb0968bac0f562ee8faee146f2142190456d9 | verified | 333 |
| launchpad-mantic-amd64-arm64-r-cran-digest-7a42effc961f | 2a8688047d25e0f545201e2aaf9573152df90ef54e50f0fde7328944952e7778 | verified | 0 |
| launchpad-noble-amd64-arm64-ocaml-sedlex-8b683e125b12 | 9e86be4b2ff231aeeac2ca94483c66f3484a4f7f9d852029f65d1f3fc06dfd45 | verified | 132 |
| launchpad-noble-amd64-arm64-python-jellyfish-ae2ffe394736 | 215391564f2735377cca4af36a2fc8cff8dd3e52da3c3087d7d4b5c97780a605 | verified | 116 |
| launchpad-oracular-amd64-arm64-lua-struct-2548b9062e0d | 0999598f003733b144cd451da8a9b14f34747933b441be81fa168825d743539f | verified | 200 |
| launchpad-questing-amd64-arm64-kdsoap-95149c86d1d7 | f8fd0239cfc34809bd536c300837a18f92968b31ecf5e40c09337df431a8c9e4 | unavailable_or_mismatched | 448 |
| launchpad-resolute-amd64-arm64-xsimd-d8f9ebb3c889 | 971b2e4909760095a6427e9083f7ffca32df82aea12551cb774c339729958607 | unavailable_or_mismatched | 184 |

另需当前可用的模型接入v0.1指南和rc.4实际下载/校验材料。当前matrix提交页与下载链接、公开版本列表不一致，详情见matrix-protocol-update-v2.json。
新任务四小时含环境准备的政策已确认；尚需官方编排计时起止及资源/仿真信息，才能判断与本地边界是否相同。
digest当前精确buildconfig SHA为2a8688047d25e0f545201e2aaf9573152df90ef54e50f0fde7328944952e7778；旧rcran-v1实际为cbd6a5ef46c39977ee7c2e0411d88b68ab53e280eb8f1f52fe087e2501976b9b。当前Mantic原件不可得，Noble模板实质差异不能推断目标文件仅是格式差异。已匹配361包不重复安装。
