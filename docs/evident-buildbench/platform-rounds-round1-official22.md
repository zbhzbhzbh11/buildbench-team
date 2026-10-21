# EvidenT 原24例：首轮交付与本轮官网22例验收

本报告是阶段记录，不是完整24例修复成绩。首轮24例均执行，22例正常交付，seq/core因整文件编辑输出截断而交付失败。未用原包或历史候选顶替。整体分母24。第二、三轮尚未运行，累计成功率待本轮可信终态。

官网任务：DV-20261021T125836Z-1a0339cd，2026-10-21 20:58:36 北京时间创建。
ZIP：round-1-cf140539b1433c4d-candidates.zip，18,891,493字节。
SHA256：4ab345de47a39ceb01da66b0c69728ce8bcc9137eb0ab66abdad963e4a797097。
官网数据集：v0.1-target-evidence-20260912T1308Z。
原20例上传意向未创建任务，已归档；当前只有这一次22例任务，没有重复提交。popgen/lib2geom历史同源失败只作对照，不能替代当前环境验收。

Agent仍为9c7b0ac/0.1.9，ZIP e61937fd89047ce8e76b11c8c153350ff9b299ffe33fc89ff16c6eaccfc54019；执行宿主仍d743b5f。新包自己的Hosted Smoke三阶段通过，完整回执见platform-rounds-hosted-smoke.json。正式比赛基线和用户停止的LongCat保持。未运行bb ready，未确认最终版本。

首轮个人模型费用3.24281096元。共享总账已结算66.20866648元，未知预留36.192438元，在途0，剩余97.59889552元，上限累计200元。原4081条记录前缀逐条一致。官网模型费用未披露，记未知。

累计质量审查保存了原始自动结果与额外证据：pyfftw把精确相等断言改成allclose，拒绝；lua-struct只改测试接受size+5，拒绝；libgnomecanvasmm关闭文档图形生成功能，待审。它们构建通过也不能自动算有效修复。未人工修补候选。其余clean为当前通用规则结论，不代表独立语义证明。

逐例记录如下。官网耗时暂未知；官网页面展示的非终态耗时未冒充独立构建时间。第二、三轮完整占位表保存在外部round-table.md/json。

|Case ID|首轮交付|净修改|工具轮|Agent秒|费用元|质量|本轮官网|
|---|---|---|---:|---:|---:|---|---|
|launchpad-focal-arm64-amd64-cysignals-efa90da21cf9|delivered|modified|19|44.39998462097719|0.05829972|clean|pending|
|launchpad-jammy-arm64-amd64-libbpp-raa-dbef5d241db0|delivered|modified|11|18.309515588916838|0.02237644|clean|queued|
|launchpad-jammy-arm64-amd64-libbpp-popgen-cce52e93a824|delivered|unchanged|30|95.46743264095858|0.29463372|clean|pending|
|launchpad-jammy-arm64-amd64-libbpp-seq-3d3d20403502|delivery_failed|unchanged|22|118.03177015064284|0.35148068|None|not_uploaded_delivery_failed|
|launchpad-focal-arm64-amd64-libgnomecanvasmm2-6-4f638ef38203|delivered|modified|15|30.900328469928354|0.04282704|review_required|pending|
|launchpad-focal-arm64-amd64-pyfftw-f9b533c96808|delivered|modified|27|54.897632042877376|0.08499444|rejected|pending|
|launchpad-focal-arm64-amd64-python-pysam-d67bcf3d58a4|delivered|modified|12|25.502301823347807|0.03606248|clean|pending|
|launchpad-jammy-arm64-amd64-libbpp-core-13069fd09280|delivery_failed|modified|17|127.2098095533438|0.35901212|None|not_uploaded_delivery_failed|
|launchpad-jammy-arm64-amd64-pyml-d615cc69fb95|delivered|unchanged|30|48.38232691260055|0.14897232|clean|queued|
|launchpad-jammy-arm64-amd64-python-reportlab-515b47bcdcf3|delivered|modified|14|35.92477513058111|0.05737188|clean|queued|
|launchpad-mantic-amd64-arm64-python-reportlab-719ab3a7184a|delivered|unchanged|30|49.8453619312495|0.14957344|clean|queued|
|launchpad-noble-arm64-amd64-eegdev-d0b87ba3dd17|delivered|modified|13|22.717061896808445|0.02323176|clean|queued|
|launchpad-kinetic-arm64-amd64-golang-github-evanw-esbuild-65a347bd1290|delivered|modified|13|38.87315718503669|0.07097096|clean|queued|
|launchpad-jammy-amd64-arm64-golang-v2ray-core-1791221b1f30|delivered|unchanged|30|55.19763500709087|0.16045608|clean|queued|
|launchpad-jammy-amd64-arm64-rust-blake3-56acd64f65be|delivered|modified|19|39.9289059843868|0.04463128|clean|queued|
|launchpad-jammy-amd64-arm64-node-re2-836a739b9d33|delivered|modified|4|8.181886503938586|0.00942644|clean|queued|
|launchpad-mantic-amd64-arm64-lib2geom-a9e4a4a637b3|delivered|unchanged|30|51.892240720801055|0.26643616|clean|queued|
|launchpad-mantic-amd64-arm64-r-cran-digest-7a42effc961f|delivered|modified|12|21.042904044035822|0.03290660|clean|queued|
|launchpad-noble-amd64-arm64-ocaml-sedlex-8b683e125b12|delivered|modified|18|28.244226787239313|0.04446616|clean|queued|
|launchpad-noble-amd64-arm64-python-jellyfish-ae2ffe394736|delivered|modified|7|12.623031587805599|0.01387484|clean|queued|
|launchpad-oracular-amd64-arm64-lua-struct-2548b9062e0d|delivered|modified|9|26.70741927018389|0.04091852|rejected|queued|
|launchpad-plucky-amd64-arm64-libunwind-f18b55e03a91|delivered|unchanged|30|55.67169336788356|0.24934420|clean|queued|
|launchpad-questing-amd64-arm64-kdsoap-95149c86d1d7|delivered|unchanged|30|57.680006803013384|0.29784800|clean|queued|
|launchpad-resolute-amd64-arm64-xsimd-d8f9ebb3c889|delivered|unchanged|30|56.51786851417273|0.38269568|clean|queued|

全部24例的候选、初始日志、请求响应、轨迹、原始树和回执已逐例归档，24个tar.gz合计241,340,499字节。完整索引位于测试结果/evident-platform-rounds-20261021/case-artifact-index-round1-complete.json，归档SHA见round1-archives.json。受测配置、旧记录和旧包不覆盖。官网上传未公开服务端ZIP SHA，身份链依据实际文件选择、上传前后本地SHA、选择的确切Case集合、已接收文件名及任务Case列表；该限制明确保留。

续接：只读此任务已有结果，不重新上传；有完整可用源码失败日志的Case可立即进入下一轮，保留上一轮实际交付及全部历史。排队、系统错误、无诊断超时暂停。按准备/编译/测试/未知分类超时。官网每队一个活动任务可能暂时阻塞新上传，不阻塞已获可信失败日志的本地修复。

seq/core的四份原始响应均incomplete/max_output_tokens、output_tokens=16000；目标symbols文件为228181/313025字节。另立宿主配置补测，不改变主实验：仅确切seq/core、同一e619ZIP和共享账本允许196608输出；父freeze SHA、来源模型和源档案身份绑定。保留30轮、1200秒、180秒请求超时、2次传输重试；预算不足在请求前拒绝。主实验仍16000。独立局部工具分支不迁入。尚未启动该补测，不能写成补测通过。

本阶段免费验证：Agent全套107/107通过；宿主全套114项，112通过、2项既有可选Docker构建跳过，无失败。6项新补测门禁测试包含在114项内。初始红测5项中1项因尚无配置入口报错，原始日志保留。18个Agent打包文件与已通过Smoke的e619 ZIP逐字节一致；本阶段只改宿主。
