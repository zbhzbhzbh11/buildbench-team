# DeepSeek 取证到根因与候选转换：实现和受阻验证（2026-10-10）

**本轮新增已验证修复为0。** 正式0.4.4的工作流、诊断检查点、缺口补证、候选计划和预算联动已实现，独立审查发现的问题已修复。正式218项及宿主39项跨平台回归通过，实际`bb check/package`通过。原树控制未复现初始故障，因此本轮没有执行新DeepSeek冒烟或A/B；不能报告真实诊断转换或修复成功率提高。正式仍未ready。

本轮执行用户提供的《取证到根因与候选编辑转换-DeepSeek执行提示词》。继续已有`feature/fullfile-evident-success-first`，开发起点`6d3b806ac082a92d197ec62164b603a0679d02bf`，修改前工作树干净。正式实现提交`51f4c64`、实验宿主提交`bd67838`、审查修复及交付冻结提交`06885164171b0022315c4ac6535e6da69f46f73d`。后续报告提交不改变冻结Agent及宿主代码。

## 原树控制为什么阻断本轮实测

固定Case仍是`launchpad-focal-arm64-amd64-cysignals-efa90da21cf9`，aarch64→x86_64、Ubuntu20.04。同一可信源码和数据集初始日志已准备。旧验证没有固定apt解析结果，本轮按授权计量一次原树控制，使用`linux/amd64`完整二进制构建和测试，没有修改源码或关闭测试。

| 证据 | 停止位置 | 可核对结果 |
| --- | --- | --- |
| 数据集初始日志 | `override_dh_prep-indep`，生成手册 | 第2056行：help2man无法从cysignals-CSI取得`--help`；第2058行Error255，最终binary阶段失败 |
| 本轮新原树控制 | `override_dh_auto_test-arch`，doctest | 第2076～2080行执行4个pyx文件的doctest；第2082行测试目标Error1，第2084行build阶段退出2 |

两者最终因果错误签名交集为空，`failure_reproduced=false`。新构建尚未到达初始日志所示手册生成错误。初始依赖列表的help2man为1.47.12，新控制安装1.47.13；只能证明验证条件已有差异，不能据此认定doctest失败的确切根因。

本轮原树控制结果绑定源码摘要`d3116caebeeeaed31f898411842ce09fcb0449c06769b834c41e0053771ece59`，环境配置摘要`6921a5b79997419e854ada5096e79f2bab3d27a4532df99dc0a83b79c510fe50`，实际验证环境摘要`3bbb2fd65801494c84506537f2b5ffb019895ebbe50c7dc66de9aff6f25d1ca1`；镜像平台核验为amd64，非OOM，容器清理确认。

宿主`freeze`要求原故障复现成立。本轮未绕过该前置条件，没有创建实验`freeze.json`、A/B模型工作树或付费请求。只创建明确标为**交付打包用途**的`delivery-freeze.json`及纯Agent快照，用于check/package；该清单不能授权真实实验。顺序为离线回归与审查→原树控制失败→交付冻结与打包，未执行建议的后续smoke→A→B。

详见[原树结果](deepseek-repair-workflow-evidence-20261010/original-control.json)、[错误对照](deepseek-repair-workflow-evidence-20261010/failure-comparison.json)、[本轮结论](deepseek-repair-workflow-evidence-20261010/run-outcome.json)。本轮没有候选，源包往返和候选目标构建均未运行；没有重复构建原树、换Case或追加模型。

## 已实现的转换流程

```mermaid
flowchart TB
  I[初始失败日志与当前源码] --> C[单Provider 单控制器]
  C --> W[RepairWorkflow 显式阶段与检查点]
  W --> L[locate 定位停止错误与源码]
  L --> D[diagnose 当前假设 引用 反证 缺口]
  D --> G[fill_gap 最多3个具体判别问题]
  G --> T[关联gap的定向读取 搜索 日志 知识]
  T --> D
  D --> P[candidate 当前原文与hash 机制 效果 风险]
  P --> E[apply_edits 版本 可见性 策略 事务校验]
  L --> E
  E --> K[check 真实净修改 静态结果 unverified]
  E --> R[rejected 按回执有限纠错]
  R --> G
  K --> F[finalize 保存候选与限制]
  G --> F
  X[上下文重建 当前引文 原文 回执] --> Q[真实序列化请求 三层硬预检]
  W --> X
  B[CaseBudget Ledger 实际计量] <--> Q
  Q --> C
  F --> H[退出后宿主 重放 源包往返 正确目标构建与产物]
  H --> V[只有独立证据通过才repair_verified]
```

简单候选可在`apply_edits.diagnosis`一并提交判断和计划，不增加强制诊断专用HTTP。failure_stage、workflow_phase和verification_status分开；模型的supported或置信度不能把根因设成confirmed。

| 模块 | 具体行为 |
| --- | --- |
| `repair_workflow.py` | 默认两轮成功只读响应后检查点；一批多个读取计一轮。35%已知Token、剩余调用或软规划压力可提前提醒。先给纠正建议，后续无缺口的广泛读取有前置条件回执；必要定向补证、编辑和finish保留路径。 |
| `tool_registry.py` / `diagnosis.py` | 有界hypothesis_status、next_action、最多3个gaps、candidate_plan；保留旧诊断和编辑协议。缺口包含可定位目标、问题、预期判别与解决状态；计划包含当前原文/hash、行为变化、机制、预期效果、风险及构建疑问。 |
| `context_manager.py` | 重要日志引用必须在实际模型可见行中；源码引用必须当前且可见。候选原文被省略就拒绝，允许必要rehydration。同ID搜索回答绑定实际query、scope、回执及范围内源码版本；合法空结果可以回答对应缺口。 |
| `controller.py` | 显式调度和审计。proposed与事务前置条件、实际应用、拒绝、unverified分开；关联一致性修改仍可执行。编辑键纳入new_text/content，重复相同拒绝有限制，针对回执改正具体内容仍可恢复。 |
| `request_planner.py` | 以workflow决定阶段和输出，不再靠next_step关键词。当前精简payload含完整schema和序列化开销；支持inline诊断+候选及finish的后续空间仅是软估算，不创建未来收费记录。冻结字节和发送字节一致，输入仍按实际UTF-8字节+512保守预留。 |
| 新宿主实验工具 | 独立run_id和不可覆盖目录、旧账本哈希关联、固定A版本和条件绑定、首个事件及逐轮指标。A的策略/重打包失败单独保留，B仍可独立验证；成功判定使用真实源包helper状态repacked。 |

观察到新字符、文件、搜索结果与推理收敛分别计量。改写判断、换gap ID或改变未执行的读取参数不刷新进展；读取结果不自动回答语义问题。重复可见原文返回短回执，被省略的必要原文重新显示时单独计rehydration；新源码版本正常读取。

0.4.3的native说明正文兼容、非法参数/重复ID/截断拒绝、合法配对和完整组裁剪、严格JSON、全文覆盖、唯一匹配、事务恢复、未知usage/超时/重启计量保护均保留。正式Agent没有shell、Docker或Validator，知识库6条内容及摘要保持不变。其他Provider仅做离线兼容验证。

## 审查与行为回归

使用执行计划技能安排一次独立整轮审查，审查者只读、未调用模型或构建。5项Important全部通过RED→GREEN修复；阶段预算与工作流显示不一致虽标Minor，但直接违反本任务要求，按Important修复。没有延后Minor，也没有第二次派发审查。[独立审查与处理记录](deepseek-repair-workflow-evidence-20261010/independent-review.md)。

新增行为回归覆盖检查点、新字符不逃逸、具体缺口继续补证、无关键词候选、未见日志/过期搜索引用拒绝、计划不等于写入、inline三请求简单流程、重复和rehydration、纠正局部/全文替换、软规划与硬预算、成功验证组合及A异常不阻断B。旧native混合输出、事务和账本回归保留。

| 验证环境 | 正式Agent | 宿主 |
| --- | --- | --- |
| Windows Python3.11.7 | 218执行：214通过、4跳过 | 39执行：38通过、1跳过 |
| Linux正式Python3.11.9镜像，禁网 | 218执行：217通过、1跳过 | — |
| WSL Python3.12.3 | 任务合同回归另留证据 | 39执行：39通过、0跳过 |

Windows正式跳过3项缺少symlink权限的用例及1项POSIX可执行模式用例，Linux补覆盖；Linux跳过Windows junction用例，Windows覆盖。Windows宿主跳过行为shell脚本夹具，Linux覆盖。跳过不计通过。

先失败、整合失败及最终通过输出全部保存在仓库外。一次临时放大离线测试预算到150000的尝试被CaseBudget硬上限拒绝，已撤回；真实80000硬上限没有放宽。最终Agent和宿主代码都在通过回归后冻结。[测试汇总和命令](deepseek-repair-workflow-evidence-20261010/test-summary.json)。

## 首次事件、逐轮指标与旧机制

本轮没有真实模型请求。下表为not_run，不能把null当成模型运行后“诊断失败”。未产生wire请求、实际usage、未知预留、active gap或逐轮收敛轨迹。

| 本轮指标 | 新冒烟 | A：0.4.3 | B：0.4.4 |
| --- | --- | --- | --- |
| 状态 | 原故障复现前置条件未满足，未运行 | 未运行 | 未运行 |
| 首次有效模型诊断/源码引用 | not_run | not_run | not_run |
| 首次候选计划/累计用量 | not_run | not_run | not_run |
| 首次apply尝试/实际应用 | not_run | not_run | not_run |
| read-only/重复/rehydration | not_run | not_run | not_run |
| 缺口、phase、拒绝和纠正 | not_run | not_run | not_run |
| HTTP及最终净修改 | 0；没有模型工作树 | 0；没有候选 | 0；没有候选 |

离线脚本Provider已证明有当前引文时第2轮可出现有效诊断和计划、第3轮真实应用；inline用例只需read→edit→finish三请求。这是控制流程行为证据，不能替代新的真实DeepSeek冒烟或固定Case效果。

开发机制审计读取的是**上轮**0.4.3 B：7次HTTP、63230实际Token，list_files2/read_log_window3/read_file12/search_text1，模型诊断0、候选0，下一请求硬预留不足。旧循环以新覆盖刷新停滞，缺少取证后判断检查点；Planner依赖自由文本关键词，无有效诊断时持续evidence额度。新实现直接改变这两个控制机制，但本轮无法做同故障的实证比较。

旧轨迹只用于开发审计，没有注入新模型输入。开发审计的首版字段known_after误标剩余Token，另存纠正版本为remaining_tokens_after，首版仍保留，没有重跑模型。[纠正后的机制审计](deepseek-repair-workflow-evidence-20261010/mechanism-audit.json)。

## 冻结、费用与证据

新run_id为`20261010T100514`。规划A固定`bc0d9a326ef73df7581ff671f811becded196d73`，交付B固定`06885164171b0022315c4ac6535e6da69f46f73d`。交付快照A/B摘要分别为`1619170db37a33d89b080726a9270c22102db84b06e0b9136319736adc3af0ee`和`74845db43605708b217c51c013c4e32022d332d50506016802e542abb9c935ff`；知识摘要`2968629a175b10c50fa382213ef1642a304e0ae94604bb46990a184cb0c371e5`。

| 账本范围 | HTTP | 已知估算费用 | 未知用量 | 完整构建 |
| --- | --- | --- | --- | --- |
| 上轮关联账本20261009T221525 | 16 | 0.250018元 | 0 | 1 |
| 本轮独立账本20261010T100514 | 0/30 | 0/3元 | 0 | 1/4 |
| 上述关联两轮相加 | 16 | 0.250018元 | 0 | 2 |

此合计仅针对两本关联账本，不能代表所有早期项目实验。旧账本及8个关键文件摘要在交付清单中关联，原文件未修改。新额度由当前执行提示词授权，独立建账并标出历史来源，没有清空旧记录冒充连续预算。预留上限仍为smoke6、A/B各12、每版80000Token/600秒、单次输出4096；构建并发1、1800秒、最多4次。本轮只有一次原树完整构建，没有超限、辅助模型或重试。

价格曾核对[DeepSeek官方价格页](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/)，规划采用峰值非缓存输入2元/输出8元每百万Token的保守估算，忽略缓存和谷时优惠，不是账单。本轮未发送请求，provider_pricing为空、records为空，不伪造未来预留。

原始结果绝对目录：`D:/竞赛/build-bench/测试结果/deepseek-repair-workflow-20261010T100514`。离线失败及通过记录：`D:/竞赛/build-bench/测试结果/deepseek-repair-workflow-20261010-implementation`。WSL快照和原树：`/home/han/deepseek-repair-workflow-20261010T100514`。[证据索引](deepseek-repair-workflow-evidence-20261010/evidence-index.json)记录原始文件的摘要与大小。Git只保留脱敏元数据，源码归档、完整构建日志、容器产物和ZIP保留仓库外。

## 包与官方ready边界

实际从交付冻结快照运行`./bb check --agent .../agents/B`和`./bb package --agent .../agents/B --output ...zip`，均退出0。41个ZIP文件分别与冻结快照及0688516对应Git blob比较一致，知识、配置、第三方许可和入口资源完整，无宿主工具或缓存。包不会包含凭据。

- ZIP：`D:/竞赛/build-bench/测试结果/deepseek-repair-workflow-20261010T100514/fullfile-evident-0.4.4-deepseek-repair-workflow-20261010T100514.zip`
- SHA-256：`33712e8ba01374541912490596d3fc0678014e4042d1a5af3ce2f2948e0db5ec`
- 大小：127224字节；文件数41。

[包逐文件核对](deepseek-repair-workflow-evidence-20261010/package-verification.json)。初次精确凭据扫描覆盖169个文件及41个ZIP成员，命中0；报告交付前还会复核新元数据。

交付前[最终复核](deepseek-repair-workflow-evidence-20261010/final-audit.json)已确认冻结代码/包/历史摘要一致、实际HTTP0和完整构建1，新增报告及元数据的精确凭据扫描仍为0命中。

当前官方rc.3 runner摘要仍为`665a99457e7d26c5c689bb1be1b8513a0e71078b7199b216e641a96ae9c4785c`，运行时network none，未注入正式模型配置和key。已确认的历史ready退出5继续有效；本轮没有重复Hello构建或修改官方Runner、bb、模板和例题。[官方边界复核](deepseek-repair-workflow-evidence-20261010/official-access-evidence.json)。

可打包已验证；本轮新真实接口未验证；候选构建未运行；官方ready=false。这四项状态分开记录。未上传官方平台、创建PR、合并main、运行24/200或扩展其他Case/模型。

## 后续未完成工作与裁决

剩余工作是先建立能复现初始help2man故障的可信验证条件，核对依赖与测试行为，再明确冻结新一轮实测。当前一次控制日志没有证明doctest失败根因；不能把替换初始日志、跳过doctest或修复另一个错误当成本轮完成。同一run的原树控制已经计量并保留，当前宿主禁止覆盖或重复阶段。

随后才可重新安排新真实smoke和固定A/B，逐轮核对首次诊断、候选、实际编辑，并对所有非空候选完成重放、源包往返、正确目标构建和产物验证。本轮环境前置条件未满足，不把控制代码通过或新增诊断字段当作胜出。

执行裁决：观察接口增加context参数以绑定搜索源码版本；预算显示问题按显式要求提升为Important；软规划采用支持的inline诊断+候选与finish，不强制额外诊断HTTP；原故障未复现时保留实验门禁，只做交付冻结。没有延后Minor。审查者未判断真实效果，本报告明确将其保留为未完成。
