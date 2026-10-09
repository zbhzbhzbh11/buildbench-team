# FullFile + EvidenT 正式 Agent 交付与验证

正式入口已改为 0.4.1，已打包，未 ready。本轮三种具体配置的合成接口均通过；六次真实尝试都没有修改，新增已验证修复为 0。没有足够证据说明修复率提高。

开发基点 `26b5725e8e04652ce8f78d9ce29bfcf862f29b82`。分支为 [feature/fullfile-evident-success-first](https://github.com/zbhzbhzbh11/buildbench-team/tree/feature/fullfile-evident-success-first)。Agent 的最终受测/打包代码为 `c9f38acb07f74cd74495b3d0a1d8c64dc037ac04`，Agent 树哈希 `a0760ca7583e2f5fa1c7b859f0006ce30124e4746de3965deb5669183002e482`。后续宿主反馈适配和文档提交不改变包内代码。

## 实际实现与来源

正式包只依赖 Python 3.11 标准库。入口 `src.main` 调用一个控制器；Provider 接收工具注册表，所有请求统一预留/结算。源码读取有版本与覆盖区间，编辑支持唯一局部替换、完整读取后的全文替换、新文本文件和多文件恢复。诊断引用日志行与当前源码哈希，轻量检索可关闭，候选和环境分别绑定摘要。未构建的候选保持 unverified。

```mermaid
flowchart TB
  I[初始日志与源码] --> M[main v0.1]
  M --> C[controller 单循环]
  C <--> P[显式单 Provider]
  C <--> B[Ledger 与 CaseBudget]
  C --> D[版本化诊断与日志窗口]
  C --> R[按条件检索 包内原创知识]
  C --> S[读取与源码事务]
  S --> K[候选哈希 静态策略检查]
  K --> C
  C --> O[最终树 completed]
  O --> V[独立宿主 重放 源包 目标产物检查]
  V --> F[BuildFeedback 转换]
  F -.开发模式合同接口.-> C
  H[官方运行中构建反馈 未启用]
```

正式工具没有 shell、Docker 或 Validator。开发反馈接口不启动构建；本轮模型只看数据集初始失败日志，退出后才审计，没有真实反馈再修复循环。RPM/RISC-V 目前提供元数据、检索和反馈合同，实际后端只实现 Debian。

| 模块 | 来源与处理 |
| --- | --- |
| providers/capabilities | 选择性改写 FullFile `57e04d7` 的协议解析/native 历史，新增外部工具注册与凭据响应拒绝 |
| budget/controller/runtime_config | 独立集成；持久额度，有限纠错，运行内单调计时；重启回拨拒绝 |
| source_tools/candidate/policy_guard | 独立版本化编辑/恢复；保留原型适用保护，参考 EvidenT 局部编辑思路 |
| diagnosis/environment_profile/retrieval/feedback | 参考 EvidenT 证据与检索机制；本轮未复制 MCP 服务或隐含付费分析工具 |
| knowledge/entries.json | 6 条原创 MIT 通用知识，附公开资料链接、条件、版本与风险；未搬运 781 条 CSV/历史答案 |
| tools/formal_case_validation.py | FullFile `57e04d7` 宿主构建脚本/profile 的选择性改写；完整依赖检查、重放/源包/产物审计和统一反馈适配 |
| regression/*.json | 从固定 FullFile 提交恢复的 200/24 清单元数据；没有运行整套回归 |

详细来源、许可与固定提交见 [来源清单](fullfile-evident-sources.md) 和包内 `src/THIRD_PARTY_NOTICES.md`。参考树、数据集与历史结果未合并/覆盖。

## 离线工程验证

| 范围 | 执行 | 通过 | 跳过 | 失败 |
| --- | ---: | ---: | ---: | ---: |
| Agent，Windows Python 3.11.7 | 171 | 167 | 4 | 0 |
| Agent，Linux 官方 Python 3.11.9 镜像 | 171 | 170 | 1 | 0 |
| 宿主工具，Windows | 22 | 21 | 1 | 0 |
| 宿主工具，WSL Python 3.12.3 | 22 | 22 | 0 | 0 |

Windows 跳过不能等同于通过：包括不具备权限的符号链接行为和 POSIX 模式/执行位行为；Linux 已执行这些项目。Linux 跳过 Windows junction；Windows 已执行。宿主 Windows 跳过实际 Linux shell fixture；Linux 使用隔离命令替身执行，没有暗中完整构建。

覆盖 native ID、严格 JSON、非法/截断响应、有限恢复，持久预算重启/未知用量、运行内时钟调整、版本分页/过期拒绝、创建/模式/中断回滚、缓存失效/重复读取、RAG 条件/关闭、开发反馈绑定/正式拒绝，以及独立包的 v0.1 完成记录。重要修复经过 RED→GREEN，独立审查已复核。静态绕过识别仍是启发式检查，不是语义正确证明。

## 冻结与公平性

原始运行目录：`D:/竞赛/build-bench/测试结果/fullfile-evident-success-first-20261009T190000/`。脱敏摘要为 [summary.json](fullfile-evident-evidence-20261009/summary.json)，原始数据哈希索引为 [index.json](fullfile-evident-evidence-20261009/index.json)。

- 合成冒烟：`99531d3`，0.4.0，三模型同代码。
- Luna 两例：`1063c8f`，0.4.0；第一例触发 WSL 墙钟回拨保护，第二例因下一请求 Token 预留不足，均不追加重试。
- DeepSeek/LongCat 两例和最终检查：`c9f38ac`，0.4.1，已修复运行内计时。

因此六条不能当作同版本公平模型比较。旧记录保留原终止标签，没有冒充 0.4.1 的测试。真实尝试每例 600 秒/80000 Token、每请求最多 16000 输出、60 秒超时、最多 12 HTTP。正式默认输出为 4096，本轮真实 Case 采用上限 16000。

预留输入使用 UTF-8 字节数加余量作为保守 Token 上界。即使累计已知用量尚未达到 80000，下一请求最坏预留不足也会停止。5 条真实尝试因此提前结束；关键历史固定保留也增加请求成本。这暴露了当前配置/上下文效率限制，未追加模型重跑来填满成功样本。

## 三模型接口冒烟

首轮具体配置：Luna 是第三方 NovaCode `https://ai.novacode.top/v1` 的 `gpt-5.6-luna` Responses/native；DeepSeek 是 `https://api.deepseek.com` 的 `deepseek-flash` Responses/native；二者 reasoning.effort=none。LongCat 是 `https://api.longcat.chat/openai/v1` 的 `LongCat-2.0` Chat Completions/严格 JSON，thinking.type=disabled。没有替换模型、协议、域名或借用其他 key。

| 配置 | HTTP | 输入 Token | 输出 Token | 秒 | 估算元 | 结果 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| Luna / NovaCode | 3 | 4046 | 172 | 69.54 | 0.009812 | read/edit/finish 和磁盘检查通过 |
| DeepSeek | 4 | 8342 | 393 | 4.504 | 0.019828 | read/edit/finish 和磁盘检查通过 |
| LongCat | 3 | 5728 | 189 | 7.876 | 0.012968 | read/edit/finish 和磁盘检查通过 |

DeepSeek 第一响应同时带正文，严格 native 解析拒绝并进行一次有限纠正，4 次尝试全部计入账本。其余接口冒烟各 3 次。3/3 只证明这些配置的小文件接口往返，不是修复率。

## 两个真实 Case

C1：`launchpad-focal-arm64-amd64-cysignals-efa90da21cf9`，aarch64→x86_64，Ubuntu 20.04。C2：`launchpad-mantic-amd64-arm64-python-reportlab-719ab3a7184a`，x86_64→aarch64，Ubuntu 23.10 ARM 容器。

数据集 SHA-256 `94372a28dbd81ece8f5007b83ec4b4ff1b0590de43a528be4461ae7f2bbd675d`；固定两例源输入 aggregate、candidate/environment/config/code SHA 均在摘要中。可信 ZIP 与固定清单交叉核验后提取；未知源架构不由目标推导。

| 模型 | Case | 代码 | HTTP | 已知 Token | 秒 | 估算元 | 终止 | 净修改 |
| --- | --- | --- | ---: | ---: | ---: | ---: | --- | --- |
| Luna / NovaCode | C1 | 1063c8f | 2 | 26453 | 31.109 | 0.053282 | 墙钟回拨保护 | 空 |
| Luna / NovaCode | C2 | 1063c8f | 2 | 22245 | 67.407 | 0.046522 | 下一请求 Token 保守预留不足 | 空 |
| DeepSeek | C1 | c9f38ac | 3 | 35246 | 3.656 | 0.071824 | 下一请求 Token 保守预留不足 | 空 |
| DeepSeek | C2 | c9f38ac | 4 | 35791 | 5.18 | 0.073718 | 下一请求 Token 保守预留不足 | 空 |
| LongCat | C1 | c9f38ac | 3 | 36518 | 8.5 | 0.073504 | 下一请求 Token 保守预留不足 | 空 |
| LongCat | C2 | c9f38ac | 4 | 45673 | 21.41 | 0.092042 | 下一请求 Token 保守预留不足 | 空 |

C1 原树完整构建退出 2，在 help2man 生成手册时失败。C2 原树完整构建退出 0；默认 Docker 镜像查询读到多平台索引而误判，旧 invalid_artifacts 记录保留。使用支持的 `docker image inspect --platform linux/arm64` 复核相同已有构建，确认 ARM 工具链、4 个预期包的 Changes/SHA/版本/架构，重新审计通过，没有重建。C2 数据集原失败未复现，该通过不能归因于 Agent。

六个候选均与原树相同。逐一完成完整 Git 干净重放、模式/字节比对、源包重打包再提取，6/6 通过。比对 candidate、环境 profile、验证配置和实际构建环境摘要后引用本次原树证据；没有启动六次重复构建。零补丁不满足比赛修复要求，全部 repair_verified=false，不能算六次修复成功。实际完整构建只有两次原树和一次官方 Hello，持久计量 3/9，并发 1。

本次 28/90 HTTP：Luna 7、DeepSeek 11、LongCat 10，均小于单模型 30。已知输入 218969、输出 1827 Token；未知用量 0。合计估算人民币 **0.453500 元**，不是供应商账单。Luna 2/10、DeepSeek 2/8、LongCat 2/8 元/百万输入/输出，缓存折扣不计。NovaCode受控环境文件没有当前费率；2/10是本轮显式预算估值，不能称为已独立核验的当前供应商价格。账本中rechecked标签核对的是配置，费用不能代替真实账单。依据为受控 NovaCode 保守估价、[DeepSeek 价格](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/) 与 [LongCat 价格](https://longcat.ai/platform/docs/zh/pricing/longcat-2.0)，冻结配置/来源见 manifest。没有模型辅助调用或新的付费重跑。

## 官方检查与提交包

实际 rc.3 `bb --help` 已读取。最终 `bb check` 通过，0.4.1、37 文件、323052 字节。`bb ready` 退出 5，Hello 0/1：正式 Agent 正常 completed，但 rc.3 本地 Runner 使用 `--network none`，不传入 `BB_AGENT_PROVIDER`/允许网络标志/模型凭据；入口记录配置不可用，Canonical patch 阶段因没有允许的文本修改失败。没有改 Runner、题目、模板或注入演示答案。

独立 `bb package` 成功：37 文件，98197 字节。ZIP 内容与冻结 Agent 全文件逐项 SHA 匹配，包含知识/配置样例/许可，不含凭据、宿主工具、baseline、原始运行或缓存。首次直接输出仓库外路径在 managed 容器中权限失败；随后用受支持的 Starter Kit dist 路径打包，再复制到原始结果目录，两个命令记录均保留。

- ZIP：`D:/竞赛/build-bench/测试结果/fullfile-evident-success-first-20261009T190000/formal-fullfile-evident-0.4.1.zip`
- SHA-256：`9bd2b909ee7f747c16b6cbc5cced800a4cf7554e99f0a5e7fea25243e5eb673f`
- 状态：**可打包，未 ready**。没有 Hosted Smoke Test、官方上传或新排名结果。

## 五种能力验收

| 能力 | 工程实现与离线证明 | 本轮真实证据 | 尚未证明 |
| --- | --- | --- | --- |
| 诊断 | 日志错误链、源码版本引用、结构化假设；完整工具轨迹测试 | 六次初始日志分析/取证记录 | 已确认真实根因或成功修复 |
| 编排 | 单控制器、注册工具、条件检索、失败回执、统一开发反馈合同；正式禁止构建 | 三种模型往返、有限格式纠正、预算终止 | 真实多轮反馈修复、官方运行中反馈 |
| 泛化 | 三架构别名/未知源、Debian/RPM 元数据和知识条件测试，无包名答案表 | 两个迁移方向的输入/原树验证 | RISC-V 实际构建、六方向、200 例/留出集修复率 |
| 效率 | 哈希缓存、局部编辑、上下文选择、软停滞、持久费用与 Token 预留 | 28 次/0.453500 元、未知用量 0 | 成功率不退化、RAG 消融或成本改善；本轮预算提前停止需优化 |
| 可信 | 事务恢复、版本/策略、候选绑定、重放、源包/包产物校验 | 六树重放和源包通过；原树 ARM 四包复核 | 合法非空补丁的真实通过、官方 ready；静态策略不是语义证明 |

## 未完成与下一步

优先解决官方允许的模型配置/联网注入方式；当前本地 Runner 限制不能用改官方脚本绕过。下一轮先优化保守预留与关键历史的体积，并降低不必要的输出预留；用新的冻结版本、相同配置和预算进行小样本对照。本轮不自动重跑、扩到 24/200、加入其他模型或创建官方任务。

实际 RPM/RISC-V、真实开发反馈循环和完整回归仍未验证。新的宿主反馈转换只做离线合同验证，不把它描述为本轮模型已使用。实际密钥精确匹配审查扫描2584份文件，三种密钥各0命中；结果见同目录credential-audit.json。完整来源索引在同目录证据摘要中；私有加载器、DPAPI 和认证缓存不进入 Git。
