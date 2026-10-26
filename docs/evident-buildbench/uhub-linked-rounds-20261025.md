# uhub 精确镜像恢复、完整验收与链接多轮收尾

## 已完成

本轮恢复了历史精确镜像，并在独立 VM 各执行一次 uhub 原包和原样历史候选。原包复现源码首错，候选完整构建、正常 recipe 和必需产物检查通过。新增的是受控 RISC-V 开发构建路线，不是官网环境等价或本轮 Agent 修复成绩。

| 验收项 | 实际结果 |
|---|---|
| 本机 RISC-V 执行 | 复用上一轮程序层证据；本轮进一步完成真实 uhub 包构建。 |
| uhub 历史结果 | 原包退出2，55.99秒；候选退出0，100.52秒，产生主包及调试包。 |
| 同候选官网对照 | 缺证。本轮无官网请求，不能称官网 succeeded。 |
| 独立构建 Runner | 实际接入并验收。新候选须经宿主冻结 manifest；普通自动 Agent 三轮尚未全部接通。 |
| 符号链接多轮 | Windows guarded 261项：257通过、4条件跳过；Linux 24项：22通过、2个Windows条件跳过。R1→绑定反馈→R2准备→再次交付通过离线集成。 |

## 精确镜像与旧环境恢复

镜像完整 ID 为 `sha256:724946853810af598d6014a3a31d0da278d3a0d362abe212a71eee72a79b4c3d`，linux/riscv64。经已授权的旧 Engine c4ec135a 受控启动，核实0活动、104停止容器后只导出一次。归档375015424字节，SHA256为 `2c3ebf0f1a8358e737ea14d1c53fe4f71934df6ead66b7cc5e80646b4ba1167a`，保存在本证据目录 inputs/uhub-724946853810.tar。

OCI index、manifest、config、5层的大小/摘要及解压 diffID全部核验。镜像ID是manifest摘要，config是64b3fe8d…，二者不是同一对象。首次误按config摘要判断失败的记录保留，没有重新导出。VM导入后Id/Descriptor、平台、5层和228项已装包清单均匹配。包清单SHA84ac6abf…；镜像默认apt准备命令未执行，实际命令显式覆盖。

旧Desktop正常停止；Ubuntu集成代理退出后自然停止。最终3个旧WSL发行版均Stopped、Desktop/backend进程为0；无全局shutdown、无Windows重启、无prune。旧共享binfmt导出前后逐字相同。VM仍为b301e837…、Engine a753db3b…，SSH指纹固定HY+AWSHZ…；ARM/RISC-V handler及QEMU二进制SHA保持原样。当前无活动构建、容器或RISC-V进程。

## uhub 输入、命令与真实结果

Case精确ID为 `lp-noble-uhub-6d84782cad`，uhub 0.4.1-3.2build2。原DSC f091d0c8…、解包树cc19f38b…；候选DSC 27c32b23…、交付往返树3c89fc26…，不是历史Agent工作树d63be42e…。两组完整DSC及附件、7个后端文件、配置和228项依赖均绑定SHA，未重打包或修改候选。

VM/控制器为x86_64，构建工具容器和目标为riscv64。固定Ubuntu QEMU8.2.2、CPU rv64、jobs2、内部1800秒、外层1920秒、network none、2CPU/4GiB/1024pids。使用历史 `DEB_BUILD_OPTIONS=parallel=2 dpkg-buildpackage -b -uc -us`，无新增nocheck、notest或功能关闭。完整launch、命令记录、退出码、阶段文件、日志和源码树归档均保留；命令记录提供准备与构建各调用耗时，build_seconds和backend_elapsed分别记录，不把两者混用。

原包log377行首错为 `src/core/commands.c:395:86: error: expected ')' before 'CPUINFO'`，与精确Case历史错误一致。真实构建退出2；旧清理解析不识别Docker小写“no such object”，使原始wrapper终态成为environment_error。已仅修复本次自有容器缺席识别；通过原日志、源码归档、claim、命令和当前无容器状态生成独立reconciliation：build_failed、exit2、新构建0。原始错误receipt和失败记录未覆盖，原包没有重跑。

候选退出0，Builder99.985秒、含本轮收尾的build_seconds100.520秒。产物：uhub_0.4.1-3.2build2_riscv64.deb（130442字节，db1b2d16…）和uhub-dbgsym_0.4.1-3.2build2_riscv64.ddeb（501366字节，7847730f…）。.changes的Source/Version/Architecture、声明和校验和全部匹配。各包11个ELF，均ELF64 little-endian e_machine243；主包2个程序和9个插件齐全。

log465行到达dh_auto_test，461行已编译test程序；原recipe没有注册CTest用例，因此不能把这次正常recipe阶段写成744项测试通过。原有BUILD_TESTING=OFF保持原样；本轮未添加或删改。历史额外744/744手工测试单独保留，本次未重跑，不作为无限送验门槛。

## Runner改动、回归与适用范围

独立 `vm_riscv_uhub` 入口绑定镜像、源包、树类型/字节/权限/链接、CPU、资源、时限、串行锁和每角色一次claim，执行正常后端并严格检查主包、调试包和ELF。原包用362bda69版，候选/收尾核验用11eba020版，最终模块为5b04b9ed…：只新增宿主冻结候选manifest准入及provenance，AST证明锁内执行逻辑相同。最终代码在VM重新只读核验两套真实输入，未重复构建。具体版本映射见JSON及两份AST证明。

POSIX模式显式opt-in为source_return_mode=posix_archive_v1；Windows只保存归档、清单、平铺源包及元数据，完整树留Linux。新启动任务以一次性claim授权快照；旧saved缓存仍只读。离线集成驱动真实Experiment.finalize、validate_case、VMBridge回执消费、完整反馈bundle、guest prepare_round和R2交付，仅外部Agent/构建/传输由受控夹具替代。Linux真实执行归档捕获/还原，保留相对链接、断链、链、目录和权限；越界路径、错误类型/模式/身份/反馈均有拒绝用例。没有模型调用。

普通自动三轮的最终选包及POSIX Agent恢复仍明确早拒绝；不能直接把普通Experiment.run作为已资格化的POSIX自动三轮入口。离线R1→R2通过不等于真实Agent完整三轮已执行。Core/Digest默认配置未变，未重建或操作官网。现有Ectrans真实R1原归档用加强后的准入再次检查通过，未重跑其构建。

统一回归发现Windows空锁文件在持锁前初始化可能E13。最小修复移至取得OS锁后；锁域、重入、超时与预算策略不变。受控空文件byte0已锁状态旧代码10/10失败，新4项和原预算测试通过；原8线程CRT微时序未确定性重放，160轮未复现负结果亦保留。独立审查无剩余must-fix。真实账本未改。

运行入口为Linux侧 python3 -m tools.evident_eval.vm_riscv_uhub <冻结config> <冻结source_manifest> <original|candidate> <全新output>；操作者先完成身份/资源/空闲门禁。原会话两项claim已使用，不得为重跑而删除claim。适用范围仅此精确uhub材料和新冻结候选，不能配置即默认放行其他RISC-V Case。回退时在新任务中停用本轮独立入口及POSIX opt-in，继续固定原54c7851路线；保留全部镜像、归档和claim。本轮未改binfmt或系统安全设置，无需全局重注册、清理镜像或删除数据。

## 未完成

这是RISC-V开发测试环境：精确恢复了历史镜像和材料，但历史CPU没有冻结、新CPU是rv64；并非官方10例RISC-V Validator材料。缺官方完整配置及同候选官网回执，不将本结论推广到wlrctl、ggml、其他10例或原24例。官网规则本轮未重新核实，只使用已保存材料/历史记录。缺官网对照本身不无限阻止本地试修。

Ectrans未来R2必须从53483ef3…交付DSC往返树和对应完整fiat失败反馈开始。引用清单78项核验已保存；通用R1→R2接线现在已通过，但实际旧R1恢复终态尚须进入一个新的冻结round book，不能改旧book/STOP或直接next_round。Pybigwig原轨迹与结论保留，无新实验。Core/Digest官网任务不属本任务，未操作。

## 下一步

Ectrans需完成新book的真实R1导入、选择受支持的逐轮有界入口，并重新核对授权、模型身份、真实余额和共享预留。uhub已具备独立完整构建基础；付费试修前仍需将普通Agent调度、验证过的归档交付与uhub构建反馈绑定为新实验，并补齐或明确避开尚不支持的自动选包/恢复路径。冻结新Runner和新候选manifest后才能开测；本轮不自动开始。

本轮项目模型请求0、新费用0。Agent42b3326和生产ZIP bc95ed41不变；共享账本473863b8、未知预留、9项受保护实验数据不变。agent.md由其他工作更新为fe19b62/9ed72814，已读取并保留新快照，本轮不重算历史成绩。所有新大文件/缓存/输出在D或D盘VHDX，迁移备份保留。

代码普通提交/push及新Runner SHA以receipts/publication.json和handoff本轮命名空间为准；不把文档提交后的SHA倒写成前面两次构建实际运行版本。
