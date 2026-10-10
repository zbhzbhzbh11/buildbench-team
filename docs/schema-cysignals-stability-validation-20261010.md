# Schema 纠错与 cysignals 计时稳定性

本轮继续 feature/fullfile-evident-success-first，正式 Agent 为 0.4.5。schema 和有限纠错已修复，当前 B 的真实 DeepSeek 合成冒烟通过；本地 A/B 仍不能启动。共享 WSL/宿主的 realtime 时钟跳变触发明确停止条件，未运行最终两个完整原树控制。没有 push 或官方上传。

起始提交 be625ca11e96d172ba1f9ea9fa7481f08a52398e。实现提交 47db3c103845fbbbb578864f006e079fe8f8a240，终审修复和实际受测 B 为 **7f2d44cc9ccfdec62408e7fcc68aa2210a0c5b3d**。后续交付提交仅更新脱敏文档，不另造未经冒烟的新代码 B。已有 2d39434、be625ca 和全部旧失败保留。

## 已完成

八个 failure stage 来自同一合同，两个诊断入口 schema 与运行时一致。next_action=candidate 才要求候选计划。原生非法参数有合法 call_id 的配对回执，提供有限字段、允许值和下一动作，压缩后仍可见。没有新增 if/then 等 Provider 不支持的 schema 关键字。

捕获的非法 stage→缺 plan→完整合法诊断已转成脱敏 fixture。同一 before→after 补丁可在第三次修订时经真实离线事务应用并独立 finish。纯验证不追加诊断，不写事务，不修改源码；提交成功后才记录应用。同补丁共四次尝试，相同未解决拒绝两次后继续阻止，改文字、ID、JSON 排序不刷新额度。原文覆盖、当前版本、保护路径、测试策略及事务保护保留。

宿主配置统一传入 Docker 命令与实际环境摘要。冻结绑定 cpus/cpuset、4g 内存、1024 pids、parallel、原测试命令和允许名单环境。实际 Docker inspect 核对资源。历史定向额度 8 只读，新合同为 12。生产准备必须消费 case-ready；未来 freeze/A/B/validate 持续绑定受测 B 和同一资源配置。

## 计时证据与停止条件

资源保持 CPU 2、内存 4 GiB、pids 1024。外部观察只读取固定 cgroup 统计、负载、进程和时钟，不包装 rundoctests 或改信号处理，不写 doctest 比较的 stdout。

9 次原 doctest 调用全部计量和保留。第 1 次漏传 pyx 参数，运行 0 文件，属于无效调用；修正后实际 glob 包含 5 个原 pyx。其余 8 次完整定向调用中 7 次通过、1 次 pari 在 pselect.pyx:306 失败：期望 0.2～0.9 秒，实际 133.394879579 秒，而整次 monotonic 耗时仅 16.135 秒。固定有/无观察器对照和后续四次时钟观察均保留，不挑选成功结果。

可用实时容器样本未见 CPU 节流，取消未受证据支持的取消配额方案，没有执行资源修复。directed-8 外部记录 wall clock 的 −132/+133 秒跳变。独立 40 秒目标镜像时钟探针捕获 −132.349 秒与 +133.220 秒跳变，对应 monotonic 各约 0.050 秒，前后都是 CPU 2。Windows 与 WSL 只读时钟对照相差约 133 秒，内核保留连续 Time jumped backwards 消息。

时钟不稳定是直接观察事实。原失败 doctest 的 t0/t1 没有被插入仪器，具体共享时钟同步组件尚未证实。计时处理状态 unresolved，不能宣称根因已修复或有界缓解通过。继续修复需要共享 WSL/宿主时钟层干预，超出隔离容器授权，触发提示词明确停止条件。没有修改原树、断言、数据集、镜像、依赖或全局时钟；未运行最终两个完整控制或真实 A/B。

## 验证与下一步

Windows v3 正式 232 项（4 平台跳过）、宿主 58 项（1 Linux shell 跳过），零失败。Linux/Python 3.11 v3 正式 232 项（1 Windows 跳过）、宿主 58 项（无跳过），零失败。宿主首轮旧 shell fixture 少传新配置环境而有 1 项失败，证据保留；修正为使用实际配置环境后，完整 v2、v3 回归通过。

一次新上下文只读终审提出 3 项 Important、1 项 Minor，均在一个 TDD 修复批次内处理。四个正式回归与小数 CPU 四个子场景先失败。补丁身份只取 kind 对应的实际行为字段，create 默认 executable=false 统一；拒绝身份纳入排序后的 required_fields/allowed_values；实际事务失败单独分类并保留重复拒绝锁，纯诊断合法不会自动消除它。运行时仍拒绝无关编辑字段，OS 异常文本不向模型反射。小数配额以 Decimal 精确核对。无需延期或拒绝任何审阅发现。

Windows 4 项跳过为 symlink 权限与 POSIX executable mode，Linux 对应项已执行；Windows 宿主跳过 Linux shell fixture，Linux 已执行。Linux 正式只跳过 Windows junction，Windows 已执行。原生说明正文、call_id 配对、非法参数、截断、重复 ID、严格 JSON、凭据反射、覆盖、版本、事务、未知 usage 与预算边界等既有回归均在正式全量内执行；其他模型没有发送真实请求。

本轮独立上限为 6 HTTP/3 元、4 完整构建、12 定向、3 单变量方案。最终用了 3 HTTP、0 完整构建、9 定向、0 方案，smoke 1/2。剩余 3 HTTP、估算 2.941218 元、4 完整构建、3 定向、3 方案。停止条件优先，未使用剩余额度继续目标试验。

关联前三轮历史 22 HTTP、5 完整构建、保守费用 0.375246 元；加入本轮后的关联累计为 25 HTTP、5 完整构建、0.434028 元。这是本轮 preparation 中关联的三轮账本与本轮之和，不是整个项目所有实验的总费用。历史账本与关联证据的 SHA 均再次核对未变，旧余额没有并入本轮。

## 当前 B 的真实 DeepSeek 冒烟

使用既有 deepseek-flash、https://api.deepseek.com、Responses native、reasoning.effort=none、非流式。官方现行 profile 和价格核对保存在本轮原始目录。计费按输入非缓存 2 元/百万 Token、输出 8 元/百万 Token 的峰值口径保守估算，未把估算称为账单实付。[DeepSeek 官方价格](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/)

smoke-1 实际 3 次 HTTP，输入 24759、输出 1158，共 25917 Token，估算 0.058782 元，未知 usage 为 0，耗时 6.783 秒。实际动作是首请求 read_file + read_log_window，第二请求带合法诊断和 candidate_plan 的 apply_edits，第三请求独立 finish。模型读取冻结合成 probe 与真实初始日志，正式 controller/Provider/SourceTools 执行，宿主没有替写答案。

磁盘 probe 为 after\n，冻结模板仍为 before\n；一个真实事务 journal 为 committed，全部 call_id 唯一且配对，回执均成功，诊断字段合法。first_applied 在请求 2，独立 finish 在请求 3。剩余 Case Token 54083。候选状态保持 unverified、target_validation=not_run，没有把合成成功当作真实 Case 或目标构建成功。

interface-freeze、离线证据、host hashes、配置、代码 B 和预算账本一致。schema/知识/Agent/合成输入都有摘要绑定。Agent 内容摘要为 f37c2aaca5273d5e73ebbf496c60a4d6a2314de5e7174beeee3a5f630b1a2d12。

## 原树控制、打包与生产门禁

最终两个完整原树控制均未运行，不能拿上轮 final-1/final-2 或本轮定向成功来替代。CPU quota 仍为 200000/100000，即 --cpus=2；cpuset 未另设，内存 4g、pids 1024、parallel=2、PYTHONUNBUFFERED=1。没有修改原测试命令、依赖或镜像。定向测试复用上一轮可信诊断镜像 sha256:e45418d2ce28a66731b67b84f747a16bd0c8db9241c889df32b69edbac5dbb4f，实际原树调用均有清理确认。

本轮定向结果如下。它们用于调查波动，不用于复现最终 help2man 门禁。

| 顺序 | flavour | 外部观察 | 退出 | monotonic 秒 | 裁决 |
| --- | --- | --- | --- | --- | --- |
| 1 | bare | 无 | 0 | 0.653 | 未传文件、0 文件，无效调用，计量保留 |
| 2 | bare | 无 | 0 | 16.103 | 原五文件通过 |
| 3 | bare | 有 | 0 | 16.288 | 原五文件通过，样本未见节流 |
| 4 | pari | 无 | 1 | 16.135 | pselect:306 实际 t=133.394879579 |
| 5 | pari | 有 | 0 | 16.306 | 原五文件通过，样本未见节流 |
| 6 | bare | 有 | 0 | 16.252 | 原五文件通过 |
| 7 | pari | 有 | 0 | 16.253 | 原五文件通过 |
| 8 | bare | 有 | 0 | 16.266 | 断言通过但外部时钟捕获跳变 |
| 9 | pari | 有 | 0 | 16.272 | 原五文件通过 |

精确耗时及 SHA 以 timing-evidence.json 为准。独立 40 秒、798 样本时钟探针不调用原 doctest，单独保留，不伪称定向成功。零 CPU 节流只是采样窗口内结果，不覆盖容器退出后区间。计划、参数修正、所有无效/失败/成功日志和后续时钟矩阵均保留。

实际 ./bb check 与 ./bb package 均退出 0。ZIP 43 文件、133638 字节，与冻结 B 逐文件逐字节一致，SHA-256 为 **95f2f5c870026ddec2f03e129e95d9bec02e3169c390d638f9a720b0ec2664ad**。包不含宿主 tools、真实 Case 源码、运行时日志或凭据；小型脱敏回归 fixture 随正式测试保留。新 raw/native/正式 Agent 共 397 文件及 ZIP 展开内容扫描实际受控凭据，未发现泄漏；没有输出密钥或其摘要。

生产命令 `python3 -B -m tools.deepseek_repair_workflow_experiment case-ready --run-id 20261010T122049 --preflight --stability` 实际退出 1，报告 host_harness_failure FileNotFoundError，因为本轮没有 final-1.json、final-2.json。独立纯门禁也拒绝 unresolved 计时状态。没有 case-ready.json，更没有写一个手工 true 来绕过生产入口。离线回归已验证 prepare --prepared-from、freeze/A/B/validate 会持续消费合法清单和配置；此次清单缺失，后续入口不能启动。

official_ready=not_checked_this_run。旧 rc.3 禁网、缺少受支持配置注入和 ready 退出 5 是独立限制，没有修改官方 Runner/bb/模板或重新运行 ready。演示 Agent 的通过不代表正式比赛 Agent 就绪。

## 终态与下一项决策

```text
formal_contract_regression_passed = true
bounded_correction_regression_passed = true
timing_root_cause_status = unresolved
deepseek_synthetic_smoke_passed = true
initial_failure_reproduced_twice = false
local_case_tests_can_start = false
real_AB_status = not_run
real_candidate_verified = false
official_ready = not_checked_this_run
```

最小下一项决策是授权在约定维护窗口处理共享 WSL/宿主时钟同步。当前没有授权全局配置、重启共享服务或中断其他任务。环境恢复稳定后仍需固定矩阵的新证据、同冻结条件两份独立可信原树完整控制与生产 case-ready；正式代码或配置若改变，还需要新同 B 冒烟。此处不提供当前可启动的 A/B 命令，以免把关闭的门禁当许可；未来 A 固定 bc0d9a326ef73df7581ff671f811becded196d73，B 固定正式受测代码，新增模型与候选构建另需明确额度。

执行裁决均已记录：保留忽略的过程账本满足失败证据要求；schema 指导沿用既有工具说明与配对回执，避免重复说明使旧预算边界多出 215 Token；零采样节流和反证使取消配额方案未执行；按共享宿主停止条件停目标试验并完成独立交付。这些裁决的代价分别为保留本地过程文件、字段指导依赖回执、配额方案未实测、case-ready 保持关闭。终审四项全部接受并修复，没有延期或拒绝的发现，也没有二次审阅。

原始证据：D:/竞赛/build-bench/测试结果/schema-cysignals-stability-20261010T122049。包含 summary.json、evidence-index.json、模型/构建/定向账本、冻结、时钟探针、全部成功/失败/无效调用、RED 与中间回归失败、四组 v3 GREEN、smoke-1、bb 日志、ZIP、凭据扫描与 gate-status。仓库中只保存此报告与 schema-cysignals-stability-summary-20261010.json 的脱敏摘要和原始证据索引 SHA。
