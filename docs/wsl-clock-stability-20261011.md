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

## 进行中

仓库外的新宿主世代为 `tmp/wsl-clock-stability-threecase-20261011T035229Z`。正式 Agent 不导入宿主诊断或获得任何新反馈。最终宿主纯回归 Windows 122 项（跳过 1），WSL 117 项（跳过 2），均退出 0；前后源码 SHA 相同。自然退出、有限超时、启动失败、独占日志/回执失败、QPC 全样本及失败收尾阻止后续阶段均有实际独立假进程回归。旧字符串断言和 fixture 隔离错误保留，修正测试后重跑完整套件，生产证明和八个实际采样器字节未改。

公共宿主差异在 `docs/wsl-clock-host-stability-20261011.patch`，SHA `4c29f103faef4754276eddd07061e9dc9e26d25f02211b200bcb6c3c5684f95d`。在新临时副本真实 `git apply --check` 和应用均退出 0，21 个文本文件全字节匹配，原件和证据未改。这些宿主文件不进入正式 Agent 包。独立终审已放行，记录 SHA `464989ae1d16453b35b6a2f9a6ee82d0508bec2a63236c22b7b614a5d284583c`。

明确列出的 25 个已闭合诊断/回归/审查目录共 564 文件已生成完整 kind/bytes/SHA 清单，SHA `750894525d0ea0d4705f469ff3255f39baece619cbedadd82fdfd4bfd0274a25`。没有扫描活动世代目录作历史或重写原有映射。下一步依次执行预冻结门禁、官方 check/package、冻结、同 B DeepSeek 冒烟和固定三例。

## 未完成

本报告此版本尚未执行新冻结、DeepSeek 或完整目标构建。新增 0 模型 HTTP、0 完整目标构建、0 元；旧累计 72 HTTP、9 完整构建、保守 1.361568 元不变。诊断短容器单列，不能计成完整目标构建或修复成功。不能扩大到 24 例。

准备 6 HTTP/3 元，三例合计 36 HTTP/3 元，每例 12 HTTP/1 元/80000 Token/600 秒，完整构建合计 6 次（原树 3、候选最多 3）。串行、每例一次、余额不转移、旧失败和账本不重置。固定案例仍为 cysignals/help2man、libbpp-raa/缺符号、r-cran-digest/ARM 遇到 x86 头文件。生产模型只见可信归档原始源码和初始失败日志，instruction=None。

官方 `bb ready` 此前未通过，本轮尚未运行，不称包就绪。未 push、PR、合并 main、官方上传或扩大案例。

## 下一步

在三窗口证明和宿主回归通过后，沿上述硬上限依次冻结、冒烟和固定三例。任何实际全程时钟、协议、预算、清理或原故障复现门禁失败，停止后续付费动作并封存，不重复挑选结果。每个阶段结束后更新此报告和仓库外开发进度。
