# EvidenT 官网反馈多轮实验

本分支从最新 main 26b5725 创建。迁入范围：

- `agents/evident-buildbench`、`tools/evident_eval`、固定 24 例清单来自
  6a3eeb16ce38c3431a3345091e711958cdf6db5c。迁入时 Agent 与
  12f158de78ec76cbf085905b08b594f8fa2767d5 一致；宿主包含其后验证修复。
- 累计质量规则 `quality.py` 来自已验证宿主 388a303f1e51f571bbcba9e9bbf8649fe6c91f89，
  SHA256 `7536a3d2e04a33096216f986222d652eee723a89422448b93c7ba87e8f68b4e4`。
  没有迁入旧诊断器或历史成功补丁。

## 运行合同

新模式 `controlled_runtime.delivery_policy=after_delivery`，`max_build_attempts=0`，
`max_tool_rounds_per_attempt=30`，`external_max_rounds=3`，Agent 每轮 1200 秒，
单请求不超过 min(配置超时、600、剩余 Agent 时间)。没有 HTTP 请求次数上限。
初始化、模型、工具与交付在 Agent 计时内；官网构建、排队、下载独立计时，缺失时间记未知。
正式轮数尚未公告；三轮来自用户参考论文的实验合同，20 分钟是本地设置。

入口正常 `finish` 才可交付。检查工具不构建、不结束 Agent，也不返回成功。
旧 `candidate_first` 与同步模式、测试保留。旧报告不改，LongCat 已停止队列不恢复。

官网每团队一次只能运行一个 Development Validation 任务。这是服务容量限制。
Case 的自动修复按各自可信终态独立推进；新上传受该实际服务限制约束，不取消或重复提交旧任务。

## 证据与恢复

`run-config.json` 与 `freeze.json` 完全一致。冻结 Agent ZIP、宿主、原档案和清单 SHA、
模型协议及费率、预算基线、Smoke 和日志归档核验回执。每 Case 每轮独立目录。
首轮从原始档案干净提取；后轮重新解包上一轮实际交付并被验收的同一 DSC 及附件。
不重新应用已生效 quilt 补丁；打包元数据差异和 Agent 树身份分别保存。

每轮保留完整已观测轨迹、源码包、往返解包树、原始源码身份、轮次起始候选身份、日志 SHA、
修改与失败历史、累计 diff、累计质量检查、Agent 时间和费用。环境错误、超时、待定、交付失败
不会自动当作普通编译失败。通过但质量待审单列，停止自动续轮。
超时需记录 preparation/compilation/tests/unknown；有源码问题及完整可用诊断上下文才可续轮。
不完整或不能诊断的片段不作续轮依据；官网原始超时判定保持。

上传包仅含候选 DSC 与完整附件。`round-N-<identity>-upload-intent.json` 在上传前生成；
真实官网回执单独保存。不确定上传结果时只对账，不自动重复提交。
每轮可有多个独立上传批次。`rounds.json`、`round-table.json/md`、`case-totals.json` 和
`handoff.json` 是续接入口。进程启动前先记 claim；中断后只恢复已完成回执，否则保留现场待审，
不重新调用模型、不覆盖历史产物。

```sh
python3 -m tools.evident_eval.platform_rounds run RUN --native NATIVE --round 1
python3 -m tools.evident_eval.platform_rounds bundle RUN --round 1
# 官网实际上传后，以包含 upload_id、task_id、ZIP SHA、Case ID 和原始证据的回执登记
python3 -m tools.evident_eval.platform_rounds upload-receipt RUN --round 1 --receipt RECEIPT
python3 -m tools.evident_eval.platform_rounds feedback RUN --receipt CASE_RECEIPT
python3 -m tools.evident_eval.platform_rounds run RUN --native NATIVE --round 2
```

命令不调用官网私有 API，也不代替人工核对官网回执。回执必须来自实际官网观察和下载，
不能为了开门禁编造 JSON。官方未提供服务器源码独立下载 SHA 时，应明确其身份核验边界。

## 费用与资格

共享账本累计上限经此次明确授权从 100 提至 200 元。原账本同锁迁移只改上限，保存迁移前
SHA、完整记录前缀及写前意图。未知预留全部保留；旧 100 元配置仍受原约束，不能偷偷扩大。
每请求同锁检查共享与实验新增预算并保守预留；不足时停止。用量估算不冒称服务商账单。

Smoke 必须是受测 ZIP 自己的模型接入、Agent 执行、最终构建三阶段通过；官方费用未知单列。
付费前还必须成功完成一次已有失败任务日志的下载、读取及任务/Case/上传候选身份归档核验。
日志缺失、无法诊断的截断或仅环境错误均不能自动续轮。代码与本地 synthetic fixture 测试
不能代替官网资格。不确认最终版本，不替换稳定基线。


## 开发实验统计说明（2026-10-22修订）

统计按[官网评分规则](https://matrix.cstcloud.cn/build-bench/rules.html?lang=zh#evaluation-scoring)第5.1、5.2、5.4节区分开发验证、正式评分与本地审查。详见[当前统计修订](platform-rounds-statistics-revision-20261022.md)。旧运行时quality_pending还包含未修改通过，不能把它直接算作本地质量不通过或正式no_fix。新离线统计按最初原始源码到当前候选的累计差异重新审查；历史标记保留，但已实际消除的问题不永久继承。冻结Agent与执行控制器未因本次统计修订改变。


2026-10-22只读续接：第二轮官网已完成，7例4通过3失败；截至第二轮累计官网构建通过12/24＝未修改2＋本地审查确认9＋有修改待审1＋有修改本地不通过0。完整终态、逐Case证据、时间与费用见[第二轮终态统计快照](platform-rounds-round2-terminal-statistics-20261022.md)。上一统计修订快照原样保留，第三轮未运行，本结果不是正式排行榜成绩。


2026-10-22第三轮已恢复：raa、lib2geom、xsimd三例正常交付，并仅一次提交官网DV-20261022T045459Z-39767fdc。当前排队待定，累计确认仍12/24。完整证据与续接见[第三轮进展](platform-rounds-round3-progress-20261022.md)，不把已提交写成已完成。
