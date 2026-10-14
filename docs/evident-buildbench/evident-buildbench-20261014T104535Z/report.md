# EvidenT 固定 24 例本地评估

- Run ID：evident-buildbench-20261014T104535Z
- 冻结代码：e190c8b09aa5ef81011b5b0a5f27e6a96e5a11bf；Agent 包 SHA-256：064cb399ea8c2b5ce8ea00d0e9701aec0a53ae531a7c9084f13aa4a94afc7542
- 输入归档 SHA-256：94372a28dbd81ece8f5007b83ec4b4ff1b0590de43a528be4461ae7f2bbd675d
- 模型：已配置 DeepSeek V4.1 Flash（deepseek-flash），Responses 协议，reasoning effort=none
- 执行环境：Linux/WSL + Docker/QEMU + APT；这是本地开发验证环境，不是官方冻结构建环境
- 状态：24/24 已终态；pending 文件全终态；未结算预留为 0

## 结果

| 指标 | 结果 |
| --- | ---: |
| 固定样本 | 24 |
| aarch64-to-x86_64 | 12 |
| x86_64-to-aarch64 | 12 |
| 本地构建与产物验收通过 | 19 |
| 本地构建失败 | 1 |
| 模型错误、构建未验证 | 4 |
| 候选有净修改 | 21 |
| 源包/DSC 导出审计通过 | 24 |
| Case 模型 HTTP 调用 | 585 |
| 24 例模型费用 | ¥11.01326384 |
| 全共享台账累计 HTTP | 1098 |
| 全共享台账累计费用 | ¥23.03723944 |
| ¥30 上限剩余 | ¥6.96276056 |

完整逐例字段见 cases.json 与 cases.csv；每例源包、DSC 和附件 SHA-256 见 source-index.json。原始运行轨迹、模型请求、构建日志及工作树保存在本机 WSL 运行目录 WSL:/home/han/evident-buildbench-20261014T104535Z，不提交到 Git。

## 失败与解释

- 4 例以模型错误结束，且未进入本地构建；其中候选有修改的 xsimd 最终 Responses 返回 incomplete/max_output_tokens，候选保留但构建未验证。
- v2ray-core 三次构建尝试后仍缺少 Go 依赖 github.com/marten-seemann/qtls-go1-18，按 Case 失败记录；未改变共享 runner。
- 19 例在各自本地目标架构容器中通过构建及产物验收。部分发行版仓库已归档，构建日志会标示切换到官方 old-releases 镜像。
- 24 例都没有同版本、同环境的本地原树对照。现有公开历史失败日志不能证明这些修改的修复贡献，因此本地通过数不等于修复因果成功数，也不等于官方成绩。
- 24 例源包导出均为 candidate 且审计通过；本地通过数与官方 Development Validation 结果分开统计。

## 工作树包与网页状态

- Worktree Bundle 已生成并通过归档完整性校验。包路径：submissions/development-validation/evident-buildbench-20261014T104535Z/evident-buildbench-20261014T104535Z.zip；大小 19,648,767 字节；SHA-256 为 2c238f664332e9a4c060bd9044e2dbb71745ff40d3d73ea30d36e0d83c3acd14。
- Bundle 清单含 24 个固定 Case；24 个 DSC、51 个源附件的哈希及 DSC 内附件引用均核对通过，无重复、额外条目或原始包回退项。校验明细见 bundle-verification.json。
- 2026-10-14 13:46 UTC 检查官方页面时，团队“西电构智”已有 Run DV-20261014T105024Z-853b49de 运行中，平台显示 25%，已完成 3 通过、9 失败、12 排队。页面规定每队同一时间只能运行一个验证任务，创建按钮不可用。该既有任务保留且未修改。
- 当时本轮 Bundle 尚未上传；既有 Run 终止并释放团队任务锁后，已按清单创建本轮唯一验证任务。

## M4 官方开发验证

- 团队“西电构智”于 2026-10-14 17:35:11 UTC 创建 Run [DV-20261014T173511Z-0d496a33](https://matrix.cstcloud.cn/build-bench/development-validation-run.html?run=DV-20261014T173511Z-0d496a33&lang=zh)。使用 `development-recommended-v1`，Bundle SHA-256 为 `2c238f664332e9a4c060bd9044e2dbb71745ff40d3d73ea30d36e0d83c3acd14`，包含 24 个 Case、24 个 DSC 和 51 个源附件。
- 官方任务已完成，24/24 Case 进入终态：16 通过、7 失败、1 超时；平台成功率为 66.7%。方向统计为 aarch64→x86_64 7/12、x86_64→aarch64 9/12。
- 官方逐例终态、时间和尝试次数保存在本机 `测试结果/evident-buildbench-20261014T104535Z/monitoring/official-archive/case-results.json`。24 份可下载官方构建日志均已归档；脱敏 Case 状态和日志 SHA-256/字节数见 `official-case-index.json`，日志正文留在仓库外。
- 固定集 Case ID 与本地 24 例逐项匹配。交叉结果为：15 例本地与官方均通过；3 例本地通过而官方失败；1 例本地通过而官方超时；4 例本地未验证而官方失败；1 例本地构建失败而官方通过。官方冻结环境与本地 APT/Docker 环境不同，不能把状态差异归因于 Agent 修复效果。脱敏逐例状态和日志哈希见 `official-case-index.json`；完整比较表留在本机官方档案目录。
- Run 页面快照、截图、逐例官方结果及原始日志均保存在 `测试结果/evident-buildbench-20261014T104535Z/monitoring/`，没有加入 Git。

## 证据与限制

- 真实入口冒烟报告：运行目录 smoke-0.1.2-report.json 和 smoke-0.1.2-export-recovery-check-report.json。
- 24 例结果和逐例目录：运行目录 fixed24-results.json、fixed24/<case-id>/；冻结清单：freeze.json。
- 共享费用账本：测试结果/evident-buildbench-20261014T075107Z/model-ledger.json。基线为 513 HTTP / ¥12.02397560，完成后为 1098 HTTP / ¥23.03723944；实际增量 ¥11.01326384。账本为保守计价估算，不是服务商账单。
- bb ready 未执行，不能称为比赛就绪。M4 官方 Development Validation 已完成；官方结果仅用于开发反馈，不代表正式比赛成绩。
