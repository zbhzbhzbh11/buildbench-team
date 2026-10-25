# POSIX源码回传修复与原R1恢复验收

原回传失败来自Windows Python的VMLink.fetch_job。完整raw tar已下载且通过逐项验证后，Path.symlink_to在重建original-source/src/transi/include/ectrans/transi.h时报WinError1314。它是相对POSIX链接，目标../../transi.h；另一项version.h同理。新D目录的最小实测也复现1314。未更改Windows安全设置。

新接口明确选择archive_only。Windows只保存原归档、原回执、严格索引及平铺DSC附件；Linux保留源码树，执行既有交付、累计差异、质量与干净重放检查。保留文件字节、执行权限、目录、相对链接、断链及链接链。危险归档项、重复/越界路径、链接父目录和逃界链接继续拒绝。旧缓存缺失/损坏只读失败，不重建旧证据。Core/Digest默认镜像回传入口保持原行为。

原始旧归档未记录目录项，不能追溯证明R1结束时的空目录和目录模式；新的Linux捕获记录当前目录元数据，并核对旧归档记录的全部文件/模式/链接未变。Agent工作树f33e6f…与DSC解包树53483e…只在既有允许的quilt导出元数据上不同，两者分别绑定，不修改或重打包候选。

实测：Ectrans原R1完整回传，869节点严格核对；Libmceliece2215个链接、2732节点原生捕获/恢复完全一致，无Agent或Case构建。宿主和VM针对性回归覆盖普通/目录/执行文件、断链、链、环、安全../与拒绝用例。完整日志留在D盘证据目录。独立审查的重要项已加入失败测试并修正。

本提交仅冻结恢复入口，尚未运行Ectrans完整构建。后续使用原R1候选53483ef3d2b7b54247581793627ee8bb3bab45fde58cbfdfe81796895fd3a339，DSC b43ed89a…；镜像59301332…、官方run.sh 218dbd8f…、jobs2/内部3600秒不变。外层4200秒，收尾4500秒。独占intent只允许一次，异常保留并停止，不记R2，不调用模型。

Pybigwig审计另见pybigwig-analysis.md。R1修改确实进入真实链接命令，但未修复外部非PIC静态库；R2有明确撤销轨迹，正确收到R1候选与反馈。没有实施Agent建议。

所有证据：D:/竞赛/build-bench/测试结果/runner-posix-return-20261025T105148Z。旧STOP、roundbook、候选、账本及失败全部保留。新增模型费用0，生产Agent/ZIP未改变。未执行bb ready，不声明参赛包就绪。
