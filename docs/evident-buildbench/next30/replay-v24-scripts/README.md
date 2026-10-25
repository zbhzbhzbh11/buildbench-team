# 本轮执行脚本快照

这些是本机冻结实验的执行脚本，不是正式Agent或通用SDK入口。读取仓库外tmp/replay-v24-run.txt及已保存的selection-freeze，实际调用固定镜像中的build-case。原严格校验路径没有增加fallback。运行前应先核对现存输出目录，不能覆盖或重跑有效候选。

obs-v2用于Noble借用配置，去掉不在闭包中的模板fakeroot要求；obs-v3对legacy分发行版显式采用OBS支持的direct dsc初始化，保留原版合同和已校验DEB。这些都标实验环境，不是官网精确配置。当前执行来源基线cd07c73，逐次脚本SHA在freeze.json；早期可变工作文件的SHA对应外部immutable-script-bindings.json。

队列异常回归：使用EVIDENT_REPLAY_LAUNCHER指向本目录launcher-v2.py，再以Python运行test-launcher.py。测试使用已冻结元数据和假的Future，不执行任何构建或模型。原launcher未读取Future结果，离线3项测试中2项RED；最小修复后3项GREEN。真实后续重放使用修复后的队列。原始RED、GREEN和旧launcher位于外部证据目录。

obs-v4仅修正Kinetic借用模板的额外libapparmor1预装要求；锁定闭包、apt依赖和候选均不要求该包。Focal/Kinetic冻结说明改为追加，保留direct dsc记录。4项离线配置测试3项RED、修复后4项GREEN；初次测试夹具缩进错误单独保留，不算有效RED。Noble/Jammy实际配置不变，不重复有效正例。Kinetic完整重放仍在跑，尚未宣称Case验证成功。

v26补充：两份Kinetic候选已实际完成构建尝试，均在Wasm模块代理访问处失败，早于此处的Go本地构建通过；它们没有复现官网lfstack，不能把双方失败当作首错校准成功。

recover-postflight.py只恢复已持久化终态后端的后置校验，不调用Case构建。调用前确认对应Case容器已结束。它重验原冻结输入树、DSC、锁包、源码树和模块，再查changes/产物；既有回执不覆盖，原外层计时丢失记null，失去监控后超过诊断cap仍记unknown。EVIDENT_POSTFLIGHT_RECOVERY指向该文件后运行test-recovery.py，6项回归覆盖中断恢复、输入改变、未结束后端、产物错误、旧证据及guard超限。原入口适配器6项中5项RED，恢复实现6项GREEN；真实首份pyfftw只补验证，没有重跑测试。不要在还有工作子进程时退出调度器；后端容器存活不等于回执工作进程存活。

audit-elf.py为本轮amd64/arm64产物的补充只读审计，独立于通用DEB元数据检查。它不宣称完整ABI/功能合格，也不替代RISC-V的既有质量检查。
