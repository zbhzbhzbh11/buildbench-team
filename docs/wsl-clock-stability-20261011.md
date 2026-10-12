# WSL 计时来源修复与稳定性验证

本轮辨明了真实写钟者，并停用及屏蔽 Ubuntu 的独立 `systemd-timesyncd`。修复后首次完整窗口仍失败，原件保留；系统 PHC 恢复后，预先固定的空闲、CPU/IO 负载和新进程三窗口全部通过，且独立复算一致。结论限于实际测试条件，后续冻结、冒烟和每例构建继续检查全部首末区间，不能据此宣称永久根治。

## 已完成

- 继续 `feature/fullfile-evident-success-first`，开始工作树干净，起始提交 `f6413557a769e71d63d27b8093ed6adb843e2e9d`。正式比赛 Agent 仍为 0.4.10，55 个正式文件与 `f2fd178a118db849fa7df075909f58ff85b5249a` 相同，摘要 `98f06b02c6e84f5a01434e01d577ade69bb42f598cdc64e2c3b9d0f40b18a4ea`。演示 Agent 不代表正式 Agent。
- 只读诊断保留原 wall→MONOTONIC、100ms 阈值及首区间。增加单调夹取、vDSO/直接 syscall、RAW 和 BOOTTIME 参考。实际 JSON 写入→读取重算、非法值和 ABI 回归完成：Windows/WSL 窄 24 项、完整宿主 82 项通过，全部 RED 和中间失败保留。
- 90 秒基线的 WSL/Docker 最大偏移为 211.496/211.499ms。夹取和 syscall 同样证实偏移，读取跨度约 40μs。私有内核追踪捕获 Docker `initd` 的非空 `settimeofday`→`do_settimeofday64`→返回 0，与原始偏移区间一致。32 CPU 无追踪丢失，私有实例清理，全局配置前后相同。
- 独立参数追踪确认系统 `chronyd` 实际调整 freq/tick，Ubuntu `timesyncd` 也向同一时钟注入 146.559ms 的 PLL 校正。注册错误、改正后的真实追踪及分析中间失败均保留。不能仅凭服务 active 或 API 返回 0 判定实际写钟。
- 最小可逆修复只执行一次：`systemctl disable --now systemd-timesyncd.service`，然后 `systemctl mask systemd-timesyncd.service`。状态由 active/enabled 变为 inactive/dead/masked/PID0，实际前后输出、命令、SHA 和回滚保存。没有改 Windows、系统 PHC、Docker、tick、freq 或 clocksource。
- Windows 的初次低分辨率 MONOTONIC 重值仍如实判为 invalid。后续使用 QPC 高精度单调计数器，保持原始读取顺序和全部首区间，不修改旧记录。

## 保留的失败与收敛证据

停用独立 NTP 后的首次 300 秒空闲仍失败，WSL/Docker 最大为 115.832892/115.833770ms。Windows QPC 为 1.035713ms。5968/5968/5989 个完整样本、310 秒私有追踪、退出码和清理结果均保留，没有从尾段择优计分。

独立关联将两次超限唯一对应到 `initd`。其后主窗口内八次写钟量由 94.923ms 降至 12.161ms。后续实际 PHC tracking 为 56.177ppm slow、residual −0.002ppm、system offset 13.492μs，与停止竞争后的控制器收敛一致。这是推断的支持证据，单独不作门禁通过。不执行无依据的第二次校时配置修改。

只允许一套收敛后的新完整三窗口。在任何新样本前绑定配置，SHA 为 `abd79a819f3b958636b418711addbde6e535d5143075dc78ccad3b5fa66e49e8`；目录为 `tmp/wsl-clock-convergence-20261011T044200Z`。每个窗口仅执行一次，旧失败被证明精确绑定。

| 窗口 | WSL 最大偏移 ms | Docker 最大偏移 ms | Windows 最大偏移 ms |
| --- | ---: | ---: | ---: |
| 空闲 300 秒 | 1.728682 | 1.727174 | 0.442892 |
| CPU/IO 负载 300 秒 | 1.905829 | 1.906363 | 0.438637 |
| 新进程 180 秒 | 1.606858 | 1.607601 | 0.747433 |

实际 CPU/IO 负载为 330.080298 秒，817517 次 hash、688914432 字节 IO，覆盖两侧五条读取路径的全部首末，双线程停止。三个固定目标缓存镜像串行各完整 60 秒，最大偏移为 1.612494/1.287308/1.338501ms。ARM 的原始整数 ns、syscall 113、8 字节 ABI 和直接夹取均独立复算一致。全部子进程自然退出 0，拥有的容器清理确认。

单套 `clock-stability-proof.json` 已唯一生成，SHA 为 `bd86e104b72401f2d8d0747175a9f6bb85cdb41b350b97a12111ac70f2cc9c74`。Windows 和 WSL 严格 verify 均退出 0，复算全部原始数组，核对实际负载、私有追踪、缓存镜像、新进程、清理、预绑定和原失败。原始数据没有过滤首区间、改用 RAW 门禁或放宽 100ms。

## 冻结、冒烟与第一例原树

仓库外的新宿主世代为 `tmp/wsl-clock-stability-threecase-20261011T035229Z`。正式 Agent 不导入宿主诊断或获得任何新反馈。最终宿主纯回归 Windows 122 项（跳过 1），WSL 117 项（跳过 2），均退出 0；前后源码 SHA 相同。自然退出、有限超时、启动失败、独占日志/回执失败、QPC 全样本及失败收尾阻止后续阶段均有实际独立假进程回归。旧字符串断言和 fixture 隔离错误保留，修正测试后重跑完整套件，生产证明和八个实际采样器字节未改。

公共宿主差异在 `docs/wsl-clock-host-stability-20261011.patch`，SHA `4c29f103faef4754276eddd07061e9dc9e26d25f02211b200bcb6c3c5684f95d`。在新临时副本真实 `git apply --check` 和应用均退出 0，21 个文本文件全字节匹配，原件和证据未改。这些宿主文件不进入正式 Agent 包。独立终审已放行，记录 SHA `464989ae1d16453b35b6a2f9a6ee82d0508bec2a63236c22b7b614a5d284583c`。

明确列出的 25 个已闭合诊断/回归/审查目录共 564 文件已生成完整 kind/bytes/SHA 清单，SHA `750894525d0ea0d4705f469ff3255f39baece619cbedadd82fdfd4bfd0274a25`。完整冻结历史为 4697 个文件、42 个去重目录。没有扫描活动世代目录作历史或重写原有映射。

提交 `9a098678199e93d70cf42696452ee95ea49cf965` 的官方 `bb check`、`bb package` 均退出 0。ZIP SHA 为 `2bf001df1ad46f7eb45f9f943935aa3409df40a27561a7f8b078a7c9783fa533`，55 个正式文件与原四套回归的受测映射全字节相同，未把旧回归宣称为本轮重跑。不可覆盖冻结 SHA 为 `cc6e7aca5cf3ec3653c60fbd3978de873d9541af4523d9417d4aa6378debb004`。

一次预冻结及一次冻结后完整时钟门禁均通过。预冻结 WSL inner/full/Windows 最大为 1.684035/1.683689/1.927211ms；冻结后为 1.837972/1.836772/10.804064ms。全部原始首末区间已严格复算。

唯一同 B DeepSeek 冒烟实际自然退出 0，并经独立审查。真实 typed 诊断、计划、事务编辑 `before→after` 和独立 finish 完成。6 个原生 HTTP ID 对应 6 个 wire 请求和 6 个 known/settled 账本记录，50674 Token、16.449 秒，保守费用 0.114992 元。准备 6 次 HTTP 已全部消耗。冒烟 WSL inner/full/Windows 最大为 0.875394/1.708889/1.530932ms。

固定第一例 cysignals 的唯一原树完整构建完成，128.386 秒，先通过 bare/pari 两次四文件 doctest，再于最终因果窗口复现 help2man 原故障。构建退出非零属于预定故障，外层启动器退出 0，清理确认。独审 90 项检查和 15 项离线回归通过。五组完整时钟最大为 WSL inner 1.502051ms、full 1.504597ms、Windows 2.782660ms、resource 1.503637ms、实际容器 9.451590ms，均低于 100ms，最坏 Windows 区间就是首区间。

这些计时证据来自 2026-10-11 的实际运行。2026-10-12 再查 `timesyncd` 仍 inactive/dead/masked/PID0；服务状态不替代新的全程时钟样本，也不证明以后永久稳定。

## case-ready 阻断与离线修复

2026-10-12 实际执行旧冻结的 `case-ready --case 1`，退出 1，未创建 case-ready 或 B。首个实际阻断为 `closed_history_additions_actual_inventory_changed`：证明读取器 `load_module` 动态导入时在闭合三窗目录新增两个 Python 缓存。25 份旧清单中的原文件没有缺失，字节和 SHA 全部不变。两个新增缓存按精确路径移入取证目录，SHA、字节和 mtime 保持；原封存清单未改，恢复后 25 个目录完全匹配。

新的仓库外副本让读取器执行已校验源码字节，并在嵌套导入期间禁写缓存，`finally` 恢复原策略。真实 RED、旧缓存读取错误和嵌套导入失败均保留。4 项新增回归通过；包含原证明测试的 Windows/WSL 各 23 项通过，WSL 跳过 1 项仅 Windows 测试。两端使用默认启用缓存的 Python 重新读取真实三窗证明，全部 25 个闭合目录前后完全一致。

独立审查同时发现第二个潜在阻断：镜像门禁把 container 的 manifest 引用 `sha256:8feb…` 与平台 config Id `sha256:c664…` 直接比较。实际只读 `linux/amd64` 查询证实前者精确解析到后者。最小修复在新的宿主副本中绑定平台 config Id、OS、架构和实际 inspection reference/platform，并保留 manifest 原记录；不覆盖或改名旧结果，不改构建环境。

镜像修复真实 13 项失败回归先 RED，再通过；加上原宿主流程，两端各 27 项通过。新函数仅只读校验真实旧 baseline/freeze，成功并不生成 case-ready。两个修复经独审无重大 P1/P2。交付补丁 `docs/wsl-host-readonly-image-binding-20261012.patch` SHA 为 `50ecc24cc04e39ee09a0105805e34f475ae21a32c85de43a1ea50e7ea6ce1366`，包含两个最小函数修复、17 项新增回归和实际元数据 fixture。真实 `git apply --check`、应用均退出 0，六个交付文件与受测源码全字节相同；组合回归 Windows 50 项、WSL 50 项（跳过 1 项 Windows 专属测试）通过。补丁导出格式、换行和测试目录配置的中间失败均保留，无额外模型或完整构建。

原冻结 helper、旧 smoke、原树结果和账本始终保持。离线副本通过不能授权生产 B。代码修改必须重新冻结和冒烟；准备阶段 6 HTTP 已耗尽，按执行文档第 76、159、169、210、212 行停止付费动作，不借用三例预算，不重置账本。

## 未完成

本轮新增 **6 模型 HTTP、1 完整原树构建、保守 0.114992 元**；累计 **78 HTTP、10 完整构建、保守 1.476560 元**。全部请求 known/settled，构建已闭合并清理。生产三例账本仍各 0 HTTP；B 和候选尚未启动，完成三例为 0，不能扩大到 24 例。诊断短容器另列，不等同完整目标构建。

准备 6 HTTP/3 元，三例合计 36 HTTP/3 元，每例 12 HTTP/1 元/80000 Token/600 秒，完整构建合计 6 次（原树 3、候选最多 3）。串行、每例一次、余额不转移、旧失败和账本不重置。固定案例仍为 cysignals/help2man、libbpp-raa/缺符号、r-cran-digest/ARM 遇到 x86 头文件。生产模型只见可信归档原始源码和初始失败日志，instruction=None。

官方 `bb ready` 此前未通过，本轮尚未运行，不称包就绪。未 push、PR、合并 main、官方上传或扩大案例。

## 下一步

本轮在“宿主代码改变后，准备 HTTP 不足以重新冒烟”停止。先交付两个独立的最小修复、失败回归、补丁、报告和纯封存。新的准备阶段 HTTP 授权到位后，使用新宿主世代重新检查时钟、冻结、同 B 冒烟，再执行预定三例；不得静默继承旧 smoke、复用构建产物、重置旧账本或把准备请求记入 Case。

纯封存实际退出 0，目录 `测试结果/wsl-clock-stability-stop-20261012T065051Z`。1,358 个索引条目，加索引及 seal 共 1,360 文件；索引 SHA 为 `8552542f873f6f5b7c3459a74e0089d72dab61a6de492d35fa0f34a173e6aa11`。36 个已闭合补充目录、原生工作材料、来源全字节映射、未知 usage=0、已结算请求、构建清理和实际锁检查均保留。导出不调用模型或构建，状态明确为 `stopped_or_partial`，不能据此判三例成功。
