# RISC-V 材料只读预盘点

日期：2026-10-25。这里只读 D 盘已有文件，重算小型材料的 SHA-256。未启动旧 Docker/WSL，未连接 SSH、查询 Engine、导入镜像、注册模拟器、构建、调用模型或访问官网。只在本 reports 目录写本报告和同名 JSON。

当前优先级不变：先完成 Runner 符号链接修复和 Ectrans 独立构建；本盘点不授权或启动 RISC-V 配置/构建。

## 已完成

推荐先用 **lp-noble-wlrctl-dce14ac1e8** 做后续新分支的 RISC-V 本地路线。它有精确原始/成功候选 DSC、完整原错日志、独立候选构建反馈及定向质量证据。uhub 为第二选择。ggml 尚有完整入口时长阻塞。

| 完整 Case ID | 真实方向 / target | 历史结果 | 顺序 |
|---|---|---|---|
| lp-noble-wlrctl-dce14ac1e8 | x86_64 → riscv64，noble，0.2.2-1 | 本地原错重现；候选独立构建成功 | 先做 |
| lp-noble-uhub-6d84782cad | aarch64 → riscv64，noble，0.4.1-3.2build2 | 本地原错重现；候选独立构建成功 | 其次 |
| lp-resolute-ggml-4c144b6f6b | aarch64 → riscv64，resolute，0.9.8-2 | 无候选；完整原树 jobs2 1800.763 秒超时，后续 jobs1 225 秒仍超时 | 暂缓 |

`evident-riscv2-candidatefirst-12f158d-longcat-20261020T140041Z` 实际只含 davs2（lp-noble-davs2-8fcc395af2，target aarch64）与 blis（lp-noble-blis-a1eb50121a，target x86_64）。二者不是本次 RISC-V 目标 Case，不能因目录名计入。

### 来源范围与原始回执链

三例属于 `launchpad-four-directions-expansion-20261017`。原始 provenance 明确 `official_case=false`、`official_validator_executed=false`。它们有 Launchpad 原始构建/日志来源，不属于已提供官方 BuildBench 验证器的精确 Case 材料。历史受控结果均不宣称官方环境等价；wlrctl、uhub 候选为 `official_status=not_submitted`。

原始来源目录：

- `D:/竞赛/build-bench/数据集/格式整理备份/格式整理备份/20261019T082040Z/可进入实测/x86_64 → RISC-V/wlrctl/元数据与来源/provenance.json`
- `D:/竞赛/build-bench/数据集/格式整理备份/格式整理备份/20261019T082040Z/可进入实测/ARM64 → RISC-V/uhub/元数据与来源/provenance.json`
- `D:/竞赛/build-bench/数据集/格式整理备份/格式整理备份/20261019T082040Z/可进入实测/ARM64 → RISC-V/ggml/元数据与来源/provenance.json`

原始历史构建链接（本次未联网）：wlrctl source 27616261 / target 27616265；uhub source 28014333 / target 28014336；ggml source 32720954 / target 32720956。完整 `launchpad.net/ubuntu/+source/.../+build/...` URL、下载回执、日志大小和 SHA 在同名 JSON 与上述 provenance 中。

### 本地精确材料

以下基目录记为 B：
`D:/竞赛/build-bench/测试结果/evident-riscv5-controlled018-longcat-20261020T111326Z`

原始 wlrctl 在：
`D:/竞赛/build-bench/测试结果/evident-riscv5-current018-longcat-20261020T105447Z/materials/lp-noble-wlrctl-dce14ac1e8/source/input/`

原始 uhub、ggml 在 `B/materials/<完整Case ID>/source/input/`。各目录的 DSC 和两个附件均在 D 盘；两架构历史完整日志在相邻 `logs/`。候选 wlrctl、uhub 在 `B/candidates/<完整Case ID>/source/`，同时保存 `evidence-index.json`、`roundtrip-inventory.json`、`agent-process-receipt.json`、`independent-final-feedback.json`、`independent-final-build.log` 和 `repair.diff`。

| 材料 | 原始 DSC SHA-256 | 成功候选 DSC SHA-256 |
|---|---|---|
| wlrctl | 565f413e743e4120102293855d34055336bdd47fc31ab2755f3de19a7eeecdfd | 3b0e2873bb9a5c59cdb39935fd378cab1bc4682fc9ce054df204f6d7a4b0e71a |
| uhub | f091d0c8f0b26c9cda4295274489d425082f268f94449f935181459f29c34f6c | 27c32b23cb83883da219e851c51e06b9063299bf5665005a5ae9545e76c646eb |
| ggml | 3aa88c14d2931c934966d45ea95f6c8c7164456932c1a5aea5823e07206959ae | 无 |

本次重算三例原始源包 9 件、两例候选源包 6 件、两架构原始日志 6 件，共 21 件。全部存在，SHA 和大小均匹配既有冻结记录。具体绝对路径、每件 SHA 和大小写入 `riscv-material-preaudit.json`。未解包或构建源码。

必须区分候选工作树和交付往返树：wlrctl 工作树 digest 为 `b2d5bceb29993a7e32d02ffbf52e6a5721a2c189d36359173db9a166349ddbb5`，交付 roundtrip digest 为 `770cf72f694834c7020aa2ee5855c917d991f62c80224cdbc221273e839e109b`；uhub 分别为 `d63be42e972df9d9442a7c8e1d93a956dd6f7626c90d058fedfee1a1f51b1fc2` 和 `3c89fc2612d886fa6a5af4dfe1690468e6c8084714d37d57eb36cd7dba96aed8`。打包产生 quilt 元数据，不能混用两种 digest。上述树 digest 来自保存的历史审计，不是本次重新提取源码树所得。

完整原生 Linux 源码树路径记在各 `evidence-index.json`，位于 `/home/han/evident-riscv5-controlled018-longcat-20261020T111326Z/episodes/controlled-riscv5/<Case ID>/`。本次没有启动或挂载旧 WSL 验证这些路径；D 上已验证的 DSC 附件可供之后在新 Linux 目录重建交付树。

### 环境、构建配置和依赖

| Case | 历史完整镜像 ID | 历史工具链 |
|---|---|---|
| wlrctl | sha256:d928e3e4aa7a6b30f2ae2804df6f1d244afd4fca3460a109efdc37284ba19e13 | Ubuntu24.04，GCC/G++13.3.0-6ubuntu2~24.04.1，binutils2.42 |
| uhub | sha256:724946853810af598d6014a3a31d0da278d3a0d362abe212a71eee72a79b4c3d | 同上，另安装 libsqlite3-dev、libssl-dev |
| ggml | sha256:38dab7e125f5b439b2de65a4b91e65ca0d202a13c01224a7afc29f73f7f4870c | Ubuntu26.04，GCC/G++15.2.0-16ubuntu1，CMake4.2.3-2ubuntu2 |

旧标准入口为 `DEB_BUILD_OPTIONS=parallel=2 dpkg-buildpackage -b -uc -us`，2 CPU、4g 内存、1024 pids、network none，内部构建上限1800秒。wlrctl 另记宿主1920秒；Agent总1200秒不能代替独立构建预算。对应 `B/<name>-control/profile.json`、原树 baseline `receipt.json` 和 `workspace/output/build-01/launch.json` 保存真实参数。当前未导入或配置新 VM 路线。

wlrctl 的 `freeze.json` 与 `installed-packages.json`、`original-control/environment/installed.tsv` 保存226项安装观察和冻结 SHA；uhub、ggml 的 `installed.tsv`、`preparation-receipt.json`、`image-inspect.json` 保存依赖观察。它们是历史镜像及安装清单，不是官方 dependency-lock 或完整 .deb 离线快照。旧 validate-dsc.py/controlled-worker.py 未见全局 flock/serial 守卫，后续必须独立纳入新 Runner 串行合同，不能原封不动运行旧脚本。

wlrctl DSC 声明 debhelper-compat13、meson>=0.61、cmake、pkg-config、ninja-build、libxkbcommon-dev、libwayland-dev、scdoc。uhub 声明 debhelper>=10、cmake>=2.8.3、fakeroot、libsqlite3-dev、libssl-dev。uhub 旧配置保留 SSL_SUPPORT、USE_OPENSSL、SQLITE_SUPPORT、RELEASE 为 ON。ggml 保留 tests、install-tests、CPU_ALL_VARIANTS、BLAS、Vulkan、BACKEND_DL 为 ON；不能为回归而关闭。

历史 Launchpad noble 编译器为13.2.0-23ubuntu3，wlrctl并发为4；ggml历史为15.2.0-15ubuntu1、parallel8。本地编译器、依赖快照、构建入口和仿真不同，首错相同不表示环境等价。

历史执行为 x86_64 WSL2 上的 Docker linux/riscv64，经 qemu-riscv64 binfmt（POCF）执行。wlrctl 的保存 cpuinfo 显示 `uarch:qemu`，有 rv64 ISA 字段；QEMU精确版本、解释器SHA和CPU型号未冻结。旧记录 `B/ggml-control/emulation-observation.json` 明确这些缺口。当前新 VM 的 RISC-V能力本次未查询。

### 已有结果边界

wlrctl 只有 keyboard.c 的 signed-char 修复；独立候选构建48.58秒通过，CLI/loader及256字节语义检查通过。包日志出现 dh_auto_test 因 nocheck 省略；额外字节检查不是包原测试。未覆盖完整 Wayland 交互、源 x86_64 回归或官方验收。

uhub 只有 src/system.h 的 __riscv CPUINFO 宏修复；独立构建116.93秒通过。额外运行原744项单元测试全通过，原CMake没有注册这些测试到CTest，不能称包dh_auto_test自动执行744项。未覆盖完整ADC/TLS会话或源ARM64回归。

ggml 完整原树 jobs2 触发1800.763秒超时，虽出现 GGML_F16_STEP 同首错，Vulkan任务未自然结束。后续完整 jobs1 的225秒实验仍停在base编译并超时。没有修复候选、RISC-V完整成功包或本地CTest通过证据。详细记录在 `B/ggml-control/结论与续接.json` 与 `B/free-regression-20261020/ggml/方案与验收边界.md`。

## 未完成

- 对应上述三完整ID的便携Docker/OCI镜像tar未定位。旧镜像inspect和10/23 images.jsonl只证明历史身份，不能当作现可导入的归档。D上现有官方 ARM/x86 runtime-image 不能替代这三个RISC-V镜像。
- 没有这三例的 BuildBench 官方 buildconfig、dependency-lock、官方环境镜像或官网候选验收回执。现有Launchpad来源链不补足此缺口。
- 没有重建/逐字节核验旧Linux完整工作树，没有证明新VM上的镜像、QEMU、编译器、依赖与旧环境一致。
- 不将ggml局部对象probe、历史aarch64成功或短timeout当成RISC-V完整验收。

## 已有磁盘备份与下一步

`D:/竞赛/build-bench/environment/legacy-storage-migration-20261023/backup-validation.json` 记录10/23离线字节校验：

| 备份文件 | 大小(bytes) | 已归档SHA-256 |
|---|---:|---|
| backup/ubuntu/Ubuntu-24.04.vhdx | 85288026112 | 8adbf6ee21a8f714db3108ac5f5bfdd97d2eb39b52a6478ff6a54214ca0a98ca |
| backup/docker-disk/docker_data.vhdx | 128067829760 | 67d1e0c70179d6a6c3200d7420666902a5858b42fd742b0b5c0141336db638b8 |

相对路径基准是上述 legacy-storage-migration-20261023。两文件当前存在且长度匹配；本次不重算超大VHDX、不挂载、不启动、不修改。`logs/docker-after-restart/images.jsonl` 记录三镜像ID；迁移报告没有提供可直接导入的新image tar。VHDX是整盘备份，不能冒充Docker image tar。

完成当前Runner/Ectrans主流程之后，另分支优先准备wlrctl。先取得合法、可核验、可导入的新RISC-V运行材料；明确采用受控开发环境路线，冻结新VM/QEMU/编译器/依赖/串行锁与新预算；随后才做原始失败和已有候选独立构建。不能为了检查材料而自动启动旧Engine/WSL或导入任何镜像。本预盘点本身没有配置、构建或官网后续动作。
