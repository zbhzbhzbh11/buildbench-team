# LongCat 原24例本地评估：用户主动停止

北京时间2026-10-21 18:47已停止worker及当前专属构建容器，停止新增Case和模型请求。未替换稳定基线。

6例已终态，包构建通过2例，其中1例通过当前局部质量规则、raa质量待审。pyfftw Agent用时160.413秒已完成交付，独立最终验收被人工中断，未取得包结论；其余17例未运行。不能按完整24例计算成功率，人工中断不算模型失败。

本轮结算1.84773696元，未知预留6.970138元；累计结算62.96585552元、总预留36.192438元、可用0.84170648元。旧29.222300元未知预留及所有新未知预留均保留，未清零。

原始6项结果和KeyboardInterrupt回执不覆盖。中断候选的源包、diff、轨迹、160秒进程回执和部分构建日志已复制并逐文件核对SHA；完整原工作区继续保留。summary.json/table.md/handoff.json追加人工中断说明。

# LongCat 原24例本地新轮

Agent：12f158d 的 0.1.8 派生实验；candidate_first；个人 LongCat。
包验收、限时交付包成功、局部质量审查和有效修复分别统计。质量结果只覆盖当前审查规则，不代表全面 ABI 验证。
本地 v29 环境类别：17 例可作为本地开发依据，5 例可运行但尚未校准，2 例已知需官网复核。分类依据是历史环境校准，不是本轮修复结果。
本轮没有官网提交、官网验证或 Hosted Smoke。

刷新：2026-10-21T10:49:11.866162+00:00；状态：stopped_by_user；已终态：6/24。

|序号|Case|状态|v29环境类别|模型状态|源包来源|包验收|限时交付包成功|局部质量|局部有效修复|限时有效修复|费用/元|
|---:|---|---|---|---|---|---|---|---|---|---|---:|
|1|launchpad-plucky-amd64-arm64-libunwind-f18b55e03a91|已终态|可作为本地开发依据|delivery_error|post_Agent_salvage|source_export_failed|否|—|—|否|0.85520208|
|2|launchpad-focal-arm64-amd64-cysignals-efa90da21cf9|已终态|可作为本地开发依据|stalled|agent_budget_delivery|build_failed|否|clean|否|否|0.29423864|
|3|launchpad-jammy-arm64-amd64-libbpp-raa-dbef5d241db0|已终态|可作为本地开发依据|completed|agent_budget_delivery|succeeded|是|review_required|否|否|0.07234112|
|4|launchpad-jammy-arm64-amd64-libbpp-popgen-cce52e93a824|已终态|可运行但尚未校准|model_error|agent_budget_delivery|build_failed|否|clean|否|否|0.15383096|
|5|launchpad-jammy-arm64-amd64-libbpp-seq-3d3d20403502|已终态|可运行但尚未校准|timed_out|post_Agent_salvage|build_failed|否|clean|否|否|0.31666080|
|6|launchpad-focal-arm64-amd64-libgnomecanvasmm2-6-4f638ef38203|已终态|可作为本地开发依据|completed|agent_budget_delivery|succeeded|是|clean|是|是|0.03213672|
|7|launchpad-focal-arm64-amd64-pyfftw-f9b533c96808|人工中断独立最终验收|已知需官网复核|completed|agent_budget_delivery|inconclusive_manual_interruption|—|—|—|—|—|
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

用户于北京时间18:47主动停止。6例已终态，pyfftw独立验收人工中断，17例未运行。人工中断不计修复失败。原始KeyboardInterrupt回执保留，属于人工停止信号。
