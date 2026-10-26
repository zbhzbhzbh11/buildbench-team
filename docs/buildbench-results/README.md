# Build-Bench 双口径计分与实验台账

版本1.1.0的final材料、Runner发布和官网终态总览，见[接线与重复生成](final-inputs.md)。原1.0.0交付与报告保持原样。

Python 3.11 标准库工具。入口是 `python -m tools.buildbench_results`。没有 Agent、模型、VM、网络、构建、队列恢复或费用账本操作。与 Runner 及材料任务的文件分开，所有报告生成到新目录。

从仓库根执行一条汇总命令：

```powershell
python -m tools.buildbench_results run --config D:/竞赛/build-bench/统计产物/dual-score-ledger-20261026/inputs/core-digest.json --config D:/竞赛/build-bench/统计产物/dual-score-ledger-20261026/inputs/pilot.json --store D:/竞赛/build-bench/统计产物/dual-score-ledger-20261026/store --output D:/竞赛/build-bench/统计产物/dual-score-ledger-20261026/reports
```

两份实验分别输出，不能合分。原文件在未来变化时，固定 SHA 不匹配会产生待定和新快照；复现本次证据时点使用交付目录的 `reproduce.ps1` 或 `report --snapshot <已保存快照ID>`，完全不读原 Runner 文件。

命令：

- `validate --config <JSON>`：校验冻结字段、Case唯一性、集合SHA和支持的选包合同；不创建台账。可以重复 `--config`。
- `import --config <JSON> --store <目录>`：保存原始字节、所有版本、证据引用和新快照。重复输入得到相同快照；同实验ID不能换冻结合同。
- `report --store <目录> --snapshot <SHA256> --output <新目录>`：只使用快照中的原始字节报告。输出路径为 `output/实验ID/快照ID/`。
- `run`：顺序完成 import 和 report，参数见上。
- `coverage --config <覆盖配置JSON> --store <独立目录> --output <新目录>`：核对官方发布ZIP和内嵌manifest，生成200例覆盖盘点与待执行台账，不生成拼接成绩。

配置及输入格式定义在 `tools/buildbench_results/schemas/`。运行时用标准库执行与计分有关的严格校验，拒绝重复JSON键、非有限数字、无时区时间和未知schema。SHA统一为小写十六进制。`case_set_sha256` 是配置 `cases` 数组的 UTF-8 JSON SHA256：`json.dumps(cases, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)`。保留冻结数组顺序。

`identity_sha256` 绑定Case集合SHA及完整 `identity` 和 `simulation`。其中计分规范只以commit和SHA参与摘要，文件位置不影响统计身份；输入列表、截止时间、报告路径不改变实验身份。模型、Runner、环境、Agent字节、轮次、选包合同或Case集合变化时必须另立实验ID。Case还保留官方源码aggregate SHA和Runner树SHA，算法不同，不混为一个哈希。

标准化输入是 `buildbench.events.v1`，包含 `simulation` 和 `events`。每条event绑定实验摘要、精确Case、源码和观察时间。kind支持 round、case、official、environment。它是证据生产方的明确断言格式：统计程序检查绑定和原始字节，不声称重新执行了生产方的测试，也不从任意日志文字推断断言。必需项未知时提供 `status: unknown`，不能填假的passed。

输入的`simulation`必须是严格布尔值且与实验一致。输入描述符可加`kinds: ["official"]`和`case_ids: ["精确ID"]`限定该文件的证据范围。新增文件半写、未知或缺失时，受影响的一侧保留待定，不能沿用旧成功；没有可确认范围时，本实验相关两侧保守待定。原始无效更正也保留在历史中。

round 必需检查为 allowed_change、delivery、clean_replay、clean_build、recipe、artifacts、required_checks、policy。每项有 `status` 和具体 `evidence: [{path,sha256}]`。构建还绑定 `build_candidate_sha256`。所有检查通过、当前Agent合法候选且有净修改才计 L。每轮失败与额外诊断保留；选最早全部通过候选，否则选最后合法候选。没有前轮、前轮候选关联或存在轮次冲突时待定，禁止从历史成功中择优。`extra_checks`的ABI/硬件未知不扣分。

选包通过与计L资格分别判断：未修改R1的构建及必要检查已通过时，不能越过它选一个修改后的R2。前轮选包条件仍未知时，也不能凭后轮官网成功替它补足选包依据。`imported_agent_from`轮次保留为历史对照，不能因交付字段写candidate就归入当前Agent。

失败以 `failure: {category,reason,evidence}` 明确分类。environment/materials/infrastructure归 B；source_build/source_test/artifact/policy/agent/delivery/no_fix在有可信证据且Case已结束时归 F。轮次未用完且无有效 `kind: case, lifecycle: ended` 证据时保持 Q。F保留原因，不能统称模型失败。环境覆盖使用独立 `kind: environment` 可用路线证据，official_exact与local_substitute分开；uncalibrated不计已核验可用。

官网event提供receipt_id、task_id、revision、supersedes、原始raw_status、候选树及DSC SHA、官方source_url与原始证据。只计原始`succeeded`，最多每Case一次。更正通过 `supersedes`指向旧receipt_id，revision递增，时间不倒退。分叉、同ID冲突、无法核对的新更正均待定；保留所有版本。不同候选、不同实验、不同源码的回执不能填分子。未上传、排队、运行中、未知、基础设施错误独立记录。本地Q也可能有有效官网S，不相互改写。

已适配旧格式 `evident-local-rounds-v1` 和 `evident-final-official-reconciliation-observation-v1`。描述符须提供冻结配置ref；官网还需selection、upload_intent、local_rounds三份ref。逐字节核对上传ZIP的DSC和附件。任务总状态`succeeded`不能替代逐Case回执。旧Runner的success/passed和额外review标签原样保存；旧receipt未声明干净完整构建、正常配方和必需检查时不自动计L。新生产方可提供身份绑定的`scoring_checks`或标准化events；不必改写旧状态。未知版本生成问题清单，不静默套用旧映射。

`capture.capture_runner(run, scoring_ref, catalog_ref, cutoff, experiment_id=...)`可从已存在的明确路径生成只读重算配置。它不会运行Runner；只读重算有独立规范版本和来源说明，不能声称旧实验原先已冻结新规范。缺少Agent SHA、逐例源码、环境或模型字段时停止该配置，继续其他实验。用完整官方catalog提供精确源码身份，不能按包名关联。

材料输入 `buildbench.materials.v1`绑定catalog SHA、精确Case、源码SHA、complete/partial/missing/unknown及证据。未知材料格式不推断材料已齐全。材料清单增量输入出现矛盾时保持未知。200例覆盖入口严格要求200个唯一ID、同版本release和与官方ZIP内manifest一致；没有统一冻结实验时显式标“未形成统一200例实验”。

报告包含summary.json/csv、cases.csv、中文report.md、全部rounds.json、官网历史json/csv、issues.json/md、无法归属记录和证据索引。首行展示L/N、S/N、F/B/Q及截止时间；有未决时只称当前进度。T只计可信L/F，E只计独立可用路线；不输出L/T冒充全集成功率。

稳定性与存储：先读取，再对本批已读文件复核内容和文件签名。半写/缺失/改变保持待定，不回用历史快照成功。`store/objects/`保存原字节，`snapshots/`保存不可变清单，`experiments/`锁定身份，`latest/`只是新快照指针。只读报告不查找历史其他尝试。输出禁止覆盖输入，旧输出如字节不同会拒绝重写。单写者目录锁冲突会退出，不操作Runner锁或生产任务。

输入不得放在store子树，防止import阶段的索引或指针覆盖证据。`identity_evidence`可列出Agent ZIP、冻结配置和清单等必需身份原件；缺失或SHA不匹配时不计分。旧Runner的`local_state_sha256`使用其公开的`sha256(json.dumps(value, sort_keys=True).encode())`，与文件字节SHA分别核对，不混用。复现报告使用交付的同一Git提交版本。

免费测试（所有临时文件在D盘）：

```powershell
$env:TEMP='D:/竞赛/build-bench/统计产物/dual-score-ledger-20261026/tmp'
$env:TMP=$env:TEMP
$env:PYTHONDONTWRITEBYTECODE='1'
python -m unittest discover -s tools/buildbench_results/tests -t . -v
```

测试仅使用合成证据，覆盖模拟200例能力；不调用Agent测试，不读真实账本或凭据。原规范快照和版本锁在 `docs/buildbench-results/scoring/`。
