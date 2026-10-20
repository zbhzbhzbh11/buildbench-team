# EvidenT Build-Bench 0.1.5

面向 Debian/Ubuntu 源码包的三架构构建修复 Agent，支持 x86_64/amd64、AArch64/arm64、riscv64 之间的六个迁移方向。基于三架构版本 0.1.4 的提交 `879476fafbc448c83157c179f03db3b3148e3aa7`，新增本地架构知识检索。

使用 Python 3.11+ 标准库，无新增第三方依赖。入口为 `python -m src.main`，从 `BB_WORKSPACE/input` 读取案例与日志，修改 `BB_WORKSPACE/work/repo`，向 `BB_WORKSPACE/output` 写入结果、证据和工具调用轨迹。未设置 `BB_WORKSPACE` 时使用 `/workspace`。

## 架构知识库

三个原始 CSV 随 `src/knowledge_data/` 一起发布，保留 `title,content` 两列和原始字节：

| 架构 | 文件 | 完整记录数 | 默认参与检索 |
|---|---|---:|---:|
| RISC-V | risc_v_knowledge_base.csv | 790 | 781 |
| ARM64 | arm64_knowledge_base.csv | 1531 | 1531 |
| x86_64 | x86_64_knowledge_base.csv | 687 | 687 |

`manifest.json` 固定库版本、文件 SHA-256、记录数和本地案例正文哈希。默认排除 RISC-V 库中的九条本地修复案例；原始 CSV 保留完整内容。`EVIDENT_KNOWLEDGE_LOCAL_CASES=on` 可启用这些案例。启用前应审核测试源码、包身份和补丁是否重叠，并在实验报告中记录范围。该开关与历史案例库开关独立；历史案例检索仍未启用。

`EVIDENT_KNOWLEDGE=off` 关闭架构检索，用于受控对比。默认开启。库属于只读的 Agent 资源，不放入待修复源码包，也不依赖宿主机绝对路径或在线下载。

`arch_knowledge_search_tool(query)` 使用实际报错、API 符号、头文件和编译参数检索当前案例的目标库与源库。无需强制分类，也不搜索第三种无关架构。英文符号和中文短语均可检索；泛化报错和未知关键词允许无命中。默认最多返回三条，优先为目标侧保留两条、源侧保留一条，再用合格候选补足，正文按相关段落截取，每条不超过 2000 字符。分数只是各库内部的词法排序分数，不是概率或语义正确性保证。

命中结果携带源/目标角色、库哈希、完整正文哈希、稳定条目标识和来源链接。`attribution_scope=entry` 表示链接来自该条正文；`library` 表示只有库级来源线索，不能声称已追溯到对应规范段落。RISC-V 早期条目多数没有逐条 URL，使用库级来源注明这一限制。扩充资料的版本和来源快照信息见 `sources.json`，版权与许可见 `ATTRIBUTION.txt` 和 `licenses/`；不同来源保留各自许可。

长条目可使用 `arch_knowledge_read_tool(record_id,start)` 分段读取，`start` 是从零开始的字符偏移，每段最多 4000 字符，`next_start` 指向下一段。读取受当前案例架构、库版本和本地案例开关约束。

返回状态区分 `matched`、`no_match`、`partial`、`unavailable`、`disabled`。文件缺失、哈希不符或清单损坏会留下错误证据，控制器可继续根据源码和日志诊断；不会静默改用另一个版本。相同查询结果稳定，避免重复查询伪装成新进展。新构建反馈到来时清空当前引用，同时保留历史检索轨迹。知识文本始终作为参考，当前源码和实际构建反馈优先。

## 模型与构建

模型连接沿用既有适配器：默认读取 `DEEPSEEK_API_KEY`，使用 DeepSeek Responses；`EVIDENT_PROVIDER=longcat` 时读取 `LONGCAT_API_KEY`，使用固定 LongCat-2.0 Responses 配置。模型调用必须符合目标运行环境的授权和协议。密钥不进入代码、知识库或提交包。

保留单一修复循环、完整文件编辑与哈希保护。大幅删减、空文件替换会被拒绝，模型收到错误后应重新读取完整文件。构建结果与候选源码哈希绑定，知识命中不会改变构建状态。

竞赛模式不启动 Docker，也不执行完整构建；缺少外部验证时结果保持 `unverified`。开发模式通过宿主回调进行构建并返回新日志。只允许宿主验证和导出源码；宿主不负责诊断或写补丁。三架构镜像与独立案例验收说明见仓库 `docs/evident-buildbench/riscv-directions.md`。

模型预算沿用既有持久化账本，默认上限 30 元；`EVIDENT_LEDGER` 可指定跨进程共享账本。每次传输前预留预算，用量未知时保留预留额。输出截断最多重新生成一次完整响应，未完成的工具参数不会执行。预算是保守估算，不是供应商账单。

## 验证

在本 Agent 目录运行：

```sh
python -B -m unittest discover -s tests -q
```

在仓库根目录运行打包后流程验收，输出目录必须不存在：

```sh
python -B scripts/validate_knowledge.py --output /absolute/new-output-directory
```

该脚本使用真实 `stage_agent` 复制 Agent、打 ZIP 并解包，在六个独立进程中执行包内 `main()`。只有外部模型传输被替换为明确标注的确定性测试模型；CSV 检索、模型请求序列化、全文扩展、受保护文件编辑和调用轨迹均走正式实现。`verification.json`、各方向 `trajectory.json`、模型收到的引用和请求记录用于复核。

这项验收证明打包后的修复流程确实查询并传递了对应知识库。它没有调用真实模型、没有编译真实软件包，也不代表接入后的修复率提高。效果评估需另行在冻结案例、模型、环境和预算下对比开关知识库的结果。未运行官方 `bb ready`。

上游为 zcyyc/EvidenT，基于提交 `5eb128f95159edd91aa86ec0c02c7828f03b70ac`；程序 MIT 许可见 `src/LICENSE`。知识资料分别适用其来源许可。
