# Luna 固定 24 例官方开发验证

上传日期：2026-10-08。任务已创建，官方构建仍在进行。这里记录官方平台反馈，原有本地结果和模型错误分类保留。

## 已提交

- 官方任务：[DV-20261008T074947Z-692de087](https://matrix.cstcloud.cn/build-bench/development-validation-run.html?run=DV-20261008T074947Z-692de087&lang=zh)。
- 数据集：Recommended Development Set，页面版本 `v0.1-target-evidence-20260912T1308Z`，suite ID `development-recommended-v1`。
- 固定 24 例，两个方向各 12 例；网页选择与 ZIP manifest 清单逐例一致。
- ZIP：`submissions/development-validation/gpt56luna-fixed24-20261008/development-validation-gpt56luna-fixed24.zip`，位于仓库外，19,631,191 字节。
- ZIP SHA256：`afa08bed82a35565a23ed49a3b768303e60e15550e7e4f6f3eb9c97c611a15ba`。
- 上传完整 `.dsc` 源码包及其引用文件，共 76 个 ZIP 条目。未上传 Case 元数据、模型日志、补丁文件、Git 目录、密钥或二进制产物。

这份工作树包在 2026-09-30 已生成。本次没有再次改写源码包：逐例核对包名、版本、所有 DSC SHA256 与大小，在隔离 Linux 目录解包后比较全部源码文件内容、符号链接和 Git 可执行位。除 `.pc` 解包元数据及 `dpkg-source --auto-commit` 生成的 quilt 补丁/series 项外，内容全部一致。所有模型改动路径也逐一一致。详见 [preflight.json](preflight.json)。原始 932 份日志/结果摘要仍全部匹配。

## 失败例如何处理

24 例全部提交：13 例正常完成模型阶段的候选补丁，以及 11 例模型错误时留下的最终工作树。其中 9 例没有改动，2 例只写入部分文件。没有按本地成功与否筛选，也没有为错误例生成新修复。

官方网站评估上传工作树的构建情况，不会重新调用模型。因此，即使某个部分改动工作树在平台通过，历史模型状态仍是 `model_error`；分别保留模型状态、本地验证状态和官方状态。不能把它改写成当时 Agent 正常完成了修复。

## 当前官方反馈

首次逐例快照见 [official-status.json](official-status.json) 和 [official-created.dom.txt](official-created.dom.txt)。平台显示 24 例：8 例构建中、16 例等待中，通过 0、失败 0。队列显示第 1、预计等待 2 小时，属于动态页面估计，不是整批完成时间承诺。

最新推送前复核：页面运行时长为 12 分 50 秒，仍为 8 例构建中、16 例等待中，通过 0、失败 0。最新原始页面快照见 [official-latest-status.json](official-latest-status.json) 和 [official-latest.dom.txt](official-latest.dom.txt)。首次回执继续保留，逐例对照表已更新到此次快照。

**官方终态尚未产生，最终成功率为空。** 页面显示的 0% 是运行中计分值，不能当作 0/24 最终结果。完成后须读取全部 24 例终态及公开构建日志，按两个方向各 12 例统计，并与本地 12/24 比较具体差异。

逐例对照见 [cases.csv](cases.csv) 和 [cases.json](cases.json)。任务、包摘要、版本、固定分母与新调用次数见 [submission.json](submission.json)。上传回执截图保存在仓库外同一提交目录 `official-created.jpg`。

## 范围

本次新模型调用为 0。没有重试 Luna、修改提示词或正式 Agent，也没有修改正在进行的 DeepSeek 实验。Development Validation 只用于公开开发集反馈，不计入正式排行榜，不等于正式 Agent 已 ready。正式 Agent 既有 rc.3 `bb test/ready` 因缺少 Provider 配置失败的记录仍有效。
