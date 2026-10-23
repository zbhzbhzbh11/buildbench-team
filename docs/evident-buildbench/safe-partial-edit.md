# EvidenT 0.1.10 局部编辑离线实验

日期：2026-10-21。分支：`feature/evident-safe-partial-edit`。
本次只开发和免费离线验证。没有真实模型调用、官网上传、Smoke、付费重跑、
新版 ZIP 或最终版本确认。模拟和归档回放不计为真实修复成功。

## 基线与隔离

- 开始时原工作区干净，停留在 `feature/evident-platform-rounds`，
  HEAD `d73ab6a4b699ac954e7c66d4982f9534399c3ffa`。
- 读取工作区 AGENTS.md、开发进度、platform-rounds-start.json、实验计划、
  rounds.json、实际 workspace 的 trajectory 和原始 request/response。
- 最新 main 为 `26b5725e8e04652ce8f78d9ce29bfcf862f29b82`，不包含 EvidenT。
  原生 worktree 工具返回 Not a git repository 后，使用 Git 在
  `D:/竞赛/build-bench/tmp/evident-safe-partial-edit` 建独立 worktree，
  在该 worktree 从 main 执行 `pull --ff-only origin main` 后建立新分支。
- 实际冻结 Agent 是 `9c7b0acb49f89536557e461ce4317cb869180d5a`。
  冻结清单、agent-0.1.9-source 与提交的 18 个打包文件全部逐字节一致。
  原 ZIP SHA256 为 `e61937fd89047ce8e76b11c8c153350ff9b299ffe33fc89ff16c6eaccfc54019`。
  本分支从该提交迁入 Agent；从实际宿主
  `d743b5f68e55632ae653736a2e5aea6fb0202b13` 迁入必要验证链和 fixed24。
  因 main 缺少整个基线，导入文件量大于本次逻辑改动。
- 原实验代码、配置、账本、候选、运行状态、上传记录不改，不停止任务。
  `platform_rounds.py`、预算、质量算法及模型协议不改。

## 已复现的问题

实际 workspace 前缀为 `/home/han/evident-platform-rounds-20261021/episodes/`，
以下两例均取 round-1。

| Case 后缀 | symbols 文件 | 字节 / 行 | 停止与净改动 |
| --- | --- | --- | --- |
| libbpp-seq-3d3d20403502 | debian/libbpp-seq12.symbols.amd64 | 228181 / 3344 | 118.032 秒；无净修改 |
| libbpp-core-13069fd09280 | debian/libbpp-core4.symbols.amd64 | 313025 / 4131 | 127.210 秒；仅 src/Bpp/Graph/TreeGraphImpl.h |

seq 原始截断响应前缀：`b034a27e999c44f1b55074b287a8d16a`、
`cb72f82dc7c74863860edff6ee3f743c`。core：
`aa3761fe996b4283a353483dea67c516`、`661f2e5ed1b041b8851f0c96026d4b99`。
均位于各 workspace 的 `output/wire/*-response.json`。
四份响应均为 incomplete / max_output_tokens，实际输出和请求上限均为 16000；
modify_file_tool 的 arguments 均不是完整 JSON。旧恢复提示再次要求整个文件。
最终 stop_reason 均为 response_output_limit。两份 symbols 仍与 original-source 相同。
这些证据不证明模型提出的 symbols 修改正确。

## 最小实现

- 保留 modify_file_tool。新增 replace_text_tool，必填 file_path、expected_hash、
  old_text、new_text。旧文本非空且精确唯一，重叠匹配也拒绝。
- 两种编辑共用路径、禁改目录、patch_policy、UTF-8 只读限制、权限复制和原子写入。
  错误哈希、匹配或写入失败不改变原字节；写后校验失败沿用回滚。
  对当前内容及首次编辑内容同时执行空文件和半量缩减保护，防止拆分缩减。
  该保护是保守机械检查，不能证明语义正确。
- 局部工具回执包含 success、modified/unchanged、前后哈希及最多 80 行 / 8192 字符 diff。
  整文件工具原回执和完整 diff 保持兼容。编辑进入原 EvidenceState，清空过时 findings；
  无变化局部调用不会刷新停滞证据。宿主只扩展首改时间观测以识别新工具。
- 输出截断后整份响应不进入会话或执行。恢复移到 Controller，每次运行最多一次，
  消耗下一次已有工具轮。恢复后整个运行禁用整文件工具，模型可读取、局部替换或 finish。
  再次截断、最后一轮截断、时间或预算不足均有界结束，不额外加轮。
  Responses 和 Hosted Chat 均走同一控制逻辑；HTTP 重试规则、预留结算规则不改。
- 仍为 16000 输出、after_delivery 30 轮、1200 秒。运行中 check_build_result 不构建。
  提示明确保留测试、symbols 和功能要求；symbols 修改仍需独立 ABI 证据。

## 免费验证与审查

日志目录：`D:/竞赛/build-bench/测试结果/evident-safe-partial-edit-20261021/`。

| 验证 | 实际数量 | 结果 |
| --- | --- | --- |
| 迁入冻结 Agent 基线 | 107 tests | 107 通过，无失败或跳过 |
| 最终 Agent 全套 | 141 tests | 141 通过，无失败或跳过 |
| 最终宿主全套 | 114 tests | 112 通过，2 跳过，无失败 |
| 独立归档 / 真实大文件副本 | 6 checks | 6 通过，无失败或跳过 |

新增单元测试为局部工具 26、恢复 8、累计质量 5、宿主首改观测 1。
它们已包含在全套数量内，不重复相加。宿主跳过项是 CachedBuild 的两个既有可选
Docker 构建测试，未设置 EVIDENT_TEST_CACHE_IMAGE。

先红后绿：局部工具原码跑 26 项出现 1 failure / 37 subtest errors；
恢复原码 6 项均失败；首改时间接线原码 1 项失败。
修复后均通过。红测暴露了缺局部入口、重复整文件恢复和累计缩减绕过。
宿主首次 114 项有 15 subtest errors，均因新 worktree 的 Windows 绝对 .git 指针
不能被 WSL Git 识别；仅新 worktree 改用相对指针后重跑通过。
首次日志保留为 host-tests-initial-worktree-path-error.log。

独立代码审查发现两处 Windows 测试夹具自动 CRLF 的 P2 问题，已改为显式字节。
审查者复核 53 项无失败、1 项链接测试跳过；这是额外跨平台定向检查，
不并入 Linux 全套数量。没有未处理的重要审查发现。

seq/core 仅在 `/home/han/evident-safe-partial-edit-20261021-offline/` 独立副本插入
机械注释，工具参数各 303 字节。逐字节证明非目标内容、权限和活动原文件不变。
未采用模型的 symbols 修复提案。
wlrctl/uhub 在冻结版和新版各回放一次，共 4 次、20 个归档响应、28 次工具调用。
逐项核对工具结果、完整轨迹和最终候选库存一致；新版每次请求的 prompt 和新增 schema
差异完整单列，其余请求严格比较。没有新模型或新 Case 构建。

原始证据见 frozen-evidence.json；最终测试见 agent-tests.log、host-tests.log；
回放见 offline/summary.json、各 Case request-comparisons.json 和 mechanical 回执。
可复用脚本为 tools/evident_eval/tests/offline_partial_edit_regression.py，
所有输入和全新输出目录须显式传入；禁止网络和子进程，拒绝与输入目录重叠。

本地命令（从此 worktree 运行，Linux Python）：

```sh
(cd agents/evident-buildbench && python3 -m unittest discover -s tests -v)
python3 -m unittest discover -s tools/evident_eval/tests -v
```

## 未完成与后续独立评估

本轮未运行 bb check、bb ready、官网 Smoke 或付费验证，不称 ready。
当前冻结版本三轮实验由原执行者继续；本分支不接续其候选或上传。
等待用户在旧实验结束后另行启动新版独立评估：

1. 冻结本分支自身源码、配置及新 ZIP。需要官网运行时，新 ZIP 重新取得自己的 Smoke 资格。
2. 用独立目录、账本记录和预算授权，从同一原始源码开始，先对 seq/core 及成功对照样本
   做独立评估，不加载历史成功补丁，不混用旧版候选。
3. 记录首次编辑、截断次数、退出原因、真实费用和独立构建结果；symbols 变动需 ABI、
   功能及测试证据。构建通过不能自动证明 ABI 正确。
4. 保留旧失败记录，新旧成绩分开统计。未取得新评估证据前不确认最终参赛版本。
