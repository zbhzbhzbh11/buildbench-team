# GPT-5.6 Luna 固定 24 例对照结果

整理日期：2026-10-08。模型为 `gpt-5.6-luna`，Provider 为 NovaCode `https://ai.novacode.top/v1`。本次整理没有调用模型，也没有重新构建源码包。

固定 24 例最终有 **12 例通过本地目标架构构建及产物检查，11 例模型错误，1 例构建失败**。这 24 例来自已完成的 200 例历史实验，包含开发期间的参数变化与显式重试。后续模型可以使用同一份清单，但不能将差异全部归因于模型。

## 样本和成功定义

清单沿用原 `regression/suite.json` 的 `daily_case_ids`，两个方向各 12 例，保持原顺序。完整 ID 见 [case-ids.txt](case-ids.txt)，包名、方向和源输入摘要见 [case-list.json](case-list.json)。没有按结果替换困难样本。

- 数据集：Development Cases v0.1。
- ZIP SHA256：`94372a28dbd81ece8f5007b83ec4b4ff1b0590de43a528be4461ae7f2bbd675d`。
- 数据集 manifest SHA256：`375ce50f7a7ea1ae2d6ff868d0b82ff4564c447db05abbdcb2b24d6aec9351c3`。
- 原回归清单 SHA256：`047fffce69666c2d7711acf25180b4675718f16e375a04c7ca9084e1d33570bc`，完整原文件保存在 [suite.json](suite.json)。其中 `full_case_count: 200` 是数据集规模，固定样本仍只有 24 例。
- 原始评估及诊断提交：`b4ebbdae84be2d670f9451cb128cda3e5c149d2d`，位于 `feature/paper-fullfile-baseline`。

成功要求干净源码树重放补丁、源包重建、目标架构构建退出 0，并通过 `.changes` 的架构、产物大小和 SHA256 核验。Agent 写出 completed 或产生文件改动不计成功。以下均为历史本地结果。2026-10-08 已将全部 24 例最终工作树上传 Development Validation，任务仍运行中；官方反馈独立保存在 [development-validation/README.md](development-validation/README.md)，不回写历史本地状态。

## 最终结果

| 方向 | 固定分母 | 本地验证成功 | 模型错误 | 构建失败 | 成功占比 | Wilson 95% 区间 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| x86_64→aarch64 | 12 | 7 | 5 | 0 | 58.33% | 31.95%–80.67% |
| aarch64→x86_64 | 12 | 5 | 6 | 1 | 41.67% | 19.33%–68.05% |
| 合计 | 24 | 12 | 11 | 1 | **50.00%** | 31.43%–68.57% |

无修复、无效补丁、环境错误、尚未运行和待验证补丁均为 0。样本区间只描述这 24 例的结果，不外推完整 200 例。

## 逐例结果

完整 Case ID、用量、失败诊断、补丁路径和验证路径见 [cases.csv](cases.csv) 与 [cases.json](cases.json)。序号与原清单一致。

| 序号 | 包 | 方向 | 最终状态 | 最终原因 |
| --- | --- | --- | --- | --- |
| 1 | cysignals | ARM→x86 | 本地验证成功 | 第 3 次模型尝试产生最终补丁 |
| 2 | libbpp-raa | ARM→x86 | 本地验证成功 | — |
| 3 | libbpp-popgen | ARM→x86 | 模型错误 | 重复写入 `debian/rules` |
| 4 | libbpp-seq | ARM→x86 | 模型错误 | `model_connection_error` |
| 5 | libgnomecanvasmm2.6 | ARM→x86 | 本地验证成功 | — |
| 6 | pyfftw | ARM→x86 | 构建失败 | 测试导入失败，日志包含 `KeyError: 'wrapped'` |
| 7 | python-pysam | ARM→x86 | 本地验证成功 | — |
| 8 | libbpp-core | ARM→x86 | 本地验证成功 | — |
| 9 | pyml | ARM→x86 | 模型错误 | 重复读取文件 |
| 10 | python-reportlab，jammy | ARM→x86 | 模型错误 | `model_connection_error` |
| 11 | python-reportlab，mantic | x86→ARM | 本地验证成功 | 第 9 次模型尝试产生最终补丁 |
| 12 | eegdev | ARM→x86 | 模型错误 | 轮数耗尽 |
| 13 | golang-github-evanw-esbuild | ARM→x86 | 模型错误 | `TimeoutError`，原记录没有更细原因 |
| 14 | golang-v2ray-core | x86→ARM | 模型错误 | 轮数耗尽 |
| 15 | rust-blake3 | x86→ARM | 本地验证成功 | — |
| 16 | node-re2 | x86→ARM | 本地验证成功 | — |
| 17 | lib2geom | x86→ARM | 模型错误 | 重复读取文件 |
| 18 | r-cran-digest | x86→ARM | 本地验证成功 | — |
| 19 | ocaml-sedlex | x86→ARM | 本地验证成功 | — |
| 20 | python-jellyfish | x86→ARM | 本地验证成功 | — |
| 21 | lua-struct | x86→ARM | 模型错误 | HTTP 524 |
| 22 | libunwind | x86→ARM | 本地验证成功 | — |
| 23 | kdsoap | x86→ARM | 模型错误 | HTTP 524 |
| 24 | xsimd | x86→ARM | 模型错误 | 下一次请求的 token 预留不足 |

## 首次尝试和额外重试

| 口径 | x86→ARM 成功 | ARM→x86 成功 | 总成功 | 模型错误 | 构建失败 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 每例第一次模型尝试及其已有本地验证 | 6/12 | 4/12 | **10/24，41.67%** | 13 | 1 |
| 保留显式重试后的最终结果 | 7/12 | 5/12 | **12/24，50.00%** | 11 | 1 |

首次口径仅使用 attempt 1。若最终所选 attempt 也是 attempt 1，则沿用与这份补丁匹配的已核验构建结果；后续成功不会回填第一次失败。本样本没有未验证的首次候选补丁。

cysignals 第 1、2 次失败，第 3 次生成通过验证的补丁。mantic reportlab 前 8 次失败，第 9 次生成通过验证的补丁。两例合计多出 10 次尝试，因此 24 个 Case 有 34 次历史模型尝试。全部 21 次 `model_error` 尝试中，11 次对应最终错误 Case，另 10 次是这两例的中间失败，不能按 21 个错误 Case 计数。

后续若每例只允许一次模型尝试，应同时查看首次口径。历史首次口径也包含旧控制器和接口配置，仍不能视为只替换模型的严格实验。

## 模型错误细分

| 终止机制 | x86→ARM | ARM→x86 | 合计 |
| --- | ---: | ---: | ---: |
| 重复工具调用保护 | 1 | 2 | 3 |
| `model_connection_error` | 0 | 2 | 2 |
| 轮数耗尽 | 1 | 1 | 2 |
| HTTP 524 | 2 | 0 | 2 |
| 下一次请求 token 预留不足 | 1 | 0 | 1 |
| `TimeoutError` | 0 | 1 | 1 |
| 合计 | 5 | 6 | 11 |

2 例没有有效模型决策记录，9 例在已有决策后失败。重复调用为读文件 2 例、写文件 1 例。libbpp-popgen 和 jammy reportlab 的失败工作树记录过 `debian/rules` 写入，但没有完整修复和目标构建成功证据，仍计模型错误。HTTP、连接、预算和控制器保护分别记录，不能统称为模型不会修复。

更细的调用阶段、重复路径、中间尝试及原始文件摘要见 [model-errors.json](model-errors.json)。13 个正常结束后产生候选补丁的 Case 均有源包重建记录，其中 pyfftw 目标构建失败；11 个模型错误 Case 未进入源包重建审计。逐例审计见 [source-audit.json](source-audit.json)。

## Token 费用和耗时

以下汇总包含 34 次尝试和重试，不只包含最终一次。

| 指标 | x86→ARM | ARM→x86 | 合计 |
| --- | ---: | ---: | ---: |
| Case | 12 | 12 | 24 |
| 模型尝试 | 20 | 14 | 34 |
| Provider 调用 | 115 | 78 | **193** |
| 输入 token | 2,275,228 | 1,456,572 | **3,731,800** |
| 输出 token | 54,185 | 46,471 | **100,656** |
| 总 token | 2,329,413 | 1,503,043 | **3,832,456** |
| 记录用量对应费用估算 | ¥1.5114363 | ¥0.9994149 | **¥2.5108512** |
| 未计量请求的费用预留 | ¥0.4395444 | ¥0.3089460 | ¥0.7484904 |
| 费用估算加预留 | ¥1.9509807 | ¥1.3083609 | **¥3.2593416** |
| 模型尝试累计耗时，秒 | 2,337.647 | 1,933.923 | **4,271.570** |

费用采用原运行记录的 Codex-Plus 输入 ¥0.6/百万 token、输出 ¥2.7/百万 token。费用和预留均是本地估算，不是 Provider 账单。没有返回 usage 的失败请求不计入已记录 token，预留也不能当作实际收费。模型尝试耗时累计约 71.19 分钟，未包含离线源包重建和构建，不代表整批墙钟时间。

## 运行配置和后续对照

每次尝试的有效参数来自原始 `events.jsonl` 的 start 事件，见 [attempts.json](attempts.json)。34 次尝试共有 9 个 Agent 代码提交、12 个参数组合和两个按方向渲染的提示词哈希：

- `33ba859a8a934516da82a95f562eb3055443a918c53942d3cd0c625a9b778900`，20 次。
- `bfbf79e98aa5897d2ee09149521875fdeabd76ddcea23b72aa50698c14c9d5d8`，14 次。

提示词版本均为 `paper-fullfile-competition.1`。冻结模板见 [full_file_prompt.txt](full_file_prompt.txt)，SHA256 为 `2b7ec3d9b030af13fa39ea29a5e27ff36e00ab1e6f3b63efdfa04bf29176e6dc`。渲染后哈希受 Case 架构方向影响，不能将其直接等同于两个模板版本。

| 历史配置 | 尝试数 |
| --- | ---: |
| 12 轮、80,000 token 上限 | 5 |
| 12 轮、160,000 token 上限 | 5 |
| 16 轮、500,000 token 上限 | 24 |

常用配置为 Responses、JSON 动作、每次回复最多 16,000 token、每次模型尝试 600 秒、费用上限 ¥10。早期接口与 JSON 参数不同，不能用这份常用配置覆盖所有旧尝试。24 次采用最终预算的尝试仍分属不同代码提交。

后续 24 例对照建议冻结同一清单、提示词模板、控制器提交、工具限制、每例尝试数及本地构建验证器。Provider 参数适配单独记录。所有失败保留在 24 例分母中，分别比较构建成功、接口错误、控制器终止和费用。当前整理没有启动新的模型实验，也没有修改正式 Agent 或论文基线控制器。

[comparison-template.csv](comparison-template.csv) 已预填 Case 顺序和 Luna 终态，新模型字段留空、状态为 `not_run`，供下一轮逐例对照。不能把空字段计作零费用或验证成功。

## 离线复核和文件完整性

本次命令重新核对数据集 ZIP 和 manifest、24 例源输入校验和、932 个原日志及记录的 SHA256，并调用原报告器重验 12 例成功证据，包括实际产物。原运行文件在导出前后都保持相同摘要。没有重复模型调用或构建。

原始日志目录为 `/home/han/buildbench-fullfile-runs/`。逐文件路径、大小和摘要见 [log-index.json](log-index.json)。这份结果包保存报告、结构化结果和日志索引；源码工作树、二进制产物和原始日志继续留在原目录。

本次不是 Agent 行为变更，没有重跑 `bb test/ready`。历史正式比赛 Agent 的 rc.3 `bb ready` 失败，不能据此结果包称为 ready。演示 Agent 的通过记录与本基线结果分别保存。

从本分支仓库根目录执行以下命令，可重新核验并导出结构化结果到新目录。需要 WSL Linux、Python 3.11 以上、`dpkg-deb`、原 ZIP、原运行目录以及源提交 Git 对象。

```bash
python3 tools/fullfile_fixed24_reference.py \
  --archive ../数据集/buildbench-development-cases-v0.1.zip \
  --runs /home/han/buildbench-fullfile-runs \
  --output /home/han/fullfile-fixed24-reference-recheck
```

脚本只读取固定 Git 对象和原运行证据，不需要 API Key。摘要统计及核验范围见 [summary.json](summary.json)。固定顺序、24 例结果和 34 次尝试可以分别复核。

交付文件摘要见 `SHA256SUMS`。在本目录运行 `sha256sum -c SHA256SUMS` 可检查这份结果包的文件完整性。原始日志与产物的核验仍需要原运行目录。
