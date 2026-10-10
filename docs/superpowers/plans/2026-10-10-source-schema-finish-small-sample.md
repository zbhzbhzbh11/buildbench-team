# 首次源码、Schema 纠错与提前收尾实施计划

> **For agentic workers:** Use the existing branch and the assigned file ownership. Run RED/GREEN before implementation and preserve fresh verification evidence.

**Goal:** 修复0.4.8真实轨迹中的三项通用阻塞，再按预先固定的三个Case验证完整修复流程，失败也完整计入结果。

**Architecture:** 正式Agent沿用当前工具协议、RepairWorkflow、ContextManager和真实请求预检。宿主三例验证只复用正式控制器及可信源包/重放/目标验证组件，脚本放仓库外；不向正式Agent提供shell或构建工具。

**Tech Stack:** Python 3.11标准库，Windows离线测试，WSL/Docker隔离测试与宿主验证，DeepSeek Responses/native。

**Spec:** 用户2026-10-10要求先修首次源码读取、诊断字段纠错、Token不足提前收尾，再验证固定3–5例；本轮选3例，预算已明确确认。根因证据见[上轮报告](../../agent-finish-recovery-20261010T201021.md)。

## 约束

- 继续feature/fullfile-evident-success-first；起始dd1a26a，工作树已确认干净。保留旧失败与累计66 HTTP/9完整构建/1.247970元保守账本。
- 原始Case、源码归档、失败日志、固定200/24清单、知识库和原测试不改。不看历史修复补丁给模型答案。
- 不自动补模型字段、注册被拒gap、声明根因确认、扩大源码可见性或退款。非法参数、重复ID、截断、修改事务和未验证状态继续受原门禁约束。
- 新授权：准备最多6 HTTP/3元；3例合计最多36 HTTP/3元，每例12 HTTP/80000 Token/600秒；完整构建最多6（原树3、候选3），串行、每例一次。
- 正式Ledger自身上限不扩。每例分配真实Ledger12 HTTP/1元，三个账本合计数学封顶36/3，余额不跨Case转移；准备独立Ledger6/3。
- 原树/候选2CPU、4GiB、pids1024、构建并行2；每完整构建1800秒。全过程时钟门槛100毫秒，清理需确认。环境或原始故障漂移保留并停止对应Case，不重跑或换例。

## 任务与验收

1. `repair_workflow.py`及其测试：未读源码但已经枚举合法文件时，重复完成页/已覆盖日志给有限read_file目标反馈；未登记或目标不同的gap不写观察，保留同一读窗口。验证分页、压缩后rehydration、gap ID复用和更换目标不扩大额度。
2. `providers.py`、`diagnosis_contract.py`、`controller.py`与新增`test_diagnosis_schema_correction.py`：拒绝给出准确数组下标、必填字段及schema枚举。控制器保留pending纠错提示，只有真正合法诊断或编辑才能清除；非法参数无decision、无执行、无gap登记，原生ID仍配对。
3. `request_planner.py`、`context_manager.py`与新增`test_early_finish_capacity.py`：序列化正常请求和真实finish-only请求，检查当前加收尾容量；不满足时发实际可用的finish请求，连finish也不满足则不发送。`plan(...,workflow=workflow)`同步阶段、预期动作和pending纠错。未知usage预留不退，所有压缩层保留候选/过期诊断/未验证限制。
4. 停编后四套新全量：Windows和Docker Python3.11正式Agent/宿主验证器。记录测试HEAD、日志SHA和全文件SHA，提交后同字节绑定；另做独立只读代码审查和`git diff --check`。
5. 固定样本按顺序：cysignals（focal arm64→amd64，help2man）、libbpp-raa（jammy arm64→amd64，dpkg-gensymbols缺符号）、r-cran-digest（mantic amd64→arm64，xmmintrin.h编译失败）。先锁可信输入/初始故障签名、工具与宿主哈希、正式B版本和旧历史。三例B-only，不能套用cysignals专用单例case-ready作为三例门禁。
6. 新同B准备冒烟最多一次6 HTTP；三份可信原树各一次，复现固定初始故障后才运行对应B。结束后实际干净重放/源包roundtrip/候选目标构建及产物验证。无候选不消耗候选完整构建，仍计入固定分母3，不择优替换。
7. 脱敏报告分别列接口通过、原树复现、候选产生、真实修复、环境失败和成本。封顶/明确门槛触发即留证停止。提交前更新仓库外开发进度；不自动push、官方上传或扩24例。

## 审查重点

- 成功列表只是路径观察，不能充当源码原文或登记gap权限。
- 等价/重复证据、ID与文字变化不能重置读窗口或刷进展。
- Schema提示只能来自本地合同，不回显任意非法工具/问题正文。
- 提前finish的正文、工具范围、阶段和运行时约束必须一致，不能假装模型已经finish。
- 三例账本均真实结算，未知usage不退；预算、原树故障、输入版本及产物闭合后才声明repair_verified。
