# 固定集合最多三轮：local / official / auto

本入口用于开发实验。本轮只准备与免费模拟；不代表原生VM、真实Agent或官网闭环已验。默认`execution_enabled=false`、`website_write_enabled=false`，没有新付费授权，禁止沿用历史峰时许可。生产Agent、提示词、工具权限、知识库与ZIP均未改。

## 集合与三个模式

通用配置接受任意非空固定集合，不硬编码35。本次只使用11月2日索引版35例，ordered IDs SHA256为`4cabbeea9f16ca4cf16df542c2830fb22894633a172c89fdf4229b8629252545`。17例历史成功与18例尚未成功仅是抽样来源，不是本版本成绩。generic0.5.9历史、main的EvidenT0.1.21和旧VM0.1.12常量均不自动选择本实验Agent。

| mode | 首选验证 | 停止目标 |
|---|---|---|
| local | 已取得资格的本地路线 | local_estimate；不能配置official_confirmed |
| official | 已取得资格的官网开发验证 | official_confirmed；不强制本地完整构建 |
| auto | 优先已验证、无阻断的本地路线，否则合格官网 | 可选local_estimate或official_confirmed |

`qualified=true`必须有证据；`known_blocked=true`不可选择。证据包含版本与材料/环境身份，按冻结配置决策，不让LLM选择，也不看哪侧容易通过。两条路线都不合格即阻塞，保留集合分母。已知原始源码材料完整不等于本地完整构建或官网当前认证资格已具备。

## 轮次与验证attempt

```mermaid
flowchart TD
  A[固定集合、基线、Agent、模型、新预算授权] --> G{逐例合格路线}
  G -->|无| B[阻塞并保留固定分母]
  G -->|有| R[Agent轮次R1/R2/R3]
  R --> C{合法净修改与交付}
  C -->|无| D[无修改/交付失败/超时/Agent异常分别记录]
  C -->|有| V[独立本地或官网验收]
  V -->|本地通过 local_estimate| L[本地估计成功停止]
  V -->|本地通过 official_confirmed| O[同候选官网复核]
  V -->|官网通过| S[官网确认成功停止]
  O -->|官网失败且证据可信| F[原候选+最新官网日志+累计历史]
  V -->|可信源码或构建规则失败| F
  F --> N{尚有Agent轮次及预算}
  N -->|有| R
  N -->|无| E[最多三轮耗尽]
  V -->|已证明基础设施故障| I[同候选有界换合格路线/修复后重验]
  I --> V
  V -->|取消/未知超时/日志不足/未知| B
```

一次真实Agent执行消耗一个轮次；同候选本地构建、官网复核和基础设施重试不增加轮次。每例最多3轮，总数不是本地3轮再官网3轮。全局注册表绑定experiment_id和目录，已有实验不能用同ID换目录重置；初始化中断只能补齐同配置同目录。

候选归档为安全tar和元数据，staging完成后rename。Windows不恢复POSIX源树。R2/R3在Linux用上轮交付DSC解包，不重复应用补丁；保留原始基线、quilt状态、类型、模式、链接目标、最新日志及全部历史。历史成功补丁不参与输入。新mode专属guest/POSIX分支复用旧归档审计；没有放宽旧200例R1门禁。

默认没有合法交付就停止自动续轮，不虚构候选。重复已知失败候选不重复构建。普通源码失败不切环境。只有显式基础设施证据可auto换合格路线；取消、invalid_worktree、未知超时不能靠标签触发换路。修好基础设施后使用`resume_validation(case_id, repair)`，repair绑定同候选、前反馈SHA及证据，验证attempt仍受上限控制。未知任务不允许借repair清除后重启。

## 状态、日志和官网适配

`validation_feedback.py`保留raw_status和`validation-status-v1`映射；不改Validator原结果。统一反馈绑定experiment、Case、round、original、candidate、route、任务与包身份。Runner阶段task_id和官网真实task_id分开保存，官网绑定回执再引用原始服务器回执，双方字节哈希都核验。

日志分别标为`full_public/public_excerpt/truncated/unknown/missing`。下载成功不会变成完整。可信源码续轮须有真实日志中的明确上下文和结构化阶段/位置证据；完整公开日志、足够的公开片段或已知截断可准入，未知完整性及证据不足不续轮。不用关键词推断全部根因。反馈原文可读取且限制16MiB，超限明确拒绝，不静默裁掉错误。初始大日志复用既有流式处理，不能拿初始日志替代新的失败反馈。

新guest的R1专门复用`source.prepare_case(...,website_r1=True)`流式原日志路径，保留原ZIP入口和原始SHA。新VM冻结须含`validation_initial_log_sha256s`，可显式绑定所选Agent的`validation_max_initial_log_bytes`；缺原日志身份拒绝。R2/R3只取已验证最新反馈，不回到初始日志。这里复用的是输入准备能力，不会调用旧200例R1调度。

本地成功还要求complete_build、required_checks_passed、environment_bound及产物证明。官网成功按平台结果与身份，附加本地ABI/硬件质量备注不会扣除它；也不将未修改原包通过算成Agent产生有效修复。

`OfficialAdapter`通过显式transport支持suite/Case、已知包体/批量/活动任务限制、写前唯一意向、服务器回执、逐例状态及日志归档。槽位忙等待，不取消他人任务。提交不明只查原意向；回执迟到或进程重启不重传。Windows归档路径采用短组件，内容中完整身份及碰撞校验不省略。

`BrowserAssistedFileTransport`只消费授权操作者通过合法浏览器取得的回执及日志，不登录、不上传、不联网；真实创建任务仍需外部授权浏览器协助。它不是已验证的Runner原生无人值守官网客户端。内部请求路径没有被当成稳定公开API。模拟transport必须显式simulation_only，不存在真实服务fallback。

同轮批量接口：先收集同轮已归档候选，用`batch.make_official_bundle(ids, target, suite_id=...)`离线组包并绑定独立包身份（不改变候选或历史），再从`batch.request(state,'validation',route='official',attempt=...)`取得阶段请求，调用`service.submit_batch(requests, directories, authorization=...)`。所有stage绑定同一官网意向；后续各例独立恢复与续轮。任何已有官方stage意向的候选不得改包重传。网站槽位与Agent修复准入分开检查。

## 执行与恢复的可信边界

`RoundBatch`只协调生命周期，不发现Provider或创建另一份生产费用账本。`ServiceRuntime`组合Agent/本地backend与官网适配器；`validation_rounds_vm.Runtime`和`FrozenBackend`要求新冻结、精确Agent ZIP/commit、模型、预算、Case原始身份和操作范围全部一致，才调用显式选定Driver。默认没有生产Driver，不能通过把JSON开关改true来复用旧VM实验。

现有具体VM部署仍需新冻结物料：选定Agent/模型/自身资格、VM/staging/源树证明、原始归档、`validation_rounds_binding`、归档反馈安装器和新预算/账本授权。旧`vm_freeze.create_run`的0.1.12固定门禁不能冒充新35例冻结。此轮只验证输入桥接、真实归档校验代码、受控惰性Driver协议，没有启动/重启VM或验证实际Linux新任务。

模型准入在每次新Agent前；backend继续执行既有单请求门禁、账本预留与进程看门狗。1200秒标为本地实验配置，不冒称官方限制。默认不在峰时启动；原R1峰时授权不会授权本实验。官网只读查询、恢复观察不走模型时间门禁。网站写入还需要单独、短时、hash绑定的提交授权。

所有阶段先intent再I/O；未知只observe，已完成用绑定回执，不重复调用模型或构建。未结算模型请求暂停采纳候选，未知预留不删。只读观察失败保留未知；身份/哈希破坏明确阻塞。STOP只读，不自动移除。`run`是一次有界调度推进，不创建定时任务或后台守护。

## 数据与命令

事实导出为`buildbench-validation-rounds-export-v1`，另有既有`buildbench-runner-export-v1`兼容视图。分别保留local_estimate_success、official_confirmed_success、各自确切候选、原始状态、覆盖与未决项；Runner不计算新的分数。兼容attempt是当前轮全部路线的展平索引，原始route/attempt/request完整保留，不回写原记录。

免费检查（任何目录可运行）：

```powershell
python -X utf8 -B D:/竞赛/build-bench/tmp/runner-three-round-validation-20261103/tools/validation_rounds_check.py
```

创建禁用记录和读取状态：

```powershell
python -X utf8 -B -m tools.evident_eval.validation_rounds prepare DISABLED_CONFIG.json NEW_DIRECTORY
python -X utf8 -B -m tools.evident_eval.validation_rounds status NEW_DIRECTORY
```

未来正式启动入口（本轮不执行）：

```powershell
python -X utf8 -B -m tools.evident_eval.validation_rounds run NEW_FROZEN_DIRECTORY --authorization NEW_AUTHORIZATION.json
```

新冻结中的`runtime_factory`必须是经新授权配置SHA绑定的操作者Python文件引用及`create_runtime(config, authorization)`函数。它返回已绑定的`ServiceRuntime`；缺失时明确拒绝，绝不自动找旧Provider。工厂是经授权的执行代码，不能来自Case或模型输出。disabled/status/simulate不会导入工厂。正式启动前须核验它创建的是所选原Driver、正确费用账本与合法官网通道；本轮没有提供生产工厂或启用配置。

新授权scope为validation_rounds，绑定experiment_id、整个配置SHA、有效期、预算；VM backend还绑定新freeze SHA、模型与ZIP。官网批量写入需要其单独意向授权。旧实验/旧STOP不参与新35例。

此次逐例就绪表与禁用草案位于`D:/竞赛/build-bench/测试结果/runner35-three-round-20261103/`。全部35例源码材料可准备，但本轮现行本地及官网认证资格均未核实，因此不能将它们称为可立即付费执行。

## 公开 200 例：按已归档候选显式分批

`official_submission: operator_batch` 是显式选择。候选不需要由 Agent Driver 自带 ZIP；等待组包时其它 Case 可以继续。Runner 在同一个批次锁下检查每例的轮次、验收 attempt、原始身份、候选、DSC 与全部附件。ZIP 仅包含 manifest 与源码包，普通附件按 0644 写入并核对实际写入的字节；源码包内部的 POSIX 类型及链接不经 Windows 展开。先验证临时 ZIP，再发布最终路径。若进程在发布后、逐例绑定完成前中断，保留旧 ZIP；没有验收意向时可在新路径重组，不能覆盖旧包。已有正式组意向时只对账原组。

已授权新实验的真实组包和后续操作，从仓库根执行：

```powershell
python -X utf8 -B -m tools.evident_eval.validation_rounds run NEW_BATCH --authorization NEW_EXPERIMENT_AUTHORIZATION --new-agent-limit 16
python -X utf8 -B -m tools.evident_eval.validation_rounds pack-official NEW_BATCH NEW_ZIP --suite VERIFIED_SUITE CASE_ID_1 CASE_ID_2
python -X utf8 -B -m tools.evident_eval.validation_rounds plan-official NEW_BATCH NEW_ZIP
python -X utf8 -B -m tools.evident_eval.validation_rounds run NEW_BATCH --authorization NEW_EXPERIMENT_AUTHORIZATION --official-bundle NEW_ZIP --official-authorization NEW_INTENT_AUTHORIZATION
```

中间命令只给出包、完整组身份及授权需绑定的 `intent_sha256`。带组参数的 `run` 只派发该组，不启动 Agent。槽位忙时保存分组绑定，需同包显式重试。提交状态不明时后续 `run` 只查已有意向。使用浏览器文件适配器时，意向发布仍不会上传；获准的操作者在官网创建一次任务，然后在适配器目录下原子发布绑定 `intent_id`、`intent_sha256`、真实 task ID、官网原始状态和对应逐例日志的同名 JSON。Runner 保存逐例结果对应的原始回执；少量日志尚未到达不虚构失败或完成。当前仅证明公开日志片段通道可读；不能把片段标成全日志。

`--new-agent-limit` 只限制这次推进新开多少轮；已开始的阶段仍可对账，已完成的阶段不会重跑。首批可以在有限轮次完成后打包，官网活动期间再继续其它 Case。传 `0` 不新增 Agent 轮次；显式提交组仍需要带上述组授权参数。

公开集合额外启用 `launch_profile: public200_three_rounds_v1`。它校验有序 200 例哈希、三轮和显式组策略。进入运行前必须有新的明确授权，并用既有验证器核验选中 ZIP 自身的 Hosted Smoke。另需同实验的生产预检、模型资金/费率、认证官网能力证据及按字节绑定的 runtime factory。生产预检说明原生输入和三轮 Driver 是否经独立验收；资金证据应给出已核余额与谷价范围；网站证据应记录完整已核的 Case 列表、suite、每批 Case/字节上限、槽位和逐例反馈通道。当前草案保留这些项为空，旧试验的授权和峰时权限均不能沿用。本公开集合入口当前只支持已核谷价，峰时若后续获明确授权仍需独立接入并验证预算及请求级门禁。

2026-11-06 的 200 例准备发布另存。运行旧生产 R1 Driver 不能代替新冻结三轮 Driver 的接续验证；在冻结版本确定前只做封存 Driver 导入探针和隔离模拟。

## Hosted Linux 生产接线

`tools/evident_eval/hosted_round_driver.py:create_runtime` 可作为新实验的 SHA 固定工厂。控制器和子进程运行于已核验的同一 Linux Python 3.11。工厂核对交接、ZIP、包内入口、开关、Smoke 证据、原材料和验收资格。0.6.1 的已发布入口为 `python -m src.release_061`。该模块从包内应用联合预留补救开、证据选择器关的冻结配置。

新实验使用绝对 Linux 路径。只读原材料可位于 `/mnt/d`。可写工作树、源码解包及阶段状态位于原生 Linux 文件系统。每轮保存源、候选树、官网回执和验收 attempt 的绑定。R2 与 R3 从上一份已验证 DSC 重新解包，交付保留累积修改及链接。当前收到的失败日志放在 Agent 已支持的输入位置，原始状态和片段范围随阶段归档。Libyuv 保留原日志 SHA 和单独的原文位置。精确 0.6.1 的分析和搜索上限为 256 MiB，实际可读输入是经核验的有界摘录。

生产工厂需要发布方完成权威账本交接。`hosted_rounds.joint_authority_factory` 固定共同预算适配器的代码，`open_for_runner(config, authorization)` 返回相同 authority ID 的权威客户端。它提供 `admit(case_id)`、`session(stage_request)` 和 `request_states(stage_request)`。会话只给子进程回环网关和私有阶段令牌。会话绑定 Case、轮次、任务 ID 和完整请求 SHA。网关在每次上游发送前，按共同账本锁核验已结算、未知和在途预留、谷时、余额及仍有效的旧项目累计额度。Runner 读取权威状态，并保留任何未结算的阶段意向。旧单实验代理不满足此接口。

### 新增 120 元预算期

只有显式设置 `budget.period_id` 的新实验走增量准入。发布方在同一 authority ID 和原生锁下发布 `budget.period_authorization`，其规范化 schema 为 `buildbench-joint-incremental-budget-period-v1`。它绑定旧账本的冻结快照、当时的记录与未决条数、旧外部支出、精确账户、总上限 120 元及小回归子限额 5 元。发布方同时固定 `buildbench-joint-incremental-release-close-v1` 小回归结账快照。接续逐笔核对其身份及金额，保留未决或核对其后续结算。既有 200 元累计限额及快照用于历史核对。当前期只加总归属同一 `period_id` 的小回归与 Runner 已结算、未知和在途预留。历史请求结算仍按冻结的旧请求 ID 归类。

发布方的原子移交记录要绑定同一期、同一锁及 `runner200` 所有者。移交所签的 successor 授权是独立 SHA 固定的文件，绑定模型、ZIP 和新实验身份。Runner 启动授权还要引用其原始 SHA，并按已有流程绑定完整实验配置。此结构使发布方移交和完整配置冻结可以依次进行。Funding 证据中的 `joint_authority` 使用 `buildbench-hosted-incremental-budget-binding-v1`，固定这两份预算授权和同一锁。启动时确认已有正的真实余额，实际每次请求再核验它能覆盖下一次预留。

新版网关由 `open_for_runner(config, authorization, request_gate=gate)` 构造，并在持有同一权威事务锁时通过 `gate.dispatch(...)` 发送。权威客户端负责持久化、结算和恢复，Runner 提供校验。事务要返回 `buildbench-joint-incremental-budget-snapshot-v1`，包含移交身份和本期请求。已结算账目用实际费用，保留状态使用预留费用。认证账户快照区分可用现金和未反映的资金责任，挂账包含同账户旧期未决。网关对实际报文执行 1,048,576 输入及 16,000 输出 Token 上限，并提交该上界及实际报文 SHA。新请求先核对精确 DeepSeek 模型、谷价、余额与授权时段，再持久化预留与发送意向。最后一次时间检查在 transport 调用之前。已有请求只通过权威回执恢复。Runner 存在未知发送意向时先对账，新的请求序号也会等待。

发布方仍负责写入权威账本及移交文件。旧冻结的网关未提供上述增量事务入口。Smoke、小回归和实际网关接线全部通过后才启用。

官网采用已授权浏览器操作。先用团队认证的当前任务列表对账，再为固定 ZIP 创建一次任务。通过 `website_browser_ingest` 校验原始任务、包 SHA、逐例结果和日志，向文件适配器发布原始证据关联的回执。上传回执未知时先按包 SHA、套件及 Case 集合查历史。槽位观察必须在每次实际创建之前重新核对。
