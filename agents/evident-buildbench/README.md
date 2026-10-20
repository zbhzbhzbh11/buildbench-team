# EvidenT Build-Bench 0.1.8

面向 Debian/Ubuntu 源码包的三架构构建修复 Agent，支持 x86_64/amd64、AArch64/arm64、riscv64 之间的六个迁移方向。本分支基于历史案例接入版 0.1.7（提交 `ddf17188081a8e2662c0e6c15cdfcaa3f6eb2596`），完善修改前检索、历史展开、采用追踪和预算收尾。旧分支和知识库原始字节保留。本分支不包含另一工作区尚未提交的 0.1.6 运行时改动。

使用 Python 3.11+ 标准库，无新增第三方依赖。入口为 `python -m src.main`，从 `BB_WORKSPACE/input` 读取案例与日志，修改 `BB_WORKSPACE/work/repo`，向 `BB_WORKSPACE/output` 写入结果、证据和工具调用轨迹。未设置 `BB_WORKSPACE` 时使用 `/workspace`。

## 架构知识库

三个原始 CSV 随 `src/knowledge_data/` 一起发布，保留 `title,content` 两列和原始字节：

| 架构 | 文件 | 完整记录数 | 默认参与检索 |
|---|---|---:|---:|
| RISC-V | risc_v_knowledge_base.csv | 790 | 781 |
| ARM64 | arm64_knowledge_base.csv | 1531 | 1531 |
| x86_64 | x86_64_knowledge_base.csv | 687 | 687 |

`manifest.json` 固定库版本、文件 SHA-256、记录数和本地案例正文哈希。默认排除 RISC-V 库中的九条本地修复案例；原始 CSV 保留完整内容。`EVIDENT_KNOWLEDGE_LOCAL_CASES=on` 可启用这些案例。启用前应审核测试源码、包身份和补丁是否重叠，并在实验报告中记录范围。该开关与下面的历史案例库开关独立。

`EVIDENT_KNOWLEDGE=off` 关闭架构检索，用于受控对比。默认开启。库属于只读的 Agent 资源，不放入待修复源码包，也不依赖宿主机绝对路径或在线下载。

`arch_knowledge_search_tool(query)` 使用实际报错、API 符号、头文件和编译参数检索当前案例的目标库与源库。无需强制分类，也不搜索第三种无关架构。英文符号和中文短语均可检索；泛化报错和未知关键词允许无命中。默认最多返回三条，优先为目标侧保留两条、源侧保留一条，再用合格候选补足，正文按相关段落截取，每条不超过 2000 字符。分数只是各库内部的词法排序分数，不是概率或语义正确性保证。

命中结果携带源/目标角色、库哈希、完整正文哈希、稳定条目标识和来源链接。`attribution_scope=entry` 表示链接来自该条正文；`library` 表示只有库级来源线索，不能声称已追溯到对应规范段落。RISC-V 早期条目多数没有逐条 URL，使用库级来源注明这一限制。扩充资料的版本和来源快照信息见 `sources.json`，版权与许可见 `ATTRIBUTION.txt` 和 `licenses/`；不同来源保留各自许可。

长条目可使用 `arch_knowledge_read_tool(record_id,start)` 分段读取，`start` 是从零开始的字符偏移，每段最多 4000 字符，`next_start` 指向下一段。读取受当前案例架构、库版本和本地案例开关约束。

返回状态区分 `matched`、`no_match`、`partial`、`unavailable`、`disabled`。文件缺失、哈希不符或清单损坏会留下错误证据，控制器可继续根据源码和日志诊断；不会静默改用另一个版本。相同查询结果稳定，避免重复查询伪装成新进展。新构建反馈到来时清空当前引用，同时保留历史检索轨迹。知识文本始终作为参考，当前源码和实际构建反馈优先。

## 历史构建案例库

`src/history_data/build_history_enriched.jsonl` 是此前复核导出的完整快照，包含 208 条来源已确认的记录：28 条软件包构建、180 条 OBS 构建平台问题。其中 12 条标记为精选；这是同一库的子集，不算另一份独立证据。原始 JSONL 字节保留，SHA-256 为 `c02f0ed39db4ad9e4938a122ef982f08ece9a3b8c63411d25dbf413ac66b6eec`，由相邻清单固定。

`history_case_tool(query_log)` 默认启用。按实际诊断文本做离线词法 TF-IDF 检索，最多返回三条相似案例，不要求先分类。返回案例标识、库哈希、来源记录哈希、软件包/平台范围、诊断摘录、适用条件、方法、效果反馈出处和缺失材料。架构资料写入 `knowledge`，历史案例写入独立的 `historical_knowledge`；实际每轮源码修改/构建历史仍使用原 `history` 字段。

`methods` 只收录具有历史有效反馈状态、原始确认标记和出处证据的方法；尚未验证、仅 PR 合并或维护者有限声明的内容放入 `candidate_methods`。每类最多展示一条方法，并保留总数，方法证据优先展示效果反馈；日志、方法、证据和适用条件均有长度限制。`current_repair_verified` 固定为 false，历史方法不会改变当前构建状态。OBS 平台配置的处理方法可能超出可编辑软件包的范围，不得盲目转换为 Debian 源码补丁。

默认从只读案例元数据以及初始 `debian/control`、`changelog` 获取原包身份，并在控制器创建时冻结；之后修改包名、删除配方不会移除原包排除。案例元数据中的顶层 `source_url`、`upstream_url`、`patch_ids` 也加入初始排除范围。只有已知的精确身份可自动排除，别名和未记录的同源关系需要补充清单。

可通过 `EVIDENT_HISTORY_EXCLUSIONS_PATH` 指定 JSON 排除清单：

```json
{"packages": ["example-source"], "source_urls": ["https://github.com/example/project/issues/1"], "patch_ids": ["https://github.com/example/project/pull/2", "sha256:完整摘要"]}
```

包名忽略大小写，来源 URL 忽略评论锚点；补丁 URL 支持 `.patch`/`.diff` 对齐和短 Git 提交摘要对齐。普通 SHA-256 支持带 `sha256:` 前缀和裸 64 位摘要；`evidence-quote-sha256:` 引用摘要保留独立命名空间。排除清单损坏会返回 `unavailable`，不会静默丢弃过滤条件。

`EVIDENT_HISTORY_MODE=off` 关闭历史检索；默认值为 `enriched`。此实现不读取旧 CSV，也未新增独立精选工具；其他模式明确报不可用。`EVIDENT_HISTORY_METHODS=hide` 隐藏两个方法组、根因和缺失材料，但保留相同诊断索引供受控对比。诊断摘录会去掉已识别的 `To fix it`、`Prefer:`、解决方案等显式方法段落；这不保证所有自然语言建议都能分离，正式对照仍需审查实际返回资料。

检索状态区分正常命中、无命中、关闭及数据/配置不可用。真实调用、查询词、候选哈希、日志路径、排除范围和结果写入 `trajectory.json`。新构建反馈到来时清空当前架构/历史引用，旧调用轨迹保留；同一查询输出稳定，避免通过重复调用伪造新进展。库是随 Agent 分发的只读资源，不进入待修复源码包，无网络下载和新增第三方依赖。

`truncated` 和 `truncated_fields` 明确列出日志、证据、替代方法、适用条件等被省略的字段。`history_case_read_tool(record_id, start, library_sha256)` 可按每页最多 4000 字符展开完整的策略过滤后 JSON，使用 `next_start` 继续；只拼接 `content_sha256` 相同的页面。展开入口保留方法隐藏、原包/来源/补丁排除、库哈希及偏移检查，只允许读取已送入模型上下文的历史引用。展开不改变历史方法的效果分类，也不把历史反馈变成当前成功证据。

## 修改前检索与采用追踪

控制器在每轮模型请求开始前，依据最新失败日志的原始行号摘录及可读的包名、版本，自动查询源/目标架构库与历史库。普通语言 API、测试、依赖和打包错误同样参与检索。首个请求的 `knowledge_preflight` 包含查询词、日志路径/哈希、候选哈希和真实结果；轨迹中标记 `origin=controller_preflight`。无需模型先决定调用工具。新构建反馈会清空当前引用资格，并依据新日志重新检索；旧修改记录与引用快照保留。

在检索结果实际送入一次已完成模型请求之前，修改工具拒绝写入。`no_match`、`disabled`、`unavailable` 或 `budget_closed` 都有明确记录，可继续依据源码/日志修复；它们不伪装成已查询命中。日志不可用时明确标记，不退回旧错误冒充当前错误。相关元数据不可读时仍可查询有效日志。

`modify_file_tool` 新增必填 `knowledge_ids`（字符串数组）与 `knowledge_reason`。采用的 ID 必须在当前构建反馈周期内已送达模型；同一响应中先查询再直接采用尚未读到的结果会被拒绝。没有适用知识时传空数组，并解释源码/日志依据。真实修改回执将采用理由、引用库版本/哈希/来源、查库时候选、修改前后文件哈希、候选树哈希及实际 diff 一起写入 `trajectory.json` 和 `evidence-state.json` 的修改历史。这是模型声明的采用关系，可审计到具体修改，不是独立验证的因果收益。

## 模型与构建

模型连接沿用既有适配器：默认读取 `DEEPSEEK_API_KEY`，使用 DeepSeek Responses；`EVIDENT_PROVIDER=longcat` 时读取 `LONGCAT_API_KEY`，使用固定 LongCat-2.0 Responses 配置。模型调用必须符合目标运行环境的授权和协议。密钥不进入代码、知识库或提交包。

保留单一修复循环、完整文件编辑与哈希保护。大幅删减、空文件替换会被拒绝，模型收到错误后应重新读取完整文件。构建结果与候选源码哈希绑定，知识命中不会改变构建状态。

竞赛模式不启动 Docker，也不执行完整构建；缺少外部验证时结果保持 `unverified`。开发模式通过宿主回调进行构建并返回新日志。只允许宿主验证和导出源码；宿主不负责诊断或写补丁。三架构镜像与独立案例验收说明见仓库 `docs/evident-buildbench/riscv-directions.md`。

模型预算沿用既有持久化账本，默认上限 30 元；`EVIDENT_LEDGER` 可指定跨进程共享账本。每次传输前预留预算，用量未知时保留预留额。输出截断最多重新生成一次完整响应，未完成的工具参数不会执行。预算是保守估算，不是供应商账单。

控制器依据同一请求序列化和计价公式估算下一次预留额。当余额不高于 `max(0.5 元, 两次预计请求预留额)` 时，关闭可选知识搜索和展开，记录 `budget_closed` 原因，同时保留源码读取、受保护修改、验证和结束工具；模型响应结算后也复查阈值，旧响应不能绕过关闭状态。该预留只减少检索及上下文开销，不保证所有余额都足以发送下一请求。

若下一次请求已无法预留预算，控制器保存候选、修改历史和轨迹，返回 `model_status=budget_exhausted` 及控制器生成的 `closure`。开发模式下对尚未验证的已修改候选尝试一次可用的外部验证，仍受原构建次数上限约束；竞赛模式保留 `unverified`。收尾不会伪造模型 `finish`，也不会声称修复成功。

## 验证

在本 Agent 目录运行：

```sh
python -B -m unittest discover -s tests -q
```

在仓库根目录运行打包后流程验收，输出目录必须不存在：

```sh
python -B scripts/validate_knowledge.py --output /absolute/new-output-directory
```

该脚本使用真实 `stage_agent` 复制 Agent、打 ZIP 并解包，在六个独立进程中执行包内 `main()`。只有外部模型传输被替换为明确标注的确定性测试模型；架构 CSV 与历史 JSONL 检索、模型请求序列化、展开、受保护文件编辑和调用轨迹均走正式实现。每个方向必须在首个模型请求中收到控制器自动查询的两类引用，再将历史案例分页拼回完整 JSON（包括原先被截断的 2285 字符证据），并将知识 ID 关联到真实修改 diff，最后合法结束。另有三个独立进程验证低余额完成修改/结束、修改后预算耗尽保留候选、初始预算为零无需模型调用即可收尾。`verification.json`、各方向 `trajectory.json`、`model-observed-history-pages.json` 和请求记录用于复核。

这项验收证明打包后的修复流程确实查询并传递了架构知识与历史案例。它没有调用真实模型、没有编译真实软件包，也不代表接入后的修复率提高。效果评估需另行在冻结案例、模型、环境和预算下对比开关知识库的结果。未运行官方 `bb ready`。

上游为 zcyyc/EvidenT，基于提交 `5eb128f95159edd91aa86ec0c02c7828f03b70ac`；程序 MIT 许可见 `src/LICENSE`。知识资料分别适用其来源许可。
