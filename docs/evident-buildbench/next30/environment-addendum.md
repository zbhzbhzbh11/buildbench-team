# 环境追加验收

旧环境RUN及handoff不覆盖、不改写。当前追加范围见`handoff-v2.json`，证据位于`evident-next30-20261016T091107Z`。

core现在允许locked-local定向Agent运行。10例补充包只把原manifest的timeout从3600覆盖为14400；恢复该值并按原格式序列化后，SHA严格匹配官网`0b30a5eac8c0005460e206bc3c444bd9c3e97e898df6ac921784429ae92d21f3`。实际入口先核原字节，再显式派生四小时执行manifest，不接受任意配置替代。

使用215个已验证DEB、当前effective runtime及原始DSC执行579秒。依赖预检通过，真实编译/测试/打包到达符号检查，`dh_makeshlibs`失败；与原日志消失的12个符号集合完全一致。这是环境复现通过、原树构建失败，不是修复通过。旧LongCat关闭符号检查的候选仍被审查拒绝。资源与官方未知项继续保留。官方24例现在放行2例，另22例阻塞。

digest的361项依赖内容没有改动。按arch、filename恢复顺序后，lock字节严格匹配当前官网`ab225254029b7b4884681442dd3cb30304516ca90d17df1a6196389314e272c4`。buildconfig仍不匹配；不使用旧runtime或依赖齐全结果代替该检查。

RISC-V三种发行版rootfs均从Ubuntu官方版本化发布取得，签名和SHA验证后实际执行：Jammy22.04.5、Noble24.04.5、Resolute26.04.1。Noble原生GCC已编译并运行微型程序，且微型DSC已走实际宿主解包、冻结镜像构建、DEB身份核验和目标执行。wlrctl原树在补齐CMake后复现`keyboard.c:93`同一`-Werror=type-limits`失败。首次缺CMake的回执保留，不算源码失败。

本地Noble镜像的三次物化逐项验证InRelease签名、索引未压缩SHA、139个新增DEB的SHA及最终226个已安装包闭包。rootfs、各层image ID、引导脚本及依赖记录可追溯。不过生产入口尚未强制这些本地profile，通用构建回执仍标exploratory；未据此放行RISC-V模型修复，也未宣称六例环境完成。其余五例继续准备。

Agent0.2.2离线增加明确三架构命名合同，执行平台与观测ABI分开；riscv/riscv32不自动提升为riscv64。真实新增ID含`x86_64`下划线，已修正入口，同时继续拒绝路径分隔符。65项Agent回归通过。

新增固定30例读取器校验冻结文件、两个数据集ZIP、Case身份、源输入摘要和原日志，保持24/6与12/12/6及原顺序。已用真实30例读取通过，防止六例误读官方24例ZIP。84项宿主回归通过。Runner接线及共享正式验证器路径仍未完成；当前分支不存在`tools/formal_case_validation.py`，没有宣称其已支持RISC-V。

正在进行的libunwind单例试跑冻结为旧0.2.1提交包、宿主2588cc5，不与后续0.2.2混成一轮。没有启动完整30例或新官网24例验证。
