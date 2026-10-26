# 官方200例：一次 R1，候选集中官网验收

此模式把源码准入和本地完整构建准入分开。固定官方200个唯一Case ID，从原包和对应初始日志开始，每例只允许一次R1。Agent仍使用冻结ZIP，模型/工具参数、提示词、调查和编辑机制保持原样。缺少本地buildconfig不会阻止source-only准入；原本地构建模式仍执行原门禁。

草案默认禁用；只有独立保存的用户授权、精确包自身资格和完整冻结才能启用。`run`先拒绝未获授权的配置，再加载实际执行适配。本文与草案本身不构成启动、峰时模型调用或最终参赛版本确认。

## 输入、文件名和日志

`website_r1_inputs.import_catalog` 仅接收coverage-v3 final，并对照官方manifest核对完整200例及顺序。`verify_source` 逐例重哈希原始tar及全部平面成员，验证Case metadata、DSC Source/Version和SHA256附件关系。source-only流程不读取镜像、配方或构建依赖。完整性标签不构成执行许可。

合法Debian epoch辅助文件名和POSIX源树文件名可含冒号。路径穿越、绝对路径、Windows drive、NUL、非法链接图、特殊文件和硬链接继续拒绝。Windows不展开这些源树；Linux保存真实模式、类型、链接目标，Windows保存归档和清单。内部未改官方名字，映射记录原名、Linux名及tar member。

统一日志规则 `explicit5_anchor_first5_last40_context3_head40_tail60_line512_v3`：原文超过8 MiB才摘录；流式扫描完整原文并计算SHA，保留最先5处及最后40处信号、最先5处明确错误的前后3行、头40行、尾60行。明确错误按固定字面模式（error:、fatal error:、Failure、[ FAILED ]、undefined reference）选取，不据此推断根因。明确错误上下文先排列，并加清晰标为“excerpt marker only; no diagnosis”的定位标记；其余按原行号排列，保证未修改的Agent日志工具也看到首错。单行超过512字节时保留有界片段并记录截断，巨行中的明确错误片段优先保留。记录原文身份、原行号、字节范围、排序、规则及实际输入SHA。无错误模式命中时明确保留不确定性。普通小日志保持原字节。

正式VM准备从不可变官方ZIP流式取原日志，摘录后只删除新建的解压暂存副本；完整原文仍在原ZIP和D盘官方日志中。`input/log-input.json`保存完整ZIP入口/member及原日志SHA。冻结Agent自己的输入类和日志工具保持不变；Agent实际输入、原文入口及摘要记录随回执归档。预检只加载输入类，不运行Controller。

## 执行与恢复

`R1Batch` 每例保存单一intent，再调用可信VM适配。VM适配复用原 `Experiment.launch`、固定Agent监督器、1200秒进程控制、同一host broker和canonical账本。新增模式的VM准入固定200例、Agent/ZIP、原ZIP、源码/日志/树证明、Python/VM身份、回传模式和模型配置，不要求本地Case构建配方。

R1从原始输入开始，无历史轮次；不存在R2/R3入口。VM原始回执、交付状态、本地结果和官网结果分别保存。无修改、超时、Agent错误、交付失败、输入阻塞、未知分别记录。Agent/API失败优先分类，不能因为树没有改动而改写成未修改。原包及历史候选没有替补路径。

候选仅在真实本轮回执、合法净修改、DSC及完整附件、POSIX/回放/策略校验和费用请求对账满足时归档。归档采用staging→原子rename，清单用相对文件名，重复恢复验证相同证据。已完成不重启，已保存intent但进程/模型状态不明不重发；未知费用预留不删除。模拟输出明确标记simulation，禁止制成正式送验包。

`make_website_bundle(batch, case_ids, target, suite_id=...)`仅离线组包，使用本次合法交付的DSC及完整附件。谷时继续同一批次尚未执行的R1，峰时暂停新付费Case，集中送验当时已合法交付且尚未提交的候选，无需等待全部200例。原始输入、历史候选、无修改、模拟和未完成R1不允许替补。组包重验回执、候选清单、DSC及附件哈希，已提交/提交中/状态不明的候选须先对账，不得重打提交包。

优先将当前所有待提交候选一次组包。操作者先核实认证后的suite、单包压缩/解压上限、单任务Case数量和活动槽位；允许就一批，超限才稳定拆分。槽位忙时保留待提交清单，不取消旧任务或重复建任务。每批保存Case、R1/候选/ZIP哈希、upload ID、任务ID及逐例结果。写操作前保存提交意向，选中Case的website_status置submission_pending；成功后submitted，结果不明为submission_unknown。重启和网络异常先查询既有任务，再确定是否提交。此记录属于原实验，不建立第二套R1队列。

官网构建与结果收集可以在暂停个人模型付费调用时继续。反馈只归档，不回流R1，不因失败重跑同Case，不自动R2/R3。正式整批启动授权必须明确含website_development_validation_submission=true；该授权绑定完整配置哈希，获准后正常批次不重复索取相同许可。Runner不内置自动上传客户端；上传者沿同一实验记录和已核实官网接口执行。

## 后续真实启动入口（本轮不执行）

预算和版本获用户明确确认后，操作员使用实际API创建独立新冻结：

```python
from tools.evident_eval.vm_freeze import create_run
from tools.evident_eval.website_r1_vm import stage_execution
from tools.evident_eval.website_r1 import R1Batch

# account_observation 为现有 observe_account 的新鲜只读GET结果。
# pricing_window 为当时经核实的费率窗口；budget 为用户确认且不超现有额度的值。
create_run(new_vm_directory,
    case_manifest=prepared_cases_json,
    source_archive=official_original_zip,
    source_tree_proof=prepared_originals_json,
    credential_metadata=credential_metadata,
    account_observation=account_observation,
    remote_root=new_unique_session_root,
    website_r1_template=disabled_draft,
    pricing_window=pricing_window,
    catalog_batch_budget={"schema":"evident-model-batch-budget-v1","id":budget_batch_sha256,"limit_cny":budget})
stage_execution(new_vm_directory)  # 免费分期，不启动Agent。
# 读取create_run生成的完整run-config，再建立新的实际R1Batch。
R1Batch.create(new_batch_directory, fixed_200_ids, simulation=False, config=frozen_config)
```

启动命令已在代码中实现：

```powershell
python -X utf8 -B -m tools.evident_eval.website_r1 run NEW_BATCH_DIRECTORY --authorization EXPLICIT_START_AUTHORIZATION_JSON
```

授权记录必须为 `explicit_human_start=true`，绑定完整 `config_sha256` 和 `budget_cny`。新窗口流程还要求官网提交权限。不能用禁用草案或旧十例配置启动。整批100元是支出上限，包括付费资格检查，不是每例额度，也不要求事先具有完整100元现金；冻结记录当时批次/共享/账户三者最小可用值，逐请求仍按真实余额和预留准入。canonical累计上限仍200元，不自动充值/提额；保留所有未知预留。模型配置固定DeepSeek / deepseek-flash / responses / https://api.deepseek.com/responses，实际响应model字段从获准的首个真实回执记录，不用付费探测身份。

价格窗口、余额/预算或环境身份过期/变化时门禁拒绝，保留状态和原因。不能通过编辑冻结值、删除intent或清费用预留来继续。跨窗口的后续授权需保留已有记录并重新核验；本模式不提供静默修改冻结的选项。

## 导出与免费检查

`buildbench-website-r1-export-v1`保留交付、本地、官网独立字段。兼容视图为 `buildbench-runner-export-v1`，构建数组保持空，不编造本地或官网成功；`simulation`和`website_r1`用途显式区分。未知执行标志可为null。计分工具只读导入；Runner不计算第二套分数。原始记录不被兼容视图覆盖。

```powershell
python -X utf8 -B tools/runner_free_check.py
python -X utf8 -B -m tools.evident_eval.website_r1 status PREPARED_BATCH_DIRECTORY
```

源码原生解包/权限/链接往返是免费输入验证，不等于运行Agent、完整构建或获得修复成功。故障注入只说明离线恢复边界，不冒充真实VM在Agent执行途中中断验收。

## 指定0.1.14的独立实验准备

本分支支持在 `disabled_template(case_ids, agent_identity=...)` 显式提供指定Agent身份。0.1.14绑定生产提交 `f322049fd49f675daa54794f7e66ec2d339aa0e6` 和ZIP SHA256 `bb92943048e15e7272d0eb4b28b8ad43b5622d0851cf100bf9ff3540b815dcd6`。旧0.1.12常量与历史实验不更改。新的冻结流程保存所选包的实际路径、版本及自身Smoke引用；缺少自身Smoke保持缺少，不能补入旧版资格。

该ZIP仍有知识数据对外发布许可待核标记。免费输入核验与本地使用不代表Agent上传许可，也不表示已通过bb ready或Smoke。最终参赛版本没有在这里确认。

0.1.14的精确日志工具读取 `input/initial-build.log`。给它摘要并保留另一个ZIP归档地址，不能保持原始行号读取合同。因此此身份统一接收不超过128 MiB的原始日志；在解压日志前检查ZIP成员大小，超过上限保留阻塞，不截断冒充原文。旧0.1.12的8 MiB摘录规则保持原样。`website_r1_frozen_inputs` 必须保存原文大小、原始/实际Agent日志哈希和交付方式；0.1.14可运行输入要求大小合规、两者一致，guest还重验实际文件哈希。

本轮真实日志的纯工具检查中，4份原8 MiB以上日志在2 GiB地址空间限制内通过默认有界摘要、原始首尾行范围读取及SHA校验，最大观测RSS约526 MiB。199例可满足此输入合同。剩余libyuv约2.37 GB；固定ZIP的默认摘要和精确读取均在6 GiB地址空间限制下出现MemoryError，超过128 MiB交付上限，明确保留1例阻塞。该结果只是隔离的日志纯函数检查，没有运行Controller、模型或Case构建，也不是8 GiB完整Agent失败证明。需要变更Agent工具来容纳此例时，另行授权和冻结，不能替换当前ZIP。

`require_start` 从冻结输入推导实际阻塞集合，核对显式列表。部分输入获准先运行时，启动授权还必须有 `allow_partial_inputs=true`，固定200分母不变。Python `R1Batch.run` 和CLI均检查授权；调用Python API不能绕过它。

真实执行配置必须包含 `model_time_gate`：Asia/Shanghai、至少120秒余量、显式日期知识、可选带哈希的峰时授权。开例前必须覆盖1200秒Agent期限加120秒余量；未知日期及未获授权的峰时返回等待，不创建R1 intent。broker每次预留和每次发送前再判时，耗时账户核验之后也重新判时。峰时授权绑定实验、时间和费用范围，并要求峰时费率；不沿用较低谷时费率做峰时预留。

等待不会挂起Agent数小时或重置1200秒期限。STOP保留；已开始和已完成记录不被暂停覆盖。等待/STOP/开例前阻塞在原始状态中分列，兼容导出保持待决，不能当成修复失败。已经发出的请求仍按原截止时间及取消机制处理；取消不保证零费用，未知预留不自动清除。

准备目录下的 `prepared-batch-*` 只用于免费status及拒绝启动检查。当前实验草案由外部 `active-preparation.json` 指定，旧草案保留历史身份。它们的配置禁用、预算为空，不能直接改freeze.json把它变成正式任务。最终批准后用上述 `create_run`、`stage_execution` 和 `R1Batch.create` API生成新的批准批次；执行与恢复使用同一条 `website_r1 run ... --authorization ...` 命令。状态不明先对账，不删除intent重跑。当前没有定时任务、自动唤醒或聊天结束后的后台保证。

## 0.1.15的免费增量准备

0.1.15精确绑定生产提交`7874977922a3c9d9530d58455438e3bf313360a2`、ZIP SHA256 `2a3a2ac70c8ab5f9ee0613ef46cf253f0652cbbde533c0604142bb990b6f076f`及2207863字节。原0.1.14身份保留，不编辑旧实验冻结；新准备有独立目录、实验ID和禁用入口。

新包只新增源码按行读取和搜索上下文；构建日志工具、输入类、知识数据、Provider、预算和期限等18个成员与0.1.14相同。它继续执行原文日志128 MiB上限及guest实际大小/哈希检查。材料和源树证据按依赖复用，新增工具仅以禁网模拟Provider检查分派、响应和编辑保护。libyuv保持阻塞，不能因版本更新宣称200/200，也不声称修复率提高。

该包自身ready/Smoke及发布限制仍待处理，预算仍为空。后续独立流式日志修复只有在精确新包和Runner交接发布、另行集成验证后才可采用；这里不提前放行或自动切换。

## 精确0.1.16与可恢复费用暂停

0.1.16绑定生产4584057342d0ca7840ac5708fd30ce7021db98ae及ZIP SHA3017a6cf38ccd37de41de205d1ec167b12bdb9743c29c55521fd9c3ade5896a1，2209056字节。仅该精确版本/提交/ZIP三元身份的原文额度为3GiB；014/015仍128MiB。guest使用original_log_limit(config)，host以validate_input_log(item,config)核验，实际文件大小和完整SHA不变。新包自身资格仍单独核验，不能借旧Smoke。

开例前读取认证账户及共享/本批预留，额度不足在intent前暂停。例内明确预算拒绝只有在确认canonical ticket不存在、请求仍为preparing且不可能发送时，才记录known_not_sent；不能重发该旧身份，也不伪造结算。当前Case的真实终态/拒绝金额保留，暂停记录先于终态保存，后续Case不创建intent。费用、进程或身份不明也暂停先对账；已结算的单例归档I/O故障可单独处理。

续跑使用相同批准批次和run命令。已完成Case跳过；费用暂停复查实时额度及曾被拒绝的金额；未知Case只观察原intent，不能重启模型。旧STOP不被额度恢复或谷时解除。在途Agent继续原1200秒期限，不因峰时直接杀进程或重置时钟；未经单独峰时授权不再发新付费请求。
