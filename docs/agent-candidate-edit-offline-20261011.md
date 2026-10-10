# Agent 0.4.10 候选交接与诊断纠错离线回归

继续 `feature/fullfile-evident-success-first`。本轮修复0.4.9真实冒烟中的两条失败轨迹：诊断字段类型被拒后重复读取完整已有事实；有效候选计划形成后继续用未登记gap重复读取，始终没有编辑。

字段纠错回执增加本地schema的预期类型与约束，不回显拒绝值。待办纠错时，完全当前可见的重复源码/日志读取被拒；必要遗漏、过期刷新和合法新问题保持。候选交接给出有界字段映射，模型仍须提出`new_text/content`，计划记录不改源码。

当前有效候选无open gap、原文和日志实际可见时，模型的真实请求仅提供`apply_edits`、`record_diagnosis`与`finish`。待办纠错且已观察事实全部仍可见时使用同一子集。范围在每次真实重建后重新计算；独立重交诊断可以修订判断、登记真实缺口，并在下一轮恢复读取。该子集不是finalize，仍保留真实正常请求与最小finish的Token/CNY联合容量检查。最后一次或容量不足仍仅finish。非法参数、重复ID、截断、gap授权、源码覆盖/SHA/事务和保护规则不放宽。

新增28项正式回归，真实RED/GREEN和集成失败保留。初次正式全量346项中唯一旧`FinishRuntimeTests.test_candidate_recovery_survives_compaction_and_finishes_independently`依赖旧拒绝动作集合；更新为本次更早的工具范围拒绝，并加强四次拒绝、仅初次两个读取成功、第5次真实编辑、第6次独立finish、所有调用ID配对的断言。未删除测试。独立审查指出SYSTEM与允许改判的路径冲突，已同步；修正前四套全量通过证据也保留，不作为最终字节证明。

最终停编四套新全量均退出0：Windows Python3.11.7正式346/跳过4、宿主58/跳过1；Docker Linux Python3.11.9正式346/跳过1、宿主58/无跳过。原始日志、命令、真实运行HEAD与55个受测文件SHA保存在仓库外 `tmp/candidate-edit-offline-final-20261010T162600Z`。实际运行HEAD为`001d91aaa99f8f964b420cb843d5848cae5d25ae`，未把未提交测试时间伪改成新提交；提交后另绑定Git快照。统一POSIX摘要为 `98f06b02c6e84f5a01434e01d577ade69bb42f598cdc64e2c3b9d0f40b18a4ea`。Python版本、提交清单与README均为0.4.10。

专项证据为仓库外 `tmp/action-scope-20261011`、`tmp/candidate-convergence-20261011`、`tmp/schema-retry-focus-20261011`。同B真实冒烟和固定三例尚未运行，不能凭离线回归声明目标已修复或扩大到24例。正式Agent与演示Agent分开，Case、原测试、知识库、可信归档和固定样本未改。

用户本轮授权为准备6HTTP/3元，固定三例36HTTP/3元（每例12HTTP/80000Token/600秒，独立1元账本不转移），完整目标构建最多6次（原树3、候选最多3），串行每例一次。旧累计72HTTP/9完整构建/保守1.361568元与全部失败不重置。本报告提交前本轮付费模型/目标构建消耗为0；后续必须同字节打包和冻结、重新冒烟，通过后才跑三例。官方ready此前未通过，未执行新ready，不称包就绪。本轮不自动push、合并main或官方上传。
