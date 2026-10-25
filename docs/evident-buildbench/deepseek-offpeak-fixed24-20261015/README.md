# EvidenT 0.1.3 DeepSeek off-peak fixed-24 rerun

最新结果（2026-10-16）：本地15/24（62.5%）；官网24例全部终态，14通过、8失败、1超时、1系统错误。固定24例通过14/24（58.3%），官网可计分页面为14/23（60.9%）。两份原始源包回退分别超时和失败。完整逐例对照、失败原因和证据索引见末尾“官网24例完成归档”章节。下方原30元、60元及提交阶段均保留为历史记录。

- Run: `evident-deepseek-offpeak-fixed24-20261015T111018Z`.
- Agent baseline: `8056ca4e78f1dd1fe65016e9621db643bcb63bbc`, EvidenT 0.1.3. The Agent ZIP is byte-identical to the baseline, SHA-256 `5dc5bf60502f12272d6b3045667b165fc825bbc9c41303481013466e10e3e62d`.
- This is the previously authorized off-peak fixed-24 rerun. All original 24 inputs and evaluation criteria remain fixed; the controller, repair tools, prompts, and build validation logic are unchanged. No partial subset is deliberately selected.
- The external experiment launcher configures the already-tested metered Provider adapter from `6df2b0a` for `deepseek-flash` at `https://api.deepseek.com/responses`, reasoning `none`. Only model transport and billing configuration is adapted at runtime; the baseline ZIP is retained intact. No LongCat fallback is configured.
- Official pricing was rechecked on 2026-10-15. Off-peak rates per million tokens are CNY 1 uncached input, CNY 0.02 cached input, and CNY 4 output. The allowed launch window is 2026-10-15 18:00 through 2026-10-16 09:00 Asia/Shanghai. The launcher rejects new reservations after that window, before HTTP.
- At the original preflight, the shared ledger cap was CNY 30. Before that segment it contained 1,098 requests, CNY 23.03723944 spent estimate, no open reservations, and CNY 6.96276056 remaining. Historical entries are not revalued or reset.
- The previous fixed-24 stage was conservatively recorded at peak rates: CNY 11.01326384. Replaying its measured usage at off-peak rates estimates CNY 5.50663192; adding 20% contingency gives CNY 6.607958304, within the available balance. This is an estimate, not a guarantee of identical model usage or provider billing.
- Before each HTTP request the existing Provider reserves uncached serialized request bytes plus 8,192 overhead tokens and maximum output at the verified rates. Unknown usage retains its full reservation. Insufficient funds stop the queue; unfinished Cases remain recorded. Budget and window guards take precedence over completing all 24.
- Offline configuration validation passed ten checks with zero real HTTP calls. The real ledger's SHA-256 before and after was `111a4244eff01fe53192cb8998e011908f45bf29718c7faf788bd24eb7e3aab4`. Checks covered baseline identity, model, cost calculation, pre-request reservation, historical-record preservation, unknown usage, closed-window blocking, insufficient-budget blocking, ledger immutability, and configured credential availability.
- First segment status (original CNY 30 cap): **stopped by the pre-request budget guard**. The frozen execution commit was `646cd65b39aabb62d5f99399f59972608e785a66`; it started at 2026-10-15 19:14:15 Asia/Shanghai. At the final observation on 2026-10-15 21:47, 14 Cases had results (8 local build/artifact passes, 6 other terminal results), and 10 were not started. Raw evidence remains outside Git. No queue was restarted and no model was switched.
- The original off-peak rerun did not authorize a website upload; the user separately authorized the first upload on 2026-10-16, recorded in the submission section below. The separate LongCat official Run `DV-20261015T105533Z-54379012` has its own archived results (14/24 official passes); it is not a DeepSeek result.
- `bb ready` has not been run. No claim of competition readiness or a success-rate improvement is made.

[DeepSeek official pricing](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/)

## Initial execution checkpoint

- Checked at `2026-10-15T11:16:43.8059992Z`: 22 new real HTTP requests; 1 terminal case results so far. This was an initial historical checkpoint while the queue was running; it is superseded by the final archive below.
- New measured usage: 254921 input tokens (231808 cached), 3751 output tokens. New settled cost estimate: CNY 0.04275316.
- Shared ledger: CNY 23.07999260 spent estimate, CNY 0.103059 reserved, and CNY 6.81694840 remaining under the unchanged CNY 30 cap. These are checkpoint values, not final bills. Historical records remain unchanged.
- At that checkpoint, the budget and time guards were active. The final budget-stop archive below supersedes these preliminary values.


## 30元阶段归档（2026-10-15，预算停止）

### 已完成

完整24例队列按冻结顺序启动。21:47检查确认进程已退出，v2ray-core 记录为 `budget_exhausted / model_budget_insufficient`。14例已有终态结果：8例通过本地目标构建、干净重放和源包/产物校验；另外6例未通过验证。队列没有补跑，没有切换模型，没有修改守卫。原始14条结果和24项 pending 文件均保留，另外生成覆盖24例的归档清单。

以冻结集合为分母，本轮已验证成功8/24（33.3%）；以已执行案例为分母为8/14（57.1%）。**尚有10例未执行，因此不能将57.1%当作完整固定24例通过率，也不能把未执行案例标为构建失败。** 8例是本地评测器的构建/产物指标，其中 mantic reportlab 的架构安装规则修改仍带人工审查标记，未宣称正式比赛合规。

| 费用与用量 | 本轮新增 | 原共享账本最终 |
| --- | ---: | ---: |
| HTTP记录 | 559，全部已结算 | 1,657（原1,098条未变） |
| 输入 token | 41,036,988 | 仅统计本轮新增，不重估旧记录 |
| 其中缓存输入 token | 36,892,032 | — |
| 输出 token | 454,401 | — |
| 总 token | 41,491,389 | — |
| 已结算费用估算 | ¥6.70040064 | ¥29.73764008 |
| 未结算预留 | ¥0 | ¥0 |
| 可用余额 | — | ¥0.26235992 |

已逐项核对旧1098条账目和账本身份均未变，并逐条重算559条新请求的谷值费用。原始账本只读保留。每次请求前的保守预留优先于余额耗尽；剩余¥0.26235992不足以覆盖下一请求所需预留，因此没有继续请求。费用是本地用量估算，以供应商账单为准。

本地归档含17份构建日志、13组已校验的源包导出、逐例差异和轨迹、最终账本快照、stdout/stderr、pending和结果快照。pyfftw源包导出失败日志也已保留。另为留在独立WSL目录的52个构建产物建立大小和SHA索引。原始轨迹、评测数据、源包和模型请求均未加入Git。

逐例结果与费用见 [final-results.json](final-results.json)。以下按冻结清单顺序列出：

| Case | 本地结果 | HTTP | 费用估算/元 |
| --- | --- | ---: | ---: |
| `launchpad-focal-arm64-amd64-cysignals-efa90da21cf9` | 构建/产物通过 | 18 | 0.03676704 |
| `launchpad-jammy-arm64-amd64-libbpp-raa-dbef5d241db0` | 构建/产物通过 | 31 | 0.1702134 |
| `launchpad-jammy-arm64-amd64-libbpp-popgen-cce52e93a824` | 未通过验证 | 42 | 0.80368748 |
| `launchpad-jammy-arm64-amd64-libbpp-seq-3d3d20403502` | 未通过验证 | 45 | 1.18390964 |
| `launchpad-focal-arm64-amd64-libgnomecanvasmm2-6-4f638ef38203` | 构建/产物通过 | 13 | 0.0504292 |
| `launchpad-focal-arm64-amd64-pyfftw-f9b533c96808` | 未通过验证 | 77 | 0.49324184 |
| `launchpad-focal-arm64-amd64-python-pysam-d67bcf3d58a4` | 构建/产物通过 | 18 | 0.06720344 |
| `launchpad-jammy-arm64-amd64-libbpp-core-13069fd09280` | 未通过验证 | 47 | 0.8739362 |
| `launchpad-jammy-arm64-amd64-pyml-d615cc69fb95` | 构建/产物通过 | 89 | 1.0662598 |
| `launchpad-jammy-arm64-amd64-python-reportlab-515b47bcdcf3` | 构建/产物通过 | 16 | 0.08216288 |
| `launchpad-mantic-amd64-arm64-python-reportlab-719ab3a7184a` | 构建/产物通过；需架构规则审查 | 27 | 0.09510264 |
| `launchpad-noble-arm64-amd64-eegdev-d0b87ba3dd17` | 构建/产物通过 | 42 | 1.11419576 |
| `launchpad-kinetic-arm64-amd64-golang-github-evanw-esbuild-65a347bd1290` | 未通过验证 | 52 | 0.45595664 |
| `launchpad-jammy-amd64-arm64-golang-v2ray-core-1791221b1f30` | 预算停止（构建未通过） | 42 | 0.20733468 |
| `launchpad-jammy-amd64-arm64-rust-blake3-56acd64f65be` | 未执行（预算停止） | 0 | 0 |
| `launchpad-jammy-amd64-arm64-node-re2-836a739b9d33` | 未执行（预算停止） | 0 | 0 |
| `launchpad-mantic-amd64-arm64-lib2geom-a9e4a4a637b3` | 未执行（预算停止） | 0 | 0 |
| `launchpad-mantic-amd64-arm64-r-cran-digest-7a42effc961f` | 未执行（预算停止） | 0 | 0 |
| `launchpad-noble-amd64-arm64-ocaml-sedlex-8b683e125b12` | 未执行（预算停止） | 0 | 0 |
| `launchpad-noble-amd64-arm64-python-jellyfish-ae2ffe394736` | 未执行（预算停止） | 0 | 0 |
| `launchpad-oracular-amd64-arm64-lua-struct-2548b9062e0d` | 未执行（预算停止） | 0 | 0 |
| `launchpad-plucky-amd64-arm64-libunwind-f18b55e03a91` | 未执行（预算停止） | 0 | 0 |
| `launchpad-questing-amd64-arm64-kdsoap-95149c86d1d7` | 未执行（预算停止） | 0 | 0 |
| `launchpad-resolute-amd64-arm64-xsimd-d8f9ebb3c889` | 未执行（预算停止） | 0 | 0 |

六例未通过验证的证据结论：

- **libbpp-popgen**：`IncompleteResponse`；候选没有修改，也没有执行目标构建。不能将模型文字分析视为修复成果。
- **libbpp-seq**：模型返回 `finish`，但候选未修改，构建次数为0，因此仍是 `unverified`。
- **pyfftw**：首次构建因 `libgomp` 无法创建线程失败；第二次仍在Dask FFT测试中达到3600秒时限。源包导出还被 `dpkg-source` 拒绝：`dask2.8.patch` 第41行格式错误。候选将数值容差 `atol=1e-4` 放宽到 `1e-3`，需要语义审查；本轮没有将其计为成功。
- **libbpp-core**：加上 `-std=c++11` 后，`dpkg-gensymbols` 仍报告符号消失，`dh_makeshlibs` 失败。模型随后结束，没有成功重建。
- **esbuild**：三轮均失败。`scripts/esbuild.js` 在Go Wasm JS shim中找不到Node的 `fs` 赋值或模块，候选的兼容处理未覆盖实际shim。
- **v2ray-core**：修改了HTTP请求解析包装；本地首次构建在Go 1.18依赖选择时找不到 `github.com/marten-seemann/qtls-go1-18`。继续修复前，下一请求被预算预留守卫阻止，故记录为预算停止。模型文字对发行版依赖成因的推测不作为已验证事实。

### 进行中

本轮DeepSeek修复队列已经停止，无运行中的Case。独立LongCat官网Run `DV-20261015T105533Z-54379012` 由另一条监控继续跟踪，不混入本报告的本地结果。

### 未完成

- 固定24例中10例未启动：rust-blake3、node-re2、lib2geom、r-cran-digest、ocaml-sedlex、python-jellyfish、lua-struct、libunwind、kdsoap、xsimd。其HTTP和本轮费用均为0。
- 本轮没有上传官网，无官方通过率。`bb ready`未执行，不能称比赛就绪。
- mantic reportlab 候选改变了arch/indep安装流程，需核对各二进制包内容；当前只报告评测器验证结果。
- 旧DeepSeek结果使用Agent 0.1.2；本轮是0.1.3，且预算停止、环境和用量不同。与旧DeepSeek或LongCat比较时，不能把版本、模型和本地/官方环境混为单一因果因素。不能据此证明修复一定提高成功率。

### 下一步

按已授权的预算停止规则封存本轮结果，提交脱敏报告和索引并普通push到 `evident-baseline` 后，停止 `evident-24` 跟踪。保持原¥30上限，不补跑未完成项，不启动200例，不上传本轮DeepSeek结果。待独立LongCat官方结果完整归档后，再基于完整证据评估后续实验；本轮不具备直接升级200例的依据。

## 60元累计预算续测完成归档（2026-10-16）

### 已完成

用户明确授权将同一共享DeepSeek账本的累计上限从¥30提高到¥60。原1657条账目逐项不变，没有重置或重估。预算修改前后快照和授权记录均已保留；原30元阶段14条结果与归档也保持不变。

续测Run为 `evident-deepseek-offpeak-fixed24-60cny-20261015T143346Z`，执行冻结提交 `f56606063e6e6c3a8dc7f0f0ddbf85544c58e2ce`。原Agent 0.1.3基线8056ca4及ZIP哈希不变；修复控制器、提示词、工具、输入、构建和评测标准不变，仅外部Provider计费层接入已授权60元上限。模型仍为deepseek-flash、reasoning none，没有切换模型。请求前预留及次日09:00谷值窗口守卫保持生效。

本段于2026-10-15 22:36:56启动。2026-10-16 01:10归档检查确认进程已退出、stderr为空、全部24项pending均为terminal。原13例终态直接复用，本段新完成11例，不能将13例种子重复计为本段新完成。v2ray-core从相同原始输入追加一次独立尝试，没有伪称恢复旧内存会话；其原预算中断尝试及费用均保留。最终为24个唯一Case、25次Case尝试。

完整合并视图为**15/24通过本地目标构建、干净重放及源包校验（62.5%）**；9例未通过完整验证，0例未执行。单看目标构建有16例成功，libunwind因源包往返失败未计入15例。jellyfish没有源码修改，不能归因于Agent修复贡献；mantic reportlab仍带架构安装规则人工审查标记。这是本地评测指标，不等于官网成绩或比赛合规修复率。

| 用量及费用 | 原30元段 | 本次60元续测段 | 两段合计（含原v2ray中断） |
| --- | ---: | ---: | ---: |
| HTTP记录 | 559 | 300 | 859，全部已结算 |
| 输入token | 41,036,988 | 19,355,454 | 60,392,442 |
| 其中缓存输入token | 36,892,032 | 17,794,688 | 54,686,720 |
| 输出token | 454,401 | 268,016 | 722,417 |
| 总token | 41,491,389 | 19,623,470 | 61,114,859 |
| 费用估算 | ¥6.70040064 | ¥2.98872376 | ¥9.68912440 |
| 未结算预留 | ¥0 | ¥0 | ¥0 |

共享账本总计1957条记录，累计估算**¥32.72636384**、预留0、¥60上限下可用余额**¥27.27363616**。原23.03723944元已包含在累计中；父段6.70040064元也已包含，不能重复相加。费用按已配置谷值费率估算，以供应商账单为准；未重估任何历史记录。监控与归档没有模型调用。

本段 `final-archive/` 保存337份文件，包括13份构建日志、10组已校验源包导出、1组失败源包导出及诊断、45个构建产物/元数据文件、差异、轨迹、最终账本和运行快照。每份文件有大小与SHA索引。原WSL工作树、原始wire请求和重放树继续保留；原始请求、源包、大包和评测数据均不加入Git。父段208份归档文件和52个WSL产物索引保持不变。

逐例结果与25次尝试历史见 [combined-final-results.json](combined-final-results.json)，阶段汇总及脱敏证据引用见 [continuation-60cny.json](continuation-60cny.json)。

| Case | 最终本地结果 | 所有尝试HTTP | 所有尝试费用/元 |
| --- | --- | ---: | ---: |
| `launchpad-focal-arm64-amd64-cysignals-efa90da21cf9` | 构建/源包通过 | 18 | 0.03676704 |
| `launchpad-jammy-arm64-amd64-libbpp-raa-dbef5d241db0` | 构建/源包通过 | 31 | 0.1702134 |
| `launchpad-jammy-arm64-amd64-libbpp-popgen-cce52e93a824` | 未通过完整验证 | 42 | 0.80368748 |
| `launchpad-jammy-arm64-amd64-libbpp-seq-3d3d20403502` | 未通过完整验证 | 45 | 1.18390964 |
| `launchpad-focal-arm64-amd64-libgnomecanvasmm2-6-4f638ef38203` | 构建/源包通过 | 13 | 0.0504292 |
| `launchpad-focal-arm64-amd64-pyfftw-f9b533c96808` | 未通过完整验证 | 77 | 0.49324184 |
| `launchpad-focal-arm64-amd64-python-pysam-d67bcf3d58a4` | 构建/源包通过 | 18 | 0.06720344 |
| `launchpad-jammy-arm64-amd64-libbpp-core-13069fd09280` | 未通过完整验证 | 47 | 0.8739362 |
| `launchpad-jammy-arm64-amd64-pyml-d615cc69fb95` | 构建/源包通过 | 89 | 1.0662598 |
| `launchpad-jammy-arm64-amd64-python-reportlab-515b47bcdcf3` | 构建/源包通过 | 16 | 0.08216288 |
| `launchpad-mantic-amd64-arm64-python-reportlab-719ab3a7184a` | 构建/源包通过；需架构审查 | 27 | 0.09510264 |
| `launchpad-noble-arm64-amd64-eegdev-d0b87ba3dd17` | 构建/源包通过 | 42 | 1.11419576 |
| `launchpad-kinetic-arm64-amd64-golang-github-evanw-esbuild-65a347bd1290` | 未通过完整验证 | 52 | 0.45595664 |
| `launchpad-jammy-amd64-arm64-golang-v2ray-core-1791221b1f30` | 未通过完整验证 | 105 | 0.61394676 |
| `launchpad-jammy-amd64-arm64-rust-blake3-56acd64f65be` | 构建/源包通过 | 8 | 0.03390152 |
| `launchpad-jammy-amd64-arm64-node-re2-836a739b9d33` | 构建/源包通过 | 5 | 0.00834292 |
| `launchpad-mantic-amd64-arm64-lib2geom-a9e4a4a637b3` | 未通过完整验证 | 75 | 0.88699676 |
| `launchpad-mantic-amd64-arm64-r-cran-digest-7a42effc961f` | 构建/源包通过 | 22 | 0.09002256 |
| `launchpad-noble-amd64-arm64-ocaml-sedlex-8b683e125b12` | 构建/源包通过 | 46 | 0.25223904 |
| `launchpad-noble-amd64-arm64-python-jellyfish-ae2ffe394736` | 构建/源包通过；无源码修改 | 5 | 0.01146288 |
| `launchpad-oracular-amd64-arm64-lua-struct-2548b9062e0d` | 构建/源包通过 | 10 | 0.06054204 |
| `launchpad-plucky-amd64-arm64-libunwind-f18b55e03a91` | 构建通过；源包往返失败 | 21 | 0.67802344 |
| `launchpad-questing-amd64-arm64-kdsoap-95149c86d1d7` | 构建/源包通过 | 15 | 0.12060192 |
| `launchpad-resolute-amd64-arm64-xsimd-d8f9ebb3c889` | 未通过完整验证 | 30 | 0.4399786 |

九例未通过完整验证的原因：

- **libbpp-popgen**：模型响应不完整（IncompleteResponse）；候选未修改，目标构建未执行。
- **libbpp-seq**：模型结束时无源码修改、无目标构建，保持unverified。
- **pyfftw**：首次libgomp无法创建线程，第二次FFT/Dask测试达到3600秒时限；源包dask2.8.patch第41行格式错误。候选放宽数值容差需语义审查。
- **libbpp-core**：添加C++11选项后dpkg-gensymbols仍报告符号消失，dh_makeshlibs失败；随后模型结束。
- **golang-github-evanw-esbuild**：三次构建均未解决Go Wasm JS shim中的Node fs兼容错误。
- **golang-v2ray-core**：父段缺少qtls-go1-18后预算停止；新增独立尝试前两次仍缺该依赖，第三次mk-build-deps不能安装依赖（environment_error），未验证成功。
- **lib2geom**：两次CTest均为22/24通过，ellipse-test与elliptical-arc-test失败，候选未解决几何测试问题。
- **libunwind**：目标构建通过，但导出源包重新提取后src/Makefile.am与候选不同，roundtrip_file_or_mode_changed；不能计作可提交修复通过。
- **xsimd**：30次请求后IncompleteResponse，候选无修改，目标构建未执行。

### 进行中

本轮DeepSeek修复进程和模型请求均已结束，没有运行中的Case。31项归档、账本及报告核验通过，核验期间真实模型请求为0。提交、推送和监控停止回执保存在实验目录的closure-receipt.json；监控停止条件为普通push经核对成功。

### 未完成

- 本轮DeepSeek未获官网上传授权，没有官方通过率。LongCat独立官方Run的14/24（58.3%）与其本地17/24（70.8%）已在独立报告归档，不能当作本轮DeepSeek成绩。
- 九例问题及reportlab架构安装规则仍需后续复现或审查，jellyfish无净修改通过不能证明修复贡献。
- 旧DeepSeek使用Agent0.1.2，本轮为0.1.3，且存在预算中断追加尝试、模型与执行环境差异。当前合并62.5%不能证明某个改动或模型带来单因素提升，也不能保证修复成功率一定提高。
- bb ready未执行，不能称比赛就绪。200例未启动，本轮不授权200例或追加模型请求。

### 下一步

核验归档、账本、逐例结果与报告一致后提交脱敏报告和索引，普通push到evident-baseline，保留其他工作。确认推送后停止本条监控；提交SHA和停监控回执写入实验目录closure-receipt.json及仓库外开发进度。保留全部失败证据，再决定后续针对共性问题的复现与更大规模实验。


## 官网开发验证已提交（2026-10-16）

### 已完成

用户随后明确要求上传EvidenT0.1.3的固定24例结果，追加授权覆盖本轮首次官网提交；不包含新的模型调用、补跑或200例。此前本地阶段“未授权上传”及combined-final-results.json中的not_submitted字段是当时的封存快照，不回写原始实验；当前提交状态以 [development-validation.json](development-validation.json) 为准。

团队“西电构智”于2026-10-16 **09:07:44北京时间**创建唯一官方任务 [DV-20261016T010744Z-d6e81be2](https://matrix.cstcloud.cn/build-bench/development-validation-run.html?run=DV-20261016T010744Z-d6e81be2&lang=zh)。提交前刷新任务历史，9个旧任务全部终态，没有同名包或重复Run，团队任务锁已释放。新任务只点击最终提交一次，没有修改或取消旧任务。

Bundle名称为`evident-deepseek-offpeak-fixed24-60cny-20261015T143346Z.zip`，19,639,319字节，SHA-256为`2d3765434b0ad1c7ae09776d2a3f1d8e3ca39234c6914ba9d784f1e50be059d2`。套件development-recommended-v1，数据集v0.1-target-evidence-20260912T1308Z，24个Case、24个DSC、51个源附件，两个方向各12例。107项本地打包检查通过；页面显示包名和18.7MiB，未显示SHA字段。已清空平台默认选择的111例，只勾选冻结24个ID；提交后Run的24个ID也逐项匹配。

**本次包有22份候选来源及2份原始源包回退。** pyfftw因候选补丁格式错误、libunwind因源包往返文件不一致，原本就导出失败；已有runner合同为它们保留并明确标记original_fallback。本次没有手工修补冻结候选，也没有借用旧DeepSeek或LongCat候选。官网收到这两例的原始源包，不能将其官方通过解释为对应候选通过或Agent修复贡献。两例本地source_validation=failed仍保留。22份候选来源中也包含无源码净修改的Case，不能将来源数量当作修复成功数。

首次逐例快照于09:09:26保存：**8例构建中、16例等待中，0例通过、0例失败**；页面显示运行中，队列第1、预计等待2小时。0.0%是尚无终态时的界面值，不是最终成绩。回执、创建前后DOM、截图、所选清单和逐例来源哈希均保存于本轮monitoring目录，13个证据文件有脱敏哈希引用。上传过程未调用模型，共享账本仍为1957条、累计估算¥32.72636384、预留0。

### 进行中

官方任务运行中。沿用此前授权的半小时监控，evident-24已更新为跟踪这个唯一Run；状态无明显变化时保持安静。禁止重复提交、终止或修改任务。提交后的任务详情页已保留供查看。

### 未完成

24例官方终态、可获取日志和与本地15/24的逐例对照尚未完成。两例原始源包回退须始终单列。bb ready未执行，不能称比赛就绪。200例未启动。

### 下一步

每30分钟读取官方状态，重要进展或异常时通知；全部终态后归档日志/片段及哈希，分别对照候选提交和原包回退，更新报告及仓库外开发进度并普通提交推送，然后停止监控。保持冻结代码、旧实验与账本不变，不追加模型请求。

## 官网24例完成归档（2026-10-16）

### 已完成

官方唯一Run [DV-20261016T010744Z-d6e81be2](https://matrix.cstcloud.cn/build-bench/development-validation-run.html?run=DV-20261016T010744Z-d6e81be2&lang=zh) 已全部终态：**14通过、8失败、1超时、1系统错误**。按冻结24例计算为**14/24（58.3%）**；页面显示**60.9%（14/23）**，因平台将v2ray系统错误排除出可计分分母，超时仍计入。两个方向各通过7例：aarch64→x86_64为7/12，x86_64→aarch64为7/11可计分（完整方向清单为12例）。两种分母明确区分，不能把60.9%写成固定24例通过率。

本地结果仍为**15/24（62.5%）**。本地与官网通过/未通过判定23例一致，唯一差异为sedlex本地通过、官网失败。pyfftw和libunwind仍为原始源包回退，分别官网超时和失败，本地候选导出失败结论保持不变。jellyfish无源码净修改通过、mantic reportlab架构安装规则人工审查标记均保留；构建通过不等于修复因果贡献或比赛合规。

已保全24份逐例详情、24份可取日志片段、最终状态和截图，以及逐例对照、诊断、大小与SHA索引。原始证据位于仓库外`测试结果/evident-deepseek-offpeak-fixed24-60cny-20261015T143346Z/monitoring/official-archive`，索引见 [official-evidence-index.json](official-evidence-index.json)。其中**8份日志被截断或显示省略早期输出**；平台只开放当前片段，不能称完整后台日志。cysignals下载控件取得的日志与页面文字对应，其余片段从已显示的构建日志分块完整提取，逐份校验传输长度、Case、Run和SHA。没有重新提交、取消或修改官方任务，也没有新的模型请求。

脱敏逐例对照见 [official-results.json](official-results.json)，当前官网状态及提交身份见 [development-validation.json](development-validation.json)。旧本地阶段combined-final-results.json的not_submitted为当时封存快照，不覆盖历史。

| Case ID | 本地完整验证 | 官网终态 | 官网输入来源 |
| --- | --- | --- | --- |
| `launchpad-focal-arm64-amd64-cysignals-efa90da21cf9` | 通过 | 通过 | 候选来源 |
| `launchpad-focal-arm64-amd64-libgnomecanvasmm2-6-4f638ef38203` | 通过 | 通过 | 候选来源 |
| `launchpad-focal-arm64-amd64-pyfftw-f9b533c96808` | 未通过完整验证 | 超时 | 原始源包回退 |
| `launchpad-focal-arm64-amd64-python-pysam-d67bcf3d58a4` | 通过 | 通过 | 候选来源 |
| `launchpad-jammy-arm64-amd64-libbpp-core-13069fd09280` | 未通过完整验证 | 失败 | 候选来源 |
| `launchpad-jammy-arm64-amd64-libbpp-popgen-cce52e93a824` | 未通过完整验证 | 失败 | 候选来源 |
| `launchpad-jammy-arm64-amd64-libbpp-raa-dbef5d241db0` | 通过 | 通过 | 候选来源 |
| `launchpad-jammy-arm64-amd64-libbpp-seq-3d3d20403502` | 未通过完整验证 | 失败 | 候选来源 |
| `launchpad-jammy-arm64-amd64-pyml-d615cc69fb95` | 通过 | 通过 | 候选来源 |
| `launchpad-jammy-arm64-amd64-python-reportlab-515b47bcdcf3` | 通过 | 通过 | 候选来源 |
| `launchpad-kinetic-arm64-amd64-golang-github-evanw-esbuild-65a347bd1290` | 未通过完整验证 | 失败 | 候选来源 |
| `launchpad-noble-arm64-amd64-eegdev-d0b87ba3dd17` | 通过 | 通过 | 候选来源 |
| `launchpad-jammy-amd64-arm64-golang-v2ray-core-1791221b1f30` | 未通过完整验证 | 系统错误 | 候选来源 |
| `launchpad-jammy-amd64-arm64-node-re2-836a739b9d33` | 通过 | 通过 | 候选来源 |
| `launchpad-jammy-amd64-arm64-rust-blake3-56acd64f65be` | 通过 | 通过 | 候选来源 |
| `launchpad-mantic-amd64-arm64-lib2geom-a9e4a4a637b3` | 未通过完整验证 | 失败 | 候选来源 |
| `launchpad-mantic-amd64-arm64-python-reportlab-719ab3a7184a` | 通过 | 通过 | 候选来源 |
| `launchpad-mantic-amd64-arm64-r-cran-digest-7a42effc961f` | 通过 | 通过 | 候选来源 |
| `launchpad-noble-amd64-arm64-ocaml-sedlex-8b683e125b12` | 通过 | 失败 | 候选来源 |
| `launchpad-noble-amd64-arm64-python-jellyfish-ae2ffe394736` | 通过 | 通过 | 候选来源 |
| `launchpad-oracular-amd64-arm64-lua-struct-2548b9062e0d` | 通过 | 通过 | 候选来源 |
| `launchpad-plucky-amd64-arm64-libunwind-f18b55e03a91` | 未通过完整验证 | 失败 | 原始源包回退 |
| `launchpad-questing-amd64-arm64-kdsoap-95149c86d1d7` | 通过 | 通过 | 候选来源 |
| `launchpad-resolute-amd64-arm64-xsimd-d8f9ebb3c889` | 未通过完整验证 | 失败 | 候选来源 |

10例官网未通过的具体原因：

| 软件包 | 官网状态 | 日志结论与解释边界 |
| --- | --- | --- |
| pyfftw | 超时 | 原始源包回退在目标构建/测试中达到4小时上限；该结果不验证导出失败的候选。 |
| libbpp-core | 失败 | dpkg-gensymbols检出符号或模式消失，dh_makeshlibs失败。 |
| libbpp-popgen | 失败 | dpkg-gensymbols检出符号或模式消失，dh_makeshlibs失败；本地因模型响应不完整而未构建。 |
| libbpp-seq | 失败 | dpkg-gensymbols检出符号或模式消失，dh_makeshlibs失败；本地模型结束时无修改、无构建。 |
| golang-github-evanw-esbuild | 失败 | 官网Go构建期间发生fatal error: lfstack.push；本地记录为Wasm shim测试失败，两种症状分别保留。 |
| golang-v2ray-core | 系统错误 | 官方依赖解析缺少golang-github-marten-seemann-qtls-go1-18-dev，尚未开始源码编译。该依赖由候选新增；保留系统错误分类，不简单归因于独立平台故障。 |
| lib2geom | 失败 | CTest共24项，ellipse-test和elliptical-arc-test失败，其余22项通过；与本地症状一致。 |
| ocaml-sedlex | 失败 | dune runtest报告jane_street_headers.cma不是字节码对象文件，dh_auto_test失败；这是唯一的本地通过、官网未通过Case。 |
| libunwind | 失败 | 原始源包回退链接失败：libgcc隐藏符号__aarch64_cas8_acq_rel被DSO引用。与本地候选构建通过但源包往返失败分开记录。 |
| xsimd | 失败 | doctest共343项，333通过、10失败；8814个断言中49个失败，dh_auto_test失败。本地响应不完整且没有执行构建。 |

v2ray的官方诊断为dependency_resolution/unresolvable、reached_real_build=false，尚未执行源码编译；该候选新增了平台无法解析的qtls-go1-18开发依赖。因此保留“系统错误”的官方分类，同时记录候选依赖修改，不将其简单归因于独立平台故障，也不重新上传或擅自联系组委会。

本轮两段真实模型实验仍为859次请求、输入60,392,442 token（其中缓存54,686,720）、输出722,417，总61,114,859 token，估算¥9.68912440。它已包含在共享累计**¥32.72636384/¥60**内，预留0、余额¥27.27363616。旧记录、父段及续测快照未重估或覆盖；官网监控与归档不调用模型。费用是配置费率估算，以供应商账单为准。

### 进行中

24例及可取日志、逐例对照与报告已完成，65项证据/账本/逐例一致性核验通过。提交、普通push和停止evident-24监控的最终状态以仓库外monitoring/official-closure-receipt.json为准；只有确认本地和远端SHA一致后才停止监控。

### 未完成

- sedlex本地/官网环境差异的受控复现尚未进行。libbpp符号校验、Go运行时、几何/SIMD测试及源包导出问题仍保留为后续工作。
- 原始回退不能验证失败候选。jellyfish无净修改通过和reportlab审查标记不能抹去；本轮不证明所有通过均由Agent修复造成。
- 旧DeepSeek使用Agent0.1.2，本轮为0.1.3，v2ray有独立追加尝试。版本、模型、重试和环境差异不能当作单因素提升或退化证据。LongCat独立官网为14/24，与本轮相同的通过数不意味着逐例相同。
- bb ready尚未执行，不能称比赛就绪。200例未启动，没有追加模型调用或补跑。

### 下一步

提交并普通push脱敏报告与索引到evident-baseline，核对远端SHA后停止本条定时监控。保留现有Run、全部本地/官网证据和冻结源码；后续先依据共同失败机制和sedlex差异设计受控复现，再决定修复或扩大规模。
