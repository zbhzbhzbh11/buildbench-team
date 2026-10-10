# RPM 修复可靠性与功能质量合并实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 用同一修复循环处理十例失败暴露的问题类别，并以独立功能证据避免构建成功被误认可。

**Architecture:** 复用现有候选快照、Docker构建、工具循环、预算及报告。加入五个职责明确的小模块，差异/说明/日志/环境/核验共用候选身份；功能判定只保留一套。

**Tech Stack:** Python/unittest、MCP、RPM/rpmspec/zypper、strict-docker、RISC-V、Python3.13。

**Spec:** ../specs/2026-10-09-rpm-repair-quality-merged-design.md

**Status:** 核心实施及十例真实评估完成。主agent在既有隔离工作区顺序执行，没有新增agent或提交既有修改。原分解清单保留为设计记录；实际证据、逐例结果及边界见下节和实施报告。

## 实际执行状态（2026-10-09）

- Tasks1–7的日志/依赖事实、准备视图、差异/说明、功能核验、有限迁移及报告循环均已接入；冻结前187项测试，185通过、2跳过。
- 真实合成RISC-V RPM验证功能通过、回归、0检查、超时的状态分流及真实只读%prep；历史六负例和三正常候选仅做差异/门槛审计。
- 十例原始失败全部匹配，最终均进入模型。2候选构建通过、2功能待核查、0认可有效。API断连后六例另做独立复测，首轮保留；不能当作单轮预算统计。
- 实测后补上test.py/tests.py识别、说明参数校验、环境查询schema/提示、临时连接错误不全局跳过和跳过原因。194项完整测试，192通过、2跳过；这三份产品文件小修正未进行完整模型重测。
- **未达到的细项：** 诊断Docker运行限额300秒，预检/清理仍单独限时，严格端到端300秒总期限尚未实现。可信功能覆盖有限、模型使用准备工具和预算分配仍需改进。
- 实施记录：`docs/rpm-quality-20261009.md`；最终数据：`runs/local/quality-20261009/final-results.json`及同名Markdown；代码版本分别保存冻结与实测后哈希。无人工代写十包补丁，无Build-Bench Debian入口。

## Global Constraints

- 修复对象继续为 RISC-V RPM，验证使用 strict-docker 和 /usr/bin/python3.13。
- 每包累计 30 轮逻辑模型调用，最后 8 轮优先修改与验证；最多 3 次不同候选实际构建。沿用当前计数方式，不因重试、核验或新增工具重置预算。
- 每包最多 2 次额外准备/动态环境探查，每次总时限 300 秒；共用额度。读取已保存事实不执行新进程探查。完整构建自己的 %prep 不占额外探查额度。
- 每项功能检查默认上限 120 秒，每候选功能核验总时限 300 秒；单项剩余时限不得超过总剩余时限。容器启动、安装及清理等开销须纳入相应操作期限与运行记录。
- 错误摘要最多 8 组、30000 字符；完整原始字节日志不截断、不覆盖，记录 SHA256。
- 保留原数据、历史候选、旧报告和现有未提交修改；评估使用新目录。当前合并不修改产品代码。
- 不自动降版本、删断言、跳过测试；模型不能修改可信检查登记、检查脚本和预期。程序不能按模型文本认可有效修复。

## Review Focus

- 并行日志与恢复下载混在一起：unknown或多错误组优于误报唯一根因；Task1覆盖。
- 新依赖无法满足且仓库同时刷新失败：环境错误，不因候选改了依赖就判可纠正；Task2覆盖。
- 条件宏改变补丁顺序及旧视图：真实准备与同候选绑定，不能仅静态检查；Task3覆盖。
- 一个接口已核验而同标签的另一个接口未核验：pending，不依赖风险标签计数；Task5覆盖。
- 正常测试迁移与生产代码/测试同步削弱：用可信原契约区分，检查数量相同不能证明等价；Task6覆盖。

## 文件职责与共用接口

新建五个模块：

- tools/validation/failure_evidence.py：阶段、具体错误与上下文提取。
- tools/repair/rpm_prepare.py：真实准备、补丁上下文与只读视图。
- tools/validation/build_facts.py：受控环境事实收集/查询。
- tools/repair/candidate_review.py：归档差异、有限风险、受影响契约、修改说明。
- tools/validation/functional_review.py：可信检查执行、覆盖核对与唯一功能判定器。

修改 server.py、client.py、tools/validation/docker_build.py、tools/repair/edit_guard.py、tools/validation/batch.py、tools/validation/ten_case_run.py、utils/prompts/merged_prompt_loop.txt、config/paths.yaml。批量入口的准确位置是 tools/validation/ten_case_run.py，不在仓库根目录。

记录字段统一：candidate_sha256；环境 fingerprint；风险 risks；待核验 affected_contracts；build.status/artifacts_checked；functional_review.status/effective_repair/missing_coverage；操作次数与耗时。候选变更让旧说明、视图和功能核验失效；同候选复用构建证据不能顺便认可旧环境下的功能证据。

新增七份测试：test_failure_evidence、test_candidate_dependency、test_rpm_prepare、test_build_facts、test_candidate_review、test_functional_review、test_test_migration（均位于 tests/）；接入现有 test_local_repair_loop、test_local_batch、test_ten_case_run、test_reliability_guards、test_rpm_optimization。

## Task 1：最终失败证据

**Files:** 新建 failure_evidence.py 与 tests/test_failure_evidence.py；修改 server.py、docker_build.py。

**Interface:** summarize_failure(log_path: Path, candidate_sha256: str, exit_code: int | None) -> dict；返回 stage/failure_class/error_groups（含行号）/log_path/log_sha256/candidate_sha256/truncated。

- [ ] 写 test_recovered_download_does_not_hide_compile：恢复404后编译失败，首组为具体编译错误；并行歧义不得编造唯一主因。
- [ ] 写 test_patch_and_test_context：保留失败补丁/hunk/目标，或测试名及断言上下文；没有证据 stage=unknown。
- [ ] 写 test_bounded_summary_keeps_raw_bytes：最多8组/30000字符，原日志哈希不变。
- [ ] 运行 `.venv/Scripts/python.exe -X utf8 -m unittest tests.test_failure_evidence -v`，确认新行为未实现而失败。
- [ ] 实现阶段标记和确定性提取；接入异常摘要工具，不增加模型调用。
- [ ] 重跑同命令通过；只读抽查既有失败日志，保存主因与全文位置。

## Task 2：依赖事实及可纠正候选错误

**Files:** 修改 docker_build.py、server.py、client.py；新建 tests/test_candidate_dependency.py。

**Interface:** 构建结果增加 failure_class/recoverable/dependency_evidence。仅满足 spec 三条件时 status=failed、failure_class=candidate_dependency_missing、recoverable=true。

- [ ] 写 test_same_defines_for_query_and_build：依赖查询和实际构建的Python/架构 define 一致。
- [ ] 写 test_new_missing_dependency_can_be_corrected：明确无提供者且仓库健康，失败反馈后新哈希可构建；同哈希复用结果。
- [ ] 写 test_repository_failure_and_original_dependency_are_not_candidate_errors：刷新失败或原始缺失依赖不误归候选。
- [ ] 写 test_failed_dependency_attempt_counts_toward_three：安装阶段失败仍计一次实际候选；模型预算不重置。
- [ ] 运行 `.venv/Scripts/python.exe -X utf8 -m unittest tests.test_candidate_dependency tests.test_local_repair_loop -v`，确认失败。
- [ ] 实现提供者证据、一致宏、精确停止/继续策略，保留真实环境故障终止行为。
- [ ] 重跑通过；受控RPM依赖 fixture 验证分类，不篡改原数据。

## Task 3：真实准备与受控环境事实

**Files:** 新建 rpm_prepare.py、build_facts.py 和对应两份测试；修改 docker_build.py、server.py。

**Interfaces:** prepare_candidate_tool(input_dir: str, package_name: str) -> str；collect_build_facts(context: dict) -> dict；inspect_build_environment_tool(input_dir: str, package_name: str, kind: str, query: str) -> str。kind仅允许 dependencies/files/python_api/pkgconfig/header。输出候选哈希、指纹、来源与探查次数；只读准备视图不是提交输入。

- [ ] 写 test_real_conditional_patch_context_and_conflict：宏条件真实展开，准备失败保留具体补丁证据。
- [ ] 写 test_read_only_view_is_bound_and_not_submission：旧哈希失效，视图不允许模型编辑，不自动删/忽略/重排补丁。
- [ ] 写 test_prepare_and_probe_share_two_call_cap：合计两次、单次300秒，读已保存事实不新增探查。
- [ ] 写 test_actual_paths_versions_and_stale_facts：实际lib64/版本可读；旧依赖环境事实标记过期。
- [ ] 写 test_no_arbitrary_shell_or_host_import：拒绝命令拼接，宿主不导入候选；符号存在不产生功能通过结论。
- [ ] 运行 `.venv/Scripts/python.exe -X utf8 -m unittest tests.test_rpm_prepare tests.test_build_facts -v`，确认失败。
- [ ] 复用容器所有权、字节日志、归档边界核验和清理；优先保存已有构建环境事实，必要动态查询才消耗额度。
- [ ] 重跑通过；合成RPM真实准备/查询验证，不做十例专用补丁。

## Task 4：差异风险与修改说明

**Files:** 新建 candidate_review.py、tests/test_candidate_review.py；修改 server.py、提示词。

**Interfaces:** build_candidate_review(original_dir: Path, candidate_dir: Path) -> dict，返回候选身份/changed_files/risks/affected_contracts/uninspectable_files；bind_repair_intent(review: dict, changes: list[dict]) -> dict；record_repair_intent_tool(input_dir: str, package_name: str, changes: list[dict]) -> str。

说明项固定 file/reason/affected_functions/suggested_checks；模型不能填入已验证结论。契约ID由可信原输入和受控配置生成，无法识别的实质修改为 unknown_semantics。

- [ ] 写 test_api_conversion_global_thread_removal_risks：按修改类型标风险，模型理由不能清除程序识别的风险。
- [ ] 写 test_intent_missing_or_changed_candidate：遗漏修改或候选变化说明失效。
- [ ] 写 test_unknown_archive_and_external_links：未知修改不能低风险；不跟随外部链接、不改原输入。
- [ ] 写 test_rules_do_not_depend_on_package_names：同差异换包名，风险一致。
- [ ] 运行 `.venv/Scripts/python.exe -X utf8 -m unittest tests.test_candidate_review -v`，确认失败。
- [ ] 实现有限差异规则及说明绑定，记录于运行目录；不做全面语义分析。
- [ ] 重跑通过；确认规则标记的是核验需求，不直接拒绝所有业务修改。

## Task 5：可信核验与唯一功能判定器

**Files:** 新建 functional_review.py、tests/test_functional_review.py；修改 docker_build.py、config/paths.yaml。

**Interfaces:** run_registered_checks(context: dict, review: dict, executor) -> dict；classify_functional_review(build: dict, review: dict, checks: dict) -> dict。登记项包含 id/script_sha256/expected_basis/covers_risks/covers_contracts/input_scenarios/timeout；结果绑定候选、环境及检查定义。

- [ ] 写 test_no_checks_zero_tests_timeout_environment_failure_are_pending：这些情形均不判回归或有效。
- [ ] 写 test_trusted_contract_failure_is_regression：只有可信预期和新增行为失败才 regression_found。
- [ ] 写 test_risk_label_without_all_contract_coverage_is_pending：同标签两个接口只检查一个，missing_coverage包含另一接口。
- [ ] 写 test_changed_candidate_environment_or_script_invalidates：旧证据不能复用；相同镜像不同依赖仍不匹配。
- [ ] 写 test_model_self_report_cannot_verify：模型文本、自改检查或预期不能 verified。
- [ ] 写 test_complete_evidence_verifies_with_scope：构建/原检查/说明/契约覆盖完整才effective_repair=true，输出实际范围。
- [ ] 运行 `.venv/Scripts/python.exe -X utf8 -m unittest tests.test_functional_review -v`，确认失败。
- [ ] 实现可信只读登记与总期限；在构建环境清理前执行，或核对额外环境指纹。保存build-result与functional-result，功能失败不覆盖构建成功/RPM。
- [ ] 重跑通过；小型真实容器验证0测试、超时、配置隔离和分别保存原始日志。

## Task 6：有依据的有限测试迁移

**Files:** 修改 edit_guard.py，新增 tests/test_test_migration.py；复用 Task4/5，不另建判定器。

**Interface:** review_change(name: str, before: str, after: str, migration_evidence: dict | None = None) -> None；新增参数可选，保留原调用兼容。依据由可信登记提供，不能由模型工具透传任意自授权字典。

- [ ] 写 test_mock_kwargs_match_original_call：保留原位置参数/预期，只接受原实现确实传入的新增关键字。
- [ ] 写 test_production_and_test_changed_together_cannot_self_justify：同步削弱实现/测试不得据新实现放行。
- [ ] 写 test_fixture_import_migration_preserves_check_purpose：可信依据下保留原输入、断言目的和测试数量；数量相同但预期削弱仍拒绝。
- [ ] 写 test_removed_algorithm_assertion_or_unproven_expectation_not_equivalent：算法/断言删除或无依据预期变化不自动放行。
- [ ] 运行 `.venv/Scripts/python.exe -X utf8 -m unittest tests.test_test_migration tests.test_reliability_guards tests.test_rpm_optimization -v`，确认失败。
- [ ] 扩展两类有限迁移；无法解析先取得完整文件/视图，仍不能证明则拒绝或pending。迁移通过编辑门槛也必须完整构建和独立核验。
- [ ] 重跑通过；规则不包含Django/Kafka等包名分支。

## Task 7：循环、报告和统一评估

**Files:** 修改 server.py、client.py、batch.py、tools/validation/ten_case_run.py、提示词及三个对应现有测试。

**Interfaces:** 保留原构建字段；增加 functional_review。报告 candidate_build_verified/functional_pending/regressions_found/effective_repairs，后三者是构建通过的功能分类，不能与构建数相加。

- [ ] 写 test_build_success_with_regression_continues_within_budget：反馈预期/实际/修改位置，继续修正但不重置30轮/3候选。
- [ ] 写 test_pending_without_check_finishes_pending：没有可执行检查不无限请求；缺说明且仍有预算只补说明/重做证据，不无谓重建相同候选。
- [ ] 写 test_cached_build_does_not_imply_functional_verification：复用构建时重新核对功能证据；无效证据不能升级。
- [ ] 写 test_report_separates_build_function_and_legacy：旧报告未核验，真实构建日志和RPM保持，计数不重复。
- [ ] 运行 `.venv/Scripts/python.exe -X utf8 -m unittest tests.test_local_repair_loop tests.test_local_batch tests.test_ten_case_run -v`，确认失败。
- [ ] 接入唯一状态机、配置传递和提示词；读取最终报告由程序保存，不让模型猜报告路径。
- [ ] 重跑通过，再开启现有Docker保护测试所需配置，运行 `.venv/Scripts/python.exe -X utf8 -m unittest discover -s tests -q`；记录实际通过/跳过/失败，不以未执行Docker测试冒充通过。
- [ ] 冻结源码哈希；在新目录评估通用合成样本、六份坏候选及少量正常兼容正样本。负样本不得有效，不能执行时pending而非假回归。
- [ ] 使用原始输入评估 pyp、junos-eznc、exiv2、jellyfish、django-tastypie、kafka-python、pyroma、PyKMIP、Js2Py、cage；只有当轮原失败匹配才进入模型。
- [ ] 保存模型/依赖/镜像/宏指纹、输入/日志/产物哈希、探查/核验/构建耗时和预算；与历史十例同口径比较，报告待核查及检查覆盖缺口。
- [ ] 保存结果与限制，不承诺十例全成功，也不由十例推断全部31例能力提升。

## 合并与风险自检

- 原方案五类失败与四项质量措施分别归入七任务；准备和环境查询共用额度，功能判定/报告只实现一套。
- 所有跨任务接口、候选哈希及功能状态统一；真实批量入口路径已纠正。
- 可靠依赖判断、具体契约覆盖、环境一致、正负样本、缓存失效均有明确否定测试。
- 工具流程可行性高；复杂迁移和功能预期覆盖存在边界，以pending表达，不扩建通用证明平台。
- 成本算术上限与成功数解释见合并设计的“风险与控制”；功能核验可能使有效数暂降。
- 实际执行记录以上述状态和最终证据报告为准；下述原始步骤不是逐项执行日志。
