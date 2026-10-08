# RISC-V 原始失败 RPM 50 例测试实施计划

> 本文是测试执行计划；只有收到执行指令后才启动 Docker 重建和模型修复。

**目标：** 从 `riscv_failed_repair` 中固定 50 个原始 OBS 失败包，逐例核对本地失败复现，并仅对匹配的案例运行 EvidenT 修复及严格 RPM 重建。

**测试架构：** 50 例分为五个互不覆盖的 10 例批次，沿用现有 `run_ten_case_evaluation.py` 入口。每例在独立工作区先构建原始输入，再比较 OBS 失败阶段和具体错误；只有匹配后才尝试修复。每批有独立的 `run.json`、日志和审计结果，最后合并统计全部 50 例。

**运行环境：** Windows 总控、项目 `.venv`、固定 `linux/riscv64` Docker 镜像、容器内 Python 3.13、`strict-docker`、已配置的模型接口。宿主 Python 版本不能代替容器内版本。

**固定输入：** [50 例主清单](../../../../RISC-V-failed-50-selection.json) 和 [五个批次清单](../../../../RISC-V-failed-50-batches)。主清单 SHA-256：`f8327f56f14d32e0704ea91cd6ad971f465d3ec6b05c3e443a7c7c35a3c3a0b1`。所有案例均来自原始失败目录，保存了 spec、OBS 日志和输入树哈希。

## 选择原则与范围

- 40 个 Python RPM：保留前次 14 例作同条件复测，增加 26 个输入完整且 OBS 失败阶段清楚的案例；优先较小的源码包。旧 14 例的结果只供比较，不计入本轮成功数。
- 10 个其他 RPM：选择源码较小、输入完整、错误明确的包；其中 `jrnl`、`libSavitar`、`marisa`、`rpmconf`、`ufw` 涉及 Python 兼容问题，`pgvector_postgresql17` 和 `stalld` 提供 RISC-V 编译错误样本。
- 未选的 7 个 Python 包列在主清单 `excluded_python_cases`：主要是源码或依赖较重，或 OBS 日志无法提取可比较的 RPM 阶段。未选不代表构建成功或无法修复。
- 静态检查已确认：50 例均 `input ready`、原始 OBS 记录失败、恰有一个 spec 和 OBS 日志、清单哈希一致、无重复；其中原始 `%check` 失败 30 例、`%build` 失败 20 例。**这不代表本地已经复现。**

## 批次清单

| 批次 | 10 个案例 | 用途 |
|---|---|
| 01 | `python-requests-hawk`, `python-wirerope`, `python-expiringdict`, `python-openwrt-luci-rpc`, `python-jdatetime`, `python-mediafile`, `python-web.py`, `python-pyp`, `python-slimit`, `python-opencensus-ext-azure` | 上轮回归 1–10 |
| 02 | `python-cpplint`, `python-odorik`, `python-pytools`, `python-junos-eznc`, `python-simplegeneric`, `python-espeak`, `python-rencode`, `python-pyaes`, `python-hid-parser`, `python-autopage` | 上轮回归 11–14，加 6 例小包 |
| 03 | `python-exiv2`, `python-cluster`, `python-yappi`, `python-sfs`, `python-WSME`, `python-pandas-datareader`, `python-pscript`, `python-encore`, `python-jellyfish`, `python-pyscard` | 新增 Python 包 |
| 04 | `python-pylink-square`, `python-anyio3`, `python-django-tastypie`, `python-django-debug-toolbar`, `python-kafka-python`, `python-pyroma`, `python-pytaglib`, `python-PyKMIP`, `python-azure-devops`, `python-Js2Py` | 新增 Python 包 |
| 05 | `cage`, `clazy`, `jrnl`, `libSavitar`, `marisa`, `pgvector_postgresql17`, `rpmconf`, `stalld`, `perl-SGML-Parser-OpenSP`, `ufw` | 非 `python-*` RPM 对照组 |

表中省略目录名前缀 `failed_`；实际运行以 JSON 清单中的 `directory` 为准。五批均为正式样本，没有候补替换或失败后删除案例的规则。

## 执行步骤与检查点

### 1. 冻结输入、代码和环境

- [ ] 记录主清单与五个批次清单的 SHA-256、仓库 Git 状态、固定镜像 ID `sha256:d5ab38cbbae6bdd93f70f2767e36fb384a1150bda3269aa1e82f4da3e02bd228`、Docker/QEMU/RPM/Python 版本和可用磁盘空间。原始数据目录只读。
- [ ] 在启动每批前由入口重新校验 10 例的输入树、spec、OBS 日志哈希、原始失败记录和失败阶段；任一项变化即停止该批，不自动改清单。
- [ ] 使用 `runs/local/runtime-recovery-20260929/strict-config.json`。确认容器可执行嵌套 tar 解包探针、启用 `linux/riscv64`，并记录本轮在线仓库及 BuildRequires 实际版本。模型连通性失败必须单列为环境问题，密钥不得写入报告。
- [ ] 先用**独立的新输出目录**运行批次 01 的 `--preflight-only`。该目录只保存预检，不复用为正式运行目录。

### 2. 五批逐一正式执行

- [ ] 每批创建新的、不存在的输出目录，按 01→05 串行执行。任何一例失败均继续完成该批剩余案例；全局 Docker/QEMU 故障才停止下一批。前一批结果检查完成后再启动下一批，避免五组并发争用镜像、磁盘和模型额度。
- [ ] 每例沿用现有上限：最多 3 次候选构建、默认最多 20 次模型调用和 120 次工具调用；单次 Docker 构建上限 3600 秒，案例总控 `--case-timeout 18000` 秒。达到上限即记录 `timeout` 或 `repair_failed`，不算验证成功。
- [ ] 每例先对未修改输入运行 `strict-docker`。只有构建确实失败、OBS 与本地阶段相同且有具体共享错误签名，才标 `baseline_match` 并调用模型。构建成功、失败阶段不同、依赖下载失败、日志为空和超时分别记录，均不得当成原始失败复现。
- [ ] 保留每次候选的源码差异、模型/工具轨迹、Docker 原始字节日志、退出码和 RPM 产物。候选修改不得覆盖数据集。模型 API 错误与候选编译错误分别记账。

在仓库根目录使用以下命令模板；将 `01` 依次替换为 `02` 至 `05`，每次使用新目录名：

```powershell
$env:EVIDENT_LOCAL_CONFIG_PATH = (Resolve-Path 'runs/local/runtime-recovery-20260929/strict-config.json').Path
$manifest = 'D:\Build-Bench 挑战赛（ICSE 2027）\EvidenT-resources\RISC-V-failed-50-batches\batch-01.json'
$runDir = Join-Path 'runs/local' ('riscv50-batch-01-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
.\.venv\Scripts\python.exe scripts/run_ten_case_evaluation.py --manifest $manifest --output-dir $runDir --case-timeout 18000
```

预检命令在正式命令后加 `--preflight-only`，同时使用单独的目录名，例如通过 `Join-Path 'runs/local' ('riscv50-preflight-01-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))` 生成。入口当前没有原位续跑能力；若某批中断，保留旧目录，以新的目录重跑整批或用单例入口重跑受影响的案例，并在总表标记重跑关系，不覆盖旧证据。

### 3. 每批结束立刻审计

- [ ] 检查 10 个案例都有终态和非空过程日志；逐项复算输入、构建日志和 RPM 产物哈希。非零退出但 `build.log` 为空时记日志异常，查看进程 stderr，不推断失败阶段。
- [ ] 对 `baseline_match` 人工复核主错误，尤其是多处通用 `failed` 字样或依赖安装失败时；不把自动匹配当作唯一依据。
- [ ] 只在相同镜像和 `strict-docker` 下候选构建退出码为 0、生成可核验的 SRPM 与 `riscv64`/`noarch` RPM、构建日志完整且原始输入哈希未变化时标 `local_verified`。对原始 `%check` 案例还要检查候选确实执行测试；跳过 `%check`、删测试、强制 `--nodeps` 或仅修改断言以掩盖问题的候选另列，不能算有效修复。
- [ ] 专门复核上一轮暴露的风险：`expiringdict` 的补丁可应用性、`opencensus` 候选归档完整性、`cpplint` 超时后磁盘日志与报告是否一致、`junos-eznc` 是否误写不存在的 Python 路径、`pytools` 依赖安装错误。新的 50 例不预设这些问题已解决。

### 4. 合并五批结果

- [ ] 合并五个 `summary.json`，核对案例目录集合与主清单完全一致且恰好 50 个，不得把旧 14 例历史结果或重跑结果重复计数。
- [ ] 分别报告总体 50 例、Python 40 例、其他 10 例、新增 36 例、上轮回归 14 例的：基线匹配数、基线不匹配数、输入/环境/超时数、修复尝试数、严格验证成功数、修复失败数。
- [ ] 成功率同时给出 `严格验证成功数 / 50` 和 `严格验证成功数 / 实际修复尝试数`，并列出不匹配及环境错误的具体理由。仅在本机、本次镜像和当时仓库版本范围内解释结果，不等同论文 OBS 原环境的修复率。

## 风险和停止条件

上一轮 14 例耗时约 4 小时 13 分；按此粗估，50 例可能持续十余小时，新增 C/C++ 和依赖较多的包使耗时、磁盘和模型用量更不确定。五批分开保留检查点，批间检查剩余磁盘、模型连接和 Docker 健康状态。固定镜像 ID 不能固定在线软件仓库版本，遇到依赖变更应记录真实版本并将无法对齐的例子归类为环境或基线不匹配。

**本计划完成标准：** 主清单 50 例与五批输出一一对应；每例都有可审计终态；基线匹配有阶段及具体错误证据；修复成功有真实构建与 RPM 产物证据；日志异常、模型错误、依赖故障和超时不混入修复失败或成功统计。
