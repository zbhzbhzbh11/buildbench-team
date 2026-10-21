# 12f158d＋LongCat 原24例本地评估启动

这是新一轮启动快照，时间为北京时间 2026-10-21 16:25:50。实时结果以运行目录的 summary.json、table.md、handoff.json 为准。不是24例完整成绩。

- Agent源码12f158d，0.1.8派生实验版；ZIP SHA256 `f435ecba1da51c4321f77357480ace50ea640255c23e91522e7df00f4956bf27`。
- 实际宿主62ae582，development、candidate_first和v29逐例环境保持不变。没有改Agent策略，也不替换稳定evident-baseline31e7d0。
- 个人LongCat-2.0，Responses；未缓存输入/缓存输入/输出按2/0.04/8元每百万token冻结，平台实际账单为准。推理none、输出16000、30轮、最多3次构建反馈、原2次传输重试。
- Agent总时限1200秒，完整请求取180秒与剩余总时间的较小值；独立最终构建另计，不向退出的Agent反馈。逐例构建合同和3600秒本地诊断保护单列，保护触发记未定。
- 24例均从原始源码一次episode，前三例为libunwind、cysignals、libbpp-raa。17例有正例支持、5例只有负例支持，pyfftw/esbuild保留官网风险。
- 10/10启动器模拟测试通过，24例免费材料预检通过。实际已调用LongCat，费用进入原账本；首例当前为 `launchpad-plucky-amd64-arm64-libunwind-f18b55e03a91`。
- 启动前结算61.11811856元、旧未知预留29.222300元，可用9.65958144元。快照时结算61.93556936元、全部预留31.027408元、可用7.03702264元（预留可能含在途）。累计100元上限及所有旧未知预留保留；剩余预算可能不足以完成全部24例。
- 普通模型、内容或构建失败继续；身份/额度/预算/执行/清理问题或连续两例终态通道错误暂停。不反复重启挑成功。未运行和预算不足不算模型修复失败。
- 本轮不调用官方模型、不上传官网、不运行Smoke。旧DeepSeek成绩及官网任务单独保留，不混算。没有恢复用户已停止的定时聊天汇报。

运行目录：`D:/竞赛/build-bench/测试结果/evident-longcat-candidatefirst12-fixed24-20261021T080941Z`。
冻结SHA256：`fe2eefaf4abfee404aae60c971663d34dfbd2d293fa0b164df9ee7fb22c3de72`。逐例表是该时点快照，功能/ABI审查与包构建分列。

# LongCat 原24例本地新轮

Agent：12f158d 的 0.1.8 派生实验；candidate_first；个人 LongCat。
包验收、限时交付包成功、局部质量审查和有效修复分别统计。质量结果只覆盖当前审查规则，不代表全面 ABI 验证。
本地 v29 环境类别：17 例可作为本地开发依据，5 例可运行但尚未校准，2 例已知需官网复核。分类依据是历史环境校准，不是本轮修复结果。
本轮没有官网提交、官网验证或 Hosted Smoke。

刷新：2026-10-21T08:25:40.674789+00:00；状态：running；已终态：0/24。

|序号|Case|状态|v29环境类别|模型状态|源包来源|包验收|限时交付包成功|局部质量|局部有效修复|限时有效修复|费用/元|
|---:|---|---|---|---|---|---|---|---|---|---|---:|
|1|launchpad-plucky-amd64-arm64-libunwind-f18b55e03a91|运行中|可作为本地开发依据|—|—|—|—|—|—|—|—|
|2|launchpad-focal-arm64-amd64-cysignals-efa90da21cf9|未运行|可作为本地开发依据|—|—|—|—|—|—|—|—|
|3|launchpad-jammy-arm64-amd64-libbpp-raa-dbef5d241db0|未运行|可作为本地开发依据|—|—|—|—|—|—|—|—|
|4|launchpad-jammy-arm64-amd64-libbpp-popgen-cce52e93a824|未运行|可运行但尚未校准|—|—|—|—|—|—|—|—|
|5|launchpad-jammy-arm64-amd64-libbpp-seq-3d3d20403502|未运行|可运行但尚未校准|—|—|—|—|—|—|—|—|
|6|launchpad-focal-arm64-amd64-libgnomecanvasmm2-6-4f638ef38203|未运行|可作为本地开发依据|—|—|—|—|—|—|—|—|
|7|launchpad-focal-arm64-amd64-pyfftw-f9b533c96808|未运行|已知需官网复核|—|—|—|—|—|—|—|—|
|8|launchpad-focal-arm64-amd64-python-pysam-d67bcf3d58a4|未运行|可作为本地开发依据|—|—|—|—|—|—|—|—|
|9|launchpad-jammy-arm64-amd64-libbpp-core-13069fd09280|未运行|可作为本地开发依据|—|—|—|—|—|—|—|—|
|10|launchpad-jammy-arm64-amd64-pyml-d615cc69fb95|未运行|可作为本地开发依据|—|—|—|—|—|—|—|—|
|11|launchpad-jammy-arm64-amd64-python-reportlab-515b47bcdcf3|未运行|可作为本地开发依据|—|—|—|—|—|—|—|—|
|12|launchpad-mantic-amd64-arm64-python-reportlab-719ab3a7184a|未运行|可作为本地开发依据|—|—|—|—|—|—|—|—|
|13|launchpad-noble-arm64-amd64-eegdev-d0b87ba3dd17|未运行|可作为本地开发依据|—|—|—|—|—|—|—|—|
|14|launchpad-kinetic-arm64-amd64-golang-github-evanw-esbuild-65a347bd1290|未运行|已知需官网复核|—|—|—|—|—|—|—|—|
|15|launchpad-jammy-amd64-arm64-golang-v2ray-core-1791221b1f30|未运行|可作为本地开发依据|—|—|—|—|—|—|—|—|
|16|launchpad-jammy-amd64-arm64-rust-blake3-56acd64f65be|未运行|可作为本地开发依据|—|—|—|—|—|—|—|—|
|17|launchpad-jammy-amd64-arm64-node-re2-836a739b9d33|未运行|可作为本地开发依据|—|—|—|—|—|—|—|—|
|18|launchpad-mantic-amd64-arm64-lib2geom-a9e4a4a637b3|未运行|可运行但尚未校准|—|—|—|—|—|—|—|—|
|19|launchpad-mantic-amd64-arm64-r-cran-digest-7a42effc961f|未运行|可作为本地开发依据|—|—|—|—|—|—|—|—|
|20|launchpad-noble-amd64-arm64-ocaml-sedlex-8b683e125b12|未运行|可运行但尚未校准|—|—|—|—|—|—|—|—|
|21|launchpad-noble-amd64-arm64-python-jellyfish-ae2ffe394736|未运行|可作为本地开发依据|—|—|—|—|—|—|—|—|
|22|launchpad-oracular-amd64-arm64-lua-struct-2548b9062e0d|未运行|可作为本地开发依据|—|—|—|—|—|—|—|—|
|23|launchpad-questing-amd64-arm64-kdsoap-95149c86d1d7|未运行|可作为本地开发依据|—|—|—|—|—|—|—|—|
|24|launchpad-resolute-amd64-arm64-xsimd-d8f9ebb3c889|未运行|可运行但尚未校准|—|—|—|—|—|—|—|—|

各例适用范围保存在 summary.json 的 applicability_limit 字段。
精确源包和修复差异的复制归档记录见 archive-index.json。归档不重新导出、不重新构建。
