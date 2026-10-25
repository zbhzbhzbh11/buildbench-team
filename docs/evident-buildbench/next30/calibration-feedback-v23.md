# 组织者反馈草稿（未发送）

我们正在校准本地验收，使同一候选的结论能预测 Development Validation。已有同候选历史对照覆盖21/24个公开开发Case；目前仍有测试、依赖和资源条件差异。

烦请提供以下公开开发材料或获取路径：

1. [21例精确buildconfig及期望SHA](feedback-v18-missing-buildconfigs.csv)，以及[kdsoap/xsimd的manifest及期望SHA](feedback-v18-missing-manifests.csv)。DEB已全部校验，不需要重新提供依赖大包。
2. sedlex锁定的libjane-street-headers 0.16.0-3对象格式与OCaml4.14.1不匹配；同候选官网报cma/cmxa格式错误，我们已用锁定DEB对象读取复现。请确认这是该公开Case的预期环境故障，及是否有版本化材料更正。
3. esbuild的Go1.18 lfstack.push错误、pyfftw测试超时，以及libunwind的ptrace/SVE差异，需要实际CPU/仿真、capability、cgroup/并发配置与完整阶段日志协助区分。我们不会仅凭耗时或地址推断配置。
4. 新任务4小时包含环境准备这一政策已知。请说明生产计时的实际起止阶段，或提供分阶段时间，以核对本地计时范围。

相关任务包括DV-20261014T173511Z-0d496a33、DV-20261015T105533Z-54379012、DV-20261016T010744Z-d6e81be2，以及libunwind通过任务DV-20261016T145519Z-5ceb3e61。包及逐例证据关联见[校准台账](calibration-ledger-v23.md)。服务器输入SHA未公开，我们只声明上传包与任务关联。

这里只请求公开开发Case的材料和验证合同，不请求隐藏评测材料。草稿没有自动发送。
