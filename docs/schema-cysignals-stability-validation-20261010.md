# Schema 纠错与 cysignals 计时稳定性

本轮继续 feature/fullfile-evident-success-first，正式 Agent 更新为 0.4.5。保留 2d39434、be625ca 和全部旧失败，不 push。本地 A/B 暂不能启动，尚未进行本轮真实模型调用。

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

本轮独立上限为 6 HTTP/3 元、4 完整构建、12 定向、3 单变量方案。当前 0 HTTP、0 完整构建、9 定向、0 方案。关联历史为 22 HTTP、5 完整构建；旧余额不并入本轮。

先完成代码审阅与同 B DeepSeek 合成冒烟、实际 bb check/package 和脱敏交付。共享时钟环境恢复稳定后，仍需新的稳定性证据、同冻结条件两份独立可信原树完整控制与生产 case-ready；本轮不会把接口通过冒充 Case 就绪。

原始证据：D:/竞赛/build-bench/测试结果/schema-cysignals-stability-20261010T122049。目标探针和所有成功、失败、无效调用、初始 Linux 回归失败均保留。
