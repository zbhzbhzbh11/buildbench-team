# 12f158d实验包 Hosted Smoke

2026-10-21，刚完成DeepSeek原24例的同一份ZIP取得自己的官网Smoke通过结果：**1/1**。模型接入、Agent执行、独立最终构建三阶段均通过。

- 源码：`12f158de78ec76cbf085905b08b594f8fa2767d5`；YAML版本仍为0.1.8，身份是派生实验版。
- ZIP：`f435ecba1da51c4321f77357480ace50ea640255c23e91522e7df00f4956bf27`，26056字节，18个文件。18/18与Git及本地评估冻结逐字节一致，未重打包。
- 提交：`20261021T045547Z-ccab41f0`。
- Run：`hosted-20261021T045547Z-ccab41f0-8cafe5c7faf8`。
- 本地rc.4 `bb check`退出0，官网静态检查通过。本次仅启动一次Smoke，没有重试。
- 官网Agent结果：`completed: model_finish; model_requests=4; model_successes=4`，修改`input/buildbench-hello.spec`。原始失败复现、规范补丁生成及最终验证均通过。

回执、截图、下载的Agent结果、预检及预算快照位于`测试结果/evident12f-hosted-smoke-20261021T045547Z`。结构化记录见同名JSON，含证据SHA。部分附件下载操作超时，完整Agent/构建日志未归档；这属于证据下载问题，不能写成模型或Smoke失败。官方token及费用未知，未记零费用，也未从个人账本推算。

这次资格只关联f435包。旧0.1.8提交`20261020T083019Z-d1f20bf4`的a92包、旧失败及后来通过记录分别保留。本次同时从官网列表看到a92包三阶段通过，不转移其资格。

本地`candidate_first`、v29宿主验收及限时包装不在这个Agent ZIP中。Smoke的hello通过不能证明原24例官网通过率，不能替代功能/ABI审查；本地11/24原结果不变。未运行`bb ready`，不宣称完成全部就绪检查。

稳定`evident-baseline`仍为`31e7d002c6d27dc6d8861c9e6f43951359cd4ab7`。没有修改Agent/Runner，没有确认最终参赛版本。后续保持冻结，是否选择正式版本仍由用户决定。
