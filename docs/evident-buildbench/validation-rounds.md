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

`OfficialAdapter`通过显式transport核对suite、Case、包体、批量和活动任务限制。先保存原始回执与任务ID，再逐例处理日志。迟到日志单独等待，错误哈希单独阻塞。每例反馈保留产生该状态的原始回执引用，后续空回执或登录失效不会替换它。仅将原始逐例 `succeeded` 和绑定的产物证据视为官网成功。提交不明时只查原意向。Windows归档路径使用短组件并保留完整身份校验。

`BrowserAssistedFileTransport`只消费授权操作者通过合法浏览器取得的回执及日志，不登录、不上传、不联网；真实创建任务仍需外部授权浏览器协助。它不是已验证的Runner原生无人值守官网客户端。内部请求路径没有被当成稳定公开API。模拟transport必须显式simulation_only，不存在真实服务fallback。

`official_submission=operator_batch` 让 Runner 等待操作者收集同轮候选。先运行 `pack-official` 离线组包，再运行 `plan-official` 读取授权所需的 `intent_sha256`。提交时检查 STOP、冻结配置及授权，然后在同一写锁内一次性为包内各例保留当前构建尝试。中断后只沿用同一 ZIP 和意向。若槽位忙，待槽位空闲后显式接续同一批；已持久化的远端意向只查询。逐例可信失败可进入后续轮次。原有省略此字段的配置继续使用 `per_case`。

## 执行与恢复的可信边界

`RoundBatch`只协调生命周期，不发现Provider或创建另一份生产费用账本。`ServiceRuntime`组合Agent/本地backend与官网适配器；`validation_rounds_vm.Runtime`和`FrozenBackend`要求新冻结、精确Agent ZIP/commit、模型、预算、Case原始身份和操作范围全部一致，才调用显式选定Driver。默认没有生产Driver，不能通过把JSON开关改true来复用旧VM实验。

现有具体VM部署仍需新冻结物料：选定Agent/模型/自身资格、VM/staging/源树证明、原始归档、`validation_rounds_binding`、归档反馈安装器和新预算/账本授权。旧`vm_freeze.create_run`的0.1.12固定门禁不能冒充新35例冻结。此轮只验证输入桥接、真实归档校验代码、受控惰性Driver协议，没有启动/重启VM或验证实际Linux新任务。

模型准入在每次新Agent前；backend继续执行既有单请求门禁、账本预留与进程看门狗。1200秒标为本地实验配置，不冒称官方限制。默认不在峰时启动；原R1峰时授权不会授权本实验。官网只读查询、恢复观察不走模型时间门禁。网站写入还需要单独、短时、hash绑定的提交授权。

所有阶段先保存意向再执行。未知阶段只观察，已完成阶段复用绑定回执。未结算模型请求暂停采纳候选，未知预留继续保留。归档复制中断后从已保存的 Agent 回执恢复；只有副本哈希通过才发布。下一轮预算或时间门禁拒绝时停在该轮准入，不回头重验上一候选。`run` 是一次有界调度推进，STOP 由操作者管理。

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

未来官网同轮组包和接续入口也只适用于新冻结实验。本轮只在模拟适配器中验收。

```powershell
python -X utf8 -B -m tools.evident_eval.validation_rounds pack-official NEW_FROZEN_DIRECTORY BUNDLE.zip CASE_ID_1 CASE_ID_2 --suite development-recommended-v1
python -X utf8 -B -m tools.evident_eval.validation_rounds plan-official NEW_FROZEN_DIRECTORY BUNDLE.zip
python -X utf8 -B -m tools.evident_eval.validation_rounds submit-official NEW_FROZEN_DIRECTORY BUNDLE.zip --authorization NEW_AUTHORIZATION.json --official-authorization NEW_INTENT_AUTHORIZATION.json
```

使用现有文件回执 transport 时，最后一个命令保存 Runner 意向并等待授权浏览器交付回执。浏览器操作仍需单独授权。后续 `run` 按原意向读取反馈。

新冻结中的`runtime_factory`必须是经新授权配置SHA绑定的操作者Python文件引用及`create_runtime(config, authorization)`函数。它返回已绑定的`ServiceRuntime`；缺失时明确拒绝，绝不自动找旧Provider。工厂是经授权的执行代码，不能来自Case或模型输出。disabled/status/simulate不会导入工厂。正式启动前须核验它创建的是所选原Driver、正确费用账本与合法官网通道；本轮没有提供生产工厂或启用配置。

新授权scope为validation_rounds，绑定experiment_id、整个配置SHA、有效期、预算；VM backend还绑定新freeze SHA、模型与ZIP。官网批量写入需要其单独意向授权。旧实验/旧STOP不参与新35例。

此次逐例就绪表与禁用草案位于`D:/竞赛/build-bench/测试结果/runner35-three-round-20261103/`。全部35例源码材料可准备，但本轮现行本地及官网认证资格均未核实，因此不能将它们称为可立即付费执行。
