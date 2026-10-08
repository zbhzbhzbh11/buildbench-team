# Ten Original Failed RISC-V Cases Test Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 从本地 101 个真实原始构建失败包中选 10 个小包，测试 EvidenT 的本地失败复现、迭代修复和 RPM 验证。

**Architecture:** 使用 `../riscv_failed_repair` 中的失败源码、OBS 失败元数据和日志作为修复输入。分三例先导和七例扩展运行 `strict-docker`；每个包先自动核对原始失败基线，只有匹配才调用模型。`riscv_succeed_repair` 是另外 118 个包的成功快照，不是所选失败包的一一对应修复结果。

**Tech Stack:** Windows PowerShell、Python/uv、Docker `linux/riscv64`、openSUSE RPM、NovaCode OpenAI-compatible API。

**Spec:** `README.md` 的 “Local RISC-V RPM experiments” 与 “Build Repair Results”、`runs/local/runtime-recovery-20260929/RESULTS.md`，以及本机 `../riscv_failed_repair`、`../riscv_succeed_repair`。

## 数据来源核对

- `riscv_failed_repair` 有 101 个包：101 份元数据标为 `failed`，101 份 OBS 日志通过原始失败判定；94 包源码静态齐全，7 包需补全文件。
- `riscv_succeed_repair` 有 118 个包：116 份元数据标为 `succeeded`，2 包缺元数据；118 份日志均不属于原始失败。两个目录去掉 `failed_`/`success_` 前缀后互不重叠，合起来恰好覆盖论文清单中的 219 包。
- 此前盘点的 `../EvidenT-riscv-219-dataset/packages` 是另一份当前成功构建快照，不能替代上述 101 个失败输入。先前“只有一个失败包”的结论只适用于 EvidenT artifact 自带的缩减样例，已撤回。

## 十个目标案例

“源码体量”为包目录中除 OBS 构建日志外的文件合计，仅衡量输入体量，不代表 Docker 依赖安装时间。十例均为 `failed` 元数据、原始失败日志和静态齐全源码，体量低于 43 KiB。选择两种失败阶段和一个非 Python 包，避免全部只测同类错误。

| 包目录 | 源码体量 | 原始失败阶段 | BuildRequires 条数 |
| --- | ---: | --- | ---: |
| `failed_python-requests-hawk` | 10,674 B | `%check` | 5 |
| `failed_python-wirerope` | 15,473 B | `%check` | 7 |
| `failed_python-simplegeneric` | 16,445 B | `%build` | 4 |
| `failed_python-expiringdict` | 18,353 B | `%check` | 5 |
| `failed_python-espeak` | 20,383 B | `%build` | 5 |
| `failed_python-openwrt-luci-rpc` | 20,988 B | `%check` | 6 |
| `failed_python-jdatetime` | 27,109 B | `%check` | 8 |
| `failed_python-rencode` | 29,313 B | `%build` | 7 |
| `failed_python-pyaes` | 31,838 B | `%build` | 3 |
| `failed_stalld` | 42,689 B | `%build` | 1 |

已将十例的输入 SHA-256、spec 和 OBS 日志 SHA-256、依赖列表及先导/扩展分组固定在 `../RISC-V-ten-case-manifest.json`。五例失败于 `%check`，五例失败于 `%build`；本表只确认原始证据存在，尚不代表本地基线已复现。

未选体量最小的 `failed_rtla`（8,200 B）：它在 `%prep` 失败且依赖 `kernel-source`；源码小不意味着本地构建便宜。其余案例也必须先通过依赖和基线检查，不能预设十例都能在当前 RISC-V 仓库重建。

## Global Constraints

- 原始数据只读；每轮输出使用新的 `runs/local/` 目录，保存输入哈希、OBS 失败阶段、具体错误签名、模型及工具调用次数。
- 使用 `strict-docker`，通过 `EVIDENT_LOCAL_CONFIG_PATH=runs/local/runtime-recovery-20260929/strict-config.json` 固定镜像 ID `sha256:d5ab38cbbae6bdd93f70f2767e36fb384a1150bda3269aa1e82f4da3e02bd228`；启用 BuildRequires 和 `%check`。
- 只有本地基线与原始失败阶段和具体错误匹配的包才能进入 agent 修复。依赖不可用、QEMU 问题和基线不匹配分别记录，不计入已验证修复。
- 每包最多 20 次模型请求、120 次工具调用、3 次候选构建；密钥留在被 Git 忽略且权限受限的 `.env`。
- 只有本地重建成功，且二进制 RPM、源码 RPM 和日志文件 SHA-256 均复核通过，才标记 `local_verified`。

## Review Focus

- 混淆 `failed_repair`（EvidenT 当时未修好）与“不是原始失败”；这 101 包的原始 OBS 状态确实为 `failed`。
- 把 `succeed_repair` 的不同包当作所选 101 包的修复后配对版本。
- 本地依赖仓库变化导致 `environment_error`，却将其计为模型修复失败。
- 本地失败阶段或具体错误与 OBS 不一致，仍调用模型或计入成功率。
- 仅凭模型结论宣称修好，没有校验二进制 RPM、源码 RPM 和构建日志。

## Task 1：冻结样本和环境

- [ ] 对十个原始目录记录文件清单、输入哈希、`failed` 元数据和 OBS 日志失败阶段；确认数据集原目录没有被修改。
- [ ] 在仓库目录运行 `uv run --locked python -m unittest discover -s tests`，检查 strict 配置指向固定镜像 ID，并确认 `linux/riscv64` 环境探针可完成嵌套 tar 解压。

## Task 2：三例先导

- [ ] 使用全新输出目录对 `failed_python-requests-hawk`（`%check`）、`failed_python-simplegeneric`（`%build`）、`failed_stalld`（非 Python，`%build`）执行 `scripts/run_local_batch.py --profile strict-docker --repair`。将 `--root` 指向 `../riscv_failed_repair`，重复 `--package` 指定三个目录，并设置 `EVIDENT_LOCAL_CONFIG_PATH` 为上述 strict 配置文件。
- [ ] 逐包核对 `original_failure.status=ready`、`input.status=ready`、`baseline.status=match`。程序只应对匹配包调用模型；任何 `environment_error` 或 `baseline_mismatch` 都需保留日志并定位原因，再决定是否进入七例扩展。
- [ ] 对成功候选核对 `repair.status=succeeded`、`local_verified=true`、构建次数不超过 3，以及二进制 RPM 与源码 RPM 的存在和哈希。

## Task 3：七例扩展

- [ ] 在先导的环境与基线判定可信后，使用另一个全新输出目录对其余七例运行同一脚本、同一镜像和预算；原始数据仍只读。
- [ ] 保留每例的完整报告、原始 OBS 日志、本地基线日志、候选补丁、构建日志与产物哈希。先导中未匹配的案例可在明确原因并修复环境后单独重试，重试结果不得覆盖首次记录。

## Task 4：结论审计

- [ ] 分开统计 `selected=10`、静态就绪数、原始失败基线匹配数、实际调用 agent 数、本地验证成功数、环境错误数和基线不匹配数；只对基线匹配且实际尝试修复的包计算本轮修复率。
- [ ] 复核每个声称成功的二进制 RPM、源码 RPM 和日志 SHA-256；比较修复前后候选文件差异，并确认十个原始目录哈希没有变化。
- [ ] 将本轮结果与论文 118/219 的结果分开呈现。模型、时间点、依赖仓库和 Docker 后端均不同，不能把本轮十例直接当作论文复现实验结果。
