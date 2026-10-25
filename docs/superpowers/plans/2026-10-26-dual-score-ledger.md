# Build-Bench 双口径工具 Implementation Plan

> **For agentic workers:** Use superpowers:executing-plans inline. Follow RED→GREEN; one fresh-context review at the end.

**Goal:** 只读生成可复现、可追溯的双口径报告和独立 200 例覆盖台账。

**Architecture:** 独立 Python 包；稳定内容寻址快照、严格冻结身份、版本化格式适配、纯函数归约和静态报告。

**Tech Stack:** Python 3.11 标准库、unittest、JSON Schema 文档。

**Spec:** `docs/superpowers/specs/2026-10-26-dual-score-ledger-design.md`

## Global Constraints

- 规范固定 fe19b62 / 9ed72814…；不自行改计分规则。
- 所有新产物在 D 盘；只读原始证据；不执行 Agent、模型、VM、构建或官网任务。
- 不修改材料任务、Runner 或 Agent 文件，不合并未完成分支。
- 固定分母，L+F+B+Q=N；本地与官网独立；不同实验不拼分。
- 真实证据不足保留未知，模拟 200 例明确标模拟。

## Review Focus

- 缺失/错误类型/未知 schema/重复 JSON 键不得提升为成功。
- 早期轮次缺证、后续成功或冲突时不得历史择优。
- 更正链分叉、错候选、错配置及截止时间后的回执不得计 S。
- 文件半写、批读取期间变化及原证据消失不得复用旧成功。
- 输出路径、相对证据路径和增量导入不得覆盖输入或重复计数。

### Task 1: 冻结身份和安全快照

Files: `tools/buildbench_results/identity.py`, `snapshot.py`, `tests/test_identity_snapshot.py`。

- [ ] 先写测试：重复 Case/错 SHA 拒绝；模型变化分组；半写及重复键待定；原字节保留；增量导入幂等。
- [ ] 执行 unittest，确认缺实现失败。
- [ ] 实现 `validate_config(config)`、`identity_digest(config)`、`Snapshot.read(ref)` 和内容寻址存储。原始证据只读，批末复核变化。
- [ ] 运行针对性测试，确认通过。

### Task 2: 双口径归约与报告

Files: `scoring.py`, `reporting.py`, `tests/test_scoring.py`。

- [ ] 先写固定分母、R1失败R2通过、未修改、环境阻塞、未结束不归F、错身份、更正和本地官网分离测试。
- [ ] 执行并确认失败，再实现 `summarize(config, events, snapshot)`。
- [ ] 明确选包、证据逐项校验；输出所有轮次和官网历史。
- [ ] 验证模拟200例 L=40/F=20/B=100/Q=40，所有格式一致且明确模拟。

### Task 3: 只读适配、CLI 和 200 例清单

Files: `adapters.py`, `coverage.py`, `__main__.py`, `schemas/*.json`, `tests/test_cli_adapters.py`。

- [ ] 先写未知 Runner schema 待定、旧本地状态不冒充成功、官网原始字段保留、CLI离线复现及官方清单身份测试。
- [ ] 看见失败后实现版本化适配与 validate/import/report/run/coverage 命令；禁止执行 Runner 模块。
- [ ] 生成配置 schema 和中文使用文档；真实小实验只读快照；材料清单若未发布保留未知。
- [ ] 全部本任务测试通过；报告逐例可追溯。

### Task 4: 免费验证、评审和交付

Files: 本任务 docs/report；外部 D 盘独立证据与报告；共享开发进度仅追加。

- [ ] 写真实报告与200例覆盖台账、问题清单、测试报告和 handoff。
- [ ] 独立 reviewer 只读审查本分支；重要问题以 RED→GREEN 修复。
- [ ] 核对原工作区未改；排他重读后追加共享进度；提交本任务文件，普通push并核对远端 SHA。
- [ ] 不运行其他 Agent 测试：它们可能启动 Agent，超出本批范围；报告本任务测试边界。
