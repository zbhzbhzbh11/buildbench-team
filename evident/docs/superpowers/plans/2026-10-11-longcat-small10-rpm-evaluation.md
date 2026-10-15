# LongCat-2.0 小体量 10 例 RPM 测试计划

> **For agentic workers:** 执行时使用 superpowers:executing-plans，依次完成下面的检查项。本计划阶段仅生成清单并核验原始输入，不启动 Docker 重建或模型修复。

**Goal:** 从固定 31 例中选择小体量的 10 例，验证 LongCat-2.0 的实际 RPM 修复能力，并分别判断构建结果与功能质量。

**Architecture:** 复用当前 agent、原始失败输入、固定 RISC-V Docker 镜像和既有评测执行器。逐例先重建原始输入，复现匹配才进入模型修复；候选构建通过后，另做差异及功能核查。

**Tech Stack:** Windows PowerShell、项目 .venv、LongCat OpenAI 兼容接口、Docker/RISC-V、RPM、容器 Python 3.13。

**Spec:** 用户要求“从31例中调10例体量较小的制定测试计划”，模型使用已完成普通对话、工具调用及工具结果回传测试的 LongCat-2.0。

## 1. 选择依据与已完成的检查

- [x] 从 `EvidenT-resources/RISC-V-rpm-31-test-selection.json` 中按 `source_bytes_excluding_obs_log` 升序选择最小 10 例，保留原 case_id。
- [x] 核实实际文件大小与原清单一致，核对 10 例完整输入、spec、OBS 日志哈希。
- [x] 读取归档目录表，确认展开体量和链接数量；未解压、修改或移动原始数据。
- [x] 生成能由既有 `load_selection()` 加载的独立清单，原 31 例清单保持不变。

输入体量包含压缩源码、spec、原补丁和辅助材料，不含 OBS 日志。下表的展开体量仅统计归档普通文件内容，非构建所需磁盘空间；依赖安装和构建产物通常更大。KiB = 1024 字节。

| 执行顺序 | 原 case_id | 包 | 输入 KiB | 归档展开 KiB | OBS 阶段 | 核查重点 | 10月8日历史整例耗时（分钟） |
|---|---|---|---:|---:|---|---|---:|
| 1 | RPM31-01 | requests-hawk | 10.4 | 27.8 | %check | 旧 unittest 断言等价迁移，原 17 项测试 | 11.6 |
| 2 | RPM31-02 | wirerope | 15.1 | 41.2 | %check | 描述符检查与异常处理，原 9 项测试 | 8.5 |
| 3 | RPM31-03 | expiringdict | 17.9 | 26.9 | %check | nose 辅助断言、repr 及自引用递归 | 8.8 |
| 4 | RPM31-04 | openwrt-luci-rpc | 20.5 | 52.1 | %check | snapshot 解析与共享版本解析器副作用 | 18.5 |
| 5 | RPM31-05 | jdatetime | 26.5 | 98.7 | %check | locale 恢复语义、原测试及合法文档链接 | 11.4 |
| 6 | RPM31-12 | rencode | 28.6 | 94.8 | %build | RISC-V 编译选项与编码解码，原 42 项测试 | 8.9 |
| 7 | RPM31-07 | pyp | 30.2 | 85.8 | %check | 异常、traceback 和调用栈语义 | 36.6 |
| 8 | RPM31-13 | hid-parser | 32.6 | 140.9 | %check | 警告捕获兼容、原 73 项测试 | 13.1 |
| 9 | RPM31-10 | odorik | 36.8 | 138.9 | %check | 断言迁移、原 63 项测试、合法文档链接 | 13.5 |
| 10 | RPM31-14 | autopage | 38.4 | 129.2 | %check | 输出编码名称兼容、原 136 项测试 | 14.7 |

历史耗时来自 `runs/local/rpm-optimization-20261008-185632/final-results.json` 的逐例 `evidence_source` 所在运行目录的 `run.json` 开始/结束时间，包含原始重建和模型修复，为最终被采纳的那次运行的耗时，不包含更早失败重试或后续独立功能审查。合计 8737.96 秒，约 2.43 小时。

这 10 例的该历史结果为 9 例候选构建通过、7 例当时认可的有效修复；`expiringdict`、`openwrt-luci-rpc` 有功能回归，`pyp` 修复未通过。历史认可限于当时核查范围，不保证复查或本轮仍成立。

## 2. 文件与环境约束

新增材料：

- 清单：`D:/Build-Bench 挑战赛（ICSE 2027）/EvidenT-resources/RISC-V-rpm-longcat-small10-selection.json`。
- 选择证据：`runs/local/longcat10-selection-20261011/selection-evidence.json`，记录全部 31 例体量排序和选中 10 例核验结果。
- 选择脚本：`runs/local/longcat10-selection-20261011/prepare_selection.py`，只读原输入和历史报告，生成上述材料。
- 本计划：`docs/superpowers/plans/2026-10-11-longcat-small10-rpm-evaluation.md`。

正式执行保持以下设置：

- 当前接入分支 `evident-model-longcat-20261011`，测试计划生成前提交 `9c1c16d24f1036903ba3937cc4848740e0dbd5c3`；RPM 修复核心来源于回退后的 14 例历史版本。
- `LongCat-2.0`，`https://api.longcat.chat/openai/v1`，请求字段 `max_tokens`。密钥从仓库外加密文件加载。
- 每例最多 30 次模型调用，最后 8 次优先收尾；120 次工具调用；每次输出上限 16000；模型请求超时 180 秒。
- 镜像固定为 `sha256:d5ab38cbbae6bdd93f70f2767e36fb384a1150bda3269aa1e82f4da3e02bd228`，严格安装 BuildRequires，不使用 `--nodeps`。
- 配置 `runs/local/runtime-recovery-20260929/strict-config.json`；记录容器实际 Python 路径及版本，不能用主机版本代替。
- 单例总超时沿用 18000 秒，按清单串行执行，先跑前两例以尽早暴露实际 agent 集成问题。
- 使用未修改的原始输入；不把旧候选、旧补丁或历史质量结论提供给模型当作答案。执行器使用目录、输入哈希、OBS 原证据等字段；`comparison_reference` 仅用于运行后的对照。
- 本轮正式执行会将修复所需的公开源码、构建日志和上下文发送到 LongCat；本计划阶段未发送这些数据。
- 保留合法包内链接并核验其边界，不因链接而省略文件。`jdatetime` 与 `odorik` 归档各有 1 个链接。
- 依赖来自在线仓库，固定镜像未冻结仓库内容；记录实际版本和仓库状态。

## 3. 执行流程

### 任务 A：启动前预检

- [ ] 保存运行说明：提交、Git 工作区差异、清单 SHA256、模型/预算、镜像 ID 和非敏感实际配置。
- [ ] 加载 LongCat profile。确认 API 验证记录 `runs/model-probes/20261011-110507-586411/result.json` 的 3 项检查通过；只有接口状态变化才重新探测。
- [ ] 在独立新目录执行 `--preflight-only`，核验输入与 RISC-V Docker 环境；预检不调用模型修复，也不重建包。
- [ ] 预检为 ready 才正式启动；如失败，先区分输入、Docker/QEMU、仓库、凭据等问题，不计为模型修复失败。

### 任务 B：完整执行 10 例

- [ ] 每例先构建原始输入，对照 OBS 的失败阶段和具体错误；匹配才调用模型。不匹配的例子保留并解释原因，不临时换包。
- [ ] 执行模型修改与候选重建，保留完整 stdout/stderr、build.log、实际结果 JSON、工具反馈、输入哈希、RPM/SRPM 和补丁差异。
- [ ] 前两例结束后核对实际工具调用、最终候选是否真正进入构建以及是否取得结果；若发现共性集成故障，先定位，避免把剩余修复都算作模型能力失败。
- [ ] 单例真实修复失败后继续下一例。遇到 API 中断时，现有执行器可能将后续案例转为仅原始重建；这些案例必须列为“模型未执行”，不能声称完整修复测试已经完成。
- [ ] 环境恢复后，从原清单生成只含未完成案例的临时子清单，在新目录补测；已完成结果保留，按 case_id 合并，并记录每例来自哪次运行。无新增通用恢复系统。

启动命令（预检和正式执行目录必须不同）：

```powershell
Set-Location -LiteralPath 'D:\Build-Bench 挑战赛（ICSE 2027）\EvidenT-resources\EvidenT-rpm-local-worktree'
& .\scripts\Use-ModelProfile.ps1 -Profile longcat
$env:EVIDENT_LOCAL_CONFIG_PATH = (Resolve-Path .\runs\local\runtime-recovery-20260929\strict-config.json).Path
$env:EVIDENT_LOCAL_PROFILE = 'strict-docker'
$env:EVIDENT_VALIDATOR_BACKEND = 'docker'
$env:EVIDENT_MODEL_MAX_CALLS = '30'
$env:EVIDENT_MODEL_FINISH_RESERVE = '8'
$env:EVIDENT_TOOL_MAX_CALLS = '120'
$env:LLM_MAX_OUTPUT = '16000'
$env:LLM_TIMEOUT_S = '180'
$selectionPath = (Resolve-Path ..\RISC-V-rpm-longcat-small10-selection.json).Path
$testStamp = (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + [guid]::NewGuid().ToString('N').Substring(0,8)

& .\.venv\Scripts\python.exe -X utf8 -B .\scripts\run_ten_case_evaluation.py `
  --manifest $selectionPath --output-dir ('runs/local/longcat10-preflight-' + $testStamp) `
  --case-timeout 18000 --preflight-only
if ($LASTEXITCODE -ne 0) { throw 'Preflight failed; inspect preflight.json before starting repairs.' }

& .\.venv\Scripts\python.exe -X utf8 -B .\scripts\run_ten_case_evaluation.py `
  --manifest $selectionPath --output-dir ('runs/local/longcat10-' + $testStamp) `
  --case-timeout 18000
```

脚本虽叫 `run_ten_case_evaluation.py`，实际按清单遍历，没有新增“必须恰好十个”的执行规则。

### 任务 C：候选功能核查和汇总

- [ ] 构建通过后逐例审查差异：没有跳过原失败测试、缩减输入覆盖、弱化断言、修改目标解释器或依赖降版本绕行，没有整文件替换导致的功能删除。
- [ ] 对允许的测试兼容修改检查原输入和断言目的是否保留；测试数量仅是线索，不能单独证明功能正确。
- [ ] 对 `expiringdict` 检查普通与自引用值的 repr、过期/容量行为；对 `openwrt-luci-rpc` 检查 snapshot 与正常版本分类、模块重载、`packaging.version.parse` 原行为。可复用历史探针逻辑，但路径必须指向本次候选，不使用旧候选的结果。
- [ ] 对 `jdatetime`、`odorik` 核对链接目标存在、内容完整，原测试继续执行；对 `pyp` 核对原错误/traceback 用例，不能改期望隐藏调用栈缺失。
- [ ] 对其他案例核对上表对应原测试、业务调用和补丁影响；运行必要的针对性补充检查，记录实际解释器、依赖、命令和输出。
- [ ] 核查结果分别标记为“构建未通过”“构建通过、功能待核查”“发现回归”“有效修复（在已核查范围内）”。证据不足的候选不得计入有效修复，说明缺什么证据。
- [ ] 汇总选中数、原失败复现数、模型进入数、候选构建通过数、有效修复数、回归数、待核查数，以及 API/环境/预算/修复方案错误。给出每例结果和证据链接。
- [ ] 与 10月8日同 10 例结果逐一对照：历史为 9 例构建通过、7 例认可、2 例回归、1 例未通过。不同轮依赖、随机输出和功能核查范围可能不同，历史对照不能单独证明变化只由模型导致。

## 4. 时间、预算和结束条件

预计预留 **3–5 小时**执行与核查，依据是该子集历史整例耗时约 2.4 小时，加上当前模型响应、网络仓库和补充功能检查的不确定性；这是规划估计，不是保证。10例的修复模型调用预算合计最多300次，不包含可选独立探测；输出上限不是预计实际消耗，不能据此估算准确费用。

结束条件：10例都有最终归类和证据；所有本轮构建通过候选都有独立质量结论，不能只列构建成功便结束。若基础环境或外部接口持续不可用，明确记录未完成项和阻塞，不把它们变成修复失败。没有人工针对包编写答案的步骤。

## Review Focus

1. 小源码不一定快：`pyp` 历史约37分钟，保留原预算与超时，不为追求速度裁剪验证。
2. 合法链接误判：在两个含链接归档的案例检查完整展开、路径边界及最终归档。
3. 构建成功却有功能回归：两个历史回归案例必须补充独立行为检查。
4. API中断导致后续模型未执行：核对 `repair_attempted`，恢复后补测未完成项。
5. 对照误用早期50例历史：本轮使用新清单 `comparison_reference` 的10月8日最终结果；原 cases 内 `historical_*` 是继承的早期50例资料。
