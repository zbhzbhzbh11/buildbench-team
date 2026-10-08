# EvidenT RISC-V Local Validation Implementation Plan

> 当前执行计划：专注 EvidenT 的 RISC-V RPM 修复和本地重建验证。暂不开发 Build-Bench 单 case 入口、工作区协议或参赛包；将来需要参赛时再依据当时规则重做适配设计。

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让 EvidenT 在本机对公开 RISC-V RPM 包完成可审计的“原始失败复现→模型修复→干净重建→RPM 产物检查→失败反馈再修复”，并对 219 包报告真实覆盖范围。

**Architecture:** 保留 `client.py` 的 MCP 修复循环和现有 openSUSE/RPM 工具；新增只读数据预检和结构化本地构建结果。先用随附 Docker 镜像完成单包闭环，再为批量包试验有完整依赖的 Docker 构建；本地 `osc build` 只作为独立、明确标记的覆盖扩展。

**Tech Stack:** Python 3.11+、`uv.lock`、MCP、OpenAI-compatible chat completions、Docker `linux/riscv64`、QEMU/binfmt、`rpmbuild`、RPM 查询工具；可选 `osc build`。

**Spec:** `docs/superpowers/specs/2026-09-29-riscv-local-validation-design.md`

## Global Constraints

- 公开数据集和原始 OBS 日志只读；运行输出位于新建的 `runs/local/<run-id>/`。
- 所有容器和模型调用有明确超时；不把环境错误、缺输入或超时伪装成包修复失败。
- `smoke` 仅作工具链检查；只有基线失败可比、依赖满足、RPM 产物检查通过的 `strict-docker` 或 `osc-local` 结果才计入各自的本地修复率。
- 保留 `%check` 和实际功能；禁止用 `--nodeps` 结果声称完整依赖验证。
- 每轮至多一次受控重建，默认最多三次候选构建；保存候选源码哈希、日志哈希、镜像 ID、补丁与产物哈希。
- 不把论文的已修复输入、成功标签或答案交给模型；不把本地结果命名为 OBS 论文复现成绩。
- 实施前在 EvidenT 的独立 Git 工作树中进行；不覆盖当前 `main` 或原始数据集。

## Review Focus

1. 缺 `.spec`、缺真实 Source/Patch 或待解析 `_service`：Task 1 测试应稳定分类，不尝试修复。
2. Docker 不可用、QEMU 无法执行 `riscv64`、镜像错误：Task 2/3 测试应返回 `environment_error`。
3. `rpmbuild` 退出 0，但无 RPM 或 RPM 架构错误：Task 2 测试应拒绝 `succeeded`。
4. 第二轮目录同时有原始 OBS 日志和新失败日志：Task 4/5 测试应只传最新绑定日志。
5. 模型给出工作区外路径、符号链接越界或重复调用：Task 4/5 测试应拒绝修改或重复执行。

---

### Task 1: 只读数据集预检与运行副本

**Files:**
- Create: `tools/dataset/preflight.py`, `scripts/preflight_dataset.py`, `tests/test_dataset_preflight.py`
- Modify: `config_utils.py`（仅增加运行目录解析）

**Interfaces:**
- Produces: `inspect_package(package_dir: Path) -> dict`，含 `name/status/spec_path/source_files/reason/input_sha256`；`inspect_dataset(root: Path) -> list[dict]`；`snapshot_package(package_dir: Path, run_dir: Path) -> Path`。
- Status: `ready`、`missing_spec`、`needs_materialization`、`invalid_input`。`ready` 只表示静态输入可用，不表示能够构建。

- [ ] 写 `tests/test_dataset_preflight.py`：缩小版包得到 `ready`；缺 `.spec` 包得到 `missing_spec`；缺 Source 且有 `_service` 得到 `needs_materialization`；快照不写原目录；符号链接越界被拒绝。
- [ ] 运行 `uv run python -m unittest tests.test_dataset_preflight -v`，确认新增测试先失败。
- [ ] 实现上述接口及 `scripts/preflight_dataset.py --root ... --output ...`，输出每包 JSON 和汇总计数；不按文件后缀猜测 Source 是否齐全，必要时将情况归入 `needs_materialization`。
- [ ] 重跑单测，确认全部通过；对 219 包实际执行预检，核对总数 219，并人工复核目前已观察到的 4 个缺 `.spec` 包。
- [ ] 提交本任务的代码与测试，保留预检报告为运行产物，不提交到源码。

### Task 2: 结构化 Docker 重建与可留存 RPM 产物

**Files:**
- Create: `tools/validation/local_result.py`, `tests/test_local_docker_result.py`
- Modify: `tools/validation/docker_build.py`, `tools/validation/check_build_res.py`

**Interfaces:**
- Produces: `run_docker_build_result(package_dir: Path, package_name: str, config: dict, output_dir: Path) -> dict` 和 `check_main_result(input_dir: Path, package_name: str, output_dir: Path) -> dict`。
- Result fields: `status/exit_code/log_path/log_sha256/source_sha256/image_id/platform/artifacts/artifacts_checked/validation_profile/reason`；`status` 为 `succeeded|failed|timeout|environment_error`。
- 保留原 `check_main(...) -> str` 兼容入口，直到 Task 5 将客户端切换完成。

- [ ] 写单测：容器退出 0 且正确 RPM/SRPM 存在才成功；退出 0 但无产物、架构错误、日志缺失均不能成功；构建失败、超时、Docker 不可用分别保留不同状态。
- [ ] 运行 `uv run python -m unittest tests.test_local_docker_result -v`，确认失败。
- [ ] 实现结果契约：构建输出挂载到新建 `output_dir/artifacts/`，在容器清理后仍存在；用容器内 RPM 工具检查包元数据，记录 SHA-256；日志写到 `output_dir/build.log`。
- [ ] 固定 `docker run --platform linux/riscv64 --pull never` 和镜像 ID；记录命令、超时和容器退出码；构建时不把生成的日志或旧 RPM 复制进 SOURCES。
- [ ] 重跑单测与原 `scripts/smoke_test.py` 的非验证模式，确认兼容入口仍可用；提交。

### Task 3: 本机构建环境与基线复现门

**Files:**
- Create: `tools/validation/baseline.py`, `tests/test_baseline_gate.py`
- Modify: `config/paths.yaml`, `scripts/validate_package.py`, `REQUIREMENTS.md`

**Interfaces:**
- Produces: `check_local_environment(config: dict) -> dict` 和 `compare_baseline(obs_log: Path, local_result: dict) -> dict`。
- Profiles: `smoke` 沿用发布镜像；`strict-docker` 关闭 `rpmbuild_nodeps`，启用明确的依赖准备并记录实际镜像 ID。`compare_baseline` 输出 `match|mismatch|environment_error` 及阶段、关键错误证据。

- [ ] 写单测：错误架构镜像、缺 QEMU、依赖安装失败不进入修复；本地日志错误阶段或根因与原 OBS 日志不符时返回 `mismatch`；可比错误返回 `match`。
- [ ] 运行 `uv run python -m unittest tests.test_baseline_gate -v`，确认失败。
- [ ] 在验证脚本加入显式 profile 和 `--output-dir`；`strict-docker` 的依赖准备须在候选构建前完成或失败关闭，禁止自动退回 `--nodeps`。
- [ ] 重跑单测；人工环境门依次验证 Docker Engine、加载的镜像 ID、`linux/riscv64` 的 `uname -m`、QEMU/binfmt 和缩小版原始 `%check` 失败。
- [ ] 记录镜像、QEMU、仓库及依赖解析证据；提交。环境门不通过时停止实时实验，不修改源码来掩盖环境问题。

### Task 4: 最新日志、受限编辑与自动历史

**Files:**
- Modify: `tools/analysis_and_repair/anomaly_detection.py`, `server.py`
- Create: `tests/test_repair_evidence.py`

**Interfaces:**
- `log_anomaly_detection_tool(input_dir: str, log_path: str) -> ...` 只处理指定的完整日志；路径必须在本次运行目录内。
- `modify_file_tool(file_path: str, new_content: str) -> ...` 保留 MCP 名称，服务端依据初始化时登记的包工作区验证真实路径，成功后自动追加修改前后哈希及差异。

- [ ] 写单测：两个日志共存时只读取显式最新日志；旧缓存因编辑失效；外部路径及符号链接越界被拒绝；一次编辑自动生成恰好一条历史。
- [ ] 运行 `uv run python -m unittest tests.test_repair_evidence -v`，确认失败。
- [ ] 修改工具实现；修正重复调用检查与记录使用的键类型；将生成的日志、构建目录与原始源码区分开。
- [ ] 重跑单测，并检查现有 `.spec` 编辑和源码归档工具仍在包工作区内执行；提交。

### Task 5: 将修复循环接入结构化本地反馈

**Files:**
- Modify: `client.py`, `server.py`, `utils/prompts/merged_prompt_loop.txt`
- Create: `tests/test_local_repair_loop.py`

**Interfaces:**
- `check_build_result` MCP 工具返回 Task 2 的结果 JSON；客户端持有 `latest_result`、`candidate_sha256` 和已用构建次数。首轮使用发布 OBS 日志；后续轮次仅使用 `latest_result.log_path`。

- [ ] 写假模型/假验证器单测：失败→更新日志→成功；环境错误立即停止；同一轮不重复构建；最多三次候选构建；结构化结果不因包含文字 `success` 而误判；未编辑候选不重建。
- [ ] 运行 `uv run python -m unittest tests.test_local_repair_loop -v`，确认失败。
- [ ] 切换客户端和服务端到结构化结果；将 MCP 工具 schema 转为 OpenAI chat-completions 所需的函数参数字段，并用兼容服务做一次真实工具调用探测。
- [ ] 更新提示词，明确 `smoke`、`strict-docker` 与最新日志的含义；修正历史与缓存的更新顺序。
- [ ] 重跑单测及无模型的 MCP 冒烟检查；提交。

### Task 6: 本地 `osc build` 可行性试验与小批量报告

**Files:**
- Create: `tools/validation/osc_build.py`, `scripts/run_local_batch.py`, `tests/test_local_batch.py`
- Modify: `tools/validation/check_build_res.py`, `README.md`

**Interfaces:**
- `run_osc_build_result(package_dir: Path, package_name: str, config: dict, output_dir: Path) -> dict` 返回 Task 2 的同一结果契约，并明确标注 `validation_profile=osc-local`。
- `run_local_batch(root: Path, output_dir: Path, package_names: list[str], profile: str) -> dict` 输出每包报告及独立的覆盖率分母。

- [ ] 写单测：`osc` 超时/缺项目参数/依赖下载失败分类为环境错误；Docker 与 `osc` 结果分开统计；基线未重现的包不进入修复率分母。
- [ ] 运行 `uv run python -m unittest tests.test_local_batch -v`，确认失败。
- [ ] 实现可选 `osc-local` 后端，显式记录 OBS API、项目、仓库、架构和构建根；仅在本机执行构建，不向 OBS 上传候选；依赖下载仍可使用 OBS 服务。
- [ ] 实现批量运行器：默认先跑预检与基线，10 包小批量需要显式模型配置，输出 `input_coverage`、`baseline_reproduced`、`local_verified`、`environment_error` 等互不混淆的指标。
- [ ] 重跑单测；实际完成缩小版单包闭环，再选择 10 个不同失败阶段的完整输入运行，并记录每个环境差异；最后仅在基线覆盖足够时启动更大批次。提交代码和文档，不提交模型密钥或运行产物。

## 里程碑与决策点

| 里程碑 | 可验收产物 | 继续条件 |
|---|---|---|
| M0 环境 | Docker、镜像、QEMU、Python 依赖健康记录 | `linux/riscv64` 命令和缩小版原始失败均可运行 |
| M1 验证器 | 干净构建的完整日志、结构化结果、留存 RPM | 无产物/缺日志/错误架构不会误报成功 |
| M2 Agent 单例 | 缩小版包的一次真实模型修复轨迹 | 失败反馈确实进入下一轮，最终产物可检查 |
| M3 十包试验 | 输入覆盖和基线重现报告 | 决定继续 Docker、试用 `osc-local` 或补齐数据 |
| M4 全集 | 219 包预检及可重现子集修复报告 | 分母和环境失败透明，结果标记为本地实验 |

**工作量预估（仅排期参考）：** 环境恢复与 M0 约 1–3 天；M1–M2 的代码及联调约 4–8 天；十包和构建依赖准备约 3–7 天。219 包批量阶段取决于缺失 Source、仓库可用性、QEMU 速度和模型调用预算，先以 M3 数据重新估算。
