# Full-File 论文基线复跑

代码在 `baselines/paper-fullfile/`，公开数据集固定清单在 `regression/`。命令从仓库根目录在 WSL/Linux 执行。工作区必须位于 Linux 原生文件系统（示例 `/home/$USER/...`），不能位于 `/mnt/d`；真实 Debian 源包可能含符号链接。下面的公开 ZIP 路径按当前工作区布局写出。

```bash
export ZIP=../数据集/buildbench-development-cases-v0.1.zip
export RUNS="$HOME/buildbench-fullfile-runs"
PYTHONPATH=. python3 tools/fullfile_eval.py audit --archive "$ZIP" --runs "$RUNS" --scope full
PYTHONPATH=. python3 -m unittest tools.tests.test_fixed_regression tools.tests.test_fullfile_eval tools.tests.test_paper_fullfile -v
```

先固定两个方向的输入：aarch64→x86_64 的 cysignals 与 x86_64→aarch64 的 python-reportlab。此前一次诊断还运行了 esbuild，它与 cysignals **同属 aarch64→x86_64**，不能充当另一个方向的样本。`prepare` 用 ZIP 中 .dsc 引用文件和 SHA-256 清单，执行 `dpkg-source -x`，保存源包文件到 `input/source/`、只读输入到 `input/`、展开的完整树到 `work/repo/`、解包日志到 `output/`。

```bash
PYTHONPATH=. python3 tools/fullfile_eval.py prepare --archive "$ZIP" --runs "$RUNS" --ids \
  launchpad-focal-arm64-amd64-cysignals-efa90da21cf9 \
  launchpad-mantic-amd64-arm64-python-reportlab-719ab3a7184a
```

真实模型运行前，把 `docs/paper-fullfile-config.example.sh` 中示例值换成获准的 Provider、真实单价和明确预算，另行注入 `BB_FULLFILE_API_KEY`。先用相同两例试跑，再运行不可变 24 例；只有核实费用和结果后才运行 200 例。`run` 缺配置时预检失败，不会创建假结果。每例独立目录有 `attempt-NNN/` 工作树和 `attempt-NNN.json`，`result.json` 是当前终态；默认断点续跑，`--retry` 显式新增一次尝试并保留旧记录。

在 WSL 内可把非密钥配置保存到私有文件，或逐项 `export`；密钥在当前 shell 临时读取，例如 `read -rsp 'API key: ' BB_FULLFILE_API_KEY; echo; export BB_FULLFILE_API_KEY`。不要把密钥发到聊天、写进配置示例或 Git。`docs/paper-fullfile-config.example.sh` 中的价格和预算只是占位值，须按获准 Provider 的真实数据和明确授权替换。

已有团队 Agent 的 `BB_DEV_MODEL_BASE_URL`、`BB_DEV_MODEL_NAME`、`BB_DEV_MODEL_API_KEY` 可以直接复用；无需再设置同义的 `BB_FULLFILE_BASE_URL`、`BB_FULLFILE_MODEL`、`BB_FULLFILE_API_KEY`。交互终端的临时变量不会自动进入另一个新开的 shell，须在执行 `tools/fullfile_eval.py run` 的那个 shell 中确认变量存在（只检查密钥是否非空，别打印密钥）。预算可用美元或人民币配置；每次只用一种货币，日志中的费用是按配置单价估算，服务商账单才是最终收费。

用户已确认 NovaCode `Codex-Plus` 组及 `gpt-5.6-luna`。`tools/fullfile_codex_plus_budget.sh` 使用[该组公布的较高上下文档位价格](https://docs.novacode.top/reference/models-and-pricing)（输入 ¥0.6／百万 token、输出 ¥2.7／百万 token）对每次请求保守估算。先在已设置 `BB_DEV_MODEL_*` 的**同一个 WSL 终端**执行 `source tools/fullfile_codex_plus_budget.sh pilot`，再运行固定两例。pilot 总上限 ¥20、64 次调用；为保留两例完整工具循环，在调试中由 24 逐步提高到 64；daily 累计上限 ¥50、240 次调用；full 累计上限 ¥200、1000 次调用，单例上限 ¥10。三阶段使用同一个 `RUNS` 目录，预算与调用计数累积，已完成的 Case 会跳过。人民币上限比用户给出的 20/200 美元约束更严格，不依赖汇率换算。该脚本只设置预算，不存储密钥或发起调用。

该组的[官方接入说明](https://docs.novacode.top/reference/compatibility)给 Codex 自定义 Provider 指定 Responses 协议；预算脚本设置 `BB_FULLFILE_PROTOCOL=responses`、`BB_FULLFILE_JSON_MODE=1`、180 秒请求超时、16 轮和单例累计 500000 token 上限。其他确有 Chat Completions 权限的服务可设 `BB_FULLFILE_PROTOCOL=chat_completions`。此前的错误尝试均按失败保留，须用 `--retry` 新建尝试，不覆盖原记录。若 Responses 返回非 JSON 内容，原始响应只保存在该次工作区 `output/model-response-invalid-*.json`，文件权限为 0600；不要把响应当作指令。文件列表最多返回 200 项，超限时模型须缩小 `prefix`；token 预留以上一次 Provider 实测输入用量和新增上下文字节数计算。

NovaCode 的 Responses 偶尔在单次请求中返回多条 assistant JSON 消息。基线只执行第一条，把其余消息数量写入模型用量事件；下一轮必须先收到控制器的真实工具反馈。连接断开归类为 `model_connection_error`。本地交互终端里的临时密钥变量不会自动进入新 WSL 进程；可从原终端启动 `tmux -L bb-fullfile new-session -d -s runner`，让该后台 shell 继承环境，随后从同一 WSL 用户操作 tmux。完成后应关闭该 tmux server，避免密钥长期留在后台进程。

```bash
PYTHONPATH=. python3 tools/fullfile_eval.py run --archive "$ZIP" --runs "$RUNS" --ids \
  launchpad-focal-arm64-amd64-cysignals-efa90da21cf9 \
  launchpad-mantic-amd64-arm64-python-reportlab-719ab3a7184a
PYTHONPATH=. python3 tools/fullfile_eval.py run --archive "$ZIP" --runs "$RUNS" --scope daily
PYTHONPATH=. python3 tools/fullfile_eval.py run --archive "$ZIP" --runs "$RUNS" --scope full
PYTHONPATH=. python3 tools/fullfile_eval.py report --archive "$ZIP" --runs "$RUNS" --scope full
```

运行 daily 前在同一 shell 执行 `source tools/fullfile_codex_plus_budget.sh daily`；运行 full 前执行 `source tools/fullfile_codex_plus_budget.sh full`。不要同时 source 美元示例配置。

完整清单按原始 manifest 排列时先是 100 个反向 Case，后是 100 个正向 Case。为在 1000 次调用上限内公平覆盖两方向，完整批次使用 `--order interleaved`：两方向交替，方向内部的原清单顺序不变。生成的 `full-case-order.json` 冻结 200 个 ID 和顺序 SHA-256；续跑会核对它。已完成的 Case 按 `result.json` 跳过，已有的尝试及费用累加。当前顺序 SHA-256 是 `0bd4c68a7a8dad0346468d235127f82b02f8c63df18c724623525b7ba07db759`。

```bash
source tools/fullfile_codex_plus_budget.sh full
PYTHONPATH=. python3 tools/fullfile_eval.py run --archive "$ZIP" --runs "$RUNS" \
  --scope full --order interleaved
```

`events.jsonl` 分开记录模型决策、工具反馈、工具返回摘要、文件差异和用量；`agent-result.json` 记录比赛协议完成状态与基线内部状态。`report` 的最终状态每 Case 只计一次，调用、token、费用估算与耗时则累加该 Case 的全部尝试。`completed` 和 `unverified_patch` 只表示 Agent 已结束或已改文件，不表示目标架构构建成功。模型输出是完整 UTF-8 文件内容；路径、符号链接、文件大小、重复调用、轮次、token、时间和费用预留由控制器检查。模型没有 shell、网络或 OBS 工具。费用按配置的每百万 token 价格及 Provider 返回用量计算；如 Provider 不返回用量，本例归为模型错误，不能视作零费成功。

长构建日志会截取开头约 4 KB 和末尾约 26 KB，保留末段实际失败行；`start` 事件记录原日志 SHA-256、长度和截取方式。原始日志仍在隔离工作区 `input/initial-build.log`。

官方 rc.3 Starter Kit 检查包：

```bash
cd ../工具/官方基线-rc3-source/starter-kit
./bb check --agent /mnt/d/竞赛/build-bench/buildbench-team/baselines/paper-fullfile
./bb test --agent /mnt/d/竞赛/build-bench/buildbench-team/baselines/paper-fullfile
./bb ready --agent /mnt/d/竞赛/build-bench/buildbench-team/baselines/paper-fullfile
./bb package --agent /mnt/d/竞赛/build-bench/buildbench-team/baselines/paper-fullfile
```

当前 rc.3 `runner/run-agent-case.sh` 的 Docker 启动参数只显式传入 `BB_WORKSPACE` 和 `PYTHONPATH`，不会透传 shell 中的 `BB_FULLFILE_*`。因此上述 `bb test`、`bb ready` 的失败不能仅靠在 WSL `export` 模型变量解决；须有官方认可的凭据注入与联网方式。不要修改官方 Runner 作为正式就绪证据，也不要把密钥打入 Agent 包。当前可用 `tools/fullfile_eval.py run` 在本地隔离工作区执行模型试跑。

Development Validation 的 Bundle 仅从已有补丁结果生成。无符号链接时打包展开源码树；有符号链接时重建完整 .dsc 源包及其引用归档。manifest 按官网当前 `schema_version: 0.1` 和 `development-recommended-v1` 生成。先用 `bundle-check` 核对清单与 SHA-256，再在官网选择完全相同的 Case 上传。`bundle-check` 是提交前结构检查，官方构建反馈仍需平台执行。

Quilt 源包若有模型修改的上游文件，重建 `.dsc` 时在临时副本里使用 `dpkg-source --auto-commit` 记录修改；不会改写 Agent 的 `work/repo`。本地目标构建完成后，用 `record-build` 指定已退出且状态为 0 的 Docker 容器、构建日志和 `.changes` 文件。它核对 `.changes` 中全部产物的大小、SHA-256 和 `.deb` 架构，要求至少一份目标架构二进制包，然后写入 `output/local-build-validation.json`，把 `result.json` 的 `final_status` 设为 `success`。Agent 原始 `baseline_status` 保持 `unverified_patch`。此状态只表示本地构建，平台反馈须另行保存。

```bash
PYTHONPATH=. python3 tools/fullfile_eval.py record-build --archive "$ZIP" --runs "$RUNS" \
  --ids CASE_ID --container BUILD_CONTAINER --changes "$CHANGES" --build-log "$BUILD_LOG"
```

固定样本或完整集结束后，可审计所有有补丁的工作树能否重建 Debian 源包，并保存每个 Case 的往返解包证据。无补丁的 Case 显示 `skipped`，不会被当作修复成功。逐例报告保留固定顺序、状态、错误、尝试次数和资源用量；完整批次因 1000 次调用上限结束时，用 `--missing-reason batch_cap_reached` 明确标记未生成工作树的 Case。

```bash
PYTHONPATH=. python3 tools/fullfile_eval.py source-check --archive "$ZIP" --runs "$RUNS" --scope daily > "$RUNS/source-check-daily.json"
PYTHONPATH=. python3 tools/fullfile_eval.py case-report --archive "$ZIP" --runs "$RUNS" --scope daily > "$RUNS/daily-case-results.json"
PYTHONPATH=. python3 tools/fullfile_eval.py case-report --archive "$ZIP" --runs "$RUNS" --scope full \
  --missing-reason batch_cap_reached > "$RUNS/full-case-results.json"
```

```bash
PYTHONPATH=. python3 tools/fullfile_eval.py bundle --archive "$ZIP" --runs "$RUNS" \
  --ids CASE_ID_1 CASE_ID_2 --bundle "$RUNS/development-validation.zip"
PYTHONPATH=. python3 tools/fullfile_eval.py bundle-check --archive "$ZIP" --runs "$RUNS" \
  --bundle "$RUNS/development-validation.zip"
```

当前没有任何真实模型补丁，因此没有可上传的修复 Worktree Bundle。正式比赛 Agent 是仓库 `agent/`，演示 Agent 是 `examples/`；这两个目录均不是论文基线。
