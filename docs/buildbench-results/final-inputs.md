# Final材料、Runner与官网终态接线

版本1.1.0新增只读总览入口。它保留1.0.0的实验计分与历史报告，扩展明确的发布格式；没有导入或执行Runner代码。

```powershell
python -m tools.buildbench_results overview-published --config D:/竞赛/build-bench/统计产物/final-evidence-overview-20261026/sources-final-v2.json --store D:/竞赛/build-bench/统计产物/final-evidence-overview-20261026/store --output D:/竞赛/build-bench/统计产物/final-evidence-overview-20261026/report-final
```

`overview-published`先将共享入口原字节保存到本任务不可变`input-manifests/entries/`，再生成带SHA的冻结输入清单。截止时间取基础配置与本次入口声明更新时间的最大值。入口未变时重复命令结果一致；上游发布新版本后，再运行同一命令才采用新版本，不改变正在生成的报告或既有实验身份。新官网观察若晚于基础截止，应另发布新基础配置并明确新的截止时间。

输出按快照SHA保存在`report-final/views/<SHA>/`，`report-final/latest.json`只指向本次成功发布。重复读取相同输入、相同截止时间及同版工具得到相同快照和相同报告。新增文件或更正回执产生新快照，旧报告保持原样。`adopted-inputs.json`同时记录共享原入口位置/SHA和本次固定副本位置/SHA。要严格重读指定输入版本，可用`overview --config report-final/input-manifests/sources-<SHA>.json`；不读取当前共享入口。只从已有快照重新展示：

```powershell
python -m tools.buildbench_results overview-report --store <同一store> --snapshot <快照SHA> --output <独立复现目录>
```

输入清单格式见`tools/buildbench_results/schemas/overview.schema.json`。固定规范、官方清单和final发布使用显式SHA；官网终态索引可只提供路径，每次读取的原始字节和实际SHA仍归档。需要统计新的证据时，在清单内添加已发布路径并更新统计截止时间，再执行同一条overview命令。不会后台轮询、恢复或运行任何任务。

统一入口为`D:/竞赛/build-bench/交接/coverage-expansion-20261026/`。配置的`shared_handoffs.materials/runner`指向各自入口。程序只采用明确发布的final产物，核验SHA和绝对路径，记录入口原始字节、入口版本、发布版本、代码提交及产物哈希。共享入口模式关闭旧direct路径和旧材料列表的回退，不能借旧文件绕过final门槛。working/blocked、缺失、半写或未知格式均列待导入。

材料生产方可在入口working期间明确保留`published_final_versions`，并由`preferred_scoring_material_release`指定既有final。此时仅消费该final版本内列出的哈希文件，同时保留入口working版本和新修订待导入项；不读取working产物列表。没有明确final声明时不能套用此规则。

材料适配`buildbench.material-handoff.v1 / 1.0.0 / final`，以及共享发布中的`buildbench.material-case-catalog.v2 / 2.0.0 / final`。v2还核对`buildbench.material-expansion-static-verification.v1`的catalog SHA、passed、final阶段和Case数。按发布SHA读取catalog、CSV和验证报告，检查官方manifest SHA、唯一Case集合和CSV集合一致。逐Case读取源码身份元数据和版本化依赖库存，检查精确源码aggregate SHA、库存数量、确认标记及哈希。统计程序消费材料任务的已验证库存，不重新下载或执行构建。报告明确标明证据来自生产方校验。

配置后续发布还支持`buildbench.configuration-only-catalog-verification.v1`，要求final、passed、catalog SHA、Case/CSV数一致，并明确原Case/包/平台/依赖证据未变。继续读取原始源码元数据和依赖库存哈希；不把此次配置补齐说成重新验证了所有DEB。`coverage-v2`已发布200份精确manifest及产物规则，仍有182例缺online buildconfig；材料、路线和修复成绩继续分开。

覆盖CSV分别列出源码、online manifest/配置/锁、材料版本及范围、依赖present/total/missing、可选版本及完整版本、Runner配置引用、路线准入和真实构建。线上文件须与公布的expected SHA匹配。官方离线补充齐全不自动等于在线环境一致。材料完整、引用核验、路线接入和真实构建是不同阶段。

Runner读取发布handoff、publication和`buildbench-material-import-check-v1`，检查它引用的是当前final catalog。消费`buildbench-runner-export-v1`时保留完整原始Case状态、候选、Agent request、每轮build attempts和诊断；同候选基础设施重验不增加Agent轮次。错freeze、Case、轮次或候选保持待定。该export原始合同没有完整Agent Git/ZIP/模型等实验冻结身份，只有执行事实不能直接产生Agent分数。尚无真实新小批export时列为待导入；不使用example-only文件冒充真实运行。后续需要结合来源任务提供的完整冻结身份和必要检查，才能形成可计分实验。

官网终态读取`evident-final-official-terminal-observation-v1`。先用原始reconciliation核对冻结selection、book摘要、上传intent、ZIP中DSC和全部附件；再核对Agent请求canonical digest、Agent交付绑定的ZIP/Case/轮次、原始和候选inventory及交付DSC。继承轮次在本地账中仍保留其历史归属，不被自动改成当前Agent成功。

官网原始`succeeded`从对应Task和精确Case的存档DOM中解析。支持明确的`Validator build-result.json`或v1.0 `build-diagnostics.json`对象；诊断对象还须证明已启动、进入真实构建且stage=completed。不会搜索任意“passed/succeeded”字符串。原回执`status=success`、页面“通过”和解析出的validator原始状态分别保留。

Task必须等于页面“任务 ID”字段，不能匹配其前缀或页面其他链接。读取回执所列全部DOM；同Case终态冲突或解析不全时保持待定，不能挑第一份成功。独立候选绑定被拒绝后不能再靠普通回执回退计S。

已经核对的冻结官网候选绑定独立于本地选包推断：本地必需检查仍可为Q，同时官网S有效。此绑定必须与当前实验Agent Git/ZIP、精确Case、源码和选定候选匹配；环境验收或历史候选对照不满足此条件。冲突、更正链、未知来源与截止时间规则继续生效。

完整日志为独立归档事实。Core的可取得片段包含其精确Case的原始`succeeded`和结束诊断，足以证明官网结果；完整日志仍缺失会产生问题项，保留`full_log_obtained=false`，不自动扣S。Digest按明确的公开Latest build output完整性记录展示已归档，不宣称取得服务器私有原始日志。官网结果不会回填本地L。

两类台账分别输出。尚无统一200例Agent实验时，总览明确写“未形成统一200例实验”，没有将若干历史小实验拼成200例Agent最终成功率。

计分任务只更新自己的`scoring.json`。发布器先在本任务目录归档不可变入口，再在共享目录写临时文件并原子替换。它拒绝写入materials.json和runner.json。已发布报告和此前入口引用的产物不覆盖。来源路径与输出重叠时退出，包括Windows大小写别名，防止报告指针改写原始证据。
