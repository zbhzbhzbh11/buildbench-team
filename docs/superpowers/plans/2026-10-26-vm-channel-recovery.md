# 原 VM 公共执行通道恢复

从 fetch 后的 main 26b5725 建立独立 feature/vm-channel-recovery 工作区，再仅 fast-forward 集成已提交 776da80。原 64ffd0a、776da80 和十例 bff371b/6e02d18 目录不改代码。用户禁止新 Agent，本任务不委派。

事实：宿主12:03重启，VM策略 Shutdown/Nothing，原 VM Off。用户明确批准后仅启动一次；当前172.18.175.235，SSH指纹、DMI/Engine/镜像/脚本/依赖/输入已认证，服务正常。原Rust无receipt、日志在998秒依赖阶段结束，当前新boot、进程/容器0，旧host/guest声明均残留。现有终态恢复接口明确拒绝无回执；不制造退出码或源码失败。

最小补充：独立、默认只读的 reboot-interruption 恢复入口。原请求、源批次/配置/代码、同候选、已完成原生准备回执中的旧boot、原guest claim、现有日志及新恢复代码全部冻结。Guest在旧kernel锁内核对新boot、进程/容器空、原pid不存活、无终态回执和原冻结环境，再保存旧声明与中断审计，原子收束guest占用。Host只通过新typed可信探测核对相同审计与当前空闲后追加completed记录，退出码None，并释放自己的同一活动声明。原终态接口及paid/Agent行为不改。

步骤：先用隔离fixture复现原接口拒绝，再实现guest/host最小方法及只恢复CLI；测试错误身份/版本/boot、仍运行、连接失败、重复恢复、guest提交后host中断。受保护免费回归通过、进度串行追加、提交普通push后才执行真实恢复。新guest helper放独立目录，不覆盖旧worker或冻结脚本。旧64记录原样保留，新恢复报告单列基础设施中断，实际build退出码未知。

验收：同一原task现存全部日志取回；host/guest声明原文保留，真实boot中断证据与新鲜空闲探测绑定，host/guest占用正常释放；重复恢复不追加第二个任务或completed记录，不启动Agent/模型/构建。无需为得到整数退出码重建原包。十例STOP保留；RustR1、EctransR2、Libmceliece准备分别接续。native三例旧boot资格单列，Libunwind/官网不扩展。当前十例14:00过期的费率由十例所有者另行新冻结。
