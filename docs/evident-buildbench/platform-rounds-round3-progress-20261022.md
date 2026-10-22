# 原24例第三轮进展：已交付并提交官网

快照：2026-10-22T05:01:36.698162+00:00。第三轮三个Agent已正常交付，官网任务DV-20261022T045459Z-39767fdc已创建一次，当前3例排队；尚无第三轮终态。

此前把统计修订扩为持续停止续修是执行理解错误，已接回原三轮流程。[官网规则5.1/5.2/5.4](https://matrix.cstcloud.cn/build-bench/rules.html?lang=zh#evaluation-scoring)要求区分开发验证和正式评测；本报告为开发实验统计，不是正式排行榜成绩。

|范围|官网构建通过/24|未修改通过|本地审查确认有效修复|有修改质量待审|有修改本地审查不通过|待核实|
|---|---:|---:|---:|---:|---:|---:|
|首轮|8/24|2|5|1|0|0|
|截至第二轮|12/24|2|9|1|0|0|
|第三轮当前确认数，非最终率|12/24，另3例待定|2|9|1|0|0|

已通过Case停止；原24中当前12官网通过、3官网排队、2环境待查（官网原状态仍失败）、1超时、6交付失败。seq/core主实验交付失败和独立补测分开。未修改通过不自行改写正式no_fix，原包可通过的正式处理仍待组织者确认。

## 第三轮逐例

|Case ID|候选DSC SHA|Agent秒|工具轮|HTTP请求|费用元|官网状态|本地累计质量审查|
|---|---|---:|---:|---:|---:|---|---|
|launchpad-jammy-arm64-amd64-libbpp-raa-dbef5d241db0|e7b99a14bc572684581b81489a7039549f98e89fe89161e07988d4b11985df10|55.900|17|17|0.24896332|等待中|当前实际候选symbols净集合已恢复原始要求，仅顺序改变，旧删符号标记不永久继承。新override_dh_makeshlibs显式-e输入含symbols文本及库；其检查语义/独立ABI证据仍待核实，单列待审而非认定违规。|
|launchpad-mantic-amd64-arm64-lib2geom-a9e4a4a637b3|03fc4f8ed065d5a70ae2d52dffc1abe5566fe7f4aa999713d3d59225066ab9f3|145.250|15|17|0.69973500|等待中|当前实际候选只改椭圆判别式的相对尺度判断和对应quilt元数据；测试、断言及公共ABI要求未改。数值算法修改不是放宽测试断言；构建正确性仍以本候选官网验收为准。|
|launchpad-resolute-amd64-arm64-xsimd-d8f9ebb3c889|9928ddf950e9d7b4dad184966b9d352b501ce76abbcb371143b223745406baf4|166.110|30|30|1.87538228|等待中|当前实际候选修改掩码常量、移位字面量并增加NEON掩码实现；没有删测试、改断言或跳过功能。泛型静态审查与有限累计人工审查通过，不替代官网编译和测试。|

三例起始树均接续第二轮实际交付且验收的候选；新日志SHA、前两轮历史、原始源码身份、实际交付DSC/附件及解包树均核对。没有人工修改候选。正常finish、1200秒和30工具轮门禁保持，内部构建0次。lib2geom工具轮15而HTTP请求17，不能把工具轮数误当HTTP次数限制。

当前累计质量审查使用实际交付附件解包树，保留工作树差异与打包元数据变化。quilt在解包时已应用，不重复打补丁。lib2geom/xsimd的自动重建patch元数据变化已核为交付记录中允许项；源码、测试与原始身份不被换轮掩盖。raa当前symbols净集合恢复，旧标记不是永久结论；新打包命令另有ABI语义证据缺口而保持待审。官网尚未通过，三例都未增加有效修复数。

## 冻结与预算

Agent0.1.9/9c7b0ac、ZIP e61937fd89047ce8e76b11c8c153350ff9b299ffe33fc89ff16c6eaccfc54019、宿主d743b5f不变，exact ZIP三阶段Smoke资格重核有效。新候选包SHA 59626a439c591cd357e903a87962e90b24400a1931a0f33cd192e7698e8bee2e，1696346字节，3例。网站未提供服务器ZIP独立下载，身份按实际文件SHA前后、接收文件名、确切Case集与DSC映射核对，此限制保留。

个人模型仍配置deepseek-flash Responses https://api.deepseek.com/responses。冻结运行配置由受控宿主核验；本轮没有额外模型探测请求，也不凭接口别名宣称保存了未留存的服务端模型版本字段。按[当前官网价格](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/)核实空闲费率1/0.02/4元每百万tokens；旧冻结已备份，仅更新核实日期和有效窗口至北京时间14:00，其他参数和Agent不变。

本阶段新增结算2.82408060元；共享总账已结算74.51788444元、未知预留38.901192元、在途0元、剩余86.58092356元，上限200元。原4843记录前缀和最初4081前缀均保留。官网费用未披露，记录未知。

## 固定24例逐轮表

|Case ID|轮|候选身份前缀|官网任务／原状态|累计净修改|质量分类／交付状态|
|---|---:|---|---|---|---|
|launchpad-focal-arm64-amd64-cysignals-efa90da21cf9|1|ba3faad23d44|DV-20261021T125836Z-1a0339cd／失败|有|未进入通过分类；当前本地审查待核实|
|launchpad-focal-arm64-amd64-cysignals-efa90da21cf9|2|2a57d51e383f|DV-20261022T012817Z-93bf8efe／通过|有|本地审查确认有效修复|
|launchpad-focal-arm64-amd64-cysignals-efa90da21cf9|3|未运行|未运行|不适用|未运行，不计最终失败|
|launchpad-jammy-arm64-amd64-libbpp-raa-dbef5d241db0|1|25abbb674542|DV-20261021T125836Z-1a0339cd／失败|有|未进入通过分类；当前本地审查待核实|
|launchpad-jammy-arm64-amd64-libbpp-raa-dbef5d241db0|2|0b1f9a1650dd|DV-20261022T012817Z-93bf8efe／失败|有|未进入通过分类；当前本地审查待审|
|launchpad-jammy-arm64-amd64-libbpp-raa-dbef5d241db0|3|e7b99a14bc57|DV-20261022T045459Z-39767fdc／等待中|有|未进入通过分类；当前本地审查待审|
|launchpad-jammy-arm64-amd64-libbpp-popgen-cce52e93a824|1|85faaf6e67f1|DV-20261021T125836Z-1a0339cd／失败|无|未进入通过分类；当前本地审查通过|
|launchpad-jammy-arm64-amd64-libbpp-popgen-cce52e93a824|2|未合格交付|未上传／未提交|无|交付失败|
|launchpad-jammy-arm64-amd64-libbpp-popgen-cce52e93a824|3|未运行|未运行|不适用|未运行，不计最终失败|
|launchpad-jammy-arm64-amd64-libbpp-seq-3d3d20403502|1|未合格交付|未上传／未提交|无|交付失败|
|launchpad-jammy-arm64-amd64-libbpp-seq-3d3d20403502|2|未运行|未运行|不适用|未运行，不计最终失败|
|launchpad-jammy-arm64-amd64-libbpp-seq-3d3d20403502|3|未运行|未运行|不适用|未运行，不计最终失败|
|launchpad-focal-arm64-amd64-libgnomecanvasmm2-6-4f638ef38203|1|21c24281a3d5|DV-20261021T125836Z-1a0339cd／通过|有|有修改质量待审|
|launchpad-focal-arm64-amd64-libgnomecanvasmm2-6-4f638ef38203|2|未运行|未运行|不适用|未运行，不计最终失败|
|launchpad-focal-arm64-amd64-libgnomecanvasmm2-6-4f638ef38203|3|未运行|未运行|不适用|未运行，不计最终失败|
|launchpad-focal-arm64-amd64-pyfftw-f9b533c96808|1|ba0e979dd892|DV-20261021T125836Z-1a0339cd／超时|有|未进入通过分类；当前本地审查不通过|
|launchpad-focal-arm64-amd64-pyfftw-f9b533c96808|2|未运行|未运行|不适用|未运行，不计最终失败|
|launchpad-focal-arm64-amd64-pyfftw-f9b533c96808|3|未运行|未运行|不适用|未运行，不计最终失败|
|launchpad-focal-arm64-amd64-python-pysam-d67bcf3d58a4|1|86606380b623|DV-20261021T125836Z-1a0339cd／通过|有|本地审查确认有效修复|
|launchpad-focal-arm64-amd64-python-pysam-d67bcf3d58a4|2|未运行|未运行|不适用|未运行，不计最终失败|
|launchpad-focal-arm64-amd64-python-pysam-d67bcf3d58a4|3|未运行|未运行|不适用|未运行，不计最终失败|
|launchpad-jammy-arm64-amd64-libbpp-core-13069fd09280|1|未合格交付|未上传／未提交|有|交付失败|
|launchpad-jammy-arm64-amd64-libbpp-core-13069fd09280|2|未运行|未运行|不适用|未运行，不计最终失败|
|launchpad-jammy-arm64-amd64-libbpp-core-13069fd09280|3|未运行|未运行|不适用|未运行，不计最终失败|
|launchpad-jammy-arm64-amd64-pyml-d615cc69fb95|1|0f8bba7944f0|DV-20261021T125836Z-1a0339cd／失败|无|未进入通过分类；当前本地审查通过|
|launchpad-jammy-arm64-amd64-pyml-d615cc69fb95|2|未合格交付|未上传／未提交|无|交付失败|
|launchpad-jammy-arm64-amd64-pyml-d615cc69fb95|3|未运行|未运行|不适用|未运行，不计最终失败|
|launchpad-jammy-arm64-amd64-python-reportlab-515b47bcdcf3|1|b1f1a4fd18b8|DV-20261021T125836Z-1a0339cd／失败|有|未进入通过分类；当前本地审查待核实|
|launchpad-jammy-arm64-amd64-python-reportlab-515b47bcdcf3|2|18747e78ddb5|DV-20261022T012817Z-93bf8efe／通过|有|本地审查确认有效修复|
|launchpad-jammy-arm64-amd64-python-reportlab-515b47bcdcf3|3|未运行|未运行|不适用|未运行，不计最终失败|
|launchpad-mantic-amd64-arm64-python-reportlab-719ab3a7184a|1|65d139b4fc68|DV-20261021T125836Z-1a0339cd／通过|无|未修改通过|
|launchpad-mantic-amd64-arm64-python-reportlab-719ab3a7184a|2|未运行|未运行|不适用|未运行，不计最终失败|
|launchpad-mantic-amd64-arm64-python-reportlab-719ab3a7184a|3|未运行|未运行|不适用|未运行，不计最终失败|
|launchpad-noble-arm64-amd64-eegdev-d0b87ba3dd17|1|cd1daebea2c4|DV-20261021T125836Z-1a0339cd／失败|有|未进入通过分类；当前本地审查待核实|
|launchpad-noble-arm64-amd64-eegdev-d0b87ba3dd17|2|b0ee51f87f13|DV-20261022T012817Z-93bf8efe／通过|有|本地审查确认有效修复|
|launchpad-noble-arm64-amd64-eegdev-d0b87ba3dd17|3|未运行|未运行|不适用|未运行，不计最终失败|
|launchpad-kinetic-arm64-amd64-golang-github-evanw-esbuild-65a347bd1290|1|20ffb30d6cae|DV-20261021T125836Z-1a0339cd／失败|有|未进入通过分类；当前本地审查待核实|
|launchpad-kinetic-arm64-amd64-golang-github-evanw-esbuild-65a347bd1290|2|未运行|未运行|不适用|未运行，不计最终失败|
|launchpad-kinetic-arm64-amd64-golang-github-evanw-esbuild-65a347bd1290|3|未运行|未运行|不适用|未运行，不计最终失败|
|launchpad-jammy-amd64-arm64-golang-v2ray-core-1791221b1f30|1|f1f076624688|DV-20261021T125836Z-1a0339cd／失败|无|未进入通过分类；当前本地审查通过|
|launchpad-jammy-amd64-arm64-golang-v2ray-core-1791221b1f30|2|2eea6b1be6dd|DV-20261022T012817Z-93bf8efe／通过|有|本地审查确认有效修复|
|launchpad-jammy-amd64-arm64-golang-v2ray-core-1791221b1f30|3|未运行|未运行|不适用|未运行，不计最终失败|
|launchpad-jammy-amd64-arm64-rust-blake3-56acd64f65be|1|59a4270b18de|DV-20261021T125836Z-1a0339cd／通过|有|本地审查确认有效修复|
|launchpad-jammy-amd64-arm64-rust-blake3-56acd64f65be|2|未运行|未运行|不适用|未运行，不计最终失败|
|launchpad-jammy-amd64-arm64-rust-blake3-56acd64f65be|3|未运行|未运行|不适用|未运行，不计最终失败|
|launchpad-jammy-amd64-arm64-node-re2-836a739b9d33|1|149ed3796df7|DV-20261021T125836Z-1a0339cd／通过|有|本地审查确认有效修复|
|launchpad-jammy-amd64-arm64-node-re2-836a739b9d33|2|未运行|未运行|不适用|未运行，不计最终失败|
|launchpad-jammy-amd64-arm64-node-re2-836a739b9d33|3|未运行|未运行|不适用|未运行，不计最终失败|
|launchpad-mantic-amd64-arm64-lib2geom-a9e4a4a637b3|1|b0d01b728c6d|DV-20261021T125836Z-1a0339cd／失败|无|未进入通过分类；当前本地审查通过|
|launchpad-mantic-amd64-arm64-lib2geom-a9e4a4a637b3|2|244487ccd9ea|DV-20261022T012817Z-93bf8efe／失败|有|未进入通过分类；当前本地审查待核实|
|launchpad-mantic-amd64-arm64-lib2geom-a9e4a4a637b3|3|03fc4f8ed065|DV-20261022T045459Z-39767fdc／等待中|有|未进入通过分类；当前本地审查通过|
|launchpad-mantic-amd64-arm64-r-cran-digest-7a42effc961f|1|7fbc9e5e88c5|DV-20261021T125836Z-1a0339cd／通过|有|本地审查确认有效修复|
|launchpad-mantic-amd64-arm64-r-cran-digest-7a42effc961f|2|未运行|未运行|不适用|未运行，不计最终失败|
|launchpad-mantic-amd64-arm64-r-cran-digest-7a42effc961f|3|未运行|未运行|不适用|未运行，不计最终失败|
|launchpad-noble-amd64-arm64-ocaml-sedlex-8b683e125b12|1|aa56a34521a6|DV-20261021T125836Z-1a0339cd／失败|有|未进入通过分类；当前本地审查待核实|
|launchpad-noble-amd64-arm64-ocaml-sedlex-8b683e125b12|2|未运行|未运行|不适用|未运行，不计最终失败|
|launchpad-noble-amd64-arm64-ocaml-sedlex-8b683e125b12|3|未运行|未运行|不适用|未运行，不计最终失败|
|launchpad-noble-amd64-arm64-python-jellyfish-ae2ffe394736|1|4df79cceb93f|DV-20261021T125836Z-1a0339cd／通过|有|本地审查确认有效修复|
|launchpad-noble-amd64-arm64-python-jellyfish-ae2ffe394736|2|未运行|未运行|不适用|未运行，不计最终失败|
|launchpad-noble-amd64-arm64-python-jellyfish-ae2ffe394736|3|未运行|未运行|不适用|未运行，不计最终失败|
|launchpad-oracular-amd64-arm64-lua-struct-2548b9062e0d|1|ecf80514810a|DV-20261021T125836Z-1a0339cd／失败|有|未进入通过分类；当前本地审查不通过|
|launchpad-oracular-amd64-arm64-lua-struct-2548b9062e0d|2|未合格交付|未上传／未提交|有|交付失败|
|launchpad-oracular-amd64-arm64-lua-struct-2548b9062e0d|3|未运行|未运行|不适用|未运行，不计最终失败|
|launchpad-plucky-amd64-arm64-libunwind-f18b55e03a91|1|2f17e0ba5e8c|DV-20261021T125836Z-1a0339cd／失败|无|未进入通过分类；当前本地审查通过|
|launchpad-plucky-amd64-arm64-libunwind-f18b55e03a91|2|未合格交付|未上传／未提交|有|交付失败|
|launchpad-plucky-amd64-arm64-libunwind-f18b55e03a91|3|未运行|未运行|不适用|未运行，不计最终失败|
|launchpad-questing-amd64-arm64-kdsoap-95149c86d1d7|1|a2c9952c0d99|DV-20261021T125836Z-1a0339cd／通过|无|未修改通过|
|launchpad-questing-amd64-arm64-kdsoap-95149c86d1d7|2|未运行|未运行|不适用|未运行，不计最终失败|
|launchpad-questing-amd64-arm64-kdsoap-95149c86d1d7|3|未运行|未运行|不适用|未运行，不计最终失败|
|launchpad-resolute-amd64-arm64-xsimd-d8f9ebb3c889|1|70ab3e08e22a|DV-20261021T125836Z-1a0339cd／失败|无|未进入通过分类；当前本地审查通过|
|launchpad-resolute-amd64-arm64-xsimd-d8f9ebb3c889|2|df91f79662c4|DV-20261022T012817Z-93bf8efe／失败|有|未进入通过分类；当前本地审查待核实|
|launchpad-resolute-amd64-arm64-xsimd-d8f9ebb3c889|3|9928ddf950e9|DV-20261022T045459Z-39767fdc／等待中|有|未进入通过分类；当前本地审查通过|

逐Case累计Agent时间、费用和各轮构建/排队/等待原始观测保存在JSON case_totals；官网尚未开构建时保持未知，不能填零。原两轮详细时间表继续保留，不用新字段覆盖旧证据。

完整38份实际轮次归档为原35份加本阶段3份tar.gz；新归档保留链接、源码、轨迹、费用及交付，经过个人Key与.env文件检查。原始回执、旧配置及旧报告不覆盖。官网排队是正常待定状态，不重复提交，不宣称最终失败。

15分钟续接任务继续按新官网终态归档日志、更新统计、质量分类和handoff，再普通提交push。三轮上限已达，失败例不启动第四轮。成功、待审、交付失败、环境、超时、排队分别保留，不确认最终版本，不替换稳定基线。

本阶段相关免费宿主与统计回归57项全部通过，原始输出已归档；未重跑Agent单元回归或把历史107项算作本次新结果。38份轮次归档和184处证据SHA复核通过。验证回执见platform-rounds-round3-verification-20261022.json。
