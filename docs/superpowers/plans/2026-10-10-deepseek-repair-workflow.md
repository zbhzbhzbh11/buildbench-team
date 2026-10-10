# DeepSeek 取证到候选转换 Implementation Plan

> **For agentic workers:** Use superpowers:executing-plans inline. Follow RED→GREEN, then a fresh whole-change review before paid verification. The user supplied the design and explicitly authorized execution; continue on the existing branch without another design approval.

**Goal:** 将长期取证转换为版本化诊断、具体缺口和合法候选，完成限定 DeepSeek A/B 与独立交付。

**Architecture:** 新增轻量 RepairWorkflow；Diagnosis 保持故障阶段和未确认根因语义，workflow 独立管理定位、检查点、补证、候选和收尾。控制器校验模型可见引用与取证关联；RequestPlanner 用显式阶段和真实精简 payload 估计软规划余量，硬预检与持久账本保持。

**Tech Stack:** Python 3.11 标准库、unittest、PowerShell、WSL、官方 rc.3。

**Spec:** `D:/竞赛/build-bench/文档/取证到根因与候选编辑转换-DeepSeek执行提示词.md`

## Global Constraints

- 基点 6d3b806ac082a92d197ec62164b603a0679d02bf，现有 feature/fullfile-evident-success-first；不回 main、不新建分支/PR、不强推、不官方上传。
- 新实验独立 run_id，关联旧 run_id；保留历史记录和累计账本。3元/30HTTP，smoke6、A/B各12；各80000Token、600秒、输出最多4096；完整构建4、并发1、1800秒。
- A=bc0d9a326ef73df7581ff671f811becded196d73，B=新冻结提交。仅既有 DeepSeek Responses/native，同原树/初始日志/参数/RAG/6条知识；各一次，失败不重跑换题。
- 正式包无 shell/Docker/Validator；源码版本、模型可见原文、事务、native正文/ID、严格JSON、未知usage/重启保护不变。根因不能由模型置信度变confirmed。
- 提交前更新仓库外开发进度。官方check/package后核对ZIP；ready阻塞未变化时保留已有失败，不重复构建。

## Review Focus

- 一批多个读取只计一轮；新文件/新字符或改写诊断不能逃过检查点，必要具体补证仍可执行。
- 当前hash正确但引文被压缩省略时，拒绝诊断/编辑引用；必要原文可rehydrate，不能把原覆盖当可见。
- 计划记录与实际写入区分；事务/策略拒绝不写applied；编辑后旧假设/计划不继续授权。
- 新gap ID、同义改写和不同读取参数不能刷收敛；明确新判别事实与反证允许继续。
- 软规划使用实际payload而非额外收费预留，硬预算失败保持准确终止；host新冻结/旧ledger不可覆盖。

### Task 1: 正式诊断、工作流与控制器

**Files:** Create agent/src/repair_workflow.py, agent/src/tests/test_repair_workflow.py; modify diagnosis.py, context_manager.py, tool_registry.py, request_planner.py, controller.py, runtime_config.py, main.py, README.md, version/manifest.

**Interfaces:** RepairWorkflow(checkpoint_rounds=2, convergence_fraction=.35) exposes before_request(context,budget,remaining_calls), guard(decision,context), record(record,context), observe(decision,receipt,novelty,attempt,budget), end_round(...), state(). ContextManager.require_visible_diagnosis(data) verifies current visible source/log citations and candidate original text; context.workflow carries the compact state. record_diagnosis accepts optional hypothesis_status/next_action/gaps/candidate_plan. Reads accept optional evidence={gap_id,reason,new_gap}; apply_edits accepts optional diagnosis for one-turn structured proposal. Legacy fields remain accepted.

- [x] Write behavioral tests for checkpoint, targeted gaps, candidate without text keywords, wording/ID no-progress, visible citations, repeat/rehydration, simple edit, rejected transaction recovery and near-budget soft planning. Run RED and save output outside Git.
- [x] Implement bounded typed fields and version/visibility validation; integrate explicit workflow, paired receipts, bounded corrections and audit metrics. Gap targets use declared tool/path/query/line or character range; model describes expected discriminator, source mechanism, risk and unresolved build questions.
- [x] Run complete Windows and official Python3.11 Linux regression; compare actual skips. Update progress and commit formal 0.4.4. Expected: zero failures, no credential/host dependency.

### Task 2: 新实验冻结、历史关联和指标

**Files:** Create tools/deepseek_repair_workflow_experiment.py, tools/tests/test_deepseek_repair_workflow_experiment.py; reuse formal_case_validation and controlled credential helper; no old harness edits unless required by regression.

**Interfaces:** CLI prepare/baseline/freeze/smoke/A/B/validate with --run-id; fixed A commit and new B snapshot; immutable manifests and history refs; rounds include workflow transition/checkpoint/reasoning progress/first events, usage/wire bytes and candidate validation. Reuse only fully-bound evidence; otherwise one measured baseline.

- [x] Write and run RED for history association, immutable run/freeze, fixed A, stage order, snapshot/input binding, accounting and metrics.
- [x] Implement new independent ledger and meter linked to prior final evidence; same source/initial log, no A/history model decisions given to B. Smoke uses actual default SYSTEM and typed diagnosis/edit contract.
- [x] Run host Windows/Linux tests. Expected: zero failures and explicit platform skips. Update progress and commit host harness.

### Task 3: 审查、限定实测与报告交付

**Files:** docs/deepseek-repair-workflow-validation-20261010.md, docs/deepseek-repair-workflow-evidence-20261010/*; raw outside repo.

- [x] Fresh reviewer checks the complete delta, spec and Review Focus; fix Important findings with RED→GREEN/full suite before new freeze.
- [ ] Freeze B and same conditions; run smoke, original control and once A/B within limits; if smoke fails, stop dependent real runs and preserve failure. Validate all nonempty candidates with clean replay/source roundtrip/target build/artifacts. Expected: honest results, including failure/no_candidate.
- [x] Execute actual bb check/package and verify all frozen Git blobs, package SHA, resources and secrets. Preserve ready=false while known runner blockage remains.
- [x] Report first effective diagnosis/plan/apply events, gap/phase/rehydration/progress per round and full cumulative ledger. Update local progress, commit explicit paths, normally push and verify remote SHA/clean status. Expected: complete auditable delivery; no invented success. Real events explicitly not_run because experiment gate is blocked; push receipt is retained outside Git.

## 执行记录

- 原始失败机制已与0.4.3控制器/阶段选择和逐轮轨迹交叉核验。新实验预算由本提示词执行授权，旧轮账本不重置，独立关联保留。
- Task 1：正式213项，Windows209通过/4跳过，官方Python3.11 Linux212通过/1跳过，零失败。新增15项行为回归；旧上下文独立测试使用可配置检查点30轮隔离调度，预算夹具按扩展schema的实际体积调整为33900。无新增付费HTTP或目标构建。
- Task 2：宿主37项，Windows36通过/1跳过，Linux37通过。六项新增冻结/历史关联/阶段顺序/指标测试先RED再GREEN。DeepSeek官方价格页核对，采用峰值非缓存2/8元每百万Token作为保守估算，非账单。
- 最终独立审查：5项Important均用离线RED→GREEN修复。阶段预算显示不一致虽标Minor，但违反明确的阶段预算要求，提升为Important并修复。正式218项Windows214通过/4跳过、官方Python3.11 Linux217通过/1跳过；宿主39项Windows38通过/1跳过、Linux39通过。
- 裁决：观察接口增加context参数，以绑定实际搜索的源码版本。软预算按支持的inline诊断+候选请求及finish估算，避免强制额外诊断HTTP；硬80000Token上限不放宽。审查者未判断真实转换效果，后续限定实验负责给出证据。
- Task 3实测受阻：新原树控制1次，停在doctest，未复现初始help2man错误，因果签名交集为空。实验freeze前置条件不成立；没有smoke/A/B付费请求，没有候选。保留失败，不改初始日志，不关闭测试，不覆盖阶段或换Case。
- 仅交付冻结0688516。实际bb check/package退出0；41文件与冻结快照及Git blob一致，127224字节，ZIP SHA33712e8ba01374541912490596d3fc0678014e4042d1a5af3ce2f2948e0db5ec。正式仍未ready。真实转换效果保持未完成，不能勾选实测步骤。
