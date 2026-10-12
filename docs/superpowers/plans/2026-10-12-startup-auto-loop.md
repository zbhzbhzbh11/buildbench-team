# FullFile-EvidenT 启动验收自动闭环

> **For agentic workers:** Use the assigned independent TDD tasks; root alone runs real model requests, clock gates, freezes and target builds.

**Goal:** 修复当前已证实的启动链缺陷，达到同一受测版本的本地完整测试启动验收，或明确硬停止。

**Architecture:** 正式 Agent 保留严格工具、事务与预算契约，按真实执行边界修复诊断拒绝分类。宿主以外层持久总账本管理所有世代，内层继续使用正式单次 Ledger；旧证据只读引用。

**Tech Stack:** Python unittest、PowerShell、WSL、既有原生 DeepSeek Provider、官方 bb check/package。

**Spec:** 本线程 2026-10-12 用户“验证→失败定位→修复→重新验证”提示词。

## Global Constraints

- 继续 feature/fullfile-evident-success-first；起始743c2a9，正式版本0.4.11，工作树干净。
- 最新闭合历史90HTTP/10完整构建/保守1.692838元；不是重置为84。
- 总HTTP文本存在200/60冲突，按明确硬停止采用60；总保守费用30元。每世代真实冒烟最多min(6,剩余)，共享额度、不借三例。
- 目标完整构建既有总6次，已用cysignals原树1次；仅允许补libbpp-raa和r-cran-digest各1次，保留3次候选额度。
- 不改Validator/系统时钟/判定；不运行生产三例模型修复、候选构建、24例、bb ready、push/上传/PR/合并。
- >100ms完整时钟跳变、无法闭合账本/身份、范围外环境/账户问题、同根因连续3修复无进展，均硬停止。

## Review Focus

- 语义诊断拒绝发生在源码检查之前，不能误增恢复路径；真实原文不可见/旧hash/事务失败必须仍可恢复。
- 已有事务锁存和恢复路径不得被后续诊断拒绝或新诊断清掉。
- 非法顶层candidate_plan拒绝后应给明确合法层级提示，不替模型移字段或接受非法参数。
- 每轮失败/重启/换版本的请求及未知usage保守预留必须保留，共享账本锁冲突须拒绝发送。
- cysignals旧原树必须重新核验完整身份，不能因禁止重跑而默认继承。

## Task 1: 语义诊断恢复分类

Files: agent/src/controller.py、repair_workflow.py、新原生集成回归及脱敏fixture。

- [ ] 原生saved动作、controller/observe、level2及实际wire构造RED，断言无编辑、无错误新增pending、3工具纠错合法重试。
- [ ] 最小可信边界标记/分类修复；保留真正恢复、计数、锁存、finish-only。
- [ ] 定向GREEN与既有相关回归，保存实际输出。

## Task 2: 参数层级纠错

Files: agent/src/providers.py、diagnosis_contract.py及相关新测试。

- [ ] 额外顶层candidate_plan原生拒绝缺纠错的RED。
- [ ] 保持schema拒绝，提供结构化正确层级信息；真实恢复/预算优先级不变。
- [ ] 原生链、压缩、实际wire、合法纠正编辑及独立finish GREEN。

## Task 3: 共享循环预算

Files: tools/loop_budget.py、tools/tests/test_loop_budget.py。

- [ ] 重启/失败/多世代、未知usage、unsent与收尾预留的RED。
- [ ] 外部60HTTP/30元持久总账本与正式每世代Ledger适配，不改正式硬上限。
- [ ] 临时账本GREEN和实际Provider边界接入离线验收。

## Task 4: 当前代码验收与真实冒烟

- [ ] 版本/manifest/文档同步；Windows、Linux、WSL正式Agent与受影响宿主真实重跑。
- [ ] 实际bb check/package，57或新增受测文件的HEAD/工作树/快照/ZIP逐字节一致。
- [ ] 更新仓库外进度，本地提交，提交后再核对。
- [ ] 新世代：源码/包/宿主/输入/共享预算身份绑定，冻结前后完整100ms门禁。
- [ ] 唯一真实冒烟读取、合法诊断、实际编辑、独立finish、usage/账本/全时钟闭合；失败保留后定位并回到RED，不能盲重试同版本。

## Task 5: 固定三例生产启动预检与交付

- [ ] 严格核验旧cysignals原树身份及依赖/工具链/镜像/配置/完整时钟，不能默认继承。
- [ ] 原树预算核对后，补另两例各最多一次原树构建；预期故障作为证据，不修改原树。
- [ ] 同一受测版本正式初始化/Provider/预算/恢复/case-ready三例均通过；不启动生产模型或候选构建。
- [ ] 封存全部失败与最终结果，核对交付代码/包/提交，列后续命令、预算与限制。
