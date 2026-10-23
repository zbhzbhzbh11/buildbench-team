# EvidenT 0.1.12 固定8例本地阶段报告（按7bc规范复核）

整理日期：2026-10-23。计分快照截至08:15:53Z，复用XSIMD R1首次验收终态与root显式裁决；北京时间16:56完成本轮私人证据封存。本阶段以环境阻塞收尾，本文不是最终参赛版本确认。

## 阶段结论

按指定计分规范，当前已确认本地经验证构建成功 **4/8＝50%（未完结）**：CYS、EEG、SEQ、PYML。另有 CORE `invalid_patch`、Lib2Geom `failed`、GNOME 与 XSIMD 两例 `environment_blocked`。固定分母8保留；24例扩展仍暂停。

4/8来自同一批候选的必要条件复核；SEQ/PYML的额外未知不自动扣分。口径复核本身不是新增模型修复或成功率提高的证据。原Runner状态、构建日志、质量登记及旧统计均保留。

| 指标 | 当前值 | 解释 |
| --- | ---: | --- |
| 新计分口径已确认成功 | 4/8（50%） | 必要条件口径；2例环境阻塞，非完整可比终态成绩 |
| 最新轮合法交付 | 7/8（87.5%） | GNOME R2被宿主误拒；R1历史合法交付不替代R2 |
| 未修改通过 | 0/8 | 未使用原包或历史候选替补成功 |
| 最新轮构建成功 | 5/8（62.5%） | CYS、EEG、SEQ、CORE、PYML；CORE产物/策略仍不合格 |
| 原有限独立质量认可 | 2/8（25%） | 原CYS/EEG已登记认可；不同门槛，不称由2例“新增修复”为4例 |
| 同版同候选官网结果 | 全部 unknown | ZIP自身Smoke另列，不冒充Case官网通过率 |

## 受测身份、协议与环境

- 正式Agent 0.1.12，源码 `42b3326893e0652e641293b78d571880548af097`。
- ZIP SHA256：`bc95ed4118513c4415fcbcc05d9e74934ba68dee5f04da151dfbf80f78a22769`。122文件源码清单与冻结身份绑定，ZIP内为18个生产文件。
- 122文件清单 SHA256 `3b221b986823eebbdb1118acfcb189a24a3328a51b576694494d265afc64cdc0`；新6例协议 SHA256 `0627aea507d94b537049c9d0c2d17e76ce284ce027321cfa8328d5bb6acc8524`。报告提交与受测源码提交分开，未重新打包。
- 计分规范固定为 `7bc1d5c71cb189385cf474c8902b77709927ba47`；agent.md SHA256 `ca3c0d4b5d8dc08116b02a88068a1adde101c0239e611e88861ccd393e4ea403`。后续动态文案不混入本批。
- 精确ZIP自身Smoke提交 `20261023T020409Z-1847613e`，模型访问、Agent执行、独立最终验收三阶段均通过；原回执保留，不是8例修复成绩，也未确认最终参赛版本。
- Smoke关联回执 SHA256 `c5d51fce1fba0db170902f28440ccdd0886f8984c412d76714366b83127fc3b0`；服务端展示的ZIP哈希前缀匹配，未重下载远端完整ZIP。此轮未重新上传或启动Smoke。
- 模型为 DeepSeek Responses 通道 `deepseek-flash`。每Case每外轮Agent总限1200秒，最多3外轮；最多30工具轮，单次输出上限16000 token，Agent内完整构建0次，交付后独立验收。
- 实际接口 `https://api.deepseek.com/responses`，启动归档中的官方模型说明为DeepSeek-V4.1-Flash-1017；reasoning=none、stream=false，temperature/top_p未显式设置。各次启动前核对模型、费率与预算，配置没有中途更换；缺少seed和不可变权重指纹，不能仅凭同一模型ID排除服务端变化。
- 单Agent、单独立构建角色并发；独立构建2CPU/8GB、pids2048、固定镜像/依赖锁、禁网。角色间可跨Case交叠，耗时求和不是实验墙钟。
- 本地practical-v29并非官网等价环境：WSL/Docker仿真、隔离chroot、借用模板及部分依赖处理、工具链与官方资源和计时边界存在已披露差异。运行时架构和每Case目标包架构分别核验，不将ARM64运行容器等同于全部目标包架构；旧实验只能有限对照。
- Agent1200秒与独立构建的3600秒本地诊断保护、14400秒后端有效契约分开；XSIMD触发独立构建诊断保护，不是Agent超时或官网超时。

## 逐Case必要条件与原始状态

`succeeded`只表示本地声明环境的必要策略、完整正常构建与必需产物有证据；额外ABI/硬件/压力诊断单列。六项必要条件的逐条映射及完整SHA保留在私有证据表。

| Case / 最新轮 | 原Runner状态 | 最新独立构建 | local新状态 | 必要依据或缺口 | extra / 未覆盖 | 官网 |
| --- | --- | --- | --- | --- | --- | --- |
| CYS R2 | succeeded | success | succeeded | 同版旧记录复用；bare/pari原doctest与example执行，6个DEB/DDEB及man/HTML/PDF已核 | 完整安装态autopkgtest、GDB、长期信号及历史ABI未覆盖 | unknown |
| EEG R1 | succeeded | success | succeeded | 原五测试+example共6通过，5个包及后端/头文件保留 | 硬件设备、完整历史ABI额外未知；Agent约36.47秒不是阻塞理由 | unknown |
| SEQ R1 | quality_pending | success | succeeded | 7项CTest通过；127头文件、库/SONAME及安装symbols与3350动态定义一致；额外放宽的1个Bpp方法和2个STL析构实际仍导出 | 多余optional弱化记录保留；完整历史ABI/旧消费者未覆盖，不自动扣分 | unknown |
| CORE R2 | quality_failed | success | invalid_patch | 19项CTest通过、DSC合法，但symbols声明4134/ELF定义4132；两公共符号缺失，抬minver掩盖原检查 | 不声称已复现历史消费者损坏；当前输出/策略缺陷已足够拒绝 | unknown |
| GNOME R2 | delivery_failed | 未验收 | environment_blocked | R2恢复DOT；合法空auto-patch规范化被宿主append-only检查误拒，最新轮无正式交付/完整验收 | R1关闭DOT策略失败另列；原环境缺dot也保留，不能互相抵销 | unknown |
| PYML R1 | quality_pending | success | succeeded | 36原测试通过、8原依赖禁用，无新增skip；runtime/dev、cma/cmxs/META及amd64 stub已核 | FILE*/dup流所有权具体静态疑点未实测；不宣称无泄漏，不因缺新增FD/压力探针扣分 | unknown |
| Lib2Geom R1 | delivered | build_failed | failed | 103编译/链接步骤完成；CTest 23/24，ArcIntersection仍在原断言得到0而需2；原测试未删 | 实际可行动测试失败；未做额外几何/分支probe | unknown |
| XSIMD R1 | delivered | environment_error | environment_blocked | 3600秒诊断保护在test_xsimd链接阶段中断；343cases/8814assertions及必需DEB未完成 | 93头文件/67测试/安装接口源未改；SVE因果/宏/硬件扩展未知，不判修复成败 | unknown |

CORE的invalid_patch是修复/输出策略违规，不是hunk或DSC非法；构建success仍保留。GNOME R1主动关闭DOT导致全局图形层次能力缺口，与R2恢复配置后被宿主误拒是不同事件；原缺dot事实不构成自动质量通过，R1成功构建也不能替代R2。

XSIMD真实编译命令同时出现 `-march=armv8-a`、`-mcpu=native`、`-mtune=native` 与 `-flto=auto`。`[100%] Linking`不代表完整成功；后续编译警告不是功能失败证明。完整捕获至guard不等于正常配方完成，artifact目录为空，未执行正常产物验收。root已采纳环境阻塞；原 `delivered/environment_error` 和 `native_next_round=None` 保留，不运行R2。

## 固定集合与候选身份

以下cand均取最新合法交付的roundtrip inventory SHA前12位；GNOME R2仅列工作树/未接纳DSC，不能作为合法包补位。PYML与Lib2Geom的模型树和源包往返树哈希因规范metadata不同，完整双哈希及附件列表见私有表。

| Case | 完整Case ID | cand（短SHA） | DSC（短SHA） |
| --- | --- | --- | --- |
| cys | `launchpad-focal-arm64-amd64-cysignals-efa90da21cf9` | `b6be6ab2b3d5` | `ea85eb8168d4` |
| eeg | `launchpad-noble-arm64-amd64-eegdev-d0b87ba3dd17` | `8c53194f3e4c` | `a269efde6a8b` |
| seq | `launchpad-jammy-arm64-amd64-libbpp-seq-3d3d20403502` | `0a739cbddaf4` | `daabfcd031b5` |
| core | `launchpad-jammy-arm64-amd64-libbpp-core-13069fd09280` | `e1bf3ad8607c` | `949b16e662d6` |
| gnome | `launchpad-focal-arm64-amd64-libgnomecanvasmm2-6-4f638ef38203` | `64b3f7f87a08（工作树，未接纳）` | `3183770c0658（留存，未接纳）` |
| pyml | `launchpad-jammy-arm64-amd64-pyml-d615cc69fb95` | `2c443f6d710e` | `fd8b51d00850` |
| lib2geom | `launchpad-mantic-amd64-arm64-lib2geom-a9e4a4a637b3` | `5121ba693a03` | `744403f41dd1` |
| xsimd | `launchpad-resolute-amd64-arm64-xsimd-d8f9ebb3c889` | `19dd5a4fa94f` | `fc0c93b351f2` |

私有完整身份索引：`analysis/scoring-stage-20261023T081438Z/scoring-stage.json`（SHA256 `7f6ac0b261670ca6d80e25a224dc40ace4a66fbdabbb06a96274b83f75dda988`）；XSIMD终态与裁决以 `analysis/root-xsimd-scoring-decision-20261023T0815Z.json`、`diagnostics/xsimd-r1-terminal-guard-20261023T080849Z/diagnosis.json` 补充。原始模型通信、用户路径、授权文件及大包不进入Git。

## 轮次、耗时与费用

时间来自最终阶段表绑定的逐轮终态记录；XSIMD独立验收3608.307233秒。累计包括失败轮和诊断保护终态，不只计最后一轮，不等于并发墙钟。GNOME R2未执行独立验收。

| Case | 已用轮 / 最新轮 | Agent累计秒 | 独立验收累计秒 | 归属记账元 |
| --- | ---: | ---: | ---: | ---: |
| cys | 2 / R2 | 70.461 | 1283.836 | 0.28433572 |
| eeg | 1 / R1 | 36.468 | 528.765 | 0.04442932 |
| seq | 1 / R1 | 50.581 | 589.471 | 0.58969560 |
| core | 2 / R2 | 188.527 | 1166.906 | 2.91713424 |
| gnome | 2 / R2 | 56.771 | 812.182 | 0.46853352 |
| pyml | 1 / R1 | 31.863 | 507.604 | 0.14597056 |
| lib2geom | 1 / R1 | 56.803 | 1908.147 | 0.26002216 |
| xsimd | 1 / R1 | 56.007 | 3608.307 | 0.33693992 |
| 合计 | 11次Agent执行 | 547.481 | 10405.218 | 5.04706104 |

旧2例复用3次Agent执行/57请求；新6例8次执行/174请求；合计11次/231请求。独立验收10次终态：6次构建成功、3次真实构建/测试失败、1次本地诊断保护阻塞。按轮计数不能替代按Case的4/8；成功Case最多计一次。

- 共享上限200元，5350条记录：已记83.75356980元，历史unknown保留38.901192元，可用77.34523820元；原5176条前缀保留，新unknown为0。
- 新6例4.71829600元按冻结峰价2/0.04/8元每百万token的保守上界记账，非Provider实际invoice；旧2例保留原谷价记账0.32876504元，已经在共享前缀内，不重定价、不重复扣除。
- 归属本固定8例累计5.04706104元，不是另从可用余额再扣一次。机器资源费、Provider实际账单和本版Case官网费用unknown；计分复用既有记账，收尾只读核对账本身份，未改写账本。

## 旧三轮对照：只作有限比较

旧固定三轮为Agent 0.1.9，源码 `9c7b0acb49f89536557e461ce4317cb869180d5a`、ZIP `e61937fd89047ce8e76b11c8c153350ff9b299ffe33fc89ff16c6eaccfc54019`。以下复用旧归档，不重跑或追写旧账。旧官网耗时包含环境准备，只有已知小计；旧R3本地补充采用另一镜像及2CPU/4g，当前为2CPU/8g，本地反馈与官网反馈也不同。不能从这些差异计算单因素提升或总体官网成功率。

| Case | 旧轮数 / Agent累计秒 / 个人费用元 | 旧验收的最后归档证据 | 42b当前对应结果 |
| --- | --- | --- | --- |
| cys | 2 / 91.051 / 0.20185228 | 官网R1失败、R2 passed；两次官网构建5318秒 | R1失败、R2本地成功；本版官网unknown |
| eeg | 2 / 57.937 / 0.09522440 | 官网R1失败、R2 passed；两次官网构建5327秒 | R1本地成功；不能直接归因于提醒 |
| seq | 1 / 118.032 / 0.35148068 | 输出上限导致交付失败，未构建 | 合法局部交付、原测试/当前符号与产物通过；真实截断恢复没有触发 |
| core | 1 / 127.210 / 0.35901212 | 输出上限导致交付失败，未构建 | 合法交付已恢复，但R2公共符号契约失败，不计修复成功 |
| gnome | 1 / 30.900 / 0.04282704 | 官网passed、文档图质量待审；官网构建3780秒 | R1关图策略失败；R2宿主误拒，不能以旧passed补位 |
| pyml | 2 / 183.233 / 0.54725488 | R1官网Filename测试SEGV，已知构建1115秒；R2截断未交付 | R1本地36测试通过；环境差异与所有权疑点保留 |
| lib2geom | 3 / 297.993 / 1.40604420 | 官网R1/R2失败，已知小计1170秒；R3本地1375.007秒、22/24测试通过 | R1本地23/24通过仍失败，未用满3轮，不据此称进步 |
| xsimd | 3 / 419.037 / 3.08312096 | 官网R1/R2失败，已知小计3120.990秒；R3本地3836.819秒、337/343通过 | R1被本地诊断窗阻塞，尚无可比完整测试结果 |

旧8例共15轮、Agent1325.394秒、个人记账6.08681656元。旧R3本地秒数为含镜像/环境准备、编译、链接和测试的 `total_local_seconds`，不是纯编译用时。旧官网R3最后观察为2026-10-22T07:44:06Z，当前线上状态未fresh核对；旧本地终态不覆盖官网待返回状态。完整逐轮候选/日志/来源及缺失值在私人 `diagnostics/old-control-fixed8-readonly.json`，SHA256 `a6350e7470890a64841df9796ad28a0259f2232e976261cdfe2312fa9ebb6862`。

直接前一版本f86的两例对照另见[原定向报告](closing-reminder-evaluation.md)：eeg 17.413秒变36.468秒是单次效率变差，但限定成功能力保留、远低于时限，不作为阻止扩展的理由。收尾提醒的成功因果仍未证实，不再反复付费证明单项提示。

## 机制覆盖：历史、离线与本轮实际分开

下表来自11次episode的既有脱敏审计，不读取隐藏reasoning，不把模拟fixture当真实触发。

| 机制 | historical：历史出现过 | offline：既有免费验证 | current actual：本轮真实触发 |
| --- | --- | --- | --- |
| 16k截断/恢复 | 旧冻结SEQ/CORE双截断导致交付失败 | controller/recovery模拟Provider测试 | 0次，不能称已覆盖成功 |
| 坏hunk拒绝/自纠 | 旧CORE hunk声明/实际行数不符 | PatchFormat/反馈/往返fixture | 0条自纠链；GNOME身份误拒不是此分支 |
| 重复失败候选停止 | 旧CYS重复候选后停止 | 重复/unknown门禁fixture | 0次，不能把“未重复”当拦截成功 |
| 工具异常/hash反馈 | 历史背景单列，不补造专门样本 | invalid JSON/stale hash等 | CYS R1 FileNotFound反馈后继续；CORE R1 stale拒绝后新hash成功，仅机械分支 |
| Agent1200截止 | 未核到同机制真实历史截止 | 假clock/短超时fixture | 0次；XSIMD构建guard不是Agent截止 |
| 局部编辑 | 历史补测不替代本版 | hash/非目标字节等fixture | 34尝试/33 changed，1 stale拒绝；不等于算法/ABI正确 |
| 一次收尾提醒 | 旧轮数耗尽是设计动机 | Agent套件含12个提醒方法 | 5次新增；另13次history携带，不是18次提醒，也未证明提高修复率 |
| source identity | 缺同类空auto-patch删除结论 | 既有往返；反向规范化专项欠缺 | GNOME R2真实触发失败，finish后误拒，无后续Provider自纠 |

既有免费回执分别为：Agent **190/190通过**；host **151项，149通过/2既有skip**；wrapper **54/54通过**。不重复相加或称本次重新执行。XSIMD的本地3600秒独立构建诊断保护真实触发，返回环境阻塞且目标容器已退出；这只覆盖该诊断返回链，不能算Agent1200秒截止覆盖或修复成功。

归档helper另有 **5/5临时目录fixture通过**，不是Agent/host/wrapper新增机制覆盖，该fixture结果本身不证明真实归档；真实封存证据见下节。

本轮工具调用329、整文件编辑3次、真实工具异常2次、Agent内完整构建0次。以上缺少截断、坏hunk自纠、重复候选和Agent截止真实触发，不能宣称机制全覆盖；覆盖缺口本身不授权追加付费Case。

## 范围、比较与后续

- CYS/EEG沿同42b/ZIP/输入/模型/验证协议复用，保留原收费来源，未重跑。其余16例没有新RUN或Agent；集外新Agent/完整构建0。
- esbuild/sedlex仅有限免费环境元数据检查：354/238依赖材料路径存在，选定5个DEB指纹/成员、Go wasm shim字符串及cmxa魔数/版本；没有完整依赖兼容性、实际Docker/chroot QEMU版本或Case构建通过结论。历史环境失败只是背景，不能冒充当前根因。
- pyfftw慢构建、LongCat仅待办；没有新增模型、构建、官网任务或最终版本确认。本稿未改变任何原始评估配置、候选、Runner、质量状态或账本。
- 旧冻结官网/旧三轮及不同环境成绩仅有限比较；旧passed/queued、旧22/24、旧资源或墙钟均不能填补本版缺项。旧官网最后归档观察不等于当前状态，当前同版同候选官网均unknown。
- 保持GNOME及受auto-patch契约影响的续轮hold；Lib2Geom真实失败虽可行动，当前也受host续轮边界约束，不强补“3轮耗尽”。24例扩展继续暂停。SEQ/PYML已满足新必要口径，不因额外ABI未知盲目R2，也不因EEG单轮约36秒阻塞。
- 最小host修复仅为后续方案：只允许无剩余上游差异时移除旧生成patch尾项，保持原patch顺序/字节与所有非metadata身份；先做append/remove正例及删除/重排原patch、内容/模式/链接变化反例。尚未实施到冻结42b，不热改当前Runner，不重导出补分。
- 当前不建议直接补齐24例或追加新代表Case：先另行处理已确认的宿主交付约束与XSIMD慢链接验证条件，再决定是否复用既有合法候选补验、恢复原失败Case剩余轮次。截断、坏hunk自纠、重复候选、Agent截止的真实覆盖缺口继续登记，优先免费回放；不为凑覆盖而启动付费样本，也不把缺少额外ABI验证作为暂停理由。

## 私有证据与封存

私有完整表按以下原件核对，公开Git仅保留本文的摘要与必要身份，不提交原始wire、授权数据、大ZIP、DEB或本机绝对路径：

- `analysis/scoring-stage-20261023T081438Z/scoring-stage.json`：原逐Case/逐轮身份、费用、耗时与已审7bc映射。
- `analysis/scoring-review-seq-v1.json`、`analysis/scoring-review-core-gnome-pyml-v1.json`、`analysis/scoring-review-adopted-lib2geom-v1.json`：六必要条件独立复核，原状态保留。
- `analysis/root-xsimd-scoring-decision-20261023T0815Z.json`：root采纳XSIMD环境阻塞；对应诊断SHA256 `ce7020ec3610f653e3ee37d4cfe248c2bd1c689bb96e702b7ef17366aa07f5e6`。
- `analysis/free-coverage-consolidated-11episodes.json`：historical/offline/current actual三栏、真实计数、引用SHA；`preparation/private-archive-mount-fixtures.json`：归档helper5项独立回执。
- 最终计分JSON SHA256 `7f6ac0b261670ca6d80e25a224dc40ace4a66fbdabbb06a96274b83f75dda988`，输入/控制快照 `c7c7ca8c6dcc26f344d357bc9a1263e8da2fe11b9ba14dcbca3083b224cc1fb6`，284项引用在收集前后稳定；该快照保留其当时状态，不因后续报告提交覆盖。
- `global-evidence-index-v2-20261023T0838Z.private.json`：D盘现有513个普通证据文件哈希及2个只登记、不跟随的解包链接，SHA256 `1932010be1c91c9e684ebeeb8b9f89fe759908022c6f6273400ed8aa9aaf3cc0`。全局analysis/diagnostics不冒充已装入native轮次tar；首稿遇链接读取失败的记录保留，未影响候选或Agent成绩。
- 报告独立审查回执 `65d2fbd2fec8137ea2fa889c9a456f6c0b8aadd74e43329514b01368550284b2`，旧对照表核对回执 `d847612053e43f272e1c9690b97876ab697e65474eaeefd7faceae3190fe093f`，没有未解决的实质问题；旧R3计时范围已补清。

新增6例的8个实际轮次已分别封存到私人 `private-native-archives/fixed8-v1`，共24,946个成员、2,050,447,360字节。每项普通文件流哈希、成员类型/模式/链接目标、源前后完整身份均核验通过，6份原始book未变；完成索引 `complete.private.json` SHA256 `20ef81eab94c6540f7bf4c41e3443b6f16085d9f53b85aab5301d8542530e376`。CYS/EEG三轮既有私人归档只核对引用，不重包。全局普通证据513项的最终复核回执 SHA256 `f0a13eafc6f1cb420334ed6c4194bd7febe8a12f9a811248b0bdc00eb65e836b`；原账本哈希仍一致。

报告提交只改变文档，受测42b、18个生产文件、原ZIP和配置均不变；该文档提交不能代替新Agent版本或最终参赛版本确认。
