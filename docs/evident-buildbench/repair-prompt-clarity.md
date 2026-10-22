# EvidenT 局部编辑＋提示词澄清离线实验

日期：2026-10-22。分支：`feature/evident-repair-prompt-clarity`。
对照基线：`472d50e627bbad0d41fb5ef29adab138776720c9`，
分支 `feature/evident-safe-partial-edit` 保留，未修改其工作树或远端。
本分支从该提交继续，不能替代已安排的局部编辑版。

## 隔离与范围

已读取工作区 AGENTS.md、局部编辑报告、免费验证回执和外部开发进度。
局部编辑工作树干净，提交与回执一致。原三轮工作树存在未提交文件，保持原样。
原生工作树工具因当前聊天目录不是 Git 仓库失败，改用 Git 创建独立工作树。
在新工作树从 main 执行 `pull --ff-only origin main`，最新 main 仍是
`26b5725e8e04652ce8f78d9ce29bfcf862f29b82`，不包含 EvidenT。
随后从指定局部编辑提交建立本分支，保留全部已提交基线，不导入旧实验新工作。

生产文件仅修改 `agents/evident-buildbench/src/prompt.txt` 和
`agents/evident-buildbench/src/controller.py` 的提示词字符串。
没有修改循环、停滞、finish 条件、工具权限、局部替换或截断恢复。
controller AST 去掉字符串值后与基线一致；文件工具、Provider、预算、入口逐字节一致。
16000 输出、30 工具轮、1200 秒、外部轮数、费率与共享 200 元规则不变。
Agent 版本元数据仍为 0.1.10，以分支和提交区分此实验变体；没有生成新 ZIP。
没有修改旧实验或自动化。已有 heartbeat 保持暂停，绑定提交仍是原局部编辑版。

## 提示词前后差异及原因

### 1. 候选实施与成功验证分开

原开头：

> make minimal complete artifact edits, then consume fresh external build feedback before the next attempt.

新开头：

> implement minimal complete candidate edits supported by the failure log and source, and report validation status honestly.

避免把运行中取得构建反馈当作实施候选的前提。
交付后验收模式的实际系统提示词现在明确：

> Acceptance happens after delivery: the platform builds and validates the candidate after this Agent exits.
> Implement a minimal candidate when the failure log and source support a causal fix; the lack of a running build interface alone is not a reason to leave it unapplied.
> Until actual acceptance, report the candidate as unverified and do not claim success.

原无修改结束句是 `When no causal fix can be found, finish with the unresolved cause.`
现在是：

> When evidence is insufficient to support a causal fix, you may finish without editing; name the specific missing evidence.

这允许诚实的无编辑结束，没有新增必须编辑才能 finish 的条件。

原 controller 仅替换同步构建段的首句，仍残留
`Failed candidates and new full log references are retained for the next attempt.`
本次将精确替换范围扩大到完整模式段，清除交付后模式中的同步承诺。
同步反馈模式保留原流程，并准确说明只有配置的 builder 可用时才构建，否则 unverified。
候选完成句的原替换锚点保持不变。没有增加条件提醒或控制阶段。

### 2. 保留功能包括原有输出与安装内容

原说明：

> Preserve existing functionality, tests, assertions, components, binary package inventory and supported architectures.

新说明补充 `library functionality`、`documentation graphics`、`installed contents`，并明确：

> retaining HTML alone does not preserve class or inheritance diagrams.
> Prioritize the build-stopping causal chain without disabling features merely to clear other warnings or errors; passing after disabling a feature does not justify that change.

HTML 还存在不能证明原文档图形完整；关闭后构建通过也不能证明关闭合理。
保留测试、断言、组件、二进制包、架构及原有 symbols/ABI 说明。
同时允许受任务和 patch_policy 支持的构建配置修复，保留 manifest/config/dependency 冻结约束；
不要求修改权限外的环境依赖。生产提示词没有新增具体 Case、历史补丁或特定文档工具策略。

## 免费验证

证据目录：`D:/竞赛/build-bench/测试结果/evident-repair-prompt-clarity-20261022/`。

| 验证 | 实际数量 | 结果 |
| --- | --- | --- |
| 修改前 Agent 全套 | 141 tests | 141 通过，0 失败，0 跳过 |
| 新增定向测试 | 3 methods，7 个模拟子场景 | 最终通过，0 失败，0 跳过；包含在最终全套内 |
| 修改后 Agent 全套 | 144 tests | 144 通过，0 失败，0 跳过 |
| 完整系统提示词实际序列化捕获 | 4 个协议／模式组合 | 4 通过；独立脚本记录，不计入单元测试数量 |

新增测试使用真实 Controller、文件工具和 Provider，只替换外部传输。
捕获 Responses `input` 及 Hosted Chat `messages` 中的完整 system，
分别覆盖 after_delivery 与 synchronous_feedback。
同一模式两个协议发送的 system SHA 相同：

- after_delivery：4181 字节，`37b0aef8f535563dd97a63cebcf4c461c7563fc207502943b018afadc724ecab`。
- synchronous_feedback：4276 字节，`6f3eb824ad2f86103b5d341e7d17b7f657fd8d27fa0c81e4f26be52b6de952ff`。

完整 system 与实际序列化请求保存在 `prompt-capture/`，并检查模式残留及新增说明接入。
模拟路径包括正常整文件编辑、局部编辑、check 后继续编辑、合法 finish、
以及明确缺失证据时不修改。交付后模式均无运行中构建，结果保持 unverified。
脚本给定调用仅证明流程兼容，不断言模型必须编辑、必须选择某种补丁或会解决真实问题。
现有全套继续覆盖同步候选反馈、局部保护、截断恢复、轮数及停滞行为。

失败记录保留：首次新增测试有 3 个子场景失败，其中 2 个复现提示词残留，
另 1 个是同步测试只提供一次响应却保留多次尝试的夹具错误。
将该提示词接入夹具限制为一次尝试后，修改生产提示词之前仍有 2 个预期失败；
修改后通过。分别见 `prompt-wire-before.log`、
`prompt-wire-before-corrected-fixture.log`、`prompt-wire-after.log`。
全套日志为 `agent-baseline.log`、`agent-tests.log`；范围核验为 `scope-check.json`。
宿主没有改动，本轮没有重跑宿主或实际包构建，不复用旧测试数字冒称新结果。

独立审查未发现重要问题。审查者核对生产差异、测试、144 项日志和四份完整实际请求，
确认模式说明、功能保留边界及离线结论一致；没有把阅读日志说成重新执行测试。

复现单元回归（Linux Python，从本分支 `agents/evident-buildbench` 运行）：

```sh
python3 -m unittest discover -s tests -v
```

## 未完成与后续

本轮真实模型、官网上传、Smoke、付费测试均为 0，未触碰共享账本。
未运行 bb check 或 bb ready，不称 ready，不确认最终参赛版本。
离线结果仅证明提示词接入和流程兼容，不能证明真实修复率提高，也不能保证无退步。
后续真实评估需另行安排，保留局部编辑版与本提示词变体做同条件独立对照；
如上传本变体的新 ZIP，必须取得该确切 ZIP 自身的 Smoke 资格。
只普通 push 本分支，不合并、不替换稳定基线或已安排受测提交。

## 2026-10-22 独立评估准备与通道诊断

用户后续授权评估，不改变上述离线提示词实验的结论。原提示词版
`9e2839c15292fae950a61be788944142632daa33` 保留为独立身份，包含
`472d50e627bbad0d41fb5ef29adab138776720c9` 的安全局部编辑及有界截断恢复。
宿主原来只接受官网反馈；本地三轮反馈需要独立来源、候选及日志绑定。
必要的来源适配会改变 Agent 包，须另立提交、重新打包并取得新 ZIP 自身 Smoke。
不修改修复策略、提示词、循环、工具权限及 16000/30/1200 限制。

旧对照的 38 个 Agent 轮次均已退出，34 次模型正常完成、4 次模型错误；
有效交付 32 次、交付失败 6 次。38 份归档身份核验通过。
旧最后三例本地终态均失败：raa 的 symbols、lib2geom 的两项 CTest、
xsimd 的六项 doctest。官网第三轮仍只保留最后一次排队观察，不能将本地结果
合称完整官网成绩。新目录封存索引保留全部原始引用，不修改旧记录。

新五例固定为 seq、core、libgnomecanvasmm、cysignals、eegdev。
后两例有旧本地有效修复及旧第二轮官网通过证据；新 Agent 只接收原始输入与失败日志。
旧成功样本的 practical-v29 环境有 2CPU/8GB 及 3600 秒外层守卫；
旧末三例的补充验收另用 2CPU/4GB、容器 14400 秒。环境和反馈来源分别记录，
不能将普通容器或不同守卫说成同环境。新独立构建不占 Agent 已结束的 1200 秒。
完整 24 例只在 DeepSeek 空闲价格窗口启动，各例最多三轮，先通过五例门禁。

LongCat 仅完成免费历史诊断，尚未适配或启动新调用。所选历史目录共 381 次 HTTP
尝试、11 次真实 429；实验内部最高 HTTP 并发均为 1，外部共享 Key 使用情况未知。
历史错误正文未保存，不能仅凭 429 判定 RPM、TPM 或配额根因。所有实际请求均是
LongCat-2.0 的 Responses 接口，urllib 客户端最多两次重试，无 SDK 或宿主额外重试。
当前固定等待 1、2 秒，不读取服务端等待提示，且缺少安全错误正文诊断。

最小提议仅为共享 Key 冷却、脱敏诊断及接管原有退避，遵从实际服务端等待，
仍受 1200 秒和原累计 200 元账本约束；不新增重试层，不释放未知预留。
拟议 API 小预检为 32K/128K/256K 真实上下文各两次工具往返，共六个逻辑请求。
按未命中缓存及每次最多 512 输出，基准费用约为折扣 1.69 元、原价 4.22 元；
含最多两次重试建议开销上限 6/15 元，发送前还须按实际序列化字节重算保守预留。
这不覆盖 16000 长输出、正式 Agent 源包交付或修复率，后者须单列实测。
通道故障保留在整体分母，首次成功、重试后成功、429 比例和等待耗时分别统计。
价格依据 [LongCat 官方价格](https://longcat.chat/platform/docs/zh/pricing/long-cat-2.0)，
限时价格以实际结算为准；本提议不授权付费预检，不替换 DeepSeek 主实验。

本阶段精确新包、免费回归、Smoke 与付费评估状态以独立评估目录的后续冻结和回执为准，
不复用旧 ZIP 资格，不确认最终参赛版本。已暂停的自动化及其绑定提交保持不变。

### 本地反馈适配的免费验证

Agent 全套执行 149 项，全部通过，0 失败、0 跳过。宿主全套执行 139 项，
137 通过、0 失败、2 跳过；跳过项是需显式设置 `EVIDENT_TEST_CACHE_IMAGE` 的可选
Docker 缓存构建测试。宿主定向 59 项包含于全套，不重复计入总数。
独立审查另外执行 7 项针对性回归，未调用真实模型或构建真实 Case。

宿主首次运行保留了 15 个错误事件和 2 个跳过。错误均来自 WSL Git 无法读取 Windows
创建的 `D:` 格式工作树指针。随后使用仓库外、只针对这个确切路径的 Git 测试启动器
重跑全套通过；没有修改 `.git` 文件、宿主生产代码或其他工作树来适应测试。

适配将本地构建、独立质量复现及官网反馈分别标记，验证精确候选、DSC、日志、
构建 launch/原始 feedback 及 bridge 的全部底层回执。质量失败实际进入下一轮 Provider
序列化请求，保留前轮 build success，不伪装为编译错误。同候选明确质量失败不能被
无关通过结果覆盖；待审质量、环境故障及未知超时不自动消耗下一轮。
`pricing_valid_from_utc` 在 Agent 启动 claim 前拒绝尚未开始的谷值窗口，原结束边界仍
覆盖完整 1200 秒及守卫余量；旧配置不含新字段时保持原行为。

范围核验确认 8 个受保护生产文件与 `9e2839c` 字节相同，包括提示词、Provider、
局部编辑、预算、截止时间和入口。Controller AST 仅 `__init__` 改变，循环、finish
与工具执行未变；CaseContext 只增加可选本地质量证据的路径和身份校验。
这些离线结论仅证明接入、归属及流程兼容，不是实际修复效果。

官方 Starter Kit 0.1.0-rc.4 的 `bb check`、`bb package` 实际退出码均为 0。
提交包含 18 个生产文件、78944 字节，ZIP 为 31255 字节，SHA256：
`1c5a2e72d9c1326fab5cb57d5ddba196ff512c593c0e12981abf1b66adb1c815`。
生产源码清单 SHA256：`f199fc2acc89886af3e6087b1e8c2a992eeeed46957211dc8f434e7f70b6e1a7`。
ZIP 条目与 staged 及当前生产文件逐字节相符；凭据、`.env` 和禁止文件扫描无发现。
未运行 `bb ready`，不称 ready。新包尚无自身 Hosted Smoke 资格，不能启动个人模型评估。
当前浏览器能枚举标签，但提交页面读取超时；没有尝试上传、点击 Smoke 或确认最终版本。
