# 固定提示词路径调整只读核验

日期：2026-11-05。核验前后 HEAD 均为 `3a4fb62ef08ff7ae7489ffc39fd657746c70c618`。本报告对应该 HEAD 上的未提交工作树快照；没有把当前全部修改归为提示词搬迁。

本审计仅执行本地读取、Git diff、Python AST 和 SHA256 比较。没有导入或运行修复 Agent，没有模型、网络、Case 构建、官网操作、测试或打包。仅新增本文件及 `prompt-path-audit.json`，没有编辑生产文件或旧报告。

## 实际位置

实际目录是：

`D:/竞赛/build-bench/tmp/evidence-decision-selection/agent/src/prompt_templates/`

其中三个运行时文本为：

| 文件 | 旧位置（3a4fb62） | 当前调用位置 |
| --- | --- | --- |
| `repair_system.txt` | `agent/src/direct_controller.py` 的 SYSTEM 赋值及后续 SYSTEM 追加 | 同文件 `SYSTEM = load_prompt('repair_system.txt')`，当前第 43 行 |
| `hosted_delivery_system.txt` | `agent/src/hosted_delivery.py` 的 SYSTEM | 同文件 `SYSTEM = load_prompt('hosted_delivery_system.txt')`，当前第 31 行 |
| `knowledge_guidance.txt` | `agent/src/direct_controller.py` 中启用知识检索时追加的固定说明 | 同文件 `prompt += load_prompt('knowledge_guidance.txt')`，当前第 447 行 |

加载器实际路径：

`D:/竞赛/build-bench/tmp/evidence-decision-selection/agent/src/prompt_loader.py`

加载器使用 `Path(__file__).resolve().parent / 'prompt_templates' / name`，不依赖进程工作目录。读取编码为 UTF-8，不裁剪返回内容、不替换变量。`text.strip()` 仅用于检查是否为空，不用于修改返回值。

`agent/prompts/` 当前不存在。这里没有 `agent/src/runner.py`。相关测试入口是 `tools/run_decision_selection_checks.py`，其本次 diff 只在 MODULES 列表加入 `test_prompt_externalization`，不是修改真实修复运行器。

原任务执行提示词仍存在于：

`D:/竞赛/build-bench/文档/证据管理改进执行提示词-基于1d135d8-20261105.md`

当前 SHA256 为 `0b0db3c1d65cd4a43f4afa41cd2821402f9046843f93e1597fac543d6def913e`。该仓库外文件没有可用于此次比较的 Git 基线，本报告只确认存在与当前指纹，没有推断其全部编辑或搬迁历史。它是开发执行说明，不是上述模型运行时 SYSTEM 的加载目标。

## 原文、字节和换行

独立从 `git show 3a4fb62:agent/src/direct_controller.py` 和 `hosted_delivery.py` 解析 AST，提取旧的实际字符串值。普通 SYSTEM 包含原来的追加字符串；知识说明使用旧代码中的合并字面量。然后直接与新文本文件原始 UTF-8 字节比较，没有只依赖其他任务生成的 golden 文件。

| 文件 | 字节数 | LF 数 | 开头 LF | 末尾 LF | 与旧运行时 UTF-8 字节 |
| --- | ---: | ---: | --- | --- | --- |
| `repair_system.txt` | 4302 | 8 | 无 | 无 | 完全相同 |
| `hosted_delivery_system.txt` | 3356 | 7 | 无 | 无 | 完全相同 |
| `knowledge_guidance.txt` | 591 | 1 | 有 | 无 | 完全相同 |

三个文件均无 UTF-8 BOM、无 CRLF、无单独 CR。新文件解码后的文本与旧字符串也完全相同。知识说明开头的换行得到保留，三个文件均没有额外追加末尾换行。

SHA256（旧运行时字符串的 UTF-8 和新文件原始字节相同）：

- `repair_system.txt`：`bf79f34daae083d501bb0bcea46f35f0629e5c477e27abb14db7cf3500a892cb`
- `hosted_delivery_system.txt`：`6ae22d0d082687a8b88e55a4b0d03ad24fa59d9ab72a93b6fe7e8baaaaa552da`
- `knowledge_guidance.txt`：`a365573e4f8d117e16962256627cc539ae8c02ac11ba7a17aa362e3fb3bb9afe`

## 逻辑比较与实际差异

将当前两个控制器中的三个 `load_prompt()` 调用替回已经逐字核验的常量，移除新增加载器 import，并把旧 SYSTEM 赋值与常量追加合并后，旧、新两个模块的完整 AST 分别相同。归一化没有删除其他分支、函数、工具或预算逻辑。

因此，在这三个资产存在且可读取的快照中，此次搬迁没有改变普通/hosted 模式选择、知识开关分支或模型收到的这三段固定指令。源码、日志、假设、预算、工具说明及其他动态规则仍由代码组装；仓库中并非所有提示文本都搬到了这个目录。该结论不覆盖工作树中同时存在的 V2 证据选择算法修改。

搬迁仍引入了具体的本地运行依赖，不能把所有故障行为说成完全不变：

- 普通与 hosted SYSTEM 在模块导入时读取，打包必须包含 `src/prompt_templates/`。
- 知识说明仍仅在启用知识检索的既有分支内读取；读取从代码常量改为本地文件 I/O。
- 缺少资产会产生 `FileNotFoundError`；空文件或全空白文件产生 `ValueError`。旧内联常量没有这些独立资产缺失情形。
- 加载器使用 `Path.read_text()` 的通用换行读取。当前资产只有 LF，所以本次没有内容差异；未来对文件进行有意修改时，不能沿用本次逐字相同结论。

## 核验范围与交接

本次三个字节比较和两个完整模块 AST 比较全部通过。核验期间相关生产源文件的 SHA256 没有变化，HEAD 没有变化。机器明细保存当前 loader、控制器、README、离线检查入口和三个文本的指纹，以便其他任务提交后确认快照身份。

已有的 `test_prompt_externalization.py`、16 组合 golden 文件和 `docs/evidence-decision-selection/prompt-extraction.md` 均只读查看，没有重跑。它们此前的测试或打包声明不作为本审计新产生的验证结果。

新文档和 handoff 应引用 `agent/src/prompt_templates/` 的实际路径，并分别记录这次固定文本搬迁与 V2 选择器改动。无需因此扩大算法、模型、预算、轮次或官网验证范围。

明细：`docs/evidence-decision-selection-v2/prompt-path-audit.json`。
