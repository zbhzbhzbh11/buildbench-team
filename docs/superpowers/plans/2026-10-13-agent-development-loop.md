# 正式Agent三例开发循环执行计划

> **For agentic workers:** Use systematic debugging and test-driven development for each owned file set. Root integrates and reviews; only root starts actual model/build phases. The user explicitly authorized continuous execution, so normal design/plan stages do not require another approval.

**Goal:** 在同一版本同一轮取得至少2/3真实验证修复成功且无系统性阻断，再以证据判go_24；否则按硬停止条件如实结束。

**Architecture:** 继续现有正式main、生产宿主、100ms完整观察和未修改Validator。Agent只修通用信息保留、首次源码/gap转换及真实请求容量/收尾。宿主消费不可变round合同，统一持久总账本管理所有轮次模型请求与最多6候选构建，各Case仍有独立12/1/80k/600上限。

**Tech Stack:** Python stdlib、PowerShell、Windows Python3.11、WSL Python3.12、已有Docker镜像与bb。

**Spec:** 用户2026-10-13“三例实测→失败分析→通用修复→新版本重新实测”指令；起始证据`测试结果/formal-threecase-evaluation-resume-20261013-01/report.md`。

## 全局约束

- 当前feature/fullfile-evident-success-first，从干净c011dab开始；正式基线0.4.12/572af2c9。首个修正版0.4.13，其后行为变化逐版更新；不重跑旧版。
- 新循环`tmp/agent-development-loop-20261013-01`，历史118HTTP/1019375Token/2.272312元/12构建只封存引用。旧50HTTP/旧三例/旧候选余额不叠加。
- 唯一总账本60实际HTTP/30元/6候选完整构建，包含准备、Case、传输失败、超时和重试；未知usage保留原始保守预留。失败/换round/nonce/目录不恢复总额度。
- 每轮准备6HTTP/3元；三例36HTTP/3元；每例12HTTP/1元/80000Token/600秒、输出最大4096、模型仅一次、候选构建最多一次。许可取总/round/Case交集，不转移Case余额。
- 固定精确Case ID和顺序沿旧报告，初始源码/日志/版本来自可信原树；instruction=None。不得注入旧补丁、Case特判/答案、前轮候选或宿主验证反馈。
- 全部模型及构建串行；原树严格绑定才继承，不重复原树。禁止Validator、标准、时钟服务、账户修改，禁止push/PR/main合并/ready/上传/24例执行。
- 完整计时>100ms、身份/账本不可信、资源不足、超范围环境、同根因三次无进展、并行冲突都硬停止。生产开始后改变合同则整轮invalid_for_comparison。

## 审查重点

1. 无正文的日志不能计可见；路径顺序/文件名变化不能改变故障相关信息保留。
2. 未注册gap仍拒绝，首次源码入口只限真实发现且当前路径；事务恢复不能被新诊断/压缩清空。
3. normal+finish真实序列化两侧边界保持安全，finish-only不能从紧凑探针重新膨胀。
4. 源码版本/原文丢失后有合法补读且不能伪造visibility；原生finish不能由正文或宿主生成替代。
5. total/local分区缺失、跨账本部分写入、换round/版本、失败/未知usage/build超时必须保留消耗并拒绝额度重播种。

## 任务1：level2通用证据保留

**Files:** `agent/src/context_manager.py`，`agent/src/tests/test_development_context_visibility.py`。
**Interfaces:** 保持ContextManager.observe/rebuild；新增`ranked_discovered_paths() -> list[str]`供工作流首次读提示，依据实际failure/log/诊断/gap/source引用，不含Case文件白名单。

- [ ] 39/97路径、不同文件名/顺序、正文不可见误标、必要原文和hash构造RED并保存输出。
- [ ] 最小改排名、log正文保留、可见集合和预算压缩优先级；保留完整audit。
- [ ] 原生Provider→controller→observe→level2→Planner→wire集成GREEN，以及版本/原文不可见/事务恢复负面检查。

## 任务2：首次源码与gap可达性

**Files:** `agent/src/repair_workflow.py`、`agent/src/controller.py`、`agent/src/tests/test_development_first_source_workflow.py`。
**Interfaces:** 工作流`first_source_execution`视图给出已发现精确path/受限read参数，使用任务1排序；Controller无evidence首读走该受限入口，虚构gap不享有例外。

- [ ] 复现已发现源码在diagnose被重复gap拒绝、无gap越界读未限制的RED。
- [ ] 无当前源码且无有效诊断/应用/真实pending_recovery时提供合法first read；否则保留原规则。
- [ ] native Responses/chat完整链，合法纠正后读→诊断→候选→编辑→独立finish，真实恢复与finish-only保护GREEN。

## 任务3：真实容量和短原生finish

**Files:** `agent/src/request_planner.py`、`agent/src/providers.py`、新增`test_development_planner_finish.py`，受影响`test_early_finish_capacity.py`。
**Interfaces:** Plan保持body/history/max_output/allowed_tools；Provider默认SYSTEM且native finish-only使用通用短收尾指引，外部instruction全文保留。parse/验证不放宽。

- [ ] 原46703>46629以及边界两侧RED，记录最终finish膨胀与原生正文/截断拒绝。
- [ ] finish-only从真实level2/短输出规划；工具范围/上下文变化后重算实际normal+finish字节、512保守余量及费用。
- [ ] actual wire三方工具一致、正文混合合法finish可接受/纯正文不可接受、外部指令与容量/费用边界GREEN。旧尺寸断言更新为行为检查，不能删除安全检查。

## 任务4：持久总预算与round合同

**Files:** 扩展`tools/loop_budget.py`的可复用保护接口；新增`tools/development_loop_budget.py`、`tools/development_round_contract.py`及对应离线测试。复用`tools/formal_threecase_evaluation.py`、runtime、validation和PowerShell包装器，增加显式round合同入口，保留旧CLI限制。
**Interfaces:** `DevelopmentLoopBudget`绑定不可变授权身份/历史SHA和固定total-budget路径；`DevelopmentLedgerAdapter`实现原Ledger的preview/reserve/mark_sent/settle/cancel/summary；`DevelopmentBuildMeter`实现官方meter的reserve/start/finish/summary。Round合同明确版本/commit/zipSHA/来源/nonce/路径/total身份，所有分区注册到总账本；实际main通过已审计宿主Ledger适配器绑定12/1和total交集。

- [ ] RED：轮次和Case额度交集、unknown/超时/传输失败、partial write、移路径/改nonce/缺账本/超额第61HTTP或第7build、同Case重复候选。
- [ ] GREEN：所有准备和Case都使用同一总记录；原Tree/日志/三Case固定，round新版本明确授权干净起始，旧closed材料不改。先登记再发送/构建，预算不足不能发。
- [ ] runtime实际main/no-send预检/transparent transport和终止结算回归；完整freeze写读/phase回执/Windows argv带合同/原树严格绑定及候选Adapter故障注入。

## 任务5：每轮验收及真实执行

- [ ] 统一完整Agent Windows/WSL、受影响宿主回归，记录实际命令/测试数/skip/exit；独立审查源代码和安全保护。
- [ ] 更新0.4.13版本/manifest/说明及仓库外进度，本地提交；实际bb check/package，Git/source/snapshot/zip逐文件一致、无cache/密钥/账本/实验产物。
- [ ] 新round准备、冻结前完整30秒100ms、freeze、冻结后完整30秒100ms、三例main no-send预检、必要一次真实烟；失败保留。确定性pre-production宿主缺陷可离线修复新冻结，不盲重烟。
- [ ] 每例严格原树/依赖/工具链/镜像/配置/时钟继承→正式main一次→净候选审计/clean replay/source roundtrip→最多一次原Validator目标构建/产物→账本/完整clock闭合。普通失败继续后三例，硬停止终止。
- [ ] 一轮结束写完整三行、版/commit、实际可见证据/首次读/合法diag/gap/plan/edit/build/artifact进展、HTTP/Token/费用/build累计。未达门槛且有合理资源与明确根因时通用RED/GREEN改新版本继续，不能跨轮拼成功。
- [ ] 同轮同版本>=2验证成功、3闭合、无已知系统性阻断时go_24，输出固定24计划/去重/建议预算，不启动。否则资源/硬停止如实no_go_24或blocked；保留全部轮次。

## 状态保存与交付

每次提交前更新外部`文档/开发进度.md`，不加入Git。上下文压缩前把loop ID、总账本、round、受测版本和下一动作存到循环状态文件。最终提交后再核代码/包/证据一致，报告真实成功补丁及产物或具体缺口。最终2/3只是开发集门槛，不是无偏泛化成功率。
