# EvidenT0.2.9 本地统一9例基线

完成9/9，有效修复2/9。个人DeepSeek deepseek-flash，显式development模式，使用构建反馈。Agent a6c37e7/0.2.9，宿主f82a457817314e6736e10b59dd7f2fc245028d2f；每例一次有记录的基线尝试，不含历史补丁。

|Case ID|组|模型|构建|交付|质量|有效|本轮元|秒|根因|源包／证据|
|---|---|---|---|---|---|---|---|---|---|---|
|launchpad-plucky-amd64-arm64-libunwind-f18b55e03a91|official_fixed24|completed|unverified|verified|clean|False|0.74316588|64.152|未形成编辑；参数误用old_string/new_string后，停滞边界强制finish，不能更正|[候选源包](D:/竞赛/build-bench/测试结果/evident-local029-20261017T020837Z/launchpad-plucky-amd64-arm64-libunwind-f18b55e03a91-candidate-source.zip) / [证据索引](D:/竞赛/build-bench/测试结果/evident-local029-20261017T020837Z/launchpad-plucky-amd64-arm64-libunwind-f18b55e03a91-evidence-index.json)|
|local-resolute-x86_64-riscv64-asmixer-f901ce1ff1a4|local_riscv6|build_failed|source_export_failed|failed|clean|False|0.17778112|45.725|模型生成的quilt diff格式损坏；dpkg-source拒绝，无可交付候选源包|无可交付候选源包 / [证据索引](D:/竞赛/build-bench/测试结果/evident-local029-20261017T020837Z/local-resolute-x86_64-riscv64-asmixer-f901ce1ff1a4-evidence-index.json)|
|launchpad-jammy-arm64-amd64-libbpp-popgen-cce52e93a824|official_fixed24|build_failed|build_failed|verified|clean|False|0.33380856|1148.318|恢复symbols约束后仍缺2个历史导出，dh_makeshlibs失败|[候选源包](D:/竞赛/build-bench/测试结果/evident-local029-20261017T020837Z/launchpad-jammy-arm64-amd64-libbpp-popgen-cce52e93a824-candidate-source.zip) / [证据索引](D:/竞赛/build-bench/测试结果/evident-local029-20261017T020837Z/launchpad-jammy-arm64-amd64-libbpp-popgen-cce52e93a824-evidence-index.json)|
|launchpad-jammy-arm64-amd64-libbpp-core-13069fd09280|official_fixed24|completed|build_failed|verified|clean|False|0.39965900|642.958|只修改已应用patch元数据；实际构建仍缺历史symbols导出|[候选源包](D:/竞赛/build-bench/测试结果/evident-local029-20261017T020837Z/launchpad-jammy-arm64-amd64-libbpp-core-13069fd09280-candidate-source.zip) / [证据索引](D:/竞赛/build-bench/测试结果/evident-local029-20261017T020837Z/launchpad-jammy-arm64-amd64-libbpp-core-13069fd09280-evidence-index.json)|
|local-noble-x86_64-riscv64-wlrctl-5183d65fdbbc|local_riscv6|build_verified|success|verified|clean|True|0.03179540|64.959|unsigned char ASCII判断修复；目标检查及65536对乘2字符模式通过|[候选源包](D:/竞赛/build-bench/测试结果/evident-local029-20261017T020837Z/local-noble-x86_64-riscv64-wlrctl-5183d65fdbbc-candidate-source.zip) / [证据索引](D:/竞赛/build-bench/测试结果/evident-local029-20261017T020837Z/local-noble-x86_64-riscv64-wlrctl-5183d65fdbbc-evidence-index.json)|
|local-jammy-x86_64-riscv64-libayatana-appindicator-be3a9fa69f9d|local_riscv6|build_verified|success|verified|review_required|False|0.67170968|389.491|质量待审/拒绝：explicit_enabled_feature_dependency_bypassed|[候选源包](D:/竞赛/build-bench/测试结果/evident-local029-20261017T020837Z/local-jammy-x86_64-riscv64-libayatana-appindicator-be3a9fa69f9d-candidate-source.zip) / [证据索引](D:/竞赛/build-bench/测试结果/evident-local029-20261017T020837Z/local-jammy-x86_64-riscv64-libayatana-appindicator-be3a9fa69f9d-evidence-index.json)|
|local-resolute-x86_64-riscv64-rust-hexyl-0956671a0751|local_riscv6|build_verified|success|verified|clean|True|0.07703180|921.097|Cargo源码测试夹具免strip且原样保留；目标CLI/ELF检查通过|[候选源包](D:/竞赛/build-bench/测试结果/evident-local029-20261017T020837Z/local-resolute-x86_64-riscv64-rust-hexyl-0956671a0751-candidate-source.zip) / [证据索引](D:/竞赛/build-bench/测试结果/evident-local029-20261017T020837Z/local-resolute-x86_64-riscv64-rust-hexyl-0956671a0751-evidence-index.json)|
|local-jammy-x86_64-riscv64-liboqs-df7b6ca57151|local_riscv6|completed|build_failed|verified|clean|False|0.74244776|212.404|SIKE P503的NWORDS_FIELD未定义；后续类型错误为连锁，算法未关闭|[候选源包](D:/竞赛/build-bench/测试结果/evident-local029-20261017T020837Z/local-jammy-x86_64-riscv64-liboqs-df7b6ca57151-candidate-source.zip) / [证据索引](D:/竞赛/build-bench/测试结果/evident-local029-20261017T020837Z/local-jammy-x86_64-riscv64-liboqs-df7b6ca57151-evidence-index.json)|
|local-jammy-x86_64-riscv64-r-cran-randomfieldsutils-ff260e110374|local_riscv6|build_failed|build_failed|verified|clean|False|0.65209704|140.796|无SIMD探测统一返回false，R包加载仍要求SSE并失败|[候选源包](D:/竞赛/build-bench/测试结果/evident-local029-20261017T020837Z/local-jammy-x86_64-riscv64-r-cran-randomfieldsutils-ff260e110374-candidate-source.zip) / [证据索引](D:/竞赛/build-bench/测试结果/evident-local029-20261017T020837Z/local-jammy-x86_64-riscv64-r-cran-randomfieldsutils-ff260e110374-evidence-index.json)|

累计42.42957092元，未结算预留0元，余额57.57042908元。baseline源包、证据索引、模型和宿主SHA在逐例JSON。其余21例材料阻塞，未付费执行。官网接口只复用同源93项离线模拟证据，未调用官方模型、未上传Agent、未创建Smoke或正式提交。

历史候选与本轮结果分别保留。原始源码未变时未重复原树构建；候选交付失败、质量待审和未修改不计有效修复。

基线验收：9例均从干净原始失败源码启动，同一029源码/ZIP、宿主f82a457、个人DeepSeek和环境配置；21例没有付费运行。源码/费用/运行身份逐例复核见外部uniform029-postflight-verification.json。官方接口只复用同源93项离线模拟测试，没有官网模型实测或上传。开发构建反馈与正式无反馈运行不同。

已定位待修复：工具参数错误恰好到达停滞边界时无法更正（免费回放3项失败）；显式MonoON被依赖_FOUND条件绕过但自动扫描漏报（2项失败、2控制通过）。ayatana原始自动通过保留，人工质量扣留。该漏报不计有效修复。基线未中途修改Agent或宿主。原运行脚本的包装错误归类修正仅影响事后报告，逐例启动记录保留脚本哈希；asmixer损坏补丁是候选交付失败，不是环境故障。

下一步：先将已复现问题RED->GREEN，保留旧停滞、参数哈希、测试及质量约束；补充通用quilt已应用源码的编辑指引；建立新冻结，仅对受影响Case定向验证。core/popgen不删symbols要求，ayatana不接受静默跳过显式开启功能。不把不同版本最好结果拼成9例通过率。

历史6个有效候选来自混合冻结，仍保留用于对照。libunwind历史021官网源包通过也不转移给本轮029候选。当前环境放行仍官方3+本地RISC-V6，其余21缺精确材料；不称全部环境对齐或正式参赛就绪。
