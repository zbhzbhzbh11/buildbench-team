# DeepSeek Context and Budget Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 保持硬保护，让正式 Agent 在有限预算内完成证据取证、合法编辑与可信收尾。

**Architecture:** 审计历史不可变。根据已观察事实重建模型上下文，以完整实际请求体进行有限预检；阶段输出额度低于独立上限。正式单控制器不获得构建能力，宿主在退出后验证冻结候选。

**Tech Stack:** Python 3.11 标准库；现有 DeepSeek Responses/native；现有 Debian 宿主验证工具。

**Spec:** `D:/竞赛/build-bench/文档/DeepSeek上下文与预算优化执行提示词.md`（用户明确授权实施、限定实测与正常推送，不为常规内部设计再次审批）。

## Global Constraints

- 按用户最新指示，继续已有 `feature/fullfile-evident-success-first`；main `26b5725e8e04652ce8f78d9ce29bfcf862f29b82`，集成基点 `40268887b5531df6f94f266888b85f2db9ce9dca`；原受测 Agent `c9f38acb07f74cd74495b3d0a1d8c64dc037ac04`。
- 本轮只调用 deepseek-flash、https://api.deepseek.com、responses/native、reasoning.effort=none、stream=false；不打印凭据。
- 新共享账本：人民币3元、HTTP总30、smoke最多6、A(case1)/B(case2)各12；每例80000 Token/600秒；默认最大输出4096，阶段512～4096；HTTP超时<=60秒。
- 完整目标构建<=4、并发1、超时<=1800秒；只使用固定 cysignals Case，不增加 reportlab/24/200/其他模型/官方上传/PR。
- 保留 UTF-8 字节加512的输入保守预留、未知用量计费、重启和单调时钟保护。不改变历史证据或账本。
- 保留 native ID 配对、严格 JSON 兼容、源码版本与覆盖保护、事务、候选绑定。正式包无 shell/构建工具和宿主依赖；知识库不扩建。
- 每次提交前更新仓库外开发进度。明确路径暂存；正常推送已有指定分支。

## Review Focus

- 含多字节长源码和大工具 schema 的完整负载必须纳入预检，最终发送不能额外注入内容。
- 重复或重叠读取不能误判新证据；摘要不能冒充全文，编辑后旧摘要必须失效。
- 截断导致的输出增长有限，最低合法额度与剩余额度不足必须准确终止。
- native 多调用组及 JSON 对话在压缩后合法，最近回执与必要局部编辑片段仍可见。
- 中断/未知 usage/跨进程恢复不能退款或重置；未发送预检不计HTTP。

### Task 1: Formal context, request planning and progress integration

**Files:** `agent/src/context_manager.py`, `agent/src/request_planner.py`（或等价职责）；`controller.py`, `budget.py`, `providers.py`, `main.py`, `runtime_config.py`；必要行为测试；Agent版本与README。

**Interfaces:** 消费已观察日志、源码版本/覆盖、诊断、知识与编辑回执；产生可重建模型历史、实际请求体、逐轮预检记录与准确终止。只在一次控制循环内部使用。

- [x] 写失败测试：多轮长源码仍能局部编辑；重复/重叠/编辑后读取；native配对/JSON；大schema计入预检；可调整继续/不可发送零HTTP；截断增长/实际发送一致；未知用量/重启。
- [x] 执行针对性测试确认缺陷，再实现结构化证据、有限3步预检、阶段额度、具体覆盖进展及统计。
- [x] 运行正式完整离线回归，保留RED/GREEN输出。提交前独立审查差异并修复。

### Task 2: Frozen single-provider A/B and candidate validation

**Files:** 宿主实验入口（仓库外运行脚本或 `tools/`）、新原始结果目录、冻结manifest与脱敏摘要。

**Interfaces:** A=0.4.1独立快照，B=Task1冻结版本；同一可信原树/初始日志/环境/RAG/4096上限；共享新Ledger、独立CaseBudget；宿主复用 `formal_case_validation.py`。

- [x] 重建旧DeepSeek请求并统计初始日志/schema/历史/输出/停止余量，保存结果。核对官方CLI/本地联网与配置路径及官方价格资料。
- [x] 准备同输入A/B工作区、纯Agent快照、现有WSL受控凭据加载；记录smoke→A→B固定顺序和来源/候选/环境/知识/配置SHA。
- [x] 首次smoke失败保留；用户明确授权兼容修复、新冻结/冒烟，共用累计<=6。新smoke通过后A/B各一次；冻结期间不改代码，所有请求入账。
- [x] 逐项核对原树绑定，不能证明可复用则计量新原树构建。A/B为空候选，干净重放确认不变，跳过无候选源包和重复构建。

### Task 3: Official package, evidence, report and push

**Files:** `docs/deepseek-context-budget-validation-20261009.md`、脱敏证据索引；仓库外进度与ZIP。

**Interfaces:** 消费Task1/2不可变证据；交付代码、能力矩阵、实际结果和分支。

- [x] Windows与正式Python3.11 Linux完整离线回归。涉及宿主工具时相应测试。
- [x] 实际CLI支持的check/package；逐文件核对ZIP/受测Agent，密钥匹配检查。无官方注入路径时不重复ready构建，状态仍未ready。
- [x] 保存所有A/B结果，分别记录实际修复、候选、预检、usage、费用、构建与限制。更新架构和五项能力矩阵。
- [x] 更新外部开发进度，完成代码/报告审查与提交准备。最后提交后正常push并核对远端HEAD、干净工作树；实际推送终态写入本地进度和最终回复，不预写成功。

## Execution ledger

- 2026-10-09：工作树干净，已更新main并建立新分支，快进合入正式集成；没有新增模型或构建调用。
- 旧DeepSeek C1累计35246、C2累计35791；每轮预留38196～60206，输出16000；C1初始上下文25619字节，C2初始13294字节，确认瓶颈为下一请求保守预留及长期固定取证历史。
- 用户后续指定继续已有 feature/fullfile-evident-success-first。已切回并移植计划提交为3dcb2a1，未提交实现与宿主改动原样保留；新建分支不再开发或推送。
- Task1首次完整离线：Windows189执行/185通过/4跳过；官方Python3.11 Linux189执行/188通过/1跳过。正式代码独立审查发现3项证据保留问题，冻结前进行一轮修复：旧诊断组失效、新日志窗口压缩可见、最新窄源码读取优先。
- Task2宿主计量支持持久降额到4；Windows27执行/26通过/1跳过，Linux27全部通过。审查修复了接口冒烟/顺序门槛、冻结输入与原树绑定、完整因果错误签名；空候选不重打源包。
- 原树新完整控制1/4，build_failed/退出2，复现同一help2man无法取得cysignals-CSI --help的故障。尚未发起本轮付费HTTP；3元/30次新账本待冻结后建立。
- 三项审查问题已加入RED→GREEN修复；通用CLI元数据失败排名修复不包含包名。最终正式Windows193执行/189通过/4跳过，官方Python3.11 Linux193执行/192通过/1跳过，零失败。最终独立审查进行中，尚未冻结或发起模型HTTP。
- 最终独立复核Yes，三项问题闭环，无未修复Critical/Important。当前DeepSeek密钥精确匹配扫描115份项目及本轮证据文件，0命中。正式代码准备提交并冻结；生产文件随后不再修改。
- 0.4.2已提交20b6c94并冻结。首次真实smoke3次HTTP，前两次body_text_in_native_mode拒绝、第三次finish，文件无修改。按当时门槛停止A/B；费用估算0.018892元，构建累计1/4。check/package通过，39文件与冻结代码一致。
- 首次失败报告和证据提交14791ba。用户追加授权兼容性修复、新冻结和重新smoke，要求保留失败与累计账本。0.4.3修复进行中；首次快照/报告不改。仍共享3元/30HTTP、smoke累计6、构建4上限。
- 宿主revision2采用B-compatibility及compatibility-*独立目录、共享根账本；路径行为RED后，Windows29执行/28通过/1跳过、Linux29通过。最终宿主复核进行中。
- 0.4.3合法native调用附带正文已加入离线RED→GREEN，正文只对话/审计不提取命令；非法参数、重复ID、截断和凭据反射仍拒绝。Windows198执行/194通过/4跳过，官方Python3.11 Linux198执行/197通过/1跳过，零失败。
- 宿主复核发现累计账本缺失可重建和跨冻结条件未固定，已补失败关闭、旧记录前缀、旧证据SHA/旧B及相同input/environment/model/budget/RAG/knowledge/Ahash门槛。最新Windows31执行/30通过/1跳过、Linux31通过。正式/宿主最终复核待完成，没有新增HTTP或构建。
- 0.4.3正式兼容性与revision2宿主最终独立复核均Yes，无未修复Critical/Important。代码准备提交并新冻结；累计预算保留首次失败3次HTTP/1次构建。
- 0.4.3提交并冻结bc0d9a3。新smoke3次完成read/edit/finish，累计smoke6/6。A3次、已知37854，下一预留65271>剩余42146；B7次、已知63230，压缩后下一预留20851>剩余16770，均无apply_edits或净候选。两树干净重放确认为空，新增已验证修复0；无额外候选构建。
- 累计HTTP16/30，已知117569 Token分属独立Case预算，未知0，费用估算0.250018/3元；完整构建1/4。官方check/package退出0，0.4.3 ZIP113842字节39文件，与受测Agent一致，SHA256 edf0865bdcd9984d79b4f0cc20b452123c740ae6bc8b1992074258d6522f6521。未ready。
- 最终报告明确A旧broad停止代码与离线重建的下一预留不足，B第8次本地预检未发送、候选为空不重复构建；保留首次失败及累计账本。密钥精确匹配扫描726文件/78ZIP成员0命中。报告最后一致性复核后提交并正常推送指定分支。
- 最终报告复核Yes，金额/HTTP/空候选/原树/包均与实际证据一致；39包成员与冻结Git blob一致，当前Agent/宿主仍等于受测bc0d9a3，所有报告链接存在。Windows198原始日志已加入新结果目录与索引。最终实际key扫描732文件/78ZIP成员0命中。
