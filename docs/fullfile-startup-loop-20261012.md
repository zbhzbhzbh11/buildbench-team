# FullFile-EvidenT 本地启动验收自动循环

当前修复版0.4.12。继续feature/fullfile-evident-success-first；起始743c2a9工作树干净。最新闭合历史90HTTP/10目标完整构建/保守1.692838元；84/10/1.586818是更早锚点，不重新计入。

实际失败原件：`D:/竞赛/build-bench/测试结果/independent-deepseek-smoke-20261012T131108Z`。第3请求原生参数合法，但内嵌编辑诊断next_action=finish；控制器正确拒绝，旧工作流却按tool失败误增恢复路径。第4请求完整原文仍可见时补读。第5模型错误放顶层candidate_plan，schema拒绝缺字段定位；当时已有Token收尾保护。

0.4.12在可信纯判断验证边界附source_recovery_required=False，保留失败计数、既有恢复及事务锁存；源hash/可见原文/原文匹配仍先按现有检查，不放宽。结构化纠错说明内嵌编辑只能candidate，错置计划属于diagnosis.candidate_plan；非法值不自动移动、注册或执行。wire与上下文仍三工具，finish-only最高优先。

宿主tools/loop_budget.py以共享外层60HTTP/30元包裹每世代正式6HTTP/3元Ledger。用户文本200与硬停止60冲突，保守采用60。正式Agent原有预算硬限不变。两层发送前预留，实际opener之前mark_sent绑定body SHA和local/global ID；未知usage保留预留，错误账本/写入中断/未闭合记录停止，不因重启或世代恢复额度。

离线实际证据位于`D:/竞赛/build-bench/tmp/fullfile-startup-loop-20261012T134244Z/offline`：

- 正式Agent Windows3.11.7、managed Linux3.11.9、WSL3.12.3各379测试，退出0，平台跳过4/1/1。
- 宿主Windows98项跳过3；WSL98项不跳过；退出0。命令、环境、原因、前后61文件map及stdout/stderr都保存。
- RED/GREEN：语义恢复原13项10FAIL、最终定向90项通过；保存实际前3用量及总46026Token时，6请求纠正诊断→编辑→finish容量回归通过。错位计划7项5FAIL→7PASS，关联66PASS。共享预算14FAIL→16PASS，含跨世代实际原生Provider离线wire和写中断。
- 独立代码审查无阻断，11项定向通过；额外结算/取消/发送标记写入失败注入符合保守计账。
- 实际bb check/package均0；61包内文件与上述受测源码字节一致，manifest/程序/README为0.4.12；无密钥、运行账本或历史实验产物。
- 包SHA256：`301a202c73dde32b1ef116d92284f5b13a847d6be4c2743de3812f4959bd608f`。

当前只记录离线修复通过；不冒充真实冒烟、Case修复或官方资格。自动循环还需新冻结、冻结前后完整100ms门禁、真实DeepSeek独立冒烟和固定三例生产case-ready。旧cysignals原树依赖/工具链/镜像/源码/配置/全时钟必须重新严格绑定，不能默认继承；仅允许另两例各最多一次尚缺原树构建，计入已占1的既有总6，保留候选3。

本次循环真实额度共用，硬停止包括60HTTP/30元或不能安全收尾、不可可信账本/身份、超过100ms、范围外环境/账户问题、同根因三次无进展、不能隔离的并行冲突。可定位代码失败保留后RED/GREEN再新世代验证，不盲重跑同冻结版本。不启动生产三例模型修复、候选构建、24/200例、bb ready、push、上传、PR或合并。
