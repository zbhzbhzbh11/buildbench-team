# RPM 通用防功能退化实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让现有 RPM agent 记录修改理由、按差异识别风险、接受独立功能核验，并分开记录构建事实与功能结论。

**Architecture:** 在现有修复、构建和报告流程中增加两个小模块：候选差异/风险记录与功能证据/结果判定。模型提供说明，程序依据可信检查计算功能结论。和十例失败优化共享同一个候选、预算、实际构建结果及反馈循环。

**Tech Stack:** Python、unittest、现有 MCP 工具、strict-docker、RISC-V RPM、Python3.13。

**Spec:** ../specs/2026-10-09-rpm-functional-regression-lean-design.md

**Status:** 2026-10-09 已合并到 [统一实施计划](2026-10-09-rpm-repair-quality-merged.md)。本文件保留作背景，不再独立执行；尚未实现或启动模型补测。

## Global Constraints

- 修复对象继续为 RISC-V RPM，验证继续使用 strict-docker 和 /usr/bin/python3.13。
- 每包累计逻辑模型预算 30 轮，最后 8 轮优先修改与验证；不同候选实际构建仍最多 3 次。
- 每项检查默认超时 120 秒，每候选功能核验总预算 300 秒。
- 保留原始数据、历史候选、旧报告及现有未提交修改。新一轮使用新输出目录。
- 候选及模型不能改写独立检查、预期和可信登记配置。模型报告不能自行宣告有效修复。
- 缺少证据、0 测试、核验超时或环境错误均为功能待核查。
- 当前不执行本计划。合并后由主 agent 顺序实施，新增测试先 RED 后 GREEN；不顺带提交既有未提交修改。

## Review Focus

- 构建通过但没有可信功能检查：必须待核查，不能默认有效。
- 候选在验证后再次修改，或旧核验来自不同依赖环境：旧结论必须失效。
- 可信检查运行不了与契约检查确认错误：前者待核查，后者才是回归。
- 模型删除接口但声称无影响、或给自己编写宽松测试：风险识别和有效判定必须独立。
- 通用规则遇到不能解析的 C/C++、Python 或补丁片段：记录未知风险，不能据此默认低风险。

## 文件职责

新增：

- tools/repair/candidate_review.py：原输入与候选差异、有限风险标签、修改说明和候选哈希绑定。
- tools/validation/functional_review.py：可信检查登记/执行接口、证据覆盖和功能状态判定。
- tests/test_candidate_review.py、tests/test_functional_review.py：相应回归测试。

修改：

- server.py：新增修改说明工具，候选验证返回风险与功能证据。
- client.py：接收功能失败反馈，避免构建成功就直接认定有效修复。
- tools/validation/docker_build.py：在实际构建环境内执行受控核验，分别保存构建与功能日志。
- tools/validation/batch.py、ten_case_run.py：保留构建指标，增加功能分类与计数。
- utils/prompts/merged_prompt_loop.txt：要求说明修改理由、受影响功能及核验目标。
- config/paths.yaml：加入核验开关、超时及可信检查配置，并由 batch 传递该配置。

## Task 1：候选差异、风险与修改理由

**Interfaces:**

- build_candidate_review(original_dir: Path, candidate_dir: Path) -> dict：返回 candidate_sha256、changed_files、risks 和 uninspectable_files。
- bind_repair_intent(review: dict, changes: list[dict]) -> dict：每项说明包含 file、reason、affected_functions、suggested_checks；返回与候选哈希绑定的说明及遗漏项。
- record_repair_intent_tool(input_dir: str, package_name: str, changes: list[dict]) -> str：保存说明，不接受通过/失败结论或任意执行命令。

- [ ] 写 test_public_api_removal_marks_contract_risk：删除公共兼容入口后包含 api_contract 或 removed_behavior，模型说明不能消除该风险。
- [ ] 写 test_unknown_source_is_not_low_risk：不可解析的实质修改含 unknown_semantics。
- [ ] 写 test_intent_is_bound_to_candidate_hash：提交后再修改候选，旧说明不能用于新候选。
- [ ] 写 test_archive_diff_does_not_follow_external_links：归档成员差异只读检查，不能访问外部链接目标或改写原输入。
- [ ] 写 test_risk_rules_are_not_package_name_specific：同一代码差异放入不同合法包名，得到相同风险类别。
- [ ] 运行 `.venv/Scripts/python.exe -X utf8 -m unittest tests.test_candidate_review -v`，记录 RED。
- [ ] 实现有限风险规则、说明工具与提示词；不加入全面语义分析。
- [ ] 运行同一组测试记录 GREEN，并检查说明文件保存于运行目录而非 RPM 输入。

## Task 2：可信功能核验和结果判定

**Interfaces:**

- run_registered_checks(context: dict, review: dict, executor) -> dict：只执行 context 中已登记的检查；登记项含 ID、脚本哈希、预期依据、覆盖标签和超时。
- classify_functional_review(build: dict, review: dict, checks: dict) -> dict：返回 status、effective_repair、missing_coverage、reason 和 candidate_sha256。
- 功能 status 固定为 pending、regression_found、verified；构建通过仍由原 build.status/artifacts_checked 表达。

- [ ] 写 test_successful_build_without_checks_is_pending：构建成功但没有检查，status=pending 且 effective_repair=false。
- [ ] 写 test_proven_contract_failure_is_regression：可信检查确认契约失败，status=regression_found。
- [ ] 写 test_check_environment_failure_is_pending：脚本启动失败或环境不匹配不能判回归。
- [ ] 写 test_changed_candidate_invalidates_evidence：检查哈希与当前候选不一致即 pending。
- [ ] 写 test_uncovered_risk_prevents_verified：部分标签未覆盖即 pending。
- [ ] 写 test_model_self_report_is_not_verification：模型提交 success 或自改预期不能得到 verified。
- [ ] 写 test_same_image_different_dependency_fingerprint_is_pending：额外核验环境不能只比基础镜像。
- [ ] 写 test_complete_trusted_evidence_can_be_verified：构建证据、原检查保留、风险覆盖及核验结果完整才 effective_repair=true。
- [ ] 运行 `.venv/Scripts/python.exe -X utf8 -m unittest tests.test_functional_review -v`，记录 RED。
- [ ] 实现判定器和受控核验接口；检查必须在真实候选环境执行，配置与脚本只读。
- [ ] 分别保存 build-result.json、functional-result.json 和原始字节日志；功能检查失败不改写真实构建退出码。
- [ ] 运行同一组测试记录 GREEN；用小型受控 Docker fixture 检查真实执行、超时及 0 测试处理。

## Task 3：接入修复循环和四类统计

**Interfaces:**

- 构建结果增加 functional_review 字段，旧 status/artifacts_checked/source_sha256 含义保持不变。
- 客户端根据功能结论决定继续纠正还是结束；effective_repair 从程序核验产生，不从模型文本解析。
- 汇总增加 candidate_build_verified、functional_pending、regressions_found、effective_repairs。
- 后三项是构建通过案例的功能分类，不能与构建通过数相加求总数。

- [ ] 在 test_local_repair_loop 中新增 test_build_success_with_regression_continues_repair，核对回归输入/预期/实际反馈给模型。
- [ ] 新增 test_pending_without_available_checks_finishes_as_pending，避免无限循环索取不存在的核验。
- [ ] 新增 test_functional_retry_obeys_original_budgets，不重置 30 轮及 3 次构建限制。
- [ ] 在 test_local_batch/test_ten_case_run 新增 test_build_and_functional_counts_are_separate，确认原构建日志/RPM证据仍保留。
- [ ] 运行上述测试得到 RED。
- [ ] 接入 server/client/batch/ten_case_run、配置传递和提示词；旧报告缺少功能字段按未核验处理，不能自动升级有效修复。
- [ ] 运行测试得到 GREEN；检查候选变化后所有旧功能证据失效。

## Task 4：合并与验证

- [ ] 将本计划与十例失败优化计划合并，统一候选身份、错误分类、预算、日志和结果字段，避免重复开发两个核验器。
- [ ] 实施顺序：错误反馈/依赖/补丁链等基础修复 → 本计划的风险与判定器 → 必要测试兼容迁移 → 共用报告 → 一轮评估。
- [ ] 启用原有 Docker 环境保护测试，运行 `.venv/Scripts/python.exe -X utf8 -m unittest discover -s tests -q`；对失败定位修复后再进入真实评估。
- [ ] 用现有六个坏候选作为负样本，核对不会误计有效修复。预期依据明确时确认回归；环境不能复现时如实待核查。
- [ ] 用已认可的兼容迁移候选作为正样本，确认不会一律阻断合理修复。
- [ ] 在新目录使用十例原始失败输入补测 agent；按当轮原失败匹配情况决定进入模型，不从历史坏候选继续加工。
- [ ] 记录十例原始失败复现数、构建通过数、功能待核查数、回归数、有效修复数、主要失败原因及实际预算。
- [ ] 与历史十例同口径比较，检查原输入/产物/日志哈希，并保存新的源代码哈希；不覆盖 2026-10-08 结果。
- [ ] 保存结果及限制。十例仍未修好时逐项归因，不人工代写包补丁冒充 agent 能力提升。

## 合并时需要保留的决策

1. 功能风险是核验触发条件，不是直接拒绝所有 API、返回值或测试修改。
2. 扩展测试兼容规则必须有原检查目的的依据，不能用“新版不一样”解释删除断言。
3. 候选新增不存在依赖应反馈给模型纠正；Docker/仓库/API真实故障仍独立报告。
4. 补丁链冲突及 0 测试属于未完成验证，不能被功能判定器绕过。
5. 十例实际成功数只能由新测试给出，不预先承诺全成功。

## 计划自检

- 四项用户要求均对应具体任务；没有把六个包名作为风险识别规则。
- 无可信检查时明确 pending；模型不能自行写入 verified。
- 基础构建成功与功能结论独立，避免再次混淆统计。
- 与十例优化共享流程、预算和输出，先合并再修改测试。
- 此次交付只有设计和计划文档；产品代码、原数据、候选与历史结果均未修改。
