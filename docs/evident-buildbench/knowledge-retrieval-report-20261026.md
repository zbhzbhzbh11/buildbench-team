# EvidenT 知识库最小接入与历史去重验收报告（2026-10-26）

离线接入已验证，Smoke 未执行。此分支是独立实验包，不替换正式冻结 0.1.12，不证明真实修复率提高。真实 Agent 模型请求、Case 构建、官网上传均为 0。

## 已完成

从最新 main `26b5725e8e04652ce8f78d9ce29bfcf862f29b82` 建立独立工作树与分支 `feature/evident-knowledge-retrieval`。主目录两份历史未跟踪报告、其他工作树和在途任务保留。main 没有 EvidenT，故第一阶段只迁入冻结 `42b3326893e0652e641293b78d571880548af097` 的 18 个生产成员及其 README/测试，没有迁入 Runner、VM、统计工具或历史报告。逐文件身份见 `knowledge-baseline.json`。

本包生产源码提交 `c50d4ab79e542bd9eb2eaaf39b29ccb8a43022e2`，Agent 版本 0.1.13。后续验收文档/测试提交与实际远端 SHA 见仓库外 `publication.json`。

三份 CSV 实读 3008 条：arm64 1531、x86_64 687、RISC-V 790。启用 2997，排除 11：9 条历史 Case 修复、2 条引用具体上游补丁的示例。没有空标题、空正文、替换字符或重复正文。逐条记录号是 CSV 记录编号，不是物理行号。输入 SHA、版本、排除依据和上下文抽查哈希见 `knowledge-data-audit.json`；完整本地逐条审计在 `normalized/audit.json`。重复生成 records/manifest/audit 字节一致，生成文件只读。

资料 859 条许可未知，2138 条有声明但本轮未核实许可条款及原始归属文件。全部数据仅留本地，不随代码 push，ZIP 也不自动公开。事实没有重新联网核实；抽查由本轮助手阅读完成，不是外部人工专家逐条复核。不能把自动标记筛查当成穷尽性污染审计。

`arch_knowledge_search_tool(query)` 真实调用进程内检索，首次按需加载并校验资料与内容哈希。技术词、中文二元词、标题和明确故障关键词参与确定排序；目标架构加权，源架构和第三架构仍可参与。无相关词返回空结果。最多三条，含元数据共 6000 字符；适用条件、版本、来源和证据限制不被静默裁剪，正文标为摘录；元数据放不下时可见省略。缺库、损坏返回 `unavailable` 与原因，不改变修复控制器。

工具结果进入模型下一请求，并按 ID 去重进入累计 12000 字符的知识槽。编辑源码保留技术参考，适用性标为待复核。资料不修改反馈槽，不伪造当前构建成功。生命周期仅限一次 Agent 进程；外部下一轮可重新查询。没有向量库、Embedding、在线搜索或额外模型。计时在轨迹诊断中记录，重复查询不会因计时变化绕过停滞规则。

检索实例（来源由原资料提取，本轮未联网确认；不能据此直接认定当前源码适用）：

| 查询及方向 | 实际命中 | 追溯来源 |
| --- | --- | --- |
| `arm_neon.h`（aarch64 → x86_64） | arm64 架构基础与规范: Arm C Language Extensions / <arm_neon.h> / 1 | `arm64_knowledge_base.csv` 记录 800；[资料内来源](https://arm-software.github.io/acle/main/acle.html#arm_neonh) |
| `栈对齐`（aarch64 → x86_64） | x86_64 架构基础与规范: 栈对齐与用户态 red zone | `x86_64_knowledge_base.csv` 记录 6；[资料内来源](https://gitlab.com/x86-psABIs/x86-64-ABI/-/raw/master/x86-64-ABI/low-level-sys-info.tex) |
| `unrecognized command-line option`（x86_64 → aarch64） | arm64 移植与修复指导: AArch64 编译参数与版本不匹配 | `arm64_knowledge_base.csv` 记录 13；[资料内来源](https://gcc.gnu.org/onlinedocs/gcc-15.2.0/gcc/AArch64-Function-Attributes.html) |
| `galactic_unicorn_absent_zz42` | 0 条，无架构兜底填充 | — |

首个实例是从源 AArch64 资料跨架构检索。完整本地响应、ID、来源及条件保存在 `retrieval-examples-performance-final.json`。额外 x86_64 → RISC-V 的 `immintrin.h` 也命中了源 x86 与 Arm 迁移参考，其适用条件仍需核对。

按侧对话追加授权，修复原 0.1.12 已有的外部历史重复注入：模型首条 user 的完整历史只在 `evidence.history` 出现一次；`external_round` 副本省略 `history`，保留 Case、轮次、来源、哈希和质量元数据。原始输入、保存历史和身份校验保留。去重独立于知识开关。没有修改修复策略、Provider、30 次请求、1200 秒、外部最多三轮、停滞/finish/恢复、成功判定、计分或编辑/ABI保护。

## 免费验收

最终 Agent Linux 全套 215 项通过，0 失败、0 错误、0 跳过；整理脚本 3 项通过。共 218 项，不重复累计红测、基线或子集。新增 Agent 方法共 25：检索/集成 22、外部历史 3。模拟 Provider 验证了真实工具调用、下一请求、知识槽、资料缺失降级、禁用、两个历史来源、空历史、输入不变和身份拒绝。独立审查的两处 P2（匹配词截丢、遗漏计数增长超预算）均先红后绿修复并独立复核，未遗留可执行问题。

原冻结 Linux 190/190。Windows 原冻结套件记录 37 个失败记录、8 个错误、3 个平台跳过，涉及 POSIX 权限、换行和信号；未掩盖为全通过。首轮新 Linux 的 /tmp 预算临时文件错误也在冻结版复现，未改预算代码。专用 home-cache 临时目录中的预算检查通过，随后仅有一条旧平台测试仍索引重复历史路径；该断言已迁到完整 evidence.history 并加强相等校验。下一轮挂载目录回归又出现 401/429 的 8 秒子进程超时及一次入口 DeadlineExpired，原测试和超时均保留。最终将源码、资料、测试逐文件 SHA256 相同的副本放在 D 盘承载的 Ubuntu VHD 原生文件系统，完整 215 项通过。首测及所有失败日志保留，不清理其他任务。

关闭检索的等价离线对照共有三个场景、18 个请求：普通候选、旧哈希拒绝，与冻结版请求/工具/结果/证据/候选相同；包含外部历史时，仅上述授权去重差异，其他行为一致。仅规范化初始日志绝对路径及已知 JSON 对象序列，不隐藏其他字段。采用合成源码和录制工具决策，是允许的等价离线检查，未冒称 wlrctl/uhub 真实归档回放或重新修复成功。

实库实际加载 2997 条。Windows Python 3.11.7 首次加载 844.901 ms；100 次热查询中位 22.392 ms，P95 26.876 ms，最大 35.265 ms。仅为本机实测，无性能保证。Linux 回归使用 Ubuntu Python 3.12.3；Windows 新行为测试也已通过。

本地最终 ZIP：`evident-knowledge-retrieval-0.1.13-local-final.zip`，2200600 字节、23 个成员。

SHA256：`394d9ebd024124c494776d4d1d5839131d553fbb3ab4cc11ce7e1662de430643`。

资料版本：`evident-csv-v1-868f7a3b5a736b7d`，默认启用，实际解包加载 2997 条。官方 rc.4 静态 checker 与打包模块在本机 Python 执行通过；干净解包后阻止全部 socket 构造，仍能从包内默认相对路径加载实库、完成模拟查询和下一请求/知识槽核验。不依赖开发数据路径，不含测试、API Key、.env、原始 CSV，也不含本轮识别并排除的答案类材料及具体历史补丁。

实际 `bb check` 包装命令退出 1：Docker Desktop Linux 管道不可用，没有启动或修复 Docker/VM。直接静态模块通过不能冒称容器检查通过。`bb ready` 包含本轮禁止的 Case 执行/构建，未运行，不能称 ready。新 ZIP 没有自身 Hosted Smoke，真实修复率开关对照未运行。

## 关闭、回退与交付

默认 `knowledge_enabled=true`。通过 `python -m src.main --run-config PATH` 传入 `{"knowledge_enabled":false}` 可关闭。关闭时不实例化、不加载、不注入资料，并恢复冻结提示词和工具描述；已授权的外部历史去重仍生效。配置回执与开关文件保存于本地。需要完整恢复旧行为时使用原冻结代码/ZIP，不通过知识开关假称新包等于旧包。

旧 ZIP SHA256 `bc95ed4118513c4415fcbcc05d9e74934ba68dee5f04da151dfbf80f78a22769` 已重新核验，原 CSV 哈希也再次一致。其他实验与任务未干预。代码、输入哈希、生成说明及本报告普通推送至本任务分支，不 force push、不合并 main、不上传数据或官网。公开 checkout 缺少本地资料，不能当完整知识包；本地 ZIP 包含完整启用资料。

后续如获另行授权，应先取得这个精确 ZIP 的自身 Smoke，再做同 Case、同模型、同环境的小样本知识开关对照。当前不启动付费测试、200 例或原实验续跑。机器回执 `验收回执.json` 及完整测试/包清单均在本报告同目录。
