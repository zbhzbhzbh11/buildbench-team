# 组织者反馈稿（仅准备，未发送）

我们正在校准公开开发Case的本地验收，希望减少同一候选“本地通过、Development Validation失败”。本轮未调用官网模型、未上传新任务。

已用锁定DEB和实际Runner完整复现两份sedlex的cma/cmxa对象格式错误、eegdev的-fno-cf-protection错误；eegdev正例和v2ray历史官网通过候选在本地保持通过。仍需以下公开开发条件协助核实：

1. 请提供附件所列21份精确buildconfig，以及kdsoap/xsimd两份manifest的官方获取路径。期望SHA见[buildconfig缺料附件](feedback-v18-missing-buildconfigs.csv)和[manifest缺料附件](feedback-v18-missing-manifests.csv)。DEB已全部核验，不需重复依赖大包，不请求隐藏评测材料。
2. esbuild两份同候选官网先报Go lfstack.push，本地锁定Go1.18.2原生构建通过，后在离线Wasm模块代理访问处失败。请提供目标执行CPU/架构、仿真器版本与参数、Go env/module/network策略及完整首错前阶段日志。我们没有将不同首错算作环境已对齐。
3. pyfftw官网超时片段仍有测试进度。本地锁定默认pybuild执行Python3.8和3.7，旧本地只3.8。请补完整测试命令/解释器集合、每套开始结束与进度，以及CPU配额、affinity可见数、线程环境、内存/swap和仿真条件，以区分测试范围与性能差异。没有仅凭耗时认定资源原因。
4. 已知新任务4小时包含准备、旧任务保留已保存预算；请补上述原任务实际预算及准备/构建/测试/产物的计时起止事件。若可公开实际入站DSC或源包SHA，也有助于独立核验服务器输入。

对应已有任务：DV-20261014T173511Z-0d496a33、DV-20261015T105533Z-54379012、DV-20261016T010744Z-d6e81be2。逐候选包SHA、DSC、Case ID和任务关联见随附重放索引。官网没有公开服务器SHA，目前只证明本地上传包与任务关联。

希望先补原任务诊断，不为增加样本数重复上传。仅当旧任务不能提供所需信息且新任务能返回额外诊断时，再安排已准备的esbuild+pyfftw两Case合并校准源包；本轮没有自动发送或提交。
