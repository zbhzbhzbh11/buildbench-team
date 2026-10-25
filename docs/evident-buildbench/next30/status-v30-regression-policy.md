# 后续Agent硬性回归门槛

2026-10-17新增要求，接续v30用户暂停记录。仅记录验收政策，不恢复Case、模型调用或官网上传。

参考基线为EvidenT 0.1.3＋LongCat-2.0；历史官网任务`DV-20261015T105533Z-54379012`，14/24通过、9失败、1超时。历史源码提交`8056ca4e78f1dd1fe65016e9621db643bcb63bbc`。证据为[历史官网逐例回执](../longcat-fixed24-20261015/official-results.json)。

- 所有后续Agent改动都必须用原24例与该基线回归对照；同一新冻结的官网构建通过数至少14/24。未完成验证、结果缺失或低于门槛的版本保持实验版本，不得宣布优于旧版或替换正式基线。
- 14个旧官网成功Case逐例对照。退步必须记录新旧冻结、源包和任务身份、首错、测试范围、已证实原因与未知项；总数达14不能省略退步解释。
- 保留独立功能/ABI质量审查。官网构建通过不等于有效修复，旧版14个构建通过也不自动代表质量通过；禁止关闭测试、放宽断言、删除symbols要求或静默关闭显式功能。
- 完成回归并达到14仅满足必要门槛，不自动证明更优，不自动替换正式基线，最终参赛确认仍留给用户。
- 当前0.2.10只完成5例本地episode，尚无本冻结官网结果，明确为实验版本。libbpp-raa、libunwind出现旧官网通过/当前本地失败信号，须在后续同包官网对照时重点解释；现阶段不能称为已证实的官网退步。

完整24例和旧成功标记已保存在[机器可读政策及对照起点](agent-regression-gate-013-longcat-v1.json)。历史结果、冻结和暂停证据均未修改。

|旧官网成功Case ID|当前本地包构建|当前独立质量|当前官网回归|
|---|---|---|---|
|launchpad-focal-arm64-amd64-cysignals-efa90da21cf9|succeeded|clean|未验证|
|launchpad-jammy-arm64-amd64-libbpp-raa-dbef5d241db0|build_failed|clean|未验证|
|launchpad-focal-arm64-amd64-libgnomecanvasmm2-6-4f638ef38203|not_run|not_run|未验证|
|launchpad-focal-arm64-amd64-python-pysam-d67bcf3d58a4|not_run|not_run|未验证|
|launchpad-jammy-arm64-amd64-libbpp-core-13069fd09280|not_run|not_run|未验证|
|launchpad-jammy-arm64-amd64-python-reportlab-515b47bcdcf3|not_run|not_run|未验证|
|launchpad-mantic-amd64-arm64-python-reportlab-719ab3a7184a|not_run|not_run|未验证|
|launchpad-jammy-amd64-arm64-rust-blake3-56acd64f65be|not_run|not_run|未验证|
|launchpad-jammy-amd64-arm64-node-re2-836a739b9d33|not_run|not_run|未验证|
|launchpad-mantic-amd64-arm64-r-cran-digest-7a42effc961f|not_run|not_run|未验证|
|launchpad-noble-amd64-arm64-python-jellyfish-ae2ffe394736|not_run|not_run|未验证|
|launchpad-oracular-amd64-arm64-lua-struct-2548b9062e0d|not_run|not_run|未验证|
|launchpad-plucky-amd64-arm64-libunwind-f18b55e03a91|build_failed|clean|未验证|
|launchpad-questing-amd64-arm64-kdsoap-95149c86d1d7|not_run|not_run|未验证|

保持用户暂停：未启动新Case、未新增付费请求、未创建官网任务。费用沿用暂停快照且未修改账本。恢复须另有用户明确指令。
