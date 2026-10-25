# RISC-V 后续运行材料索引

这是历史受控本地材料索引，不是官方冻结配置，也不启动后续运行。先完成当前 Runner POSIX 回传与 Ectrans 主流程。此次只读本地文件；未连接 SSH/Engine，未启动 Docker/WSL、注册、导入、构建、模型或官网；未改 Git、handoff、进度。

推荐先用 **lp-noble-wlrctl-dce14ac1e8**；**lp-noble-uhub-6d84782cad** 第二。两例真实 target 均为 riscv64。ggml 的完整入口仍有超时阻塞，不优先。davs2 target=aarch64、blis target=x86_64，不计入RISC-V目标。

## 历史镜像与具体构建入口

| Case | 完整镜像ID | profile / 镜像记录 |
|---|---|---|
| lp-noble-wlrctl-dce14ac1e8 | `sha256:d928e3e4aa7a6b30f2ae2804df6f1d244afd4fca3460a109efdc37284ba19e13` | [profile](D:/竞赛/build-bench/测试结果/evident-riscv5-controlled018-longcat-20261020T111326Z/wlrctl-control/profile.json) / [inspect](D:/竞赛/build-bench/测试结果/evident-riscv5-controlled018-longcat-20261020T111326Z/wlrctl-control/image-inspect.json) |
| lp-noble-uhub-6d84782cad | `sha256:724946853810af598d6014a3a31d0da278d3a0d362abe212a71eee72a79b4c3d` | [profile](D:/竞赛/build-bench/测试结果/evident-riscv5-controlled018-longcat-20261020T111326Z/uhub-control/profile.json) / [inspect](D:/竞赛/build-bench/测试结果/evident-riscv5-controlled018-longcat-20261020T111326Z/uhub-control/image-inspect.json) |

已核对每例 profile 与保存的真实 launch.json 镜像ID相同。尚未定位与两完整ID绑定的便携 Docker/OCI image tar；没有查询当前Engine可用性。tag不能代替完整ID。

两例历史构建入口均为 `DEB_BUILD_OPTIONS=parallel=2 dpkg-buildpackage -b -uc -us`。jobs=2；内部timeout=1800秒，外层进程guard=1920秒。2 CPU、4g内存、1024pids、linux/riscv64、network none、pull never、BB_ALLOW_INSTALL=0。源码提取上限300秒，环境探测上限180秒。

- wlrctl：[保存的launch](D:/竞赛/build-bench/测试结果/evident-riscv5-controlled018-longcat-20261020T111326Z/wlrctl-control/original-control/workspace/output/build-01/launch.json)；[旧validate-dsc.py](D:/竞赛/build-bench/测试结果/evident-riscv5-controlled018-longcat-20261020T111326Z/wlrctl-control/validate-dsc.py)。旧参数：`--source-origin original|candidate --dsc <精确DSC> --output <全新原生Linux绝对目录>`。
- uhub：[保存的launch](D:/竞赛/build-bench/测试结果/evident-riscv5-controlled018-longcat-20261020T111326Z/uhub-control/original-baseline-001/workspace/output/build-01/launch.json)；[旧validate-dsc.py](D:/竞赛/build-bench/测试结果/evident-riscv5-controlled018-longcat-20261020T111326Z/uhub-control/validate-dsc.py)。旧参数：`--source-origin original|candidate --dsc <精确DSC> --output <全新原生Linux绝对目录>`。

旧包装器会从 `/home/han/.../validator-host` 导入冻结代码，并调用未显式指定endpoint的 docker。它不是新VM可直接执行的配置。被核旧包装器/worker未见全局 flock/serial 守卫；新Runner必须另立串行锁、运行身份和恢复合同。

## 精确原始与成功候选源包

以下12件文件本次再次重算SHA和大小，均与上次只读盘点及历史冻结记录一致。链接目标均为绝对路径。成功候选是预算内原始交付DSC，未重打包。

| Case / 来源 | 文件绝对路径 | bytes | SHA-256 |
|---|---|---:|---|
| wlrctl / original | [wlrctl_0.2.2-1.dsc](D:/竞赛/build-bench/测试结果/evident-riscv5-current018-longcat-20261020T105447Z/materials/lp-noble-wlrctl-dce14ac1e8/source/input/wlrctl_0.2.2-1.dsc) | 1998 | `565f413e743e4120102293855d34055336bdd47fc31ab2755f3de19a7eeecdfd` |
| wlrctl / original | [wlrctl_0.2.2.orig.tar.gz](D:/竞赛/build-bench/测试结果/evident-riscv5-current018-longcat-20261020T105447Z/materials/lp-noble-wlrctl-dce14ac1e8/source/input/wlrctl_0.2.2.orig.tar.gz) | 26453 | `9d0654e0a3df08162ec893cde95fb0c46a708df22f3df4629c81e0d37ca87901` |
| wlrctl / original | [wlrctl_0.2.2-1.debian.tar.xz](D:/竞赛/build-bench/测试结果/evident-riscv5-current018-longcat-20261020T105447Z/materials/lp-noble-wlrctl-dce14ac1e8/source/input/wlrctl_0.2.2-1.debian.tar.xz) | 2472 | `10dee42aa0925d672d32ce47821e8d5749bdd4aff043935203d983b978b68430` |
| wlrctl / candidate | [wlrctl_0.2.2-1.debian.tar.xz](D:/竞赛/build-bench/测试结果/evident-riscv5-controlled018-longcat-20261020T111326Z/candidates/lp-noble-wlrctl-dce14ac1e8/source/wlrctl_0.2.2-1.debian.tar.xz) | 3144 | `968648a7e860906dd953cfc15e71723fdc36025943893d98dd0fffa37aaf489a` |
| wlrctl / candidate | [wlrctl_0.2.2-1.dsc](D:/竞赛/build-bench/测试结果/evident-riscv5-controlled018-longcat-20261020T111326Z/candidates/lp-noble-wlrctl-dce14ac1e8/source/wlrctl_0.2.2-1.dsc) | 1090 | `3b0e2873bb9a5c59cdb39935fd378cab1bc4682fc9ce054df204f6d7a4b0e71a` |
| wlrctl / candidate | [wlrctl_0.2.2.orig.tar.gz](D:/竞赛/build-bench/测试结果/evident-riscv5-controlled018-longcat-20261020T111326Z/candidates/lp-noble-wlrctl-dce14ac1e8/source/wlrctl_0.2.2.orig.tar.gz) | 26453 | `9d0654e0a3df08162ec893cde95fb0c46a708df22f3df4629c81e0d37ca87901` |
| uhub / original | [uhub_0.4.1-3.2build2.debian.tar.xz](D:/竞赛/build-bench/测试结果/evident-riscv5-controlled018-longcat-20261020T111326Z/materials/lp-noble-uhub-6d84782cad/source/input/uhub_0.4.1-3.2build2.debian.tar.xz) | 6664 | `caf6c4f1bccd6cd8d924dc3d734af3f2e79f1adb1d07cc5462caba038231ac71` |
| uhub / original | [uhub_0.4.1-3.2build2.dsc](D:/竞赛/build-bench/测试结果/evident-riscv5-controlled018-longcat-20261020T111326Z/materials/lp-noble-uhub-6d84782cad/source/input/uhub_0.4.1-3.2build2.dsc) | 1921 | `f091d0c8f0b26c9cda4295274489d425082f268f94449f935181459f29c34f6c` |
| uhub / original | [uhub_0.4.1.orig.tar.xz](D:/竞赛/build-bench/测试结果/evident-riscv5-controlled018-longcat-20261020T111326Z/materials/lp-noble-uhub-6d84782cad/source/input/uhub_0.4.1.orig.tar.xz) | 159152 | `73953785fa3063af8612366404453c6e10d3582ba9a84297d194ef6444fd2703` |
| uhub / candidate | [uhub_0.4.1-3.2build2.debian.tar.xz](D:/竞赛/build-bench/测试结果/evident-riscv5-controlled018-longcat-20261020T111326Z/candidates/lp-noble-uhub-6d84782cad/source/uhub_0.4.1-3.2build2.debian.tar.xz) | 7200 | `bf0635ee335bf47559ee48bff52fe0add8816e80d409b88564aab82d25e0bc73` |
| uhub / candidate | [uhub_0.4.1-3.2build2.dsc](D:/竞赛/build-bench/测试结果/evident-riscv5-controlled018-longcat-20261020T111326Z/candidates/lp-noble-uhub-6d84782cad/source/uhub_0.4.1-3.2build2.dsc) | 1038 | `27c32b23cb83883da219e851c51e06b9063299bf5665005a5ae9545e76c646eb` |
| uhub / candidate | [uhub_0.4.1.orig.tar.xz](D:/竞赛/build-bench/测试结果/evident-riscv5-controlled018-longcat-20261020T111326Z/candidates/lp-noble-uhub-6d84782cad/source/uhub_0.4.1.orig.tar.xz) | 159152 | `73953785fa3063af8612366404453c6e10d3582ba9a84297d194ef6444fd2703` |

工作树digest与交付roundtrip digest不同：quilt打包会新增补丁元数据。精确两种digest、Agent退出、独立build反馈/完整日志、quality SHA均在同名JSON。后续独立构建应使用上述已验证交付DSC，不把历史工作树digest冒充roundtrip。

## 依赖与证据位置

两例历史Ubuntu24.04/riscv64，GCC/G++13.3.0-6ubuntu2~24.04.1、binutils2.42、dpkg1.22.6、Meson1.3.2。原Launchpad noble为GCC13.2，不能视为同一快照。

- wlrctl 安装清单：[D:/竞赛/build-bench/测试结果/evident-riscv5-controlled018-longcat-20261020T111326Z/wlrctl-control/original-control/environment/installed.tsv](D:/竞赛/build-bench/测试结果/evident-riscv5-controlled018-longcat-20261020T111326Z/wlrctl-control/original-control/environment/installed.tsv)，SHA `161ac683078c86464850abbb8c7f9f85b9f0e5cf0600cfd7d510152872c4f47c`；冻结验证代码索引：[validator-host-files.json](D:/竞赛/build-bench/测试结果/evident-riscv5-controlled018-longcat-20261020T111326Z/wlrctl-control/validator-host-files.json)。DSC Build-Depends：debhelper-compat (=13), meson (>=0.61), cmake, pkg-config, ninja-build, libxkbcommon-dev, libwayland-dev, scdoc。
- uhub 安装清单：[D:/竞赛/build-bench/测试结果/evident-riscv5-controlled018-longcat-20261020T111326Z/uhub-control/installed.tsv](D:/竞赛/build-bench/测试结果/evident-riscv5-controlled018-longcat-20261020T111326Z/uhub-control/installed.tsv)，SHA `84ac6abf40b3206277ade2f1858a525b1238adb7703d0974360ad24a515709a4`；冻结验证代码索引：[validator-host-files.json](D:/竞赛/build-bench/测试结果/evident-riscv5-controlled018-longcat-20261020T111326Z/uhub-control/validator-host-files.json)。DSC Build-Depends：debhelper (>=10), cmake (>=2.8.3), fakeroot, libsqlite3-dev, libssl-dev。

这些清单是历史安装观察，不是官方dependency-lock，也不证明完整离线.deb归档。uhub保留SSL/SQLite为ON；它的744项额外单测不等于包dh_auto_test自动执行。wlrctl旧包测试日志有nocheck省略，CLI/loader/256字节语义为额外检查。完整质量限制见[材料预盘点](D:/竞赛/build-bench/测试结果/runner-posix-return-20261025T105148Z/reports/riscv-material-preaudit.md)。

## 旧Engine连接记录与归档范围

只读10/23保存记录：Windows context=`desktop-linux`，endpoint=`npipe:////./pipe/dockerDesktopLinuxEngine`，SkipTLSVerify=false；旧Engine ID=`c4ec135a-50fe-4178-bdf5-860aea88cf17`，Docker Desktop server29.9.2，x86_64，DockerRootDir=/var/lib/docker。这是旧宿主记录，不是新VM身份或实时连通检查。

- [context原记录](D:/竞赛/build-bench/environment/legacy-storage-migration-20261023/logs/docker-after-restart/context.json) / [info原记录](D:/竞赛/build-bench/environment/legacy-storage-migration-20261023/logs/docker-after-restart/info.json) / [旧WSL集成回执](D:/竞赛/build-bench/environment/legacy-storage-migration-20261023/receipts/ubuntu-docker-integration-after-move.json)。旧WSL名Ubuntu-24.04、用户han；被核运行记录没有明确冻结WSL socket或DOCKER_HOST，故不推造。
- [镜像身份快照](D:/竞赛/build-bench/environment/legacy-storage-migration-20261023/logs/docker-after-restart/images.jsonl)。旧Docker数据盘记录路径：`D:/竞赛/build-bench/environment/legacy-storage-migration-20261023/active/docker/DockerDesktopWSL/disk/docker_data.vhdx`。
- [整盘备份SHA/大小记录](D:/竞赛/build-bench/environment/legacy-storage-migration-20261023/backup-validation.json)。VHDX不是Docker image tar，本次未挂载、启动或重算超大备份。

归档搜索覆盖 D:/竞赛/build-bench 下的 测试结果、environment、备份、数据集、tmp；按 *.tar、*.tar.gz、*.tar.xz、*.tar.zst 及 image/runtime/riscv 名称盘点，并在已有JSON/JSONL/MD校验记录中搜索两完整镜像ID。结论是“未定位与两ID绑定的便携镜像tar”。没有检查/启动VHDX内部文件系统；不把此结论扩大为“备份盘内一定没有镜像”。

## 不能直接作为官方冻结的字段

Case来源、镜像ID、依赖版本/清单、构建argv/jobs/timeouts/资源、旧Engine连接信息、旧QEMU观测，全部是历史受控本地材料。两例原provenance均official_case=false、official_validator_executed=false，候选official_status=not_submitted。没有对应官方BuildBench buildconfig、dependency-lock或官方验收回执。QEMU精确版本/解释器SHA/CPU型号未知。

当前主流程结束后另起分支；取得合法可导入并可核验的RISC-V运行介质，冻结新VM Engine/QEMU/编译器/依赖/串行锁与预算，然后再运行原始负例和已有候选独立构建。此次索引没有执行或授权这些动作。


## 附录：官方入口架构边界与wlrctl测试复核

本附录更新前文的初筛顺序：**目前优先评估 uhub**。wlrctl材料齐，但正常测试入口的环境保留情况尚有下述缺口，不能仅据已保存的成功包称测试合同已验证。这里只读脚本/归档成员，没有运行容器、VM命令、构建或官网。

**官方包不能直接推定支持RISC-V目标。** 10例入口 [run.sh:47](D:/竞赛/build-bench/数据集/buildbench-local-development-v1/run.sh:47) 要求Case存在于固定cases；[:85-88](D:/竞赛/build-bench/数据集/buildbench-local-development-v1/run.sh:85) 只接受x86_64/amd64、aarch64/arm64，riscv64会明确exit2；[:91](D:/竞赛/build-bench/数据集/buildbench-local-development-v1/run.sh:91) 固定运行linux/arm64，[:114](D:/竞赛/build-bench/数据集/buildbench-local-development-v1/run.sh:114) 使用isolated-chroot。单例 [run.sh:23-37](D:/竞赛/build-bench/数据集/buildbench-local-rcran-v1/buildbench-local-rcran-v1/run.sh:23) 也固定ARM64 runtime；其[manifest](D:/竞赛/build-bench/数据集/buildbench-local-rcran-v1/buildbench-local-rcran-v1/case/manifest.json) 为aarch64及arm64依赖，没有wlrctl/uhub的RISC-V冻结材料。单例没有同10例的target白名单，不能把“没有在shell拒绝”当成支持。

离线读取两image tar的OCI配置并核验配置blob自身SHA：10例index为`sha256:593013328b8b8bfb1a399da4b1b0b68ad979fd289fe3373575cc578e06c9b641`，config blob为`13866346c05a487e9874a89134cb93bd5e2f976ce153d7547ccba03632234c86`；单例index为`sha256:5d7c27e0ee1e62d90d88e5170f3fa6e6448ad295ef3b87c9f23a15f6393e2967`，config blob为`141e97abd9ad6ced33a2cf1a8dae028a40bd661c8decd48a72b81b50881c4805`。两者均`architecture=arm64`、`os=linux`、入口`python3 /opt/docker-validator/bin/build-case`。这些index/image身份与config blob身份分列，不能混作一种digest。

还只读了10例tar中源码层`blobs/sha256/a37ee6093cd23b362c96cdd971b659447f61c35fb506e099bc207878089e7197`：`opt/docker-validator/src/build_case/manifest.py:465-467`把architecture当非空字符串；`preflight.py:16-23`认识riscv64别名，`:276-308`核对依赖锁目标与包架构；`runner.py:118-125`把manifest架构、buildconfig和jobs传给OBS `/usr/bin/build --arch ... --dist ... --jobs ...`。**通用解析/参数透传不证明后端具备RISC-V chroot、依赖、模拟器或完整成功能力**。现有官方Case和ARM64 runtime不能直接替换历史受控RISC-V镜像，也不应修改官方manifest/config去冒充对应Case。

**wlrctl nocheck确实出现在成功构建中。** [候选独立完整日志:93](D:/竞赛/build-bench/测试结果/evident-riscv5-controlled018-longcat-20261020T111326Z/candidates/lp-noble-wlrctl-dce14ac1e8/independent-final-build.log:93) 明确说dh_auto_test因`DEB_BUILD_OPTIONS=nocheck`被省略。原树baseline的[launch.json:47](D:/竞赛/build-bench/测试结果/evident-riscv5-controlled018-longcat-20261020T111326Z/wlrctl-control/original-control/workspace/output/build-01/launch.json:47)脚本只赋值`DEB_BUILD_OPTIONS=parallel=2`；其`:19-42`列出的显式容器env没有nocheck，旧冻结[validator.py:43](D:/竞赛/build-bench/tmp/evident-riscv5-controlled-host/tools/evident_eval/validator.py:43)也仅parallel2。当前D归档没有足够完整的候选最终进程env、旧镜像Config.Env及dpkg默认配置来解释nocheck进入点，不能凭profile排除继承配置。

原始和候选Debian附件内`debian/rules`逐字节相同，SHA均`097dba6c647906e9c417df06cf7fbe6a7cb92c86d817954d3c52e38076a1936e`；已有D上[原始rules:4-11](D:/竞赛/build-bench/测试结果/evident-riscv5-current018-longcat-20261020T105447Z/preflight-extraction/lp-noble-wlrctl-dce14ac1e8/debian/rules:4)没有设置nocheck，只运行dh/meson。原/候选patch差异仅keyboard.c的signed-char修复及quilt元数据，不是Agent新增测试跳过。原始上游[meson.build](D:/竞赛/build-bench/测试结果/evident-riscv5-current018-longcat-20261020T105447Z/preflight-extraction/lp-noble-wlrctl-dce14ac1e8/meson.build)和[protocol/meson.build](D:/竞赛/build-bench/测试结果/evident-riscv5-current018-longcat-20261020T105447Z/preflight-extraction/lp-noble-wlrctl-dce14ac1e8/protocol/meson.build)都没有注册test；因此该包自身没有可证明的Meson注册测试覆盖。历史Launchpad源架构[成功日志:1467](D:/竞赛/build-bench/测试结果/evident-riscv5-current018-longcat-20261020T105447Z/materials/lp-noble-wlrctl-dce14ac1e8/logs/source-success.log:1467)却正常调用dh_auto_test，不能用“无注册测试”解释本地nocheck的来源。

为区分日志含义，只读D上同安装版本[libdebhelper-perl_13.14.1ubuntu5_all.deb](D:/竞赛/build-bench/数据集/buildbench-local-development-v1/cases/launchpad-noble-amd64-arm64-ectrans-50e45e72102d/dependencies/ubuntu-noble-all/libdebhelper-perl_13.14.1ubuntu5_all.deb)，未安装或执行。其`usr/share/perl5/Debian/Debhelper/SequencerUtil.pm:303-307,317-323`仅在`get_buildoption(flag)`为真时打印command-omitted；`Dh_Lib.pm:2677-2695`直接读DEB_BUILD_OPTIONS。同版本`debhelper`包内`usr/bin/dh:753-754,863-869`还会把激活的nocheck profile提升到build option。故这条消息不能当作“无tests时的普通提示”；具体根因仍未证明，不推定由Agent主动设置。

uhub的[独立日志:465](D:/竞赛/build-bench/测试结果/evident-riscv5-controlled018-longcat-20261020T111326Z/candidates/lp-noble-uhub-6d84782cad/independent-final-build.log:465)实际调用dh_auto_test，另有[原744项单测回执](D:/竞赛/build-bench/测试结果/evident-riscv5-controlled018-longcat-20261020T111326Z/uhub-quality/autotest/receipt.json)全通过。其原CMake仍没有注册CTest；744项是额外手工执行，不冒充包自动测试。新运行应优先uhub并重新冻结/记录完整env及测试入口；wlrctl可保留为无注册测试、以CLI/字节语义补充检查的候选，但不能沿用未解释的nocheck状态宣称正常测试保留。
