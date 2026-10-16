# 无模型环境对齐

本目录代码起点为 main `26b5725`。仅移植 `45700af` 的 `source.py`、`validator.py` 及直接测试。Agent 和历史 runner 没有移植、启动或修改。宽松 Docker/APT Builder 保持原样，只供探索。

在 WSL 的本仓库根目录执行（这里的路径对应本机）：

```bash
W=/mnt/d/竞赛/build-bench
RUN="$W/测试结果/evident-environment-alignment-新的UTC时间"
python3 -m tools.evident_eval.environment_alignment inventory --catalog "$W/数据集/buildbench-environment.json" --selection "$W/文档/待测清单.json" --run "$RUN"
python3 -m tools.evident_eval.environment_alignment audit --catalog "$W/数据集/buildbench-environment.json" --selection "$W/文档/待测清单.json" --run "$RUN" --case-id 精确ID
python3 -m tools.evident_eval.environment_alignment report --catalog "$W/数据集/buildbench-environment.json" --selection "$W/文档/待测清单.json" --run "$RUN"
python3 -m unittest discover -s tools/evident_eval/tests -v
```

`inventory` 固定原始 JSON 字节，输出30例映射、24合同和6例未覆盖记录。重复写相同证据文件会失败；重试失败的盘点应使用新RUN。`audit` 不给 observation 时所有实际环境保持未知。运行 `build` 需要明确提供最终DSC、来源和执行锁；接口以 `--help` 为准。

合同身份算法 `sorted-json-utf8-compact-v1`：键排序、UTF-8、不转义非ASCII字符、紧凑分隔符、拒绝NaN。绝对缓存路径、时间及原始catalog SHA不进入合同SHA；原始文件和官方条目另有SHA。上游 environment_set_sha256 原样保留，不声明重算验证。runtime工具版本、当前Case工具链和原始失败日志工具链分别保留。精确Debian版本包含epoch。

依赖元数据相同但字节未核验仍为 unverified。架构名称别名不是模拟器支持。RISC-V没有官方合同。locked-local也不代表官网等价；后端、runtime、CPU/内存/仿真/网络及超时范围差异必须保留。没有验收证据不能启动新模型测试。
