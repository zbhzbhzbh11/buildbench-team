# WSL 计时偏移根因与稳定性验证计划

> **For agentic workers:** 按系统排查、测试先行和证据核验连续执行。本轮用户已明确授权定位和修复共享WSL计时，不在正常步骤重复确认。

**Goal:** 找到持续WSL wall/monotonic偏移的实际来源，实施有依据的最小可逆修复。多段稳定性证据通过后才冻结、DeepSeek冒烟和固定三例。

**Architecture:** 保留正式Agent0.4.10和既有100ms全区间门禁。增加独立只读夹取诊断，比较vDSO/syscall/RAW/BOOTTIME及宿主参考，使用私有tracefs追踪实际校时写入者。环境修复记录原配置、实际调用和回滚命令；不靠一次通过或过滤区间宣称根治。

**Tech Stack:** Python、PowerShell、WSL Ubuntu24.04、Linux tracefs、现有Docker镜像和原生DeepSeek账本。

**Spec:** 当前用户请求，前轮停止报告docs/host-clock-samples-threecase-20261010T171734Z.md及不可变原始样本。

## 全局约束

- 继续feature/fullfile-evident-success-first；起始f641355，工作树干净。只提交本轮明确改动，提交前更新仓库外文档/开发进度.md。
- 旧累计72HTTP/9完整构建/保守1.361568元不改。旧失败、原生ID、未知预留和准确来源地图全部继承。
- 准备6HTTP/3元；固定三例36HTTP/3元，每例12HTTP/1元/80000Token/600秒，余额不转移；完整构建6（原树3、候选最多3），串行，每例一次。
- 时钟诊断和纯回归没有模型HTTP或完整目标构建。所有短容器仅采样，不修改Case、不执行目标构建，另列容器调用和资源/清理。
- 100ms阈值、完整首区间和原始失败保持。不得用RAW替换正式MONOTONIC门禁，不得排除宽配对或取样失败，不重启共享WSL/Docker，不改原测试和归档。
- 最多两个本轮有证据的可逆环境修复。共享校时权威的变更须先由实际writer、参数和时间域证据支持；不盲重置tick、freq或clocksource。

## 设计与固定观察

- 诊断基线：一次90秒，WSL、Windows、一个现有Ubuntu20.04诊断容器同步采样；私有100秒trace包住基线，实际超限照常保存。
- 取样保留legacy的wall/mono原始pair。增加MONOTONIC前后夹取REALTIME、RAW、BOOTTIME和direct syscall，保存宽度及偏移区间，明确调度/时钟调整的可判别范围。
- 修复后预先固定三个独立窗口：300秒空闲、300秒受控CPU/IO负载、180秒新进程启动与目标镜像轮换。所有区间计分，阶段失败不择优重测、不进付费阶段。
- 稳定性结论限定实际测试条件和时间跨度；继续保留冻结后clock-check、冒烟及每例原树/候选全过程的时钟门禁，任何新失败停止真实评估。

## 审查重点

- 小于100ms的摘要不能覆盖非法/缺失原始样本、宽配对或开始区间。
- 多校时writer和多PID namespace必须辨明，active服务本身不足以认定根因。
- RAW不受NTP速率校正，不自动代表正确物理时间；tick9800可能是正常PHC粗频补偿，必须结合chrony和宿主参考判断。
- 私有trace必须清理、无丢失，全局tracing配置前后相同。
- 旧零消耗失败的继承不能变成预算重置，也不能丢弃3967旧文件及新封存70条目。

## 执行步骤

- [x] 读取实际WSL/kernel/Windows/系统distro/Docker校时状态及官方资料，明确竞争writer和时钟源假设。
- [x] tools/wsl_clock_diagnostics.py及tools/tests/test_wsl_clock_diagnostics.py完成真实RED/GREEN、写入读取和非法输入回归；独立审查后运行固定基线与私有追踪。
- [x] 根据实际调用与偏移作根因判定，执行最小可逆修复1；记录所有实际结果，不覆盖旧文件。不执行无依据修复2。
- [x] 保留首次失败，收敛后只预绑定一套三个固定稳定窗口；全部首末样本、真实负载/新进程、退出码、清理和SHA完整复算通过。
- [x] 新世代宿主继承完整历史与诊断证明，纯回归；正式55文件保持相同受测字节，官方check/package、冻结与新clock-check。
- [x] 一次同B DeepSeek冒烟通过，真实事务编辑和独立finish；准备6HTTP额度已用满。
- [ ] 固定cysignals、libbpp-raa、r-cran-digest逐例原树、case-ready、模型、候选验证。首例原树通过内容与计时门禁，case-ready宿主阻断；B未启动。
- [ ] 纯封存、独立交付核验、报告/进度更新、提交后验证。未通过官方ready不能称包就绪，不自动push或扩大24例。

## 调查阶段记录（按发生顺序）

- 基线90秒真实WSL/Docker最大211.496/211.499ms，Docker initd三次settimeofday对应同一偏移区间。Windows低分辨率首区间重复如实失败，后续新观察使用QPC并保留旧原件。
- 参数追踪证实两个控制器接受了实际timex写入。fix1已停用并屏蔽Ubuntu timesyncd，原配置与回滚保留。没有改Windows、PHC、Docker或tick/freq。
- fix1后首次300秒空闲全窗口仍失败，WSL/Docker最大115.832892/115.833770ms，Windows最大1.035713ms。原始数组、310秒私有trace、退出码与清理保留。该失败阶段的后两窗口、冻结、冒烟和三例未启动。
- 失败后的独立调查继续辨明剩余writer。实际PHC状态恢复，不执行无依据修复2；没有跨修复拼窗或事后挑选通过结果。
- 独立复算将前两次超限唯一绑定到initd。其后8次主窗口内校时量由94.923ms逐步降到12.161ms。当前PHC实际tracking频率56.177ppm slow、残余-0.002ppm、system offset13.492微秒，与停止竞争NTP后的控制器收敛一致；这不是稳定门禁通过。
- 不再修改PHC或Docker，不执行无依据fix2。保留首次完整失败，预先只绑定一套新的收敛后三窗口到tmp/wsl-clock-convergence-20261011T044200Z，300/300/180秒、100ms和全部首样本保持；任一失败关闭付费阶段，不继续挑选重复窗口。新helper仅代换目录/拥有的instance ID，原helper和失败数据不改。
- 新唯一三窗实际全部自然退出0并分别独立复算。空闲300秒WSL/Docker最大1.729/1.727ms；负载300秒最大1.906/1.906ms，真实CPU/IO负载330.080秒覆盖五路径全部首末；新进程180秒最大1.607/1.608ms，三个固定目标镜像各完整60秒最大1.612/1.287/1.339ms。Windows三窗最大0.443/0.439/0.747ms。私有trace、ARM整数ns/ABI、owned容器清理和旧失败绑定均通过。
- clock-stability-proof.json已唯一生成，Windows与WSL严格verify均退出0。结论仅限本次预定空闲、负载和新进程条件；冻结后与每例全程门禁继续有效，不称永久根治。当时宿主纯回归、冻结、冒烟和固定三例尚在推进。

## 2026-10-12 停止状态

- 10月11日的新冻结、预冻结/冻结后完整时钟和唯一同B冒烟均通过。首例原树前序doctest通过并复现help2man故障，五组完整时钟和独审均通过。新增6HTTP/1完整构建/保守0.114992元，累计78/10/1.476560元。
- 实际旧case-ready首阻断是proof动态导入新增两pyc，25个旧目录原文件全SHA不变。两个新增缓存原样迁移保留，原清单恢复，不过滤成员或改冻结。另一个纯校验确认的错误是manifest与configId混比。
- 两个独立宿主副本完成测试先行修复和独审。Windows/WSL组合50项通过，六文件补丁实际应用后全字节匹配；不修改旧frozenhelper或正式Agent55文件。
- 执行提示词第76/159/169/210/212行要求代码修改后新冻结和新smoke，准备6HTTP已用满。停止付费，不能借用36CaseHTTP或静默继承旧smoke。固定三例真实B和候选未执行，24例不开放。
