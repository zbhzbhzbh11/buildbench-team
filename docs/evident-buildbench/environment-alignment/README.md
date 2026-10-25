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

## 严格构建入口

`locked_builder.build_source`只接收最终DSC，先检查全部附件的名称/大小/SHA，校验归档路径和链接，再复制到唯一目录并干净解包。树身份算法`all-paths-type-sha256-executable-link-v1`包含目录、文件、可执行位、内容SHA及链接目标，不忽略文件。候选往返比较另沿用历史source.inventory逻辑（显式排除`.git/.pc`），两种算法不能直接比较hash。

先保存执行锁。以下示例采用本机已取得的libunwind模板，`SOURCE`必须是已经完成候选往返的最终DSC。不要把工作目录传给构建器。

```bash
SOURCE=/最终导出目录/libunwind_1.8.1-0.1.dsc
export SOURCE RUN
python3 - <<'PY'
import json, os
from pathlib import Path
from tools.evident_eval.environment_contract import load_catalog, make_contract
from tools.evident_eval.environment_alignment import write_once
from tools.evident_eval.locked_builder import runtime_code_identity
from tools.evident_eval.source import sha
w=Path('/mnt/d/竞赛/build-bench')
c=make_contract(load_catalog(w/'数据集/buildbench-environment.json'), 'launchpad-plucky-amd64-arm64-libunwind-f18b55e03a91')
cache=Path('/home/han/buildbench-alignment-cache')
write_once(Path(os.environ['RUN'])/'execution-lock.json', {
 'backend':'deb-obs-build', 'image_id':c['runtime']['effective_image'],
 'source_sha256':sha(Path(os.environ['SOURCE'])), 'runtime_code':runtime_code_identity(),
 'wrapper':str(cache/'development-v1/tools/build-case-docker'),
 'case_template':str(cache/'development-v1/cases'/c['case_id']),
 'materials':{d['sha256']:str(cache/'sha256'/d['sha256']) for d in c['dependencies']},
 'cpus':2, 'memory':'8g', 'pids':2048})
PY
python3 -m tools.evident_eval.environment_alignment build --catalog "$W/数据集/buildbench-environment.json" --selection "$W/文档/待测清单.json" --run "$RUN" --case-id launchpad-plucky-amd64-arm64-libunwind-f18b55e03a91 --source-dsc "$SOURCE" --source-origin candidate --execution-lock "$RUN/execution-lock.json"
```

入口核验已取得的官方wrapper SHA、runtime image ID及架构、manifest/config/lock原始SHA。依赖逐文件校验SHA并用`dpkg-deb`复核含epoch的Package/Version/Architecture。执行时使用runtime内取得的OBS后端，从冻结DEB准备干净chroot；不用滚动APT，不暴露Docker socket。启动器为本地直接Docker命令，带明确CPU/内存/PID和断网配置，与官方未知资源条件分开记录。

原始manifest先验SHA，执行副本只将jobs和timeout设为当前合同值（2、14400）。这份副本标记derived并另记SHA，不冒称官方manifest原件。计时记录总耗时、解包与后端执行；宿主源包核验/复制位于后端计时之前，外层保护为后端上限+120秒。官方当前说明明确四小时包含环境准备；本地计时边界差异仍保留。

执行锁包含五个实际宿主模块路径/SHA。换分支、代码变化或最终DSC变化后必须新建锁。没有按包名或Agent版本复用成功结果的缓存；cache_key包含源树、合同、实际依赖、后端image、架构、命令和资源。Bundle写入前及写入后重新核验全部DSC/附件，已验字节变化即失败。`original_fallback`必须由调用者显式传入，不能记作候选成功。

后端失败、超时、环境失败与产物错误分开。完整OBS构建的`.changes`可包含`source arm64`；只有DSC、附件及Source/Version一并验证后才接受source标志。微型包是构建器验收，不计入30例成绩。宿主Provider/Agent没有被此入口导入；历史offpeak复制Provider类的适配器被绕开。该适配器异常类不同的离线证据在RUN中，新的模型启动链仍需Agent阶段另验。
