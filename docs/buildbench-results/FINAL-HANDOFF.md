# 最终材料与官网终态接线交付

本轮分支`feature/final-evidence-overview`，基线main `26b5725e8e04652ce8f78d9ce29bfcf862f29b82`。代码提交和远端核验记录在本任务输出目录的handoff-v1.json，避免提交文件自引用。

代码版本1.1.0。计分规则仍冻结fe19b62，文档SHA256仍为9ed728144637323fd8c0f614526f6de28d28de666ebaf63beb1815020fb868a7。没有改Agent策略或Runner执行逻辑。

输出根目录：`D:/竞赛/build-bench/统计产物/final-evidence-overview-20261026/`。共享入口仅维护`D:/竞赛/build-bench/交接/coverage-expansion-20261026/scoring.json`。

最终统计截止2026-10-26 11:28:29（Asia/Shanghai）。采用materials-20261026-v2 / coverage-v2 final，catalog SHA256 f77ee92d29f7ee75a15c08ce56fd44becc56484c6a5ecf67c4b4d9b063ec8993。Runner入口runner-acceptance-working-2，尚无final真实export；未读取其working产物。

200例覆盖：19完整、161部分、20本地替代。精确manifest 200，online buildconfig 18，依赖库存证据200，线上原样材料齐备18；路线与构建待Runner final证据。未形成统一200例Agent实验。

Core/Digest独立实验L=0/2、S=2/2、F=0、B=0、Q=2。Core官网确认成功但完整日志仍缺；Digest公开完整输出已归档。本地原观察、历史候选归属及必需检查缺口原样保留。Pilot独立实验L=0/2、S=0/2、F=0、B=1、Q=1。

90项统计测试通过。真实来源重复汇总一致，34个输出文件离线重放逐字节一致，1134份稳定来源文件复核无变化。详情见输出目录测试报告和reproduction-verification-v1.json。模拟200例仅作统计能力验证。

使用文档及同一条可重复增量命令见final-inputs.md。新Runner final出现后运行overview-published；未知或缺少完整实验身份的执行事实仍保持待定。不会新建实验分子、启动任务或回写上游状态。已有报告与旧版交接入口已归档保存。

未完成：真实新Runner export兼容验证、路线接入及其真实构建证据导入。它们依赖上游发布，不阻塞本轮计分代码和当前已发布证据交付。
