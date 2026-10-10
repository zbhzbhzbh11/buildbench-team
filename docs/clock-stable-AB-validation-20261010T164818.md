# 校时稳定观察、原树控制与真实 A/B 结果

当前本地环境已通过开测门槛，生产 `case-ready` 退出 0。随后已按用户授权执行一次 A→B 和独立候选检查。两版均未产生补丁，下一请求的保守 Token 预留不足而停止；没有候选目标构建，也没有真实修复成功。

正式比赛 Agent 保持 0.4.5。分支为 `feature/fullfile-evident-success-first`，本轮受测 B 为 `4c07fb830b0f7bf83f2e19bc2a12404622f2a3bc`，正式内容 SHA-256 为 `f37c2aaca5273d5e73ebbf496c60a4d6a2314de5e7174beeee3a5f630b1a2d12`。正式源码、宿主生产工具和知识库未改。演示 Agent 不代表正式 Agent。本次仅本地提交脱敏报告，不自动 push。

## 已完成

用户在旧三方案失败后明确要求继续解决 0.735 秒跳变。旧 `20261010T161417` 失败窗口和累计账本保持不变。本次先调查实际写入者，再运行预先固定的 300 秒观察，全部样本计分，没有丢弃前段或选取较好子窗口。此次未新增校时配置，也未重启 WSL/Docker。

| 表面 | 样本 | 最大 wall/monotonic 阶跃 | 超过 100ms |
| --- | ---: | ---: | ---: |
| Windows | 5960 | 12.963ms | 0 |
| WSL | 5985 | 20.283ms | 0 |
| Docker | 5985 | 20.283ms | 0 |

私有 tracefs 实例捕获 initd TGID438 约每 30 秒成功调用 settimeofday。窗口内九次超过 1ms 的 guest 阶跃均有对应写入，幅度为 2.9～20.3ms，WSL/Docker 一致。32 CPU 的 overrun、commit overrun、dropped events 均为 0，549 条记录与统计一致。私有实例清理已确认，全局追踪配置未变。

这证明当前条件恢复到预先固定的 100ms 门槛。它不证明周期校时写入停止或永久根治。initd 的完整 namespace 身份未确认；成功 clock_adjtime 不等于修改时钟。Docker 最后至少约 0.256 秒样本晚于 trace 统计时间，该段无超过 1ms 阶跃，不能称追踪捕获全窗所有系统调用。记录 `restored_conditions_verified`，不冒称完整写入者归因。

当前保留 Windows W32Time Automatic、`ntp.aliyun.com,0x8`，Ubuntu timesyncd active，Hyper-V implicit 未改。WSL 对 Windows PHC 的默认同步机制可见 [WSL 2.7.13 源码](https://raw.githubusercontent.com/microsoft/WSL/2.7.13/src/linux/init/main.cpp)；独立 NTP 与宿主同步可能冲突的说明见 [Ubuntu 官方文档](https://ubuntu.com/wsl/docs/stable/explanation/time-sync/)。本轮依据实际全窗与原测试验证，没有继续变更服务。

固定 bare/pari × 有/无外部观察器四行矩阵各执行一次，全部退出 0，逐行核对原五个 `.pyx` 文件、日志、实际镜像、2 CPU/4GiB/1024 进程与清理。观察两行最大阶跃均低于 100ms。测试 stdout、信号处理、原树和时间断言未改。

从可信归档分别新建 final-1、final-2，两个独立目录和计量 attempt，各完整构建一次。两次均实际通过原 Debian bare/pari doctest 和 example，然后因初始 `help2man: can't get --help info` 故障失败。完整原 Debian doctest 每个 flavour 选取四个文件；前述定向矩阵另执行全部五个文件，没有改变原目标。

| 原树控制 | 完整构建时间 | 最大阶跃 | 初始因果故障 |
| --- | ---: | ---: | --- |
| final-1 | 99.900s | 29.547ms | 准确复现 |
| final-2 | 100.203s | 7.033ms | 准确复现 |

源码、初始输入、环境 profile、镜像、实际依赖摘要和资源配置一致，验证环境 SHA 为 `e05b214c36fba37b2730173ca95fd3e6943df3f46b28ff30edd2b36b5c17ed60`。两个容器清理已确认，没有追加第三次或借用另一任务的历史补丁控制。

新 B 接口冻结与真实 DeepSeek 合成冒烟通过。4 HTTP，输入 36039、输出 1881，共 37920 Token，保守费用 0.087126 元，未知 usage 为 0。真实读 probe 和日志、合法诊断/计划、事务编辑与独立 finish 均有证据。实际 bb check/package 退出 0，43 个文件、133638 字节，与冻结 B 逐字节相同，ZIP SHA 为 `95f2f5c870026ddec2f03e129e95d9bec02e3169c390d638f9a720b0ec2664ad`。

离线四套回归使用上一轮实际结果，明确标记复用边界：当前 Agent 和两个生产宿主工具与受测 `7f2d44c` 完全相同，之后仅 docs 变化，原四份日志摘要重新核对。本时钟阶段没有重新运行这些套件：Windows 正式232/跳过4、宿主58/跳过1；Linux/Python3.11 正式232/跳过1、宿主58/跳过0，均零失败。

## 真实 A/B

A 固定 `bc0d9a326ef73df7581ff671f811becded196d73`，B 固定本次冻结。生产 `prepare --prepared-from`、freeze、A、B、validate 实际运行，读取同一可信输入、知识与 DeepSeek profile，没有给模型注入历史成功补丁或目标构建反馈。模型仍为 deepseek-flash / Responses native / reasoning.effort=none / 非流式。现行支持和人民币价格已核对 [DeepSeek 官方价格](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/)；按高峰未缓存 2元输入、8元输出每百万 Token 保守计量，费用不是服务商账单。

| 项目 | A | B |
| --- | ---: | ---: |
| HTTP | 7 | 5 |
| 已知实际 Token | 62144 | 55408 |
| 保守费用（元） | 0.129964 | 0.120722 |
| 剩余 Case Token | 17856 | 24592 |
| 下一请求最低保守预留 | 18540 | 29920 |
| 净修改 / 编辑调用 | 0 / 0 | 0 / 0 |
| 目标验证 | no_candidate | no_candidate |

两次停止均为 `next_request_reservation_insufficient`，不是把 80000 个实际 Token 全部耗尽。A 第三轮已读到规则、wrapper 与 CSI 关键源码，随后继续读取日志/源码。B 多次以 source/input、work/repo 等不允许的路径请求 list_files，没有获得源码；进入 diagnose 后无有效 gap 的读取被拒，第五轮把 record_diagnosis 与 list_files 同批提交，被 `conflicting_tool_batch` 拒绝。没有已生成补丁被编辑策略误拒的证据。

两版已发送请求的输出上限均为2048，实际各次输出最多 A167/B780 Token，没有截断响应。最终降到512的请求未发送，不能把停止归因于输出预留过小。首轮序列化工具定义 A约3.7KB、B约15.0KB，是 B 固定开销明显增加的主要来源。B 路径/阶段拒绝的通用反馈还将字段标为 edits，缺少合法 prefix 示例；A 省略 prefix 后可列出 input/... 文件，B 没有使用该成功入口。这些是下一轮离线修复证据，不是本轮已修复功能。

干净重放检查实际执行，A/B 均无修改，因此源码往返和目标构建未启动。`real_AB_status=executed_no_candidate`、`real_candidate_verified=false`。不可把本地开测许可、合成编辑或执行完成当作 cysignals 修复成功。

## 预算与证据绑定

本轮准备预算实际 4/6 HTTP、0.087126/3 元；A/B 实际 12/30 HTTP、0.250686/3 元，未知 usage 为 0。合计 16 HTTP、155472 Token、0.337812 元、2/4 完整构建、4/12 定向测试、新校时设置变更 0。旧失败保留，上一时钟阶段未消耗的授权只延续一次，没有恢复任何已消耗调用。尚余 18 个 A/B HTTP 和 2 次候选构建额度，不能据此重置已终止的 Case 预算或重新开跑。

关联正式实验历史累计 41 HTTP、7 次完整构建、保守费用 0.771840 元；另一任务的历史补丁诊断构建单独计量，不混入本链。

生产 `case-ready.json` 已生成并通过持续重验。另补充仓库外的不可覆盖证据 closure，在 case-ready、prepare、freeze、A、B、validate 前核验时钟、矩阵、日志和资源 SHA。生产 restored 分支尚未自身重验这些原始时钟引用，本轮补充校验不能冒称已修复生产代码。

新 A/B meter 通过现有 BuildMeter API 将上限从4下调2，后续传4仍取最小值；加上两份不可变原树控制，实际合计最多4。外部最终裁决另外要求候选实际时钟≤100ms及清理成功，弥补生产 repair predicate 未检查时钟的缺口。本轮没有候选，这项额外候选门禁未实际经历目标构建。

完整证据在仓库外：

- `测试结果/clock-writer-unblock-20261010T164818/`：固定三层采样、实际内核写入与清理证据。
- `测试结果/schema-cysignals-stability-20261010T164818/`：旧账本关联、新冒烟、四行矩阵、两份完整控制、包与生产 case-ready。
- `测试结果/deepseek-repair-workflow-20261010T164818/`：真实 A/B、共享账本、干净重放与最终未验证裁决。

三目录均有 SHA 索引，受控凭据扫描通过；完整请求、源码和大日志不入 Git。辅助脚本留在 `tmp/clock-writer-unblock-20261010T164818/`。

## 未完成与下一步

当前环境可进行本地真实 Case 测试；本次 A/B 已完成，未获得候选。下一步先修证据工具的路径反馈和诊断检查点的独立调用提示，再审查固定输入与保留证据开销，保持现有 Token、原文、事务和重复保护。生产改动后需要离线回归、提交、新冻结及同 B 冒烟；不能直接消耗余量重跑本次 A/B。

正式官方 ready 本轮未重跑，旧 rc.3 禁网与缺少受支持配置注入的限制未变。没有官方上传、main 合并或自动 push。
