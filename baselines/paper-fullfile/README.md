# Build-bench Full-File（比赛适配版）

独立论文基线；不修改 `agent/` 或演示 Agent。参考 [Build-bench 论文](https://arxiv.org/abs/2511.00780)及其 [公开实现](https://github.com/zcyyc/Build-bench) 的工具循环设计，独立编写。公开实现目录未见明确源码许可证，因此未复制其源码与提示词。

入口 `python -m src.main` 遵守比赛 v0.1 工作区协议。模型逐轮选择列表、读取、完整文件写入或结束；控制器执行并记录 `output/events.jsonl`。最终修复是 `work/repo` 的文件状态。线上不调用 OBS。构建成功只能由之后的目标架构验证确定。

模型变量：`BB_FULLFILE_BASE_URL`（OpenAI 兼容 HTTPS `/v1` 地址）、`BB_FULLFILE_MODEL`、`BB_FULLFILE_API_KEY`。预算选择一种货币：美元用 `BB_FULLFILE_MAX_USD`、`BB_FULLFILE_INPUT_USD_PER_M`、`BB_FULLFILE_OUTPUT_USD_PER_M`；人民币将三者后缀换成 `CNY`。不能混用两种货币。价格单位为每百万 token 的对应货币。可选 `BB_FULLFILE_MAX_ROUNDS`、`BB_FULLFILE_MAX_TOKENS`、`BB_FULLFILE_MAX_SECONDS`。密钥仅由运行环境注入，不能写进包中。

若已有团队 Agent 的 `BB_DEV_MODEL_BASE_URL`、`BB_DEV_MODEL_NAME`、`BB_DEV_MODEL_API_KEY`，基线会自动复用这三个变量；对应的 `BB_FULLFILE_*` 值有优先权。费用与调用上限仍需单独设置，不能把示例值当作授权预算。

当前官方 rc.3 本地 Runner 只向 Agent 容器显式注入 `BB_WORKSPACE` 和 `PYTHONPATH`；shell 中设置的模型变量不会自动传入 `./bb test` 或 `./bb ready`。需等待官方支持的凭据注入与联网方式，不能把密钥写进 Agent ZIP。

## 评估结果归档

模型批次结束后，使用 `tools/fullfile_report.py` 从固定清单、逐例结果、attempt 文件和验证目录生成 200 行 `cases.json` / `cases.csv`、逐例源包审计、方向汇总和 SHA-256 日志索引。报告器会重新核对成功证据中的干净补丁重放、源包往返、目标架构、构建日志、`.changes` 哈希和全部产物；证据不足的记录降为 `unverified_patch`，并且不计算最终 Wilson 区间。报告过程不调用模型。

示例（从仓库根目录运行；输出目录应使用新的归档目录）：

```bash
PYTHONPATH=. python3 tools/fullfile_report.py \
  --archive ../数据集/buildbench-development-cases-v0.1.zip \
  --runs /home/han/buildbench-fullfile-runs \
  --source-audit /home/han/buildbench-fullfile-runs/fullfile-source-audit-final.json \
  --output docs/fullfile-results-final
```

报告目录包含 `cases.json`、`cases.csv`、`summary.json`、`source-audit.json` 和 `log-index.json`。原始 attempt 与构建日志继续保存在 `--runs` 指定的原始运行目录，不复制到 Agent 包。

Worktree Bundle 使用 `tools/fullfile_eval.py bundle`，只传入确实生成了补丁的 Case ID；生成后再运行 `bundle-check`。例如可先从 `validation-case-results.json` 读取 `baseline_status=unverified_patch` 的固定列表，再使用完全相同的列表执行两个命令。Bundle 只用于候选补丁的 Development Validation，不能解释成本地线上 Agent 构建回环。

2026-10-02 核对官方 Development Validation 页面：清单使用 `schema_version: "0.1"` 和 `development-recommended-v1`，根字段允许 `schema_version`、`suite_id`、可选 `client`、`cases`。本基线生成最小清单（不带 `client`），本地检查器接受官方允许的可选字段。每例只打包修复后的 `worktree/input/`；平台在该树之外补齐 `manifest.json`、`config/` 和 `dependencies/`。真实源码中与平台元数据同名的目录仍保留在 `input/` 内；本 Bundle 不包含本地验证日志或构建产物。

## 最终评估

2026-10-02 的最终本地报告在 [`docs/paper-fullfile-final-evaluation-2026-10-02.md`](../../docs/paper-fullfile-final-evaluation-2026-10-02.md)。固定 200 例全部有终态：52 例经补丁重放、源包重建、目标架构构建及 `.changes` 产物检查后成功；x86_64→aarch64 为 31/100，aarch64→x86_64 为 21/100。逐例 JSON/CSV、方向汇总、源包审计和日志 SHA-256 索引位于 `docs/fullfile-results-final/`。

Worktree Bundle 已本地生成并通过 `bundle-check`，共 71 个修复 Case，SHA-256 `f7ba848538d5593e207ba82932310a862ad365cdfd8e532abb9811ff026d8f48`。ZIP 在仓库外 `D:\竞赛\build-bench\文档\BuildBench-FullFile-DV-20261001.zip`，没有上传，因而没有官方平台反馈。打包保留源码树中真实的 `config/`、`dependencies/` 文件，并处理 ZIP 不支持的早于 1980 年时间戳。

完整模型阶段有 211 次尝试、1060 次调用；之后的 28 例和 13 例队列均为离线复核，没有模型请求。Starter Kit rc.3 对正式 `agent/` 的 `bb check` 通过，但无密钥 `bb test/ready` 未通过；该基线不能标记为 ready。`tools/tests` 当前 51 项均通过。
