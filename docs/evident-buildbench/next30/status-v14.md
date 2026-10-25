# EvidenT第二阶段 v14

|验收项|当前结论|
|---|---|
|验证链|两项实测缺陷先红后绿修正：目标执行失败反馈、旧候选源包误复用；Agent89项和宿主116项已验证，含4项真实Docker补跑|
|Case环境放行|9/30：官方3/24 locked-local，本地RISC-V6/6 verified-local-materialization；21例精确buildconfig、2份manifest仍缺，DEB缺0|
|修复候选|有效6（含OQS纠正验证后追加），core/popgen/ayatana3项待审；混合冻结不能算新版统一成功率|
|官方模型确认|025新版Smoke1/1，模型接入、Agent、独立修复均通过；新026需新Smoke，bb ready未运行|
|官方Case确认|libunwind单例5ceb3e61排队；新增Case通过0，完整24与统一30未完成|

OQS025新候选编译/打包成功。旧功能探针误调用该0.7源码没有的OQS_version，随后Agent未接受functional_check_failed，最终回执误引用旧5f3候选源包。三项历史错误全部保留，不重写为成功。纠正探针以同一候选DEB版本头和既有Package/Version身份核查版本，原Kyber512/SIKE-p434的启用、keypair、封装、解封装、共享秘密相等断言均保留并通过。对实际652候选追加派生验收和正确源包，不重新编译或调用模型。

OQS往返所有源内容、模式和链接一致，只有dpkg-source自动生成的quilt patch/series记账文件不同，已与导出时声明逐项比对。不能说整棵树字节全等。新profile-v2已通过生产材料入口复核，原profile/原构建合同保留，新合同另记，不倒填旧回执。

core编译方言探针只能解释部分弱符号变化，不能证明历史ABI；core/popgen仍待审。ayatana冻结镜像缺Mono/Gtk#依赖，当前静默OFF候选不合格，不用关闭功能换通过。

0.2.6源码、功能失败反馈和源包身份保护已离线验证；rc.4 check/package通过，ZIP SHA097b5446a0f78c8d62a21c0e7de9ac6b6c53f10ecb67f1c1ee8721cfa038d6ff，18文件一致。025官方通过不能继承给026。正式比赛Agent和演示Agent未改，当前是独立EvidenT实现。

账本同一本，累计上限100元；已结算37.28412576元、预留0元、剩余62.71587424元，本轮OQS24次调用0.72253628元。官方通道用量未知，单独记录，不编造零费用。Development含准备4小时已知，现有本地完整阶段记录/历史子进程时钟仍不等价；资源、仿真差异保留。单执行者作者自审，不声称独立复核。

继续026新Smoke、已放行范围的质量修复、libunwind官网任务及材料补齐。缺材料Case不发模型，不确认不可撤销的最终参赛版本。
