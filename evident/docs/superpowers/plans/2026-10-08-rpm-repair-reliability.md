# RPM 解压、结果传递与模型修改约束实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. 默认在当前会话逐项实施；本计划不授权创建其他聊天或主动分派子代理。

**Goal:** 保证修复输入完整、实际构建结果不丢失，并让危险修改无法被误计为有效修复。

**Architecture:** 保留现有修复循环和 Docker 验证。在 MCP 工具侧加入事务与修改策略，在验证侧持久化真实构建证据，客户端与报告使用同一结构化结果归因。提示词只负责说明规则，最终由工具和验证入口执行。

**Tech Stack:** Python 3.13、现有 unittest/Mock、MCP、tarfile/zipfile、Windows 文件系统、linux/riscv64 Docker/RPM。

**Spec:** `../specs/2026-10-08-rpm-repair-reliability-design.md`。状态：待审阅；本轮只写文档。

## Global Constraints

- 固定当前 RPM 修复对象、容器 Python 3.13、strict-docker 和镜像 `sha256:d5ab38cbbae6bdd93f70f2767e36fb384a1150bda3269aa1e82f4da3e02bd228`。
- 沿用 gpt-5.6-luna；每例最多20次模型、120次工具、3个不同候选实际构建；Docker 3600秒、案例18000秒、模型请求180秒。
- 原始数据及已有实验只读；测试使用新目录。不得覆盖现有未提交代码改动。
- 严格模式默认固定解释器和测试覆盖；动态行为无法确定时待审，不假装自动证明语义正确。
- 不修改系统长路径注册表；不默认迁移WSL；不新增比赛协议；不进行软件包专用大规模迁移。
- 错误记录不包含密钥或API响应正文。

## Review Focus

1. 深目录/中文路径/单成员路径超平台限制：任务1验证短路径与扩展路径、明确拒绝和回滚。
2. 压缩发布时磁盘满/进程中断：任务1验证原归档保留与不完整事务不能恢复成成功。
3. 成功来自旧候选、API错误后兜底反馈覆盖构建：任务2验证候选绑定、独立终止原因。
4. 多次小修改累计删源码，或从patch/spec sed绕过：任务3/4验证累计原始差异及最终归档检查。
5. 合法测试兼容修改被误拒、测试少跑却全绿：任务4/5验证允许的API更名、收集列表与语义待审。

## 文件职责与公共约定

新建 `tools/repair/`（含 `__init__.py`）用于归档、编辑、策略；不重写server整体。

| 文件 | 职责 |
|---|---|
| `tools/repair/archive_io.py` | 路径封装、成员清单、解压/重打包事务 |
| `tools/repair/editing.py` | 绑定SHA-256的精确文本修改与快照 |
| `tools/repair/policy.py` | 原始策略快照、修改和候选审查 |
| `tools/validation/repair_outcome.py` | 构建证据持久化、修复终态归因 |
| `tools/validation/dependency_availability.py` | 固定镜像内只查询依赖可用性 |
| `tools/validation/test_coverage.py` | 测试执行、收集数量与忽略项审查 |
| `server.py` | 调用上述组件、检查所有入口、返回结构化反馈 |
| `client.py` | 区分工具反馈与真实构建、绑定operation、传递终止原因 |
| `tools/validation/batch.py`、`ten_case_run.py` | 使用统一outcome汇总与审计 |

工具返回版本 `evident-rpm-tool-feedback.2`：`status`、`feedback_kind`（operation/build/control/policy/error）、`code`、`build_executed`、`operation_id`、`candidate_sha256`、`reason`、`details`。真实构建额外保留所有现有日志/产物/镜像字段。非构建操作build_executed=false。

策略检查返回 `PolicyDecision` 字典：`decision`（allow/reject/review_required）、`code`、`reason`、`evidence`。model参数没有关闭策略或审批字段。

## Task 1：归档事务与Windows路径

**Files:** Create `tools/repair/__init__.py`, `archive_io.py`, `tests/test_archive_integrity.py`; Modify `server.py`, `tools/validation/batch.py`, `tests/test_repair_evidence.py`。

**Interfaces:**
- `native_io_path(path: Path) -> str`：只为本地文件I/O转换扩展绝对路径，MCP路径/报告仍使用普通路径。
- `extract_checked(archive: Path, workspace: Path, state_dir: Path) -> dict`：发布workspace/extracted，manifest保存在模型无写权限的state_dir。
- `repack_checked(archive: Path, workspace: Path, state_dir: Path, allowed_changes: dict) -> dict`：检查事务、未记录文件增删、允许内容变化及模式保留；返回operation反馈。

- [ ] 先记录Git状态及已有改动，备份当前工作内容；冻结历史31例清单和报告哈希，后续不重写历史结果。
- [ ] 编写故障测试：解压第N成员失败、文件内容截断、归档hash变化、无manifest压缩、压缩写入失败、发布后状态写入失败。断言旧归档hash不变且没有可供模型使用的半成品。
- [ ] 编写路径正反例：合法中文深路径roundtrip、tar/ZIP空目录保留、多顶层成员不被改名、重复成员/大小写冲突/跨目录路径拒绝、正常修改内容仍可重打包、未修改文件mode不变；mock中断后恢复不误认提交。
- [ ] Run `.\.venv\Scripts\python.exe -m unittest tests.test_archive_integrity -v`，确认新故障测试先失败。
- [ ] 实现staging校验、同盘发布、事务manifest、已验证目录回滚、原归档备份与重打包校验。短root使用工作区根`.evident-work`；显式配置只有运行者可改变。
- [ ] server归档入口调用新组件，成功发布后才注册源码路径；记录完整结构化失败。保留现有工具名，并更新当前只检查字符串的测试以检查结构化结果。
- [ ] Run `.\.venv\Scripts\python.exe -m unittest tests.test_archive_integrity tests.test_repair_evidence tests.test_local_batch -v`。对两个真实归档仅做新工作副本的离线解压/重打包检查，列清单与hash核对，不调用Docker或模型。
- [ ] 单独提交本任务新增和修改文件；不要把用户其他改动一起提交。

## Task 2：真实构建证据与终止原因

**Files:** Create `tools/validation/repair_outcome.py`, `tests/test_repair_outcome.py`; Modify `server.py`, `client.py`, `tools/validation/batch.py`, `ten_case_run.py`, `tests/test_local_repair_loop.py`, `test_local_batch.py`, `test_ten_case_run.py`。

**Interfaces:**
- `persist_build_result(path: Path, result: dict) -> None`：临时文件+原子替换，错误不得返回成功。
- `classify_repair_outcome(*, current_candidate_sha256: str | None, build_history: list[dict], last_tool_feedback: dict | None, stop_reason: dict | None, quality_status: str) -> dict`：返回设计中的outcome.2。
- `load_completed_build(run_root: Path, operation_id: str, candidate_sha256: str) -> dict | None`：只读完成记录；复核路径、日志和产物hash。
- `check_build_result(input_dir: str, package_name: str, operation_id: str | None = None)`：旧调用允许省略operation_id，新客户端传UUID，服务器验证并保证不重复执行。

- [ ] 增加PyKMIP复现测试：APIConnectionError + 无候选控制反馈，outcome=model_error，真实构建历史为空，密钥不出现在JSON。
- [ ] 增加pyp式测试：一次真实构建失败后返回“需要重新压缩”；last_actual_build和log仍指向真实构建，控制反馈单列。
- [ ] 增加pscript式测试：响应晚到但同operation有完整持久化结果，复核后可恢复技术构建结果；记录缺失/不完整/不同hash则timeout。不能新增构建次数。
- [ ] 增加旧候选成功后新修改、预算耗尽、持久化失败、结果重复回传、API失败前已有构建等组合测试。旧候选成功不算当前修复成功。
- [ ] Run `.\.venv\Scripts\python.exe -m unittest tests.test_repair_outcome -v`，确认先失败。
- [ ] 在实际构建前记录request/running，完成后持久化，再返回；非实际构建返回build_executed=false。客户端新增独立history/feedback/stop_reason，不再无条件覆盖latest_build_result。legacy字段只投影最后真实构建。
- [ ] API错误后取消新的兜底构建；预算耗尽独立归类。batch及selection统一使用classify，不以日志关键词作为新版分类主依据。
- [ ] 保留已修好的等待公式，案例18000秒共用剩余时间；不足3600+180秒时不启动新构建。加入期限配置校验和中断的所属进程清理；响应超时按operation恢复，不能依靠stdout的Wrote字样接受成功。
- [ ] Run `.\.venv\Scripts\python.exe -m unittest tests.test_repair_outcome tests.test_local_repair_loop tests.test_local_batch tests.test_ten_case_run -v`。离线读取旧31例并生成新的归因对照报告，不覆盖旧JSON，不改变历史成功数。
- [ ] 单独提交本任务文件。

## Task 3：局部修改与整文件替换限制

**Files:** Create `tools/repair/editing.py`, `tests/test_edit_guard.py`; Modify `server.py`, `client.py`, `tests/test_repair_evidence.py`, `tests/test_local_repair_loop.py`。

**Interfaces:**
- MCP `read_file_snapshot_tool(file_path: str, start_line: int = 1, end_line: int | None = None) -> str`：返回JSON路径/hash/总行数/读取范围/内容。
- MCP `apply_text_edits_tool(file_path: str, expected_sha256: str, edits: list[dict]) -> str`，每项严格包含old_text/new_text，旧片段唯一且不重叠，事务写入。
- `preview_text_edits(original: bytes, expected_sha256: str, edits: list[dict]) -> tuple[bytes, dict]`：不写盘，输出候选字节及diff指标。

- [ ] 测试错误hash、片段0次或多次、重叠修改、写入异常，断言文件字节完全不变；正常单片段和多片段修改成功并记录diff/hash。
- [ ] 测试673行变25行、两次小修改累计超过删除阈值、猜旧工具名、未授权配置文件编辑。assert拒绝或待审且不直接替换。
- [ ] Run `.\.venv\Scripts\python.exe -m unittest tests.test_edit_guard -v`，确认先失败。
- [ ] 实现快照和原子局部编辑；strict策略下旧modify_file_tool拒绝整文件替换，并从client.model_tools移除。非模型兼容调用仍须显式可信策略。
- [ ] 保存原始快照、完整diff、累计删除、定义变化；原始至少100行且删除超过30%进入review_required。所有编辑路径均校验活动工作区边界。
- [ ] Run `.\.venv\Scripts\python.exe -m unittest tests.test_edit_guard tests.test_repair_evidence tests.test_local_repair_loop -v`，离线回放web.py危险修改和最小合法cgi兼容编辑。
- [ ] 单独提交本任务文件。

## Task 4：依赖、运行时和测试修改策略

**Files:** Create `tools/repair/policy.py`, `tools/validation/dependency_availability.py`, `tests/test_repair_policy.py`, `tests/test_dependency_availability.py`; Modify `config_utils.py`, `server.py`, `tools/repair/editing.py`, `tools/repair/archive_io.py`, `tests/test_model_config.py`。

**Interfaces:**
- `capture_policy_snapshot(source: Path, state_dir: Path, config: dict) -> dict`：固定原始spec/源码归档/patch、解释器和测试策略，写入工具侧目录。
- `review_edit(snapshot: dict, relative_path: str, before: bytes, after: bytes) -> dict`：返回PolicyDecision。
- `review_candidate(source: Path, snapshot: dict, state_dir: Path) -> dict`：比较最终spec、源码和patch累计变化，识别绕过及未知动态修改。
- `query_dependency_availability(requirements: list[str], config: dict) -> dict`：固定镜像内只查询，输出每项availability/provider/version/reason和查询时间；不安装、不修改源。
- `repair_policy`只由本地配置传到server；config_utils将该对象纳入合法override，模型路径权限不包含state/config。

- [ ] 写真实修改反例：junos/jellyfish解释器切换、hid-parser版本上限、pylink新增6忽略项、openwrt替换失败输入、删%check、pytest筛选和`|| true`。assert reject且不消耗实际构建预算。
- [ ] 写绕过反例：通过spec sed、patch文件、归档修改测试；无法分析的动态脚本assert review_required，不能自动accepted。
- [ ] 写正例：不动测试的生产代码最小修改；测试assertEquals到assertEqual且AST接收者/参数相同允许；修改断言参数或新增外层assert拒绝自动兼容规则。
- [ ] 依赖查询mock available/unavailable/unknown、包名恶意shell字符及元数据失败；使用参数数组传命令，凭据不进入输出，查询不当成实际构建。
- [ ] Run `.\.venv\Scripts\python.exe -m unittest tests.test_repair_policy tests.test_dependency_availability -v`，确认先失败。
- [ ] 实现写前策略、压缩前策略和构建前最终策略。对明确降级/覆盖削弱直接拒绝；复杂测试变更进入待审。新增依赖先查询，unknown不能当available。
- [ ] 扩展结构化feedback携带策略证据；tool外的审查记录绑定case、路径、原hash和候选hash，模型无审批权限。待审案例终止并单列，不在每次工具调用时打断用户。
- [ ] Run `.\.venv\Scripts\python.exe -m unittest tests.test_repair_policy tests.test_dependency_availability tests.test_edit_guard tests.test_archive_integrity tests.test_model_config -v`。
- [ ] 单独提交本任务文件。

## Task 5：验证质量与提示词接入

**Files:** Create `tools/validation/test_coverage.py`, `tests/test_test_coverage.py`; Modify `utils/prompts/merged_prompt_loop.txt`, `client.py`, `server.py`, `tools/validation/docker_build.py`, `tools/validation/batch.py`, `ten_case_run.py`, `tests/test_local_docker_result.py`。

**Interfaces:**
- `compare_test_coverage(baseline: dict, candidate: dict, policy_decision: dict) -> dict`：输出quality_status及收集/执行/跳过/取消选择变化；框架不支持则review_required。
- `technical_build_verified`保持原strict产物校验；`effective_repair`额外要求当前候选hash与quality_status=accepted。

- [ ] 测试原来运行测试而候选NO TESTS RAN、忽略6个失败测试、动态少收集、合法API更名、原有skip保持、不同框架无法解析。数量相同不等于语义相同，测试不得只断言数字。
- [ ] Run `.\.venv\Scripts\python.exe -m unittest tests.test_test_coverage -v`，确认先失败。
- [ ] 在已有测试命令基础上采集pytest节点/执行结果和unittest数量，节点不同或无法证明覆盖保持进入待审；不把“passed”文本作为唯一证据。原来没有%check的包不强行增加测试，但需源码语义审查。
- [ ] 接入质量结果和审查记录，分开报告技术构建通过与有效修复。保留yappi线程探针作为功能回归，明确一般AST/测试数量不能自动证明C线程语义正确。
- [ ] 更新提示词：解释新局部修改工具、失败解压停止、真实构建证据位置、固定解释器、依赖查询、不得弱化测试，以及被拒绝后如何改方案；禁止让模型通过最终文字声称成功。
- [ ] Run `.\.venv\Scripts\python.exe -m unittest tests.test_test_coverage tests.test_local_docker_result tests.test_local_repair_loop tests.test_local_batch tests.test_ten_case_run -v`。
- [ ] 单独提交本任务文件。

## Task 6：定向回归与31例受控复测

**Files:** Create `scripts/replay_repair_failures.py`, `tests/test_failure_replay.py`; 新建独立运行目录保存回放、计划和结果，不修改旧实验脚本及证据。

**Interfaces:** 离线入口接受`--historical-run`和新的`--output-dir`，不接受API Key、不请求模型。真实复测复用已有CLI，清单数量由输入决定，不写死10/31例。

- [ ] 编写回放测试：读取历史31名单，排除未进入修复的19例；历史case不重复计数，输出源hash、旧结果、新分类、依据和无法确定项。
- [ ] Run `.\.venv\Scripts\python.exe -m unittest tests.test_failure_replay -v`，确认先失败；实现回放工具，再确认通过。
- [ ] 全部离线故障回放和合法修改正例通过后，运行 `.\.venv\Scripts\python.exe -m unittest discover -s tests -v`。只因具体失败增加验证，不进行无关扩展。
- [ ] 新目录对8例定向：opencensus-ext-azure、autopage、web.py、PyKMIP、pscript、junos-eznc、hid-parser、pylink-square。API/600秒故障用Mock先证明；实际联网不能故意制造长时间中断。
- [ ] 对openwrt/yappi回放旧危险补丁并审查，运行yappi线程探针；对requests-hawk/wirerope验证合法修复仍可执行。此阶段不给出预设修复成功数量。
- [ ] 从历史31清单生成本轮清单，记录基线/环境实际版本，每例使用全新目录；当前基线不匹配则不调用模型并单列。串行执行，保留每例checkpoint；只有共同基础设施故障才暂停下一例，包级失败不影响剩余例。
- [ ] 总结历史31、本轮实际进入模型数、有效修复率、技术构建通过率、API/tool/policy/timeout数。对比同输入可比子集，不把约束后少进入模型的案例当成功率提升。
- [ ] 验收报告必须提供每次候选diff、operation记录、日志/RPM hash、测试审查和最终原因；发现策略遗漏则记录具体新规则，不临时放松全部约束。

## 完成标准与风险

所有已复现工具缺陷有自动回归证据；两个长路径归档可完整处理或明确平台拒绝而不损坏输入；危险历史补丁不会被接受为有效修复；合法最小修复不被误拒；结果按模型/工具/策略/构建分别归因。

不保证31例全部修好，也不保证任意脚本和生产代码语义可自动判定。固定镜像不能固定在线仓库；回归必须记录实际依赖。严格策略可能减少技术构建通过数量，这是拒绝不合格修复的预期结果，不能靠放松测试掩盖。Windows单路径组件极限和不支持文件名无法仅靠扩展路径修复，必须明确报平台错误。31例真实复测仍可能持续数小时以上，具体耗时以实际构建为准。

## 审阅与执行

建议在当前会话按任务1→6实施，每个任务完成后验证并保存检查点。当前只交付计划；收到执行指令后再改代码、运行Docker及模型。先完成离线测试，再进行小范围定向验证，最后复测31例，避免带着未验证工具直接启动整批。
