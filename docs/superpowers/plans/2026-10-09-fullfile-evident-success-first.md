# FullFile + EvidenT 正式 Agent Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans for integration and superpowers:dispatching-parallel-agents for the three independent modules below. Follow RED → GREEN. Workers do not commit; the coordinator reviews, updates the external progress document, and commits explicit paths.

**Goal:** 正式 `agent/` 集成一个可靠 Provider 控制循环、可审计预算、版本化编辑和证据管理，并完成限定预算验证与分支推送。

**Architecture:** 复用原正式 Agent 的日志分析与开发诊断入口。新增统一动作控制器，选择性移植 FullFile 协议适配，独立实现 EvidenT 所启发的检索和候选反馈合同。Provider、文件执行器、知识/环境模块可以独立实现，统一工具注册与入口由协调者集成。

**Tech Stack:** Python 3.11 标准库；unittest；Windows + WSL Ubuntu 24.04；官方 rc.3 Starter Kit。

**Spec:** `D:/竞赛/build-bench/文档/FullFile-EvidenT比赛Agent改造执行提示词.md` 与 `D:/竞赛/build-bench/文档/比赛Agent优化架构-成功率优先.md`。用户明确要求直接执行，内部设计和计划不再重复请求批准。

## Global Constraints

- 基点 `26b5725e8e04652ce8f78d9ce29bfcf862f29b82`，目标分支 `feature/fullfile-evident-success-first`，不合并 main，不创建 PR，不上传官方平台。
- 付费总上限 ¥10、90 次 HTTP；每模型 30 次，其中合成 6 次、每个指定 Case 12 次；串行，账本持久化，不重置。
- 单请求 60 秒、Case 600 秒/80000 token、输出 <=16000；完整目标构建 <=9 次，并发 1、单次 1800 秒。
- 正式输出 `schema_version: "0.1", status: "completed"`、正常退出 0；内部候选未真实构建必须 unverified。
- 正式模式无 shell/构建/Docker 工具；实际代码、知识和许可随包携带；不搬运未许可 CSV 或历史答案。
- 本轮只测试冻结的 cysignals/reportlab 两例；RISC-V 只验证元数据合同；不声称成功率改善。
- 每次提交前更新仓库外 `文档/开发进度.md`，明确未 ready。

## Review Focus

- native 响应混合读取与写入、finish 与副作用：拒绝副作用并给所有合法 ID 配对回执。
- 大文件、分页末尾、CRLF、重复片段、写后缓存：只有实际已观察同版本内容可修改。
- 中断事务、恢复期间路径变成链接：回滚保持模式/原字节，拒绝越界。
- 请求超时后重启、用量缺失和格式纠错：未知保留与已知结算互斥，全局额度不重置。
- 模型/日志声称成功但无匹配环境产物：保持 unverified，最终报告分开终止和构建状态。

## Task 1: Provider 与持久预算（独立工作者）

**Files:** 新增 `agent/src/providers.py`, `capabilities.py`, `budget.py`, `tests/test_providers.py`, `tests/test_budget.py`。

**Interfaces:**
- `Provider(base_url, api_key, model, *, provider_id, protocol, mode, parameters, timeout=60, tool_specs=list[dict])`。`payload(prompt, history, max_output) -> dict`；`complete(prompt, history, max_output) -> ModelResponse` 不重试也不自行预算；`feedback(history, batch, receipts, correction=None)` 保持 native ID 配对。每个调用 decision 为 `{"action": name, **args}`。
- Tool specs 是 `{"name", "description", "parameters": JSON Schema}`，注册表为外部输入，不能硬编码 FullFile 四工具。`validate_action(name,args)` 根据 schema 拒绝额外字段/类型/重复键。
- `ModelResponse.calls/history/usage/error/pairable/status`、`ToolCall.id/name/decision/error`；`TransportError.code/stage/recoverable`。
- `Ledger(path, max_cny=10, max_attempts=90, provider_limits=None)`，`reserve(provider, stage, input_bytes, max_output, input_price, output_price, pricing_basis) -> attempt_id` 原子持久记录；`settle(attempt_id, usage=None, error=None)` 结算已知/保留未知；`summary() -> dict`。stage 固定 smoke/case1/case2/hello；限制 6/12/12（hello 从总模型额度中扣除）。CaseBudget 独立限制同一运行总时间/Token，重试全入账。

- [x] 先写 wire 回放、截断、native ID、非法 JSON、不同模型 key 隔离、账本重启/未知用量/辅助调用/超限失败测试，运行看到缺失行为。
- [x] 从 `57e04d777027c3a5f41d933211bdfa0cf2b49152` 的 Provider/capabilities 选择性移植，改为注册接口；不改旧 `llm_client.py`，不新增收费调用。
- [x] 运行 `python -m unittest src.tests.test_providers src.tests.test_budget -v`，所有测试通过。

## Task 2: 版本化文件和事务（独立工作者）

**Files:** 新增 `agent/src/source_tools.py`, `candidate.py`, `tests/test_source_tools.py`；修改 `policy_guard.py` 的允许合法测试兼容编辑规则。

**Interfaces:**
- `SourceTools(workspace, output)`，`list_files(prefix="",offset=0,limit=200)`, `read_file(path,offset=0,limit=8192)`, `search_text(query,pattern="*") -> dict`。read 返回 path/hash/content/offset/next_offset/total/complete；按字符分页，记录同 hash 覆盖及精确可观察片段。
- `apply_edits(edits: list[dict]) -> dict`；kind 为 replace/edit/create，path、reason 必填；replace/edit 要 expected_sha256，replace content；edit old_text/new_text；create content 和不存在前置条件，可选 executable bool。全量校验/暂存/事务日志/发布/失败回滚；`recover() -> list[dict]` 在新模型请求前处理未完成事务。
- `candidate() -> dict` 给出 baseline_sha256、candidate_sha256、modified_paths、净差异/模式、verification_status="unverified"；`replay(destination)` 干净目录重放并核对哈希。保留原事务实现的适用测试。
- 新文件只有源码/构建/测试文本类型，禁止二进制/输入元数据/越界/测试绕过，保留兼容修改的断言和覆盖。

- [x] 先写完整/部分读取、唯一片段、过期、模式、CRLF、创建、跨文件失败和恢复、净撤回、重放、缓存与测试绕过测试，观察失败。
- [x] 实现通用工具，不设 3 文件/150 行经验硬限制；遵守文件资源安全上限。
- [x] 运行 `python -m unittest src.tests.test_source_tools -v`，Windows 排除权限缺失测试并在 WSL 补测。

## Task 3: 环境、诊断、检索与反馈（独立工作者）

**Files:** 新增 `agent/src/environment_profile.py`, `diagnosis.py`, `retrieval.py`, `feedback.py`, `knowledge/entries.json`, `tests/test_reasoning.py`。

**Interfaces:**
- `profile(metadata, repo=None) -> dict`，source_arch/target_arch 支持别名；未知为 unknown，不从包名或方向猜答案；ecosystem/build_system/toolchain_version。
- `Diagnosis(log_summary, environment)`，`record(data, source_versions) -> dict`；data 含 stage、log_lines、hypothesis、supporting_evidence、opposing_evidence、missing_information、next_step。版本引用应校验当前 source_versions；没有证据不能宣布确认根因。
- `Retriever(enabled=True, entries_path=None)`，`search(query, environment, stage=None, limit=3) -> dict`，返回 knowledge_version/items/query；条件过滤先于关键词排序，无命中可空，有限文本，符号精确保留，版本缓存。
- `consume_feedback(feedback, candidate_sha256, environment_sha256, target_arch, *, development=False) -> dict`；正式模式拒绝，开发模式检查 status/hash/架构/产物等；无实际产物不能 verified。

- [x] 先写三架构/生态合同、因果链日志、适用条件/版本/空结果/关闭 RAG、候选或环境过期反馈、正式构建不可用测试。
- [x] 只写小型原创知识条目，source/provenance/license/version/conditions/symptom/risk 齐全。EvidenT 仅启发机制，不复制 CSV/MCP 或隐含模型分析调用。
- [x] 运行 `python -m unittest src.tests.test_reasoning -v`，所有测试通过。

## Task 4: 正式入口和单控制器（协调者，消费任务 1–3）

**Files:** `agent/src/controller.py`, `tool_registry.py`, `runtime_config.py`, 修改 main/manifest/version/README；`tests/test_runtime.py`。

- [x] 先写注册工具全流程（diagnose/read/edit/finish）、多操作冲突、预算终止一致状态、工具失败恢复/停滞策略、独立包启动和官方 schema 测试并确认 RED。
- [x] 控制器只调用一个 Provider，所有请求先 reserve 后 settle，传输重试最多 2 次/有限格式纠正。只读批量允许，读取和修改混用拒绝，事务单独执行，finish 独占。
- [x] 写版本和可关闭检索摘要/候选记录/脱敏日志；关键初始日志固定，成对 native 历史作为整组压缩。同版本重复读取不硬终止，有新证据继续，软停滞提示后才停止。
- [x] 执行 Windows/WSL 全套适用测试，旧原型测试的合法语义变化明确更新；保留旧开发入口验证。

## Task 5: 有限验证、许可与交付（协调者）

**Files:** 版本化来源/架构/测试/能力报告，脱敏配置样例，必要宿主工具和离线测试；原始数据仓库外。

- [x] 核查固定来源提交、MIT 许可、知识来源；补齐冻结日常清单索引（main 无此清单时选取来源提交的元数据），不引入源码/历史答案。
- [x] 构建 run manifest 和持久费用账本，核查配置与价格依据。三模型串行相同合成 read/edit/finish；再两个指定真实 Case，每模型一次。
- [x] 每原树一次同环境对照；候选净补丁/干净重放/源包一致/目标构建/产物审计；环境不足分别记录未运行和失败，绝不换题或扩大预算。
- [x] 官方 `bb --help`, check, ready（遵守禁网/凭据合同），独立 package；记录 ZIP/SHA 与准确 ready 状态。
- [x] 全分支独立审查并修复重要问题；检查敏感内容和许可，更新外部进度，明确路径提交并正常 push；验证工作树干净和远端 SHA。

## 执行记录

- 按已授权任务直接执行内部计划，使用现有仓库的 feature 分支；不另开工作树，不重复设计审批。
- 工程集成、有限测试、审计、打包和报告已执行；check通过，ready失败及真实无修改已在报告列明。勾选表示步骤执行，不表示修复成功。
- 实测发现墙钟回拨与 Docker 多平台查询问题，新增 RED→GREEN 修复。Luna 旧记录保留，DS/LC与最终包新冻结，不将六条当同版本公平对照。
- 六候选与原树完全相同，独立重放/源包检查后引用绑定原树证据；没有六次冗余目标构建。总3次完整构建、28次HTTP，未扩大样本。
- 分支收尾遵循用户已选的正常推送方式；不创建PR、合并main或上传官方。
