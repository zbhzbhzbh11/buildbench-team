# 官方200例：一次 R1，候选集中官网验收

此模式把源码准入和本地完整构建准入分开。固定官方200个唯一Case ID，从原包和对应初始日志开始，每例只允许一次R1。Agent仍使用冻结ZIP，模型/工具参数、提示词、调查和编辑机制保持原样。缺少本地buildconfig不会阻止source-only准入；原本地构建模式仍执行原门禁。

本轮发布的是准备结果，不是启动授权。草案 `execution_enabled=false`、`vm_runner.paid_enabled=false`，预算为 `null`。`run` 先拒绝未获授权的配置，再加载实际执行适配。不会调用模型、上传ZIP、创建官网任务或修改旧STOP。

## 输入、文件名和日志

`website_r1_inputs.import_catalog` 仅接收coverage-v3 final，并对照官方manifest核对完整200例及顺序。`verify_source` 逐例重哈希原始tar及全部平面成员，验证Case metadata、DSC Source/Version和SHA256附件关系。source-only流程不读取镜像、配方或构建依赖。完整性标签不构成执行许可。

合法Debian epoch辅助文件名和POSIX源树文件名可含冒号。路径穿越、绝对路径、Windows drive、NUL、非法链接图、特殊文件和硬链接继续拒绝。Windows不展开这些源树；Linux保存真实模式、类型、链接目标，Windows保存归档和清单。内部未改官方名字，映射记录原名、Linux名及tar member。

统一日志规则 `explicit5_anchor_first5_last40_context3_head40_tail60_line512_v3`：原文超过8 MiB才摘录；流式扫描完整原文并计算SHA，保留最先5处及最后40处信号、最先5处明确错误的前后3行、头40行、尾60行。明确错误按固定字面模式（error:、fatal error:、Failure、[ FAILED ]、undefined reference）选取，不据此推断根因。明确错误上下文先排列，并加清晰标为“excerpt marker only; no diagnosis”的定位标记；其余按原行号排列，保证未修改的Agent日志工具也看到首错。单行超过512字节时保留有界片段并记录截断，巨行中的明确错误片段优先保留。记录原文身份、原行号、字节范围、排序、规则及实际输入SHA。无错误模式命中时明确保留不确定性。普通小日志保持原字节。

正式VM准备从不可变官方ZIP流式取原日志，摘录后只删除新建的解压暂存副本；完整原文仍在原ZIP和D盘官方日志中。`input/log-input.json`保存完整ZIP入口/member及原日志SHA。冻结Agent自己的输入类和日志工具保持不变；Agent实际输入、原文入口及摘要记录随回执归档。预检只加载输入类，不运行Controller。

## 执行与恢复

`R1Batch` 每例保存单一intent，再调用可信VM适配。VM适配复用原 `Experiment.launch`、固定Agent监督器、1200秒进程控制、同一host broker和canonical账本。新增模式的VM准入固定200例、Agent/ZIP、原ZIP、源码/日志/树证明、Python/VM身份、回传模式和模型配置，不要求本地Case构建配方。

R1从原始输入开始，无历史轮次；不存在R2/R3入口。VM原始回执、交付状态、本地结果和官网结果分别保存。无修改、超时、Agent错误、交付失败、输入阻塞、未知分别记录。Agent/API失败优先分类，不能因为树没有改动而改写成未修改。原包及历史候选没有替补路径。

候选仅在真实本轮回执、合法净修改、DSC及完整附件、POSIX/回放/策略校验和费用请求对账满足时归档。归档采用staging→原子rename，清单用相对文件名，重复恢复验证相同证据。已完成不重启，已保存intent但进程/模型状态不明不重发；未知费用预留不删除。模拟输出明确标记simulation，禁止制成正式送验包。

`make_website_bundle(batch, case_ids, target, suite_id=...)`仅离线组包，使用本次合法交付的DSC及完整附件。选中的Case必须已完成合法R1交付，其他Case可以尚未启动，支持提前分批组包。正式集中上传仍按目标文档在全部R1终态或明确阻塞后进行。原始输入、历史候选、无修改、模拟和未完成R1不允许替补；不上传。组包重新验证保存的回执、候选清单、DSC及附件哈希；官网反馈没有回流R1的入口。调用前由官网操作者核实当前suite、单批Case上限和包体上限，并选择符合限制的子集。任何上限未知均不能视作已确认。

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

授权记录必须为 `explicit_human_start=true`，绑定完整 `config_sha256` 和 `budget_cny`。不能用禁用草案或旧十例配置启动。授权与预算未知时不给启用配置。canonical累计上限仍200元，不自动充值/提额；保留所有未知预留。模型配置固定DeepSeek / deepseek-flash / responses / https://api.deepseek.com/responses，实际响应model字段从获准的首个真实回执记录，不用付费探测身份。

价格窗口、余额/预算或环境身份过期/变化时门禁拒绝，保留状态和原因。不能通过编辑冻结值、删除intent或清费用预留来继续。跨窗口的后续授权需保留已有记录并重新核验；本模式不提供静默修改冻结的选项。

## 导出与免费检查

`buildbench-website-r1-export-v1`保留交付、本地、官网独立字段。兼容视图为 `buildbench-runner-export-v1`，构建数组保持空，不编造本地或官网成功；`simulation`和`website_r1`用途显式区分。未知执行标志可为null。计分工具只读导入；Runner不计算第二套分数。原始记录不被兼容视图覆盖。

```powershell
python -X utf8 -B tools/runner_free_check.py
python -X utf8 -B -m tools.evident_eval.website_r1 status PREPARED_BATCH_DIRECTORY
```

源码原生解包/权限/链接往返是免费输入验证，不等于运行Agent、完整构建或获得修复成功。故障注入只说明离线恢复边界，不冒充真实VM在Agent执行途中中断验收。
