# Runner回传修复、Ectrans原R1恢复与Pybigwig审计收尾

## 已完成

Runner修复代码54c7851已普通push，原Agent42b3326、生产ZIP bc95ed41及旧实验保持原样。根因是Windows Python在fetch_job解包阶段重建POSIX链接时触发WinError1314，完整原归档早已回传；不是Agent未交付。

新增显式archive-only API，Windows留归档/回执/严格清单/平铺DSC，Linux保留源码并核验累计差异、质量、干净重放和目录/模式/链接。安全断链、链、环和相对目标保留；越界、危险类型、重复名、链接父路径、源根为链接等拒绝。没有改Windows安全设置。原旧tar缺目录项的历史边界保留，不能追溯证明旧空目录和目录模式。Core/Digest默认入口未变；未来带链接源码的Agent完整多轮流程不因本次恢复自动放行。

宿主224项：221通过、3项原生条件跳过；VM28项：27通过、1项Windows条件跳过。独立审查的重要项经RED/GREEN修复。真实Ectrans869节点及Libmceliece2732节点/2215符号链接原生往返一致。没有为Libmceliece启动Agent或完整构建。

## Ectrans原R1恢复验收

保存候选53483ef3d2b7b54247581793627ee8bb3bab45fde58cbfdfe81796895fd3a339，DSC b43ed89a，未重打包。Agent工作树f33e6f与DSC重放树53483e分别绑定，差异仅既有允许的quilt导出元数据。使用冻结54c7851 Runner、59301332镜像、原官方run.sh218dbd8f、jobs2/内部3600秒/外层4200秒，仅运行一次独立验收，不记R2。

预检0，构建1，未超时。Validator1726秒，宿主验收1775秒。339锁定依赖全通过，环境初始化及ARM64 CMake编译器探测真实运行。CMake生成报错：导入fiat目标引用不存在的/usr/lib/aarch64-linux-gnu/fortran/aarch64-linux-gnu-gfortran-13/fiat。未到正常包源码编译、测试、二进制打包；只有3项源包，DEB0，必需产物检查失败。

该首错与精确官方原始日志同错。静态核全部339个冻结DEB，libfiat-dev的导出路径与实际模块目录不一致，R1只改ectrans自身安装路径，未解决此首错。不能把这写成新Runner故障；安装后完整树和官方原DEB字节仍缺证。细分分析见ectrans-R1-restored-analysis.md。

已有候选绑定的真实失败反馈，可供未来R2使用；本次不启动R2。额外人工DEB分析若以后提供给Agent，须标为人工辅助，不能冒充无人工注入实验。R2还须重新核对授权、预算和完整交付链资格。

## Pybigwig

免费静态21项检查通过。非PIC错误来自外部libBigWig.a(bwValues.o)；pyBigWig.c已使用-fPIC。R1的notext确实进入真实链接命令，但没有把依赖静态对象重编为PIC。锁定开发DEB包含共享库链接，运行库DEB缺实体；原官方日志有同类错误，但缺当时全部DEB哈希和上游编译命令，不能扩大归因。

R2收到精确R1树和完整关键日志后，有明确轨迹主动恢复原rules，最后无净修改。不是Runner输入装错、交付计算丢补丁、预算耗尽或超时。按无净修改规则停止不跑R3成立，不表示所有合法修法不可能。建议增加只读对象归属/依赖内容诊断、已否定假设记录和诚实no_fix；本次未修改Agent。证据逐项见pybigwig-analysis.md。

## 未完成与下一步

本次没有本地通过或官网succeeded，不上传官网、不操作Core/Digest任务。所有旧失败和备份保留；费用新增0，共享账本SHA473863b8保持不变，历史未知预留未动。

RISC-V另立独立任务接续。旧Engine未运行，不启动它；没有可核验的历史镜像tar，官方10例入口硬拒riscv64。优先uhub，wlrctl历史nocheck来源未解释。小程序执行、完整历史Case、同候选官网对照分别记录，不扩大到其他Case或付费Agent。
