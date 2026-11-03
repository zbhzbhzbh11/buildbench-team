# generic 0.5.9 开发基线

本分支仅准备开发起点，未实施证据控制器改进。

- 开发分支：`feature/generic-evidence-controller`。
- 父提交：最新 `main` 的 `e469b0af5824bae00fd5e4df6122f251182ae639`（2026-11-03 远端核对）。
- 完整原始仓库基线分支：`baseline/generic-0.5.9-20261103`。
- 基线提交：`37c306b11f87071e0bafb63a1b6ec446865cbdb9`。
- 基线标记：`generic-0.5.9-baseline-20261103`。
- 基线来自 `b18d5a2634ee6c07fefea9a10da7042fee25986c`，包含冻结前已有的 `hosted_delivery.py` 竞赛边界提示。

开发分支仅以冻结基线的 `agent/` 替换 main 的 Agent 目录，保留 main 的其余基础设施；本说明是另一个新增文件。114个Agent文件与冻结清单逐字节一致。不要将本分支整仓树视为原 generic 仓库树；完整原树保存在上述基线分支。

## 冻结身份

- 源码快照 ZIP SHA256：`0115c94163970836aecfc247d1752035360ae5819803ff711fe6dae1d7e8af59`。
- Agent ZIP SHA256：`14063ef0e4742cda0ce7eac83f03ebb65171f8e8bb290008094a3cda4826feee`。
- 冻结清单 SHA256：`40d03fe2f82dfd37154dc2f17c27a21a961a25cb3a7a330adc940cbf9b38d749`。
- 版本及入口仍为 0.5.9、`python -m src.main`。

## 验证与范围

本次验证文件清单、Git树内容及SHA256，不运行模型或Case构建，不新增Smoke或宣称bb ready通过。GitHub源码归档ZIP由GitHub生成，其字节哈希不应与上述本地确定性ZIP直接比较。

固定35例由独立对话使用冻结产物测试。本分支不修改其配置、输入、日志、账本或结果；后续开发也不得覆盖其冻结目录。最新Runner工作分支没有合并到此分支，不能把main中的Runner当作已准备好的35例运行器。
