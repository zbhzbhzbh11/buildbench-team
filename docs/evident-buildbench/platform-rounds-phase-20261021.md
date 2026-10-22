> 统计口径修订说明（2026-10-22）：本文件保留为历史快照。“有效修复”仅指本地审查，不是正式得分；旧 quality_pending 状态含未修改通过，不等于质量不通过。互斥分类、当前累计差异重审和官网第5.1／5.2／5.4节依据，以[统计修订报告](platform-rounds-statistics-revision-20261022.md)为准。以下原文与当时数字保留。

# 原24例多轮官网验证阶段报告

观察时间：2026-10-21T15:25:47.143859+00:00。任务仍运行，三轮评估未完成。分母固定24。官网页面35.0%是7/20已终态，本报告按原24例记已确认包通过7/24（29.17%）、有效修复4/24（16.67%），均为当前下界。22例交付不是22例修复成功。

主实验冻结Agent 0.1.9，提交9c7b0acb49f89536557e461ce4317cb869180d5a；宿主d743b5f68e55632ae653736a2e5aea6fb0202b13。ZIP SHA e61937fd89047ce8e76b11c8c153350ff9b299ffe33fc89ff16c6eaccfc54019。整个主实验保持同一包，不人工修补候选。

## 当前结果

|累计轮数|已确认包通过/24|已确认有效修复/24|包通过质量待审|包通过但未修改|是否完整|
|---:|---:|---:|---:|---:|---|
|1|7（29.17%）|4（16.67%）|1|2|否，2例官网待定|
|2|7（29.17%）|4（16.67%）|1|2|否，第二轮未验收|
|3|7（29.17%）|4（16.67%）|1|2|否，第三轮未运行|

首轮24例均执行，22例交付、seq/core交付失败。官网22例当前7通过、13失败、2构建中；13失败中11例有可行动源码/测试日志，2例环境问题暂停。第二轮11例均执行，7交付、4交付失败；无第二轮官网终态，不能报告第二轮新增成功为0或成功。第三轮未运行。

## 逐例结果与累计资源

构建秒为本轮官网已知终态构建时间，包含环境准备；第二轮尚未构建，待定者不写0。等待秒为任务创建到验证器进入，可能包含调度及前置处理，不能当作纯排队时间。纯排队时间全部未知。Agent计时含初始化、请求、工具和交付。

|Case（完整ID见JSON）|首轮|第二轮|第三轮|累计Agent秒|首轮构建秒|官网等待秒|日志下载秒|累计元|
|---|---|---|---|---:|---:|---:|---:|---:|
|cysignals|源码/测试失败|交付/待官网|未运行|91.051|2394.000|6.002|44.134|0.20185228|
|libbpp-raa|源码/测试失败|交付/待官网/ABI待审|未运行|75.494|1229.899|200.854|43.958|0.15201916|
|libbpp-popgen|源码/测试失败|交付失败|未运行|184.134|2018.000|4.894|45.066|0.69111228|
|libbpp-seq|交付失败|未运行|未运行|118.032|未知|0.000|0.000|0.35148068|
|libgnomecanvasmm2.6|包通过/质量待审|未运行|未运行|30.900|3780.000|6.185|43.680|0.04282704|
|pyfftw|构建中|未运行|未运行|54.898|待定（已观测≥8113）|未知|44.581|0.08499444|
|python-pysam|构建中|未运行|未运行|25.502|待定（已观测≥7888）|未知|46.947|0.03606248|
|libbpp-core|交付失败|未运行|未运行|127.210|未知|0.000|0.000|0.35901212|
|pyml|源码/测试失败|交付失败|未运行|183.233|1115.000|1436.690|45.094|0.54725488|
|python-reportlab（jammy）|源码/测试失败|交付/待官网|未运行|80.507|1596.000|2029.590|43.862|0.21379424|
|python-reportlab（mantic）|包通过/未修改|未运行|未运行|49.845|252.924|3634.391|47.669|0.14957344|
|eegdev|源码/测试失败|交付/待官网|未运行|57.937|2028.000|2557.773|45.202|0.09522440|
|golang-github-evanw-esbuild|环境待查|未运行|未运行|38.873|1181.000|2407.582|43.478|0.07097096|
|golang-v2ray-core|源码/测试失败|交付/待官网|未运行|119.041|400.000|2978.745|44.063|0.38609504|
|rust-blake3|有效修复|未运行|未运行|39.929|197.183|3468.833|45.995|0.04463128|
|node-re2|有效修复|未运行|未运行|8.182|242.182|3386.747|45.200|0.00942644|
|lib2geom|源码/测试失败|交付/待官网|未运行|152.744|614.000|3596.497|43.993|0.70630920|
|r-cran-digest|有效修复|未运行|未运行|21.043|225.022|3635.455|44.240|0.03290660|
|ocaml-sedlex|环境待查|未运行|未运行|28.244|217.063|3672.989|47.065|0.04446616|
|python-jellyfish|有效修复|未运行|未运行|12.623|273.116|3801.127|43.755|0.01387484|
|lua-struct|源码/测试失败|交付失败|未运行|147.019|182.277|3866.465|28.782|0.37339756|
|libunwind|源码/测试失败|交付失败|未运行|220.935|342.774|3894.044|43.751|1.17916548|
|kdsoap|包通过/未修改|未运行|未运行|57.680|570.868|3897.263|43.662|0.29784800|
|xsimd|源码/测试失败|交付/待官网|未运行|252.926|1580.990|4054.753|43.540|1.20773868|

## 失败、待定与质量边界

有效修复四例：rust-blake3补充架构构建元数据；node-re2修正多架构安装路径；r-cran-digest按目标架构选择内在函数；python-jellyfish修正文档安装顺序。累计差异均已检查，未删测试、功能或ABI要求，官网独立构建与产物验证通过。

libgnomecanvasmm包通过但文档图形功能被关闭，质量待审。mantic reportlab与kdsoap候选未修改，包通过只说明当前环境通过，不算修复。pyfftw精确断言改allclose、lua-struct仅放宽测试预期的质量驳回保留；换轮不会清除。raa第二轮移除symbols导出要求，ABI待审。

- cysignals：help2man cannot obtain --help from debian/adhoc/wrappers/cysignals-CSI at debian/rules:50; exact command available; wrapper stderr not exposed, root cause unresolved；第二轮 delivered，model_finish
- libbpp-raa：dpkg-gensymbols existing symbol removals with complete diff; dependency_preflight passed 223/223；第二轮 delivered，model_finish
- libbpp-popgen：dpkg-gensymbols existing symbols disappeared with complete diff, dependency_preflight passed 219/219；第二轮 delivery_failed，response_output_limit
- libbpp-seq：response_output_limit
- pyfftw：Official build still running in tests; no terminal or timeout, no next round
- python-pysam：Official build still running in compilation; no terminal or timeout, no next round
- libbpp-core：response_output_limit
- pyml：pyml_tests run file with filename receives SEGV under qemu; source versus emulation root cause unresolved; compiler succeeded, numpy tests unavailable before candidate edits；第二轮 delivery_failed，response_output_limit
- python-reportlab：ModuleNotFoundError: reportlab in docs/genAll.py; full PYTHONPATH invocation and traceback available；第二轮 delivered，model_finish
- eegdev：configure compiler probe rejects -fno-cf-protection in recorded CFLAGS; full conftest command and config.log available; no package compile/test executed；第二轮 delivered，model_finish
- golang-github-evanw-esbuild：Go 1.18 package-loader runtime crashes: lfstack.push invalid packing / fatal error lfstack.push; no source-caused diagnosis established; final no-Go-files error is secondary
- golang-v2ray-core：nil-pointer panic at transport/internet/headers/http/http_test.go:70 in target test process; compiler completed; not a Go loader runtime panic；第二轮 delivered，model_finish
- lib2geom：r1.size() 0 versus expected 2 at tests/elliptical-arc-test.cpp:187; 23/24 CTest targets passed；第二轮 delivered，model_finish
- ocaml-sedlex：Installed dependency /usr/lib/ocaml/jane-street-headers/jane_street_headers.cmxa rejected as not a compilation unit description during inline-test linkage; dependency artifact/compiler compatibility unresolved, no source-only repair evidence
- lua-struct：All Lua versions compiled; Lua 5.1 dynamic test teststruct.lua line 87 assertion failed. Full named test and terminal context usable. Prior round quality rejection is retained.；第二轮 delivery_failed，dpkg-source rejects malformed quilt patch debian/patches/debian-changes-0.3-1 at line72; model_finish is not verified delivery
- libunwind：Current-task GCC14 aarch64 libgcc hidden __aarch64_cas8_acq_rel referenced by DSO linking Lperf-simple and Gperf-trace; full link command and terminal failure available. Historical record is comparison only.；第二轮 delivery_failed，source export roundtrip differs: src/Makefile.am omitted by existing extend-diff-ignore; no salvage
- xsimd：Compilation completed; doctest 343 cases, 333 passed, 10 failed, zero skipped; bool mask/count and compress/expand assertions fail on aarch64. Full failing assertions and terminal context usable; no tests may be removed or relaxed.；第二轮 delivered，model_finish

popgen、lib2geom均纳入当前任务重新构建，使用当前实际日志接续第二轮。历史同源失败只作对照。lib2geom第二轮修改数值判别尺度，xsimd修改掩码常量与位移宽度，eegdev过滤编译器不支持的参数；未修改测试。所有候选仍待官网，静态clean不等于修复成功。

libunwind第二轮正常finish但交付失败：既有debian/source/options忽略Makefile.am，实际修改src/Makefile.am没有进入DSC解包树。lua-struct第二轮正常finish但模型写入的quilt补丁第72行格式非法，dpkg-source拒绝打包。popgen/pyml第二轮输出截断。四例均保留交付失败，不上传部分产物，不兜底、不人工修补。

pyfftw当前处于测试阶段并继续输出通过项；pysam仍编译C扩展并继续推进。尚无官网超时终态，不标成卡住或源码错误。后续如超时，须分别检查准备、编译、测试或未知；无可行动日志暂停，不删除测试或放宽断言。

## 官网回执与上传阻塞

首轮任务 [DV-20261021T125836Z-1a0339cd](https://matrix.cstcloud.cn/build-bench/development-validation-run.html?run=DV-20261021T125836Z-1a0339cd)，22例ZIP SHA 4ab345de47a39ceb01da66b0c69728ce8bcc9137eb0ab66abdad963e4a797097。未创建旧20例任务，无重复提交。官网未提供服务器ZIP下载，身份依据实际文件选择前后SHA、上传名称、完整22例与DSC映射；此限制保留。

第二轮7例包已冻结，9166007字节，SHA 768bd69625d03e57ddbe355a1dfcba2589e285f8c60e0566295b471104fd3bb7，upload_id round-2-31242f25e5d1ed21。未上传。团队仅允许一个活动开发验证任务，当前两例仍运行，槽位未释放。未终止旧任务、未重复上传。0.1.10 seq/core补测2例为另一独立包，不能混入主实验。

## Smoke、免费验证与计时

0.1.9确切ZIP自身Hosted Smoke三阶段通过：提交20261021T114236Z-0d9ab9fe，任务hosted-20261021T114236Z-0d9ab9fe-1214e9db6744；官方模型接入、Agent执行、独立最终构建全部通过。Smoke使用官方注入模型；Case使用个人DeepSeek。官方费用未披露，记未知。0.1.10独立补测自身Smoke与结果见platform-rounds-seq-core-supplements.md。

免费Agent回归107/107通过。宿主最新114项中112通过、2项既有可选Docker跳过，无失败。早期失败日志保留，未执行不算通过。bb check通过；未运行bb ready，不称ready。验证覆盖检查不终止、无同步构建、正常finish、1200秒及剩余请求约束、历史身份/累计质量、成功/三轮停止/候选去重、分类隔离、恢复不重放、ZIP Smoke门禁、200元原账本保护。

本阶段新增只读证据核查：35个真实Agent运行同步构建均0，工具轮均≤30；663份请求、663份响应模型均deepseek-flash，Responses接口。请求超时均≤180秒且受本轮剩余时间约束。11例第二轮输入DSC、附件/解包身份、新日志、原始树及仅本Case完整历史一致。35份归档SHA均验证，共369886079字节。

1200秒为本地每轮设置。外部三轮参考论文，不能声称20分钟是官网已确定的跨轮规则。不另设HTTP次数上限；有限传输重试2次，模型、工具、时间和费用限制保持。

## 费用总账与续接

原共享账本4843条，旧4081条前缀逐条未改。已结算71.69380384元，未知预留38.901192元，在途0元，200元硬上限剩余89.40500416元。未知预留包含旧36.192438元及输出补测新增2.708754元，全部保留。

|范围|新增已结算元|
|---|---:|
|主实验首轮|3.24281096|
|主实验第二轮|4.04922672|
|增加输出上限独立对照|0.96428788|
|0.1.10局部编辑独立补测|0.47162276|

实际个人配置/请求/响应模型ID均deepseek-flash，Responses，https://api.deepseek.com/responses。冻结空闲费率：每百万token输入1元、缓存输入0.02元、输出4元。当前费率窗口到北京时间2026-10-22 09:00，不能覆盖完整1200秒+5秒的新运行会在付费前拒绝；不清零、不跨轮重置预算。费用为用量计价记录，不冒称供应商账单。

外部根目录：测试结果/evident-platform-rounds-20261021。完整72行逐轮表为round-table.md/json；本阶段逐例累计资源、DSC/附件/日志SHA见phase-report.json；费用fee-summary-phase.json；归档清单archive-index-20261021T151854Z.json；实际第二轮输入核查actual-round2-input-binding.json。HANDOFF.md给出冻结入口、未提交意向及续接顺序。所有本地模型进程已结束。

先等当前官网可信终态与槽位释放，再上传确切第二轮7例包。只据新候选自己的失败终态和可用日志继续第三轮；成功停止，质量待审单列，无日志/环境/原因不明超时暂停。新出现的候选应另立意向并核对既有任务，不覆盖或重复上传。LongCat保持用户停止；不确认最终版本、不合并main、不替换稳定基线、不创建定时自动化。
