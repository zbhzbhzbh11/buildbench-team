# EvidenT 0.1.3 DeepSeek off-peak fixed-24 rerun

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
- This task does not authorize an official website upload. The separate LongCat official Run `DV-20261015T105533Z-54379012` continues under its own monitor.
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


## 60元累计预算续测（2026-10-15）

### 已完成

用户随后明确授权“提高预算，提到60元，继续测试”。该授权将原共享DeepSeek账本的**累计上限**从¥30提高到¥60，不是再额外增加¥60。原1657条记录逐项不变，仅更改账本上限；预算修改前后快照及授权记录另行保留。修改前累计估算¥29.73764008、预留0；修改后可用余额¥30.26235992。30元阶段归档保持原样，仍能复核其停止时状态。

续测Run：`evident-deepseek-offpeak-fixed24-60cny-20261015T143346Z`。原14条结果全部保留；复用其中13例的终态结果，仅将因预算中断的v2ray-core追加一次独立尝试，再运行原10例未启动项。v2ray-core追加尝试从相同原始输入和Agent基线开始，是明确分开的新尝试，不伪称恢复了旧内存会话。原尝试的费用仍计入共享累计账本，最终按Case保留尝试历史。其余已结束案例不重跑。

Agent包仍与基线8056ca4字节一致；修复控制器、提示词、工具、原24例输入、构建/产物判定、每次执行的轮数和构建次数限制均保持一致。仅外部启动层把既有计费账本接入已授权¥60上限；请求前保守预留、未知用量保留预留和次日09:00谷值窗口结束时禁止新请求的守卫保持生效。模型仍为 `deepseek-flash`、reasoning `none`，没有fallback。

当前官方谷值价格重新核对为每百万token：未缓存输入¥1、缓存输入¥0.02、输出¥4。离线预检10项通过，真实HTTP为0，预检前后真实账本SHA相同。续测基线、授权、复用与执行清单、脚本及证据索引见 [continuation-60cny.json](continuation-60cny.json)。

### 进行中

预检报告已提交并普通push，执行配置冻结在 `f56606063e6e6c3a8dc7f0f0ddbf85544c58e2ce`。本段唯一进程于22:36:56启动，开始处理v2ray-core追加尝试；已恢复 `evident-24` 半小时监控。监控使用本段开始时1657条账本前缀，分别报告旧阶段559次请求及本段新增请求，防止漏记预算中断尝试的费用。

### 未完成

11例续测已启动，最终24例合并结果与逐次尝试对照尚未完成。本轮不授权官网上传。`bb ready`未执行，不能称比赛就绪。200例未启动。

### 下一步

继续跟踪现有续测队列，不重复启动。完成或被预算/谷值窗口守卫停止后，保存结果、token和费用、归档差异与日志、更新进度，提交并普通push，再停止该监控。LongCat官网唯一Run保持不变，由独立监控负责。


本段启动检查点（2026-10-15 22:37:27）：实际进程和命令已核验，stderr为空；13条父结果被复用，本段新终态为0。新增9条HTTP记录，已结算估算¥0.05349940；共享累计估算¥29.79113948、预留¥0.199029、可用余额¥30.00983152。旧1657条记录逐项未变。这是启动时检查点，不是最终费用或结果。
