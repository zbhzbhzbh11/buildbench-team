# 独立VM RISC-V路线收尾

## 三项独立结论

| 结论 | 本轮实际结果 |
|---|---|
| 本机RISC-V程序执行路线可用 | 通过有限验证：真实编译、链接、动态加载、共享库、TLS、浮点、线程、fork/exec均通过。 |
| 选定Case历史结果可复现 | 未验证。没有在新VM启动uhub原包或候选完整构建；精确历史镜像不可用。 |
| 同候选官网结果已对照 | 缺证。历史候选未提交官网，不能用本地历史通过代替官网succeeded。 |

只完成程序层，不能宣布RISC-V完整构建或官网环境对齐。没有伪造Case Runner配置，没有新的Agent、模型或官网请求。

## 环境及实际执行证据

沿用Ubuntu x86_64 VM b301e837-8728-4be3-9da0-4c937104889c，Docker Engine a753db3b-e459-4c71-83da-b10b1b552e16，SSH指纹HY+AWSHZBDk31pvPiI/jsNE9Q2Siyqrd+Uw/+C7m75I。系统盘仍为environment/official-validator-vm-20261023/disks/ubuntu-system.vhdx，位于D盘，内存/磁盘/串行门禁均通过。未重启Windows或VM，未操作旧WSL/Desktop生命周期或备份。

三个架构分开：VM宿主x86_64；本轮控制器和交叉GCC也是x86_64；生成的程序、共享库和动态加载器是riscv64 ELF e_machine243。现有Validator镜像59301332是ARM64，官方10例run.sh明确拒绝riscv64；本轮没有把它当作RISC-V Validator。历史uhub工具容器需要独立的riscv64镜像，不等同于本次交叉编译探针。

复用已有Ubuntu qemu-user-static 1:8.2.2+ds-0ubuntu1.18，qemu-riscv64-static SHA be89e201dc6112ef101617ab575c95119ad123f80ca2b51b6c36ef218ac9df65，程序与binfmt配置MD5匹配安装包记录。仅文档/man缺失，未发现该二进制校验差异。可信Ubuntu仓库认证下载22个精确版本交叉包，逐包SHA匹配APT元数据；实际安装无升级、无删除，原包版本、QEMU和ARM handler保持不变。GCC13.3.0、binutils2.42、cross libc2.39版本与包清单均保存。

探针固定CPU rv64、-march=rv64gc、-mabi=lp64d、jobs1；编译/检查每命令60秒，执行30秒，均不重试。HWCAP=4397（ACDFIM），ELF记录rv64i/m/a/f/d/c及zicsr/zifencei/zmmul。HWCAP不是全部ISA扩展枚举，未启用V或额外扩展。线程探针观察clone3返回ENOSYS，glibc正常回退后线程仍通过；未隐藏该差异或关闭测试。

首次显式QEMU基础层通过后，按已安装Ubuntu配置精确SHA b003cd57仅增加qemu-riscv64，解释器/usr/libexec/qemu-binfmt/riscv64-binfmt-P，flags OPF。ARM handler逐字不变，没有注册native-x86。之后复用首次编译的probe和libprobe.so，只执行一次fork/exec，父子/proc/pid/exe均实测为qemu-riscv64-static，未重复编译。完整stdout/stderr、系统调用跟踪、PID/start token、ELF属性和SHA保存在native-evidence。

回退：只向/proc/sys/fs/binfmt_misc/qemu-riscv64写入-1，保留ARM及其他handler；不整体清空注册。当前注册的重启持续性未资格化，VM重启后须重新只读盘点，不自动批量注册。

14项离线测试通过。独立审查发现的static程序路径、PID半写、异常子进程清理和过宽binfmt检查均有RED/GREEN证据。ARM593容器最小运行回归输出aarch64，最终无活动容器和RISC-V进程。Core/Digest冻结配置、Agent18成员/ZIP及Ectrans原R1归档准入再次核验未变。本次未完整重建Core/Digest/Ectrans，不能扩张回归结论。

安装器只执行了一次成功路径，已退休并有独占输出阻止重跑；其apt超时对子孙进程控制未资格化，不作为通用Runner安装器发布。未来若再需安装，须先建立进程组及锁保持方案，不复用这份一次性记录脚本。

## 材料、选择及阻塞

历史材料12件wlrctl/uhub原包与候选DSC/附件再次核SHA通过；合计21件源包/日志身份预审。完整源码树的文件类型、链接、权限尚未在新VM解包核验，不能以归档字节代替这层证据。全部候选保持原样。

| 精确Case ID | 实际目标 | 可用范围及缺口 |
|---|---|---|
| lp-noble-uhub-6d84782cad | riscv64 | 优先完整验收。旧原包63.472秒在CPUINFO处编译失败，历史候选有本地成功；新VM均未跑。缺镜像724946853810af598d6014a3a31d0da278d3a0d362abe212a71eee72a79b4c3d的可用归档。 |
| lp-noble-wlrctl-dce14ac1e8 | riscv64 | 源包/候选材料可核。缺镜像d928e3e4…；历史成功日志有nocheck，来源未解释，不能据其放行正常测试路径。 |
| lp-resolute-ggml-4c144b6f6b | riscv64 | 历史完整构建仍有超时阻塞，不优先，不扩大构建。 |
| lp-noble-davs2-8fcc395af2 | aarch64 | 不是RISC-V目标，不作为RISC-V验收。 |
| lp-noble-blis-a1eb50121a | x86_64 | 同上，不作为RISC-V验收。 |

历史环境provenance为official_case=false、official_validator_executed=false、official_environment=false，Ubuntu24.04/GCC13.3；没有官方BuildBench buildconfig、dependency-lock或同候选官网终态。不能称官方精确材料。

已查D盘测试结果、environment、备份、数据集、tmp及历史索引，未定位与两镜像完整ID绑定的便携tar；当前VM仅有593 ARM镜像。旧Docker进程和Engine管道不存在，没有启动旧Engine来取镜像，也没有挂载或删备份VHDX。VHDX备份不是可直接docker load的镜像归档。

因此停止完整Case与Runner接入。没有用其他镜像、当前APT依赖或ARM64 Validator悄悄替换历史路线；没有构造一个看似能跑的Case配置。独立工具只是程序层探针。

## 下一步边界

恢复可核SHA的历史镜像归档，或另行明确冻结不同开发环境条件后，方可在新VM验证完整路线。选定uhub时先核源码类型/链接/构建权限与全套环境，再串行各跑一次原包及原样历史候选；沿历史jobs2、内部1800秒、外层1920秒，D最低20GiB/来宾15GiB，保持SSL/SQLite及正常配方测试。失败先诊断，有新证据才复验。

目前没有任何RISC-V Case可据本轮直接进入付费三轮。uhub只是下一批首选，缺镜像及完整构建证据；wlrctl还缺nocheck解释，ggml另有超时。全程没有调用官网，所有“官方”判断仅基于本地保存材料及历史记录，不声称核实最新官网要求。

新增模型费用0；共享账本SHA473863b8和历史未知预留未变。没有新成绩、没有官网succeeded，不启动付费修复或其他Case。
