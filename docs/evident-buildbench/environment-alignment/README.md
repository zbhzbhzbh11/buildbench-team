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

## 2026-10-16 材料核对

证据目录：`D:/竞赛/build-bench/测试结果/evident-environment-alignment-20261016T082529Z/`。官方[下载页](https://matrix.cstcloud.cn/build-bench/data-downloads.html)链接的[development-v1说明](https://matrix.cstcloud.cn/build-bench/releases/local-validation/development-v1/README.md)提供10例补充包。整包2,287,727,742字节，SHA256 `542145b03b79cdf6deb4fdf960acaa1e21a9d24fbf52a19b1cf3be6707981d94`。本次仅提取待测集合中libunwind/core、必要bootstrap，以及与其余待测Case精确SHA匹配的依赖。没有下载200例全环境。

缓存 `/home/han/buildbench-alignment-cache/sha256/<SHA256>` 按内容去重。各Case合同保持独立。首次盘点取得941种相关依赖字节，libunwind 283/283、libbpp-core 215/215齐全；其余22例仍缺精确依赖和官方配置，逐文件期望SHA在RUN的 `materials.json` / `missing-materials.md`。

补充包wrapper SHA与官方JSON一致：`d2f86f6ab79f07142ca78dd98c22d973db3d95dfd82fed8a0df34b63b5717fef`。runtime archive SHA为`c80bb624f42a96ab5682e6ed3e113013c3e1d36857f817288a5455808fba9cd0`；加载后的Docker image ID确实为官方effective image `sha256:593013328b8b8bfb1a399da4b1b0b68ad979fd289fe3373575cc578e06c9b641`，架构arm64。image ID、repo manifest digest、RootFS层及归档SHA分别记录。

libunwind三份配置原始SHA均匹配。core补充manifest有发布者明示的timeout-only覆盖；其manifest原始字节与官网checksum不同，因此不能假称该manifest原件已匹配。buildconfig和dependency-lock分别核验。runtime内build_case后端源码已提取并记录SHA；三个网站production编排脚本没有取得，仍为unknown。

本机WSL x86_64、Docker Desktop、ARM64 QEMU执行与官网runtime同为linux/arm64是不同层级。说明页未验证本机组合；必须做本机真实构建并保留差异。
