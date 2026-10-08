# RISC-V 十例 RPM 一键测试实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 用一条非交互命令，对已冻结的 10 个原始失败 RPM 包完成输入核验、本地失败复现、符合条件的迭代修复、严格重建和结果审计；任何单例失败都留下结果并继续其余案例。

**Architecture:** 新增一个总控入口，读取 `../RISC-V-ten-case-manifest.json`，在同一次运行中按 manifest 顺序处理三例先导和七例扩展。每例在独立子进程中复用现有 `scripts/run_local_batch.py --profile strict-docker --repair`，以隔离异常和保存逐例报告。总控只汇总、审计和给出退出码，不修改 EvidenT 的修复核心。全局环境不可用时生成完整诊断报告并安全结束；单例的基线不匹配、依赖问题、模型失败或超时不阻断后续案例。

**Tech Stack:** Windows PowerShell、Python 3/uv、Docker `linux/riscv64`、openSUSE RPM、NovaCode OpenAI-compatible API。

**Spec:** `../RISC-V-ten-case-manifest.json`、`../RISC-V-数据说明.md`、`docs/superpowers/plans/2026-09-30-small-riscv-case-tests.md`、`README.md` 的 “Local RISC-V RPM experiments” 和 “Build Repair Results”。

## 固定输入与预算

- 数据根目录：`D:\Build-Bench 挑战赛（ICSE 2027）\EvidenT-resources\riscv_failed_repair`；原始数据只读，所有运行文件存入仓库被 Git 忽略的 `runs/local/` 新目录。
- 测试顺序严格按 manifest：先 `failed_python-requests-hawk`、`failed_python-simplegeneric`、`failed_stalld`，再处理其余七例。顺序仅用于观察，不设置人工确认或先导通过率门槛；全局环境仍可用时处理完整十例。
- 固定 Docker 镜像 ID：`sha256:d5ab38cbbae6bdd93f70f2767e36fb384a1150bda3269aa1e82f4da3e02bd228`，架构 `linux/riscv64`，`strict-docker` 必须启用 BuildRequires、`%check`，禁止 `--nodeps`。
- 每例最多 1 次原始基线构建、3 次修复候选构建、20 次模型请求、120 次工具调用；本轮最多 10 次基线、30 次候选构建和 200 次模型请求。沿用当前每次 Docker 构建 3600 秒超时和每次模型请求 180 秒超时。总控每例最长 18000 秒，超时须停止该例进程树并留下 `timeout` 结果。上限只是资源保护，实际耗时取决于 QEMU、仓库和模型；十例的极端上限约 50 小时。
- `.env` 中已有 `gpt-5.6-luna` 与 NovaCode URL/密钥；总控只核验变量存在与模型名，不打印密钥，也不将完整环境变量写入报告。不得把之前 Debian/Build-Bench 的 `BB_DEV_*` 设置当作本仓库的模型配置。
- `riscv_succeed_repair` 的 118 个目录不作为这十例的配对答案；本轮只测试 manifest 中的 10 个原始失败输入。

## 输出与成功判定

每次运行新建 `runs/local/ten-case-YYYYMMDD-HHMMSS-<短随机号>/`，其中 `cases/<目录名>/` 保存原有 `report.json`、原始快照、基线日志、修复日志、补丁及 RPM；根目录写 `run.json`、`summary.json`、`summary.md`。`run.json` 包含 manifest SHA-256、Git commit、镜像 ID、配置摘要、开始/结束时间和每例子进程返回码，不能含密钥。每例完成立即原子写入总控检查点；异常也要保留标准输出、标准错误与分类理由。

只有以下条件同时成立才算 `local_verified`：原始 OBS 日志判定为真实失败；manifest 的目录、spec、OBS 日志及整树 SHA-256 与运行前后吻合；本地基线的失败阶段和具体错误与 OBS 匹配；候选经同一镜像的 `strict-docker` 成功构建；`artifacts_checked=true`；至少有一个 `riscv64`/`noarch` 二进制 RPM 和一个源码 RPM；重新计算的 RPM 与构建日志 SHA-256 等于报告值。模型声称成功或修复了但没有候选构建，均不算通过。

报告分开统计 `selected=10`、`input_ready`、`baseline_reproduced`、`repair_attempted`、`local_verified`、`baseline_mismatch`、`environment_error`、`timeout` 和 `not_attempted`。修复率分母只用 `repair_attempted`，同时公开 10 例中的验证通过数；不能将环境问题算作模型修复失败，也不能直接与论文的 118/219 比较。

## Review Focus

- 全局 Docker/QEMU/仓库不可用：在调用模型前诊断并写完整报告，十例标为未执行或环境错误，不伪造零成功率。
- 单例未捕获异常或子进程超时：保存该例异常/输出并继续下一例，不覆盖已完成的案例。
- 输入在运行中变化：前后重新计算整树 SHA-256，受影响例不允许 `local_verified`。
- 本地失败阶段或具体错误与 OBS 不一致：保留基线证据，跳过该例模型调用。
- 只出现二进制 RPM、只有源码 RPM、哈希不匹配或镜像 ID 不一致：一律撤销 `local_verified` 并保留报告理由。

---

### Task 1：实现清单核验和全局预检

**Files:** Create `tools/validation/ten_case_run.py`; create `tests/test_ten_case_run.py`；create `scripts/run_ten_case_evaluation.py`。

**Interfaces:** `load_selection(manifest_path: Path) -> dict` 校验 schema、恰好十个唯一目录且都在数据根内；`preflight_selection(selection: dict, repo_root: Path, config: dict) -> dict` 返回输入哈希、spec/日志哈希、静态状态、镜像与 Docker/QEMU 探针结果。CLI 接受 `--manifest`、`--output-dir`、`--preflight-only`，输出目录必须不存在。预检前设置 `EVIDENT_LOCAL_PROFILE=strict-docker` 并加载覆盖配置，否则现有默认配置是 `smoke`。

- [x] 在 `tests/test_ten_case_run.py` 先写测试：重复/越界目录、错误整树/spec/日志 SHA、非 `ready` 输入、输出目录位于数据根内或已存在、未设置模型变量和错误镜像 ID 均被拒绝；错误消息不得包含 API key。
- [x] 运行 `uv run --locked python -m unittest tests.test_ten_case_run`，确认新测试先失败。
- [x] 实现 manifest 读取和核验，整树哈希复用 `tools.dataset.preflight.inspect_package`；spec、OBS 日志用 `tools.validation.local_result.file_sha256`；核验 `check_original_failure` 为 `ready` 及 manifest 失败阶段。全局调用 `check_local_environment`，核对返回镜像 ID；写入 `run.json` 后才开始耗时构建。
- [x] 运行新测试和现有 `uv run --locked python -m unittest discover -s tests`，要求全部通过；`--preflight-only` 不调用模型也不做包构建，仍生成输入和环境报告。

### Task 2：实现十例不中断的单次总控

**Files:** Modify `tools/validation/ten_case_run.py`；modify `scripts/run_ten_case_evaluation.py`；modify `tests/test_ten_case_run.py`。

**Interfaces:** `run_selection(selection: dict, output_dir: Path, config_path: Path, case_timeout_s: int = 18000) -> dict`。每例用当前虚拟环境的 `sys.executable` 调用现有 `scripts/run_local_batch.py --root <dataset_root> --output-dir <run>/cases/<name> --profile strict-docker --package <name> --limit 0 --repair`。通过子进程环境传入固定 `EVIDENT_LOCAL_CONFIG_PATH`；子进程标准输出/错误分别落盘。每例结束后原子写入总控检查点，直到十例均有终态。

- [x] 写假子进程测试：第二例返回非零、抛异常或超时，第三例仍被调用；基线不匹配例的 `repair_attempted=0`；已存在的输出目录绝不覆盖；每例完成后 `run.json` 可解析。
- [x] 运行新测试，确认先失败。
- [x] 实现逐例隔离。只在明确的 HTTP 401/403 或全局网络连接故障时，后续例继续跑基线但不再重复调用模型，并标注 `model_environment_error`；普通包级失败继续全量流程。用可终止进程树的方式处理 18000 秒超时，避免遗留子进程。只有 Docker/QEMU 全局探针失败才提前结束；所有提前结束路径写完终态报告。
- [x] 运行新测试和全量单测，要求全部通过。

### Task 3：实现独立审计和汇总

**Files:** Modify `tools/validation/ten_case_run.py`；modify `tests/test_ten_case_run.py`。

**Interfaces:** `audit_selection(selection: dict, run_dir: Path) -> dict` 读取各例 `report.json`，复算成功候选的构建日志和 RPM SHA、RPM 种类、`validation_profile`、`image_id`；复算十个原始输入整树哈希；生成 `summary.json` 和 `summary.md`。状态有 `verified`、`repair_failed`、`baseline_mismatch`、`input_error`、`environment_error`、`timeout`、`not_attempted`，每例保留原始报告路径及理由。

- [x] 写测试：伪造 `local_verified=true` 但缺源码 RPM、改动一个 RPM、改动日志、换镜像、改动原始输入，审计都必须拒绝；十例总数与各状态数一致，修复率分母正确。
- [x] 运行新测试，确认先失败。
- [x] 实现证据审计、统计、报告和异常时仍可输出的最终汇总；报告不得包含 `.env` 或密钥内容。
- [x] 运行 `uv run --locked python -m unittest discover -s tests`，要求全部通过。

### Task 4：正式一次运行并复核

**Files:** `runs/local/ten-case-*/`（生成，不提交 Git）；`docs/superpowers/plans/2026-09-30-riscv-ten-case-one-shot-test.md`（勾选执行状态）。

- [x] 在仓库根目录完成单测、`--preflight-only` 干跑，确认十个原始输入哈希与镜像探针均通过。干跑用独立的新输出目录，不复用正式目录。
- [x] 用下列 PowerShell 命令启动唯一一次正式运行；脚本全程不要求用户交互，十例按照固定清单运行：

```powershell
Set-Location 'D:\Build-Bench 挑战赛（ICSE 2027）\EvidenT-resources\EvidenT-rpm-local-worktree'
$manifest = 'D:\Build-Bench 挑战赛（ICSE 2027）\EvidenT-resources\RISC-V-ten-case-manifest.json'
$env:EVIDENT_LOCAL_CONFIG_PATH = (Resolve-Path 'runs/local/runtime-recovery-20260929/strict-config.json').Path
$runDir = Join-Path (Get-Location) ('runs/local/ten-case-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + [guid]::NewGuid().ToString('N').Substring(0,8))
uv run --locked python scripts/run_ten_case_evaluation.py --manifest $manifest --output-dir $runDir
```

- [x] 总控退出后读取 `summary.json`、逐例 `report.json` 和成功候选 RPM/日志；确认 `selected=10`、十例都有终态、manifest 与原始目录哈希未变、`local_verified` 仅来自独立审计通过的案例。退出码 `0` 表示流程完整且无环境/审计错误，`2` 表示流程完整但存在环境或审计错误，`1` 表示清单/全局预检失败；安全输出目录内的三类结果都必须有最终报告。修复成功数可以为零，不能预设十例均可本地复现。
- [x] 将实际模型、镜像、日期、每例状态、可复现基线数、修复尝试数、验证成功数和主要失败原因写入最终结果摘要；不要把本轮结果称为论文原始复现实验。

## 现实边界

目前现有 `run_local_batch.py` 可以一次传入十个 `--package`，但批处理在未捕获异常时可能中断，且没有上述输入哈希复核和跨案例审计。因此正式运行前须先完成 Tasks 1–3；仅有本计划文件并不表示已执行十例，也不表示已修好任何新增包。

## 执行结果（2026-09-30）

- 正式运行目录：`runs/local/ten-case-20260930-105024-e9fc78f9/`；`summary.md`、`summary.json`、`run.json` 和每例证据均已生成。正式运行退出码为 `2`，原因是一个案例遇到本地依赖仓库错误。
- 单测：`uv run --locked python -m unittest discover -s tests`，97 项通过，2 项跳过。
- 全局 Docker/QEMU 预检通过，使用固定镜像 `sha256:d5ab38cbbae6bdd93f70f2767e36fb384a1150bda3269aa1e82f4da3e02bd228`；十个输入前后哈希和 manifest 哈希一致。
- 统计：10 例中，5 例基线匹配；对这 5 例尝试修复，4 例通过 RPM/日志独立审计，修复率 4/5（80%），占全部十例的 4/10（40%）。另有 4 例基线不匹配、1 例本地构建环境错误、0 例超时。
- `failed_python-requests-hawk`、`failed_python-wirerope`、`failed_python-openwrt-luci-rpc`、`failed_python-jdatetime`：均在严格 RISC-V Docker 环境通过候选重建，二进制 RPM、源码 RPM 和日志哈希核验通过。
- `failed_python-simplegeneric`、`failed_pyaes`：本地构建未复现原始 OBS 失败；`failed_stalld`、`failed_python-rencode`：本地失败阶段与 OBS 不同。四例都按基线门控跳过模型修复。
- `failed_python-expiringdict`：基线匹配，修复候选未验证成功；repair log 记录模型续接时 `APIConnectionError`。
- `failed_python-espeak`：严格构建依赖安装失败，`python313-devel` 的仓库 URL 返回 404；此项归为环境错误，不计作模型修复失败。
- 执行中发现并修复了总控创建案例目录过早、审计器读取镜像字段位置不正确两处问题；已对完成产物重跑审计，没有重复调用模型或构建。未来运行的模型断连识别也已覆盖 `APIConnectionError`。
- 结果仅代表本机、当前仓库状态和本次依赖仓库快照下的十例测试，不等同于论文 118/219 的复现实验。
