# 独立代码评审与修复

2026-10-26，独立只读reviewer审查完整代码、schema、测试和规范。未改工作区或分支，未运行Agent、模型、VM、真实构建或官网。初始55项测试通过，额外合成探针发现6项重要问题；未发现Critical。以下全部用回归测试先复现，再修复。

| 问题 | 修复及验证 |
| --- | --- |
| 历史导入轮次可能归入当前Agent | imported_agent_from保留为historical_agent；完整检查也不能计当前L/S。test_imported_round_with_full_checks_cannot_become_current_agent |
| simulation缺失或错误类型被接受 | 严格bool并与实验一致。test_real_inputs_need_a_strict_false_simulation_marker |
| 前轮选包未知时后轮官网成功被计入 | 所有后轮选包都受前轮未知约束。test_unknown_first_round_cannot_select_last_failure_for_official_score |
| 净修改条件错误地影响最早通过选包 | 选包通过与L资格分开。test_unmodified_first_pass_is_selected_before_modified_second_pass |
| 无效更正或半写新输入沿用旧成功 | 保存未验证观察，按Case及统计侧标待定；未知范围保守处理。test_invalid_corrections_do_not_preserve_old_success、test_half_written_new_official_input_does_not_preserve_old_success、test_unknown_input_scope_conservatively_pending_both_sides |
| import指针可能覆盖输入 | 读取前拒绝输入与store写入命名空间重叠。test_store_pointer_cannot_overwrite_referenced_proof |

评审还指出selection与book、附件之间的绑定缺口。按实际影响将它提升为需修复问题：即使目前不增加S，也不能错误归属queued回执。已核对book版本、Agent ZIP、唯一Case/轮次、树/DSC和完整附件；空附件不再通过。test_legacy_selection_digest_is_distinct_from_file_hash同时验证正确旧摘要及错误轮次/候选/附件拒绝。

最终63项统计测试全通过（35.651秒）。没有遗留Important，没有延期Minor。Declined to judge为空。按inline执行流程，以回归测试和全套测试完成修复验证，没有重复发起第二轮评审。
