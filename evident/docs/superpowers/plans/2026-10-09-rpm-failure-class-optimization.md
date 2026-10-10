# RPM Agent 通用失败类别优化实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 改进根因反馈、依赖纠错、RPM 补丁协调、测试兼容迁移和环境/API事实支持，处理十例失败反映的问题类别。

**Architecture:** 在现有 server/client/Docker 修复流程中增加有限的证据提取与诊断工具，复用原始候选、预算和构建结果。测试迁移与最终成功判定使用已有通用防功能退化计划，不产生包名特判或并行的一套质量系统。

**Tech Stack:** Python/unittest、MCP、RPM/rpmspec、zypper、strict-docker、RISC-V、Python3.13。

**Spec:** ../specs/2026-10-09-rpm-failure-class-optimization-design.md

**Related plan:** 2026-10-09-rpm-functional-regression-lean.md

**Status:** 2026-10-09 已合并到 [统一实施计划](2026-10-09-rpm-repair-quality-merged.md)。本文件保留作背景，不再独立执行；不表示已经修改代码或启动模型请求。

## Global Constraints

- RISC-V RPM、strict-docker、/usr/bin/python3.13 不变。
- 每包累计 30 轮逻辑模型调用、最后 8 轮优先修改/验证、最多 3 次不同候选实际构建不变。
- 每包最多 2 次额外准备/环境探查操作，每次上限 300 秒；实际构建自身的 %prep 不受这个额外操作次数约束。
- 默认优先展示最多 8 组错误及 30000 字符上下文；原始字节日志保持完整并记录 SHA256。
- 原数据、历史候选、旧报告及现有未提交修改不被覆盖。新一轮使用新目录。
- 不新增旧 Python/旧依赖退路，不删断言/跳过测试，不让模型自行认可等价迁移或有效修复。
- 构建通过与功能结论分开记录。缺少可靠证据保持功能待核查。
- 实施使用已有工作区隔离，由主 agent 顺序进行；不顺带提交既有未提交修改。

## Review Focus

- 镜像下载 404 后恢复、最终编译失败：摘要应保留编译主因，不把 404 当唯一根因。
- 不存在依赖与网络/仓库故障：只有明确候选依赖错误可继续，真实基础设施故障独立报告。
- 条件 Patch/%autopatch/复杂 %prep：静态猜测不能代替目标环境实际应用。
- 改业务代码再同步改 Mock 预期，或删 fixture 功能以通过测试：不能通过原实现证据核验。
- 同一镜像但不同依赖版本、旧日志或旧准备视图：不能当作当前候选的接口事实。

## 文件结构

新增小模块：

- tools/validation/failure_evidence.py：从完整日志提取失败阶段、具体错误和可纠正类别。
- tools/repair/rpm_prepare.py：准备操作记录、Source/Patch上下文与只读准备视图。
- tools/validation/build_facts.py：收集/读取受控版本、路径和接口事实及环境指纹。
- tests/test_failure_evidence.py、tests/test_candidate_dependency.py、tests/test_rpm_prepare.py、tests/test_build_facts.py：对应回归。

修改现有模块：

- server.py、client.py：工具暴露、事实反馈、准确停止/继续策略与探查预算。
- tools/validation/docker_build.py：一致 define、结构化阶段标记、环境事实及错误类别。
- tools/repair/edit_guard.py：证据支撑的有限测试迁移；与 candidate_review/functional_review 合并。
- utils/prompts/merged_prompt_loop.txt：最新失败证据驱动修复，说明修改层和接口契约。
- tools/validation/batch.py、ten_case_run.py：报告新增失败类别和探查计数，共用功能结论。

## Task 1：最终根因与上下文优先

**Interfaces:** summarize_failure(log_path: Path, candidate_sha256: str, exit_code: int | None) -> dict，返回 stage/failure_class/error_groups/log_path/log_sha256/candidate_sha256/truncated，不调用模型。

- [ ] 写 test_recovered_download_error_does_not_hide_compile_failure：包含 404、下一镜像 done、随后编译 error 的日志，主阶段为 %build 且首组包含实际编译错误。
- [ ] 写 test_test_failure_keeps_names_and_assertion_context：输出失败测试名和相关断言，不仅返回 Bad exit status。
- [ ] 写 test_patch_failure_keeps_patch_and_target：保留最后应用的补丁文件、目标文件和 hunk 失败证据。
- [ ] 写 test_unknown_log_is_not_guessed_from_exit_code：没有可靠阶段信息返回 unknown。
- [ ] 写 test_bounded_summary_preserves_complete_log_hash：8组/30000字符限额不修改完整日志，明确 truncated。
- [ ] 运行 `.venv/Scripts/python.exe -X utf8 -m unittest tests.test_failure_evidence -v`，记录 RED。
- [ ] 实现提取并让 log_anomaly_detection_tool 优先返回该结构；历史异常块保留为可选辅助信息。提示词优先具体根因，不额外请求分析模型。
- [ ] 运行同一组测试记录 GREEN；对已保存失败日志只读检查摘要覆盖。

## Task 2：依赖核实与可纠正错误继续修复

**Interfaces:**

- Docker 结果增加 failure_class、recoverable、dependency_evidence，原 status/log/artifact 字段保留。
- 明确候选新增/改变依赖且仓库查询有效、无提供者时：status=failed，failure_class=candidate_dependency_missing，recoverable=true。
- 基础设施错误保持 environment_error/timeout，recoverable=false。

- [ ] 写 test_rpmspec_and_rpmbuild_use_same_defines：同一 Python flavor/架构 define 用于查询和构建。
- [ ] 写 test_new_missing_dependency_is_repairable：已确认仓库健康、候选新增依赖无提供者，程序继续接收新候选。
- [ ] 写 test_repository_failure_is_not_candidate_error：刷新失败或安装网络错误仍为基础设施故障。
- [ ] 写 test_original_missing_dependency_is_not_new_candidate_error：原环境依赖故障不能误归模型候选新增错误。
- [ ] 写 test_changed_candidate_can_retry_without_resetting_budget：新哈希可以验证，相同哈希复用失败证据，最多三份实际候选。
- [ ] 运行相关新测试及 tests.test_local_repair_loop，记录 RED。
- [ ] 修改 Docker 分类与 server/client 的终止策略，取消只因候选可纠正错误就永久复用终止结果；不给所有 environment_error 开重试口子。
- [ ] 核对 zypper 提供者信息只在有证据时反馈，不能根据模块名拼接发行版包名。
- [ ] 运行测试记录 GREEN，用受控不存在依赖 fixture 检查真实类别；不对原数据添加该错误。

## Task 3：准备后源码与补丁链协调

**Interfaces:** prepare_candidate_tool(input_dir: str, package_name: str) -> str，返回候选哈希、实际准备状态、补丁上下文、只读准备视图位置/哈希、完整日志及已用探查次数。

- [ ] 写 test_existing_patch_conflict_is_reported_before_api_guessing：准备失败明确标为补丁冲突，不伪装成编译或 API 错误。
- [ ] 写 test_prepared_view_is_read_only_and_bound_to_candidate：模型不能编辑准备视图作为正式提交，旧哈希视图失效。
- [ ] 写 test_conditional_patch_chain_uses_real_rpm_context：宏/条件未知时不能静态宣布准备成功。
- [ ] 写 test_prepare_does_not_remove_or_ignore_original_patch：错误补丁不能通过删除、模糊应用或忽略退出码绕过。
- [ ] 写 test_prepare_and_environment_probe_share_two_call_cap：额外准备/环境探查总数最多2，每次最多300秒，不重置模型预算。
- [ ] 运行 `.venv/Scripts/python.exe -X utf8 -m unittest tests.test_rpm_prepare -v`，记录 RED。
- [ ] 实现目标环境中的真实 %prep 与只读视图，复用已有容器所有权/超时清理和字节日志；模型仍通过原候选 spec/源码/现有补丁写入正式修改。
- [ ] 更新提示词：先确认准备后实际源码，再选择修改原源码或补丁层，协调另一层；后续必须完整构建。
- [ ] 运行测试记录 GREEN，用合成带条件和冲突的 RPM fixture 验证；不人工修写十例源码。

## Task 4：合理测试兼容迁移

**Interfaces:** review_change 的兼容判断增加受控迁移依据；依据绑定原输入、候选、相关原实现及检查目标，模型不能自己生成授权。复用防退化计划的功能核验和四类结论。

- [ ] 写 test_mock_added_keywords_match_original_implementation：保留原位置参数与断言，仅接受与原实现明确调用对应的新增关键字。
- [ ] 写 test_changed_production_and_matching_test_do_not_self_justify：不能先改实现，再靠新实现证明修改测试合理。
- [ ] 写 test_fixture_migration_preserves_inputs_assertions_and_test_count：有可信依据才放行，原输入、断言和测试数量保留。
- [ ] 写 test_removed_algorithm_or_assertion_is_not_automatically_equivalent：删除密码算法、异常检查或改变预期不自动放行。
- [ ] 写 test_unproven_test_migration_is_not_effective_repair：证据缺失时保持拒绝/待核查，不自动有效。
- [ ] 运行新测试和 tests.test_reliability_guards、tests.test_rpm_optimization，记录 RED。
- [ ] 实现两类有限迁移；准备视图或完整文件用于核对无法解析的补丁测试片段。迁移依据可复用于同类包，不写 Django/Kafka 包名条件。
- [ ] 通过独立契约核验检查迁移等价性；避免全面放开测试修改。
- [ ] 运行测试记录 GREEN。单独记录仍无法证明的迁移，不宣称所有规则限制均已解决。

## Task 5：环境/API事实支持与适配迭代

**Interfaces:**

- collect_build_facts(context: dict) -> dict：登记 candidate_sha256、image_id、RPM define、Python/编译器、相关依赖版本、路径及环境指纹。
- inspect_build_environment_tool(input_dir: str, package_name: str, kind: str, query: str) -> str：kind 仅允许 dependencies/files/python_api/pkgconfig/header；查询受限，不接受 shell 命令。
- 新动态准备/环境查询共用 Task3 的2次/300秒额度。读取已收集事实不重复运行探查。

- [ ] 写 test_file_query_returns_real_lib64_path：读取实际文件列表，不拼接 /usr/lib 或猜测路径。
- [ ] 写 test_api_fact_is_bound_to_actual_dependency_version：保留版本与来源，不能用另一环境的签名作为当前证据。
- [ ] 写 test_query_does_not_execute_shell_or_import_on_host：拒绝任意命令，候选模块不在宿主执行。
- [ ] 写 test_old_environment_facts_are_marked_stale：依赖/候选变化后旧事实不能视作当前环境已确认。
- [ ] 写 test_symbol_existence_does_not_mark_functional_success：仅发现 API 存在不能自动判功能等价。
- [ ] 运行 `.venv/Scripts/python.exe -X utf8 -m unittest tests.test_build_facts -v`，记录 RED。
- [ ] 实现有限事实收集、查询和上下文输出，记录每轮尚未解决的具体错误；与通用功能风险核验连接。
- [ ] 运行测试记录 GREEN；真实探查结果不能启动新一轮不受预算约束的模型调用。

## 合并后的统一测试计划

- [ ] 与防功能退化计划合并后一次性实施。顺序：Task1/2/3 → 通用修改说明/风险/功能判定 → Task4/5 → 共用汇总。
- [ ] 模块回归和完整现有 unittest 通过后，冻结新代码哈希，在新目录运行真实评估。
- [ ] 同类合成输入更换包名仍触发同样规则；这是通用能力验收，十例结果不是唯一证据。
- [ ] 十例清单：pyp、junos-eznc、exiv2、jellyfish、django-tastypie、kafka-python、pyroma、PyKMIP、Js2Py、cage。从原始失败输入开始，不人工预先修补。
- [ ] 逐例重新确认原失败是否匹配；当轮匹配的案例进入模型，同一模型/预算/目标Python，完整保存版本事实及原始日志。
- [ ] 已有六份坏候选作为质量负样本，验证不会因流程放宽被误计有效；有可靠证据才标回归，否则待核查。
- [ ] 小量既有有效兼容迁移候选作为正样本，确认新门槛不会把所有正常修复一律拒绝。
- [ ] 汇总原失败复现、模型进入、候选构建通过、功能待核查、发现回归、有效修复和预算耗尽/工具拒绝次数。
- [ ] 与历史十例按实际错误类别及同口径结果比较，保留环境变化、模型随机性及验证覆盖范围限制。
- [ ] 模型仍无法修好的案例如实归因。此计划不包含人工代写十个补丁来替代 agent 测试结果。

## 计划自检

- 五类失败均有对应改造及否定测试；规则不按十个包名写死。
- 可纠正依赖错误与真正基础设施故障严格区分。
- 实际 %prep、完整构建、可信功能核验分别提供证据，互相不替代。
- 诊断与探查有固定额度，不隐式重置30轮/3候选预算。
- 本文件与防退化计划共用质量标准，合并后才修改和测试。
- 当前交付只有文档，未执行重建、模型修复或人工包修改。
