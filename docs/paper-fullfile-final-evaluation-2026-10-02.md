# Build-Bench Full-File（比赛适配版）最终评估

评估数据为 Development Cases v0.1 的固定 200 例。模型阶段于 2026-09-30 结束；离线复核于 2026-10-01 结束；本报告于 2026-10-02 汇总。结果是本机模型运行和隔离构建证据，不是论文成功率复现，也不是官方 Development Validation 结果。

## 实现和验证边界

```mermaid
flowchart LR
  A[公开 ZIP、manifest、.dsc 和引用源文件] --> B[校验 SHA-256，冻结 200 个 Case]
  B --> C[Linux 隔离工作区，dpkg-source 解包]
  C --> D[读取源架构、目标架构和原始失败证据]
  D --> E[独立 Full-File Agent：列文件、读文件、完整写文件、结束]
  E --> F[控制器执行工具并记录事件、预算、用量和错误]
  F --> E
  F --> G[最终 work/repo 和 agent-result.json]
  G --> H[干净源码树重放补丁]
  H --> I[重建源包并往返核对]
  I --> J[隔离目标架构构建]
  J --> K[核对 .changes、架构、产物大小和 SHA-256]
```

论文 client/server 的工具循环为模型决策、控制器执行、反馈和完整文件输出提供了设计参考。比赛版按 Case 元数据生成源架构和目标架构描述，限制文件路径和大小，记录工具事件、提示词哈希、模型参数、预算和逐次尝试。线上 Agent 不调用 OBS；源包重建、目标架构构建和产物检查均在模型阶段结束后独立进行。当前 Starter Kit rc.3 也没有托管构建反馈接口。[官方提交规范](https://aiops-lab-nku.github.io/BuildBench/submission.html)

公开论文实现未见明确源码许可证，因此本基线独立编写，没有大段复制论文代码或提示词。论文中的 103/163（63.19%）和 31/105（29.52%）只作为背景数字；论文数据、构建环境和 OBS 反馈机制不同，不能据此声称复现或公平比较。

## 固定数据与样本

- 数据集：`buildbench-development-cases-v0.1.zip`，SHA-256 `94372a28dbd81ece8f5007b83ec4b4ff1b0590de43a528be4461ae7f2bbd675d`；manifest SHA-256 `375ce50f7a7ea1ae2d6ff868d0b82ff4564c447db05abbdcb2b24d6aec9351c3`。
- 固定完整清单：[regression/full_cases.json](../regression/full_cases.json)，SHA-256 `529fe5fd44be73a2bf2cf076a38b30040b1c8ec2ef6363277d7337ddc55b33f6`。方向分布为 x86_64→aarch64 100 例、aarch64→x86_64 100 例。
- 运行按方向交替，Case ID 清单哈希 `0bd4c68a7a8dad0346468d235127f82b02f8c63df18c724623525b7ba07db759`。200 例均有终态；没有按结果替换或静默排除 Case。
- 固定 24 例回归 ID 在 [regression/suite.json](../regression/suite.json)，文件 SHA-256 `047fffce69666c2d7711acf25180b4675718f16e375a04c7ca9084e1d33570bc`。这 24 例是完整 200 例的子集，不是另一轮独立 24 例实验：x86_64→aarch64 为成功 7、模型错误 5；aarch64→x86_64 为成功 5、模型错误 6、构建失败 1。
- 最初两例试跑是 cysignals 与 esbuild；实际它们都属于 aarch64→x86_64。cysignals 最终通过；esbuild 为 `TimeoutError`。之后保留原尝试，并用固定清单中的 mantic reportlab 覆盖正向样本；其最终通过。

## 200 例最终结果

成功只在干净补丁重放、源包重建、目标架构构建退出 0，且 `.changes` 及所有产物的架构、大小和 SHA-256 检查通过时计入。每个方向固定以 100 为分母。

| 终态 | x86_64→aarch64 | aarch64→x86_64 | 合计 |
| --- | ---: | ---: | ---: |
| 成功 | 31 | 21 | 52 |
| 无修复（正常结束但未改动） | 0 | 0 | 0 |
| 模型错误 | 59 | 70 | 129 |
| 环境错误 | 3 | 1 | 4 |
| 无效补丁 | 2 | 0 | 2 |
| 构建失败 | 5 | 8 | 13 |
| 待验证补丁 | 0 | 0 | 0 |
| 尚未运行 | 0 | 0 | 0 |
| 固定分母 | **100** | **100** | **200** |

| 方向 | 本地验证成功 | Wilson 95% 区间 |
| --- | ---: | ---: |
| x86_64→aarch64 | 31/100 | 22.78%–40.63% |
| aarch64→x86_64 | 21/100 | 14.17%–29.98% |

整体是 52/200；Wilson 95% 区间为 20.41%–32.49%。这是本次固定数据和本地验证器下的结果，不是官方平台反馈。

### 失败分类

- 129 个模型错误：HTTP 524 为 81，重复工具调用为 22，连接错误为 12，轮次预算耗尽为 8，token 预留耗尽为 4，其他超时为 1，HTTP 502 为 1。
- 4 个环境错误：3 个缺少构建依赖，1 个目标构建超时。
- 2 个无效补丁：libcrypt-xxhash-perl 的源包重建失败；hippomocks 的测试覆盖绕过被拒绝。
- 13 个目标构建失败均有独立日志。aarch64→x86_64 的 8 例为 pyfftw、python-pyaudio、dynarmic、fmtlib、mpi4py、gcc-riscv64-unknown-elf、python-apt 和 taffybar；问题分别包括测试导入/属性错误、Zydis API 不匹配、文档构建错误、MPI 头文件/接口不兼容、目标编译器不支持选项、C++ 类型不匹配和链接错误。x86_64→aarch64 的 5 例为 blastem、rocm-llvm、drawterm、lib1305 和 libelas；日志记录了类型冲突、窄化转换、目标汇编器不支持指令、链接失败和缺少 `emmintrin.h`。
- 所有 200 例状态、失败诊断和对应日志索引都在 [cases.csv](fullfile-results-final/cases.csv) 与 [cases.json](fullfile-results-final/cases.json)。其中没有待验证补丁或未运行 Case。

## 源包和目标构建复核

验证器提交 `facc985` 修正了 Ubuntu questing/resolute profile、dpkg 私有解包 umask 和 Git 可执行位语义。原先受影响的 28 例全部重验：22 例通过，6 例是实际目标构建失败。另 13 例早期成功结果缺少干净重放记录，纯离线补验 13/13 通过。复核过程未产生模型请求。

最终 71 个生成过补丁的 Case 中，70 个源包成功重建，1 个源包重建失败；其余 129 例没有补丁可审计。报告器再次检查了 52 个成功项的逐例证据；成功项全部有匹配的干净重放路径、重建源包、正确目标架构、构建日志哈希、`.changes` 校验和以及实际二进制包架构。没有把“Agent completed”、补丁存在或 `bb check` 通过当作构建成功。

## 模型、预算和耗时

完整参数索引在仓库外：`D:\竞赛\build-bench\文档\fullfile-运行参数-20260930T1431Z-corrected.json`，SHA-256 `3971e727b2759f94bd187b0c57fbae77d7e8e0aba1e53e9337311c364aeb4ff2`。该文件保留 211 个 attempt 的有效参数和每例结果；密钥值被省略。

| 方向 | 尝试 | Provider 调用 | token | 估算费用 | 未计量调用预留 | 累计尝试耗时 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| x86_64→aarch64 | 108 | 555 | 9,909,891 | ¥6.474751 | ¥3.283880 | 17,315.325 秒 |
| aarch64→x86_64 | 103 | 505 | 8,771,749 | ¥5.765516 | ¥3.122178 | 16,117.016 秒 |
| 合计 | **211** | **1,060** | **18,681,640** | **¥12.240267** | **¥6.406058** | **33,432.341 秒** |

费用按当时记录的 Codex-Plus 高上下文价格估算：输入 ¥0.6/百万 token，输出 ¥2.7/百万 token。含未计量调用预留的上界估算为 ¥18.646325；这不是服务商账单。累计授权上限是 ¥200 和 2,000 次调用，没有重置；本次用了 1,060 次调用。耗时是逐 attempt 时间之和，不是批次墙钟时间。

主要配置为模型 `gpt-5.6-luna`、Provider `https://ai.novacode.top/v1`、Responses JSON 模式、每 attempt 最长 600 秒、每次模型请求超时 180 秒、每 attempt 费用上限 ¥10、每 attempt 最多 500,000 token 和 16 轮、每次回复最多 16,000 token、文件最大 1 MiB、文件列表最多 200 项、工具结果最多 24,000 字符、路径最长 512 字符。实际 attempt 的轮次设置有变化：16 轮 198 次、12 轮 10 次、15/4/3 轮各 1 次。完整差异以参数索引的每次 attempt 记录为准。

历史尝试分成 17 个参数组合，涉及 11 个 Agent 代码提交和 2 个渲染提示词哈希；提示词版本均标为 `paper-fullfile-competition.1`。两种运行提示词 SHA-256 为 `33ba859a8a934516da82a95f562eb3055443a918c53942d3cd0c625a9b778900` 与 `bfbf79e98aa5897d2ee09149521875fdeabd76ddcea23b72aa50698c14c9d5d8`。当前模板 SHA-256 是 `2b7ec3d9b030af13fa39ea29a5e27ff36e00ab1e6f3b63efdfa04bf29176e6dc`。有 1 个早期 attempt 缺模型和提示词元数据；逐次记录中的空字段未推测填补。

## Starter Kit 与 Development Validation

当前 [官方提交规范](https://aiops-lab-nku.github.io/BuildBench/submission.html) 显示 Starter Kit `v0.1.0-rc.3` 只有一个本地 Example Case `hello`；`ready` 需要成功 JSON、ZIP 和匹配哈希。该版本没有托管构建反馈接口。无密钥环境下对正式 `agent/` 执行 `bb check` 通过，列出 17 个文件、77,548 字节；`bb test` 与 `bb ready` 均在 Hello 0/1 失败，因为 Agent 没有生成允许的源码修改。较早的 Full-File rc.3 运行结果还记录了 `missing_provider_configuration`。正式 Agent 当前不能称为 ready。正式 Agent 的 `bb package` 生成 28,732 字节 ZIP，SHA-256 `502d8b74e37b00a3341601004ccb1fc9a27fb9a5fa63c0653a5c239778229a51`；打包成功不等于 ready。

Starter Kit 自带的 `example-agent` 演示 Agent 在本机 `bb check/test/ready` 均通过，`ready` ZIP SHA-256 为 `e1ee1ff6977ab5ebfc09a5c4ab1b3a51ce45580d7b237f3c441e70cc7cabaf4d`。官方文档说明本地 demo 不运行参赛者的 Agent；此结果不代表正式 Agent 或论文基线已就绪。

按 2026-10-02 核对的 [Development Validation 页面](https://matrix.cstcloud.cn/build-bench/development-validation.html?lang=zh)，本地生成的 Worktree Bundle 包含根 manifest 和 71 个修复输入，使用 `schema_version: "0.1"`、`suite_id: "development-recommended-v1"`。ZIP 为 49,324,325 字节，SHA-256 `f7ba848538d5593e207ba82932310a862ad365cdfd8e532abb9811ff026d8f48`；本地 `bundle-check` 通过，含 12,042 个文件条目、没有 ZIP 符号链接。真实源码中有 9 个 `input/config/` 文件，已保留；平台配置元数据没有放在 Case 输入树里。Bundle 位于仓库外 `D:\竞赛\build-bench\文档\BuildBench-FullFile-DV-20261001.zip`，没有上传，因此没有官方平台反馈。

## 文件和复现

- 固定逐例结果：[cases.json](fullfile-results-final/cases.json)、[cases.csv](fullfile-results-final/cases.csv)。
- 方向汇总和 profile：[summary.json](fullfile-results-final/summary.json)。
- 逐例源包审计：[source-audit.json](fullfile-results-final/source-audit.json)。
- 5,228 个日志、事件及验证文件的路径、大小和 SHA-256：[log-index.json](fullfile-results-final/log-index.json)。原始日志保存在 `/home/han/buildbench-fullfile-runs/`。
- 固定 200 例清单：`regression/full_cases.json`；固定 24 例 ID：`regression/suite.json`。
- 报告与离线核验代码：`tools/fullfile_report.py`、`tools/fullfile_eval.py`。当前评估归档提交为 `843649e`；目标复核器为 `facc985`。

从仓库根目录运行离线报告和工具测试：

```bash
PYTHONPATH=. python3 tools/fullfile_report.py \
  --archive ../数据集/buildbench-development-cases-v0.1.zip \
  --runs /home/han/buildbench-fullfile-runs \
  --source-audit /home/han/buildbench-fullfile-runs/fullfile-source-audit-final.json \
  --output docs/fullfile-results-rerun

PYTHONPATH=. python3 -m unittest discover -s tools/tests -v
```

Bundle 由 `tools/fullfile_eval.py bundle` 对 `cases.json` 中 `baseline_status` 为 `unverified_patch` 的固定 ID 生成，再用 `bundle-check` 验证。生成逻辑保留包内的真实 `config/`、`dependencies/` 源目录，并把 ZIP 不支持的 1980 年以前文件时间钳制到格式下限；完整 Bundle 已单独保存，不需要重新打包才能复核本报告。

## 限制和后续

52/200 是本次公开数据集的本地模型加构建结果。它不代表比赛平台已通过，也不表示线上 Agent 能在运行时访问 OBS。实际服务商账单未取得，费用为估算。DeepSeek V4 尚未试跑；未确认该 Provider 的价格和新的费用、调用上限前不会发起请求。
