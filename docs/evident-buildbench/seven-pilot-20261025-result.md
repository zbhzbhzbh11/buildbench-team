# 七例免费核验与首批两例修复试验结果

本批已结束。**没有本地通过候选，未操作官网。** 共运行3次Agent、1次候选独立完整构建；原包没有重复构建。

## 逐轮结果

|Case/轮次|Agent秒|模型请求/费用元|独立构建|结论|
|---|---:|---|---|---|
|Ectrans R1|136.506|30 / 0.19546820|未开始|Agent正常交付；Windows源码符号链接回传失败，Runner阻塞|
|Pybigwig R1|148.072|28 / 0.08943516|1205.297秒，check0/build1|真实编译及共享链接，仍为PC32非PIC错误；DEB为0|
|Pybigwig R2|187.137|30 / 0.43104880|未重复构建|从精确R1候选/真实反馈开始，交回原树，无有效修复；停止，不跑R3|

Pybigwig R1只改debian/rules，增加`-Wl,-z,notext`，真实链接证明该改动未修复静态库PC32错误。未进入正常测试、Python3.13构建及二进制打包，不能把诊断JSON/日志当成正式软件包产物。其原始Validator只留下3项源包产物，必需DEB未生成。R2原树哈希444d…，R1为9f8599…，已核R2启动树、DSC及完整日志均绑定R1，不是Runner把它重置到原包。

Ectrans R1改5个CMake/安装路径文件，未关闭测试；原生质量检查clean，但候选没有构建，不能判断修复成败。VM完整原始tar、全部文件/模式/链接、回执和3份交付材料已核验保存。仅在绑定旧终态及新鲜空闲探针后完成占用恢复；没有重放Agent、展开链接、改安全设置或热换Runner。

## 七例现在能否启动

|Case|目标|结论|
|---|---|---|
|ectrans|aarch64|Runner回传阻塞：R1已完成；WinError1314，候选未构建。先修复宿主符号链接回传。|
|libmceliece|aarch64|暂不启动：Runner未接入；原tar含2215个符号链接，当前宿主回传存在同类资格缺口。|
|rust-subversion|aarch64|材料已核，Runner未接入：原包3371秒接近3600秒；接线后保留原预算，不自动延长。|
|libbpp-qt|x86_64|材料已核，Runner未接入：原包symbols失败；需单独冻结Case/候选/日志/产物接线和启动验收。|
|python-intbitset|x86_64|材料已核，Runner未接入：原包Cython/文档失败；必须保留文档构建，不关闭功能。|
|libevtx|x86_64|材料已核，Runner未接入：原包message_handle139；本地合同14400秒，必须单独保留测试与预算。|
|pybigwig|x86_64|本批正常停止：R1真实源码链接失败，R2回到原包；R3未运行。后续可有限使用此Runner反馈路线。|

全部7例材料、失败日志、配置与2275个DEB已核。只有所选2例接入新Runner；其余5例不能仅凭B类标签直接开跑。源码tar链接检查是元数据观察，补丁新增链接仍需解包证明。Pybigwig已验证有限源码反馈路线，但没有官网正例或正常测试/打包正例，不据此放行无边界三轮循环。

## 费用与现场

- 88次模型请求全部结算：**0.71595216元**。批次上限5元，未用4.28404784元；新增未知预留0。
- 原共享累计结算85.31796076元，历史76项未知预留38.901192元，剩余额度75.78084724元；原5421条前缀逐项未变，现5509条。
- 官方认证GET在2026-10-25T08:17:26.311987+00:00返回账户余额**68.80元**。余额与token费用账分开记录。实际响应模型均deepseek-flash；接口https://api.deepseek.com/responses，周末费率缓存0.02/未命中1/输出4元每百万token，服务端修订未获API证明。
- 收尾新VM/Engine核对通过，无工作进程或活动容器；645个所选Case材料文件及根脚本再次核对，handler仍只有原qemu-aarch64。宿主与来宾空间充足。备份未删，旧WSL/DockerDesktop未启停。
- Agent仍42b3326、ZIPbc95ed41，实验Runner62bb4ee、配置56204a62。自身Smoke复用，未新增Smoke；166项离线165过1原条件跳过，独立审查修复后通过。未运行bb ready，不称参赛包就绪。

## 最终材料与停止边界

最终本地对照包只含Pybigwig R1（最后一个有净修改、通过通用质量检查的交付，**已知本地构建失败**），没有拿R2原包或历史答案替补。它不属于待官网成功验收候选，也未获官网策略审核确认。ZIP SHA256：`0f9f8c7d4c0d59e6c23011365b41f58f7b8046919935b2050840e6a8afe63dc4`。

Ectrans单独保留VM验证过的未构建源包，没有强行并入正式final选择。旧driver的paused_cases为空只覆盖验证器阶段，不能据此忽略此次Runner回传暂停；详见独立回执。

下一步应独立修复并冻结不依赖Windows符号链接特权的Runner回传，证明POSIX链接与源码树身份不变，再接续已有Ectrans R1；不得重放该Agent。Libmceliece须通过同类门禁。其他Case先接线和免费验收。本批到报告为止，不启动其他Case、不上传、不触碰Core/Digest官网收尾，不改Agent策略。

## 证据

- 完整机器报告：D:\竞赛\build-bench\测试结果\evident-seven-pilot-20261025T065507Z\reports\final-report.json
- 免费七例审计：D:\竞赛\build-bench\测试结果\evident-seven-pilot-20261025T065507Z\reports\seven-case-free-audit.json
- 逐例启动范围：D:\竞赛\build-bench\测试结果\evident-seven-pilot-20261025T065507Z\reports\per-case-startup-scope.json
- Ectrans故障恢复：D:\竞赛\build-bench\测试结果\pilot-live-20261025T073614Z\vm-agent\ectrans\round-1\tar-only-reconciliation\reconciliation.json
- R2输入链：D:\竞赛\build-bench\测试结果\evident-seven-pilot-20261025T065507Z\receipts\Pybigwig-R2-input-chain.json
- 最终对账与账户原始证据：D:\竞赛\build-bench\测试结果\evident-seven-pilot-20261025T065507Z\receipts\final-admission.json
- 逐轮完整文件：D:\竞赛\build-bench\测试结果\pilot-live-20261025T073614Z

使用本地已校验官方材料及历史官网证据，未声称核实了最新官网要求。此结论不能推广到原10例全部或原24例。
