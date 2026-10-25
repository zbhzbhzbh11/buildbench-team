# 当前验证链实际重放v24（进行中）

本轮已从历史整理进入真实构建；尚未结束，不宣称5例或24例已校准。当前冻结见[9份候选](replay-candidates-v24.json)，执行脚本见[快照](replay-v24-scripts/README.md)，外部完整证据目录为`/mnt/d/竞赛/build-bench/测试结果/evident-replay-v24-20261017T042942Z`。

sedlex的013候选（DSCc2c5a80f…）完成最终源包→Linux干净解包→238项锁定DEB→实际固定Runner/OBS→包构建/测试，769.6秒自然失败于dune runtest：jane_street_headers.cma is not a bytecode object file，与其官网首错相同。没有修改候选或升级依赖。初版替代Noble模板要求闭包不存在的fakeroot，启动失败保留；仅去掉借用模板这项额外要求后才进入构建。此结论只支持该候选及对象ABI机制，不放行整个Case；该Case没有合适官网通过正例。

v2ray的012官网通过候选首次重放未进入编译，legacy debootstrap在ldconfig后留下不完整根，apt-cache/dpkg-buildpackage缺失，正确计environment_error，不算双方失败或原问题已解决。源和304项锁包未改，另冻OBS支持的direct dsc实验初始化路径，等待实际重放。官网锁包是Go1.17.3与qtls-go1-17，不是旧本地滚动APT的Go1.18组合；尚需真实安装及完整构建证明修正效果。

sedlex的012候选、eegdev的LongCat负例正在构建。eegdev离线工具已追到锁定Ubuntu dpkg1.22.5生成-fno-cf-protection，锁定GCC13.2拒绝该参数；旧本地dpkg1.22.6ubuntu6.6实际生成-fcf-protection=none。历史官网正例已有参数strip，已冻结为正例回归，尚未执行；不修改任何历史候选。

esbuild的Go1.18.2最小GC探针在native与默认QEMU8.2.2均通过；单独地址观测程序在QEMU内部SIGSEGV，与官网lfstack首错不同。官方CPU/仿真条件仍未知，不能把探针结果当完整Case结论。QEMU诊断包仅按本机APT索引SHA核验并解包，没有安装进Case或更改全局binfmt。pyfftw旧日志显示到14396/14399秒仍有测试进展；本地旧套件1337项完成。新完整构建尚未启动，统一正常2CPU/8GiB、两并发上限；每次一小时诊断guard不等于官网4小时超时，没有sleep/限速制造结果。

发现实验队列忽略Future异常。离线失败测试3项中2项捕获缺陷，最小修复为读取每个Future结果；3项GREEN，独立任务先提交、异常仍传播。没有改正式Agent、Provider或原严格构建门禁。相关生产组件未变，沿用已验证130项宿主测试；新队列单独测试，不用微型构建代替Case结果。

统计：7份历史本过官失候选目前1份完成真实构建并同根因正确拦截，6份仍待完成或等待环境路径修正。v2ray未解除，正例回归未完成。当前完整覆盖1个Case、1份候选、1个官网观测；探针和环境启动失败不计入。v23的58条/55候选/21Case及50/58保持原样。

费用账2399条记录、累计42.86559960元、预留0、余额57.13440040元，上限100元。本轮无个人或官方模型调用、官网上传、Hosted Smoke或参赛确认。严格环境仍原官方3+本地6；21份buildconfig与两份manifest仍缺，所有锁定DEB已齐。后续继续剩余实际重放、相关正例及逐例handoff，不等待精确材料或官网502。
