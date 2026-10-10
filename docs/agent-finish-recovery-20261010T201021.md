# Agent 0.4.8 重复补证与 finish 实测结果

正式比赛 Agent 已修正重复补证的进展计数和最后一次调用的收尾约束。四套离线回归、同版本 DeepSeek 合成冒烟、两次原树控制和生产 case-ready 均通过相应门禁。随后实际 A/B 各运行一次，两版均未产生候选补丁；本轮没有验证出 cysignals 自动修复成功。

## 受测版本与修改

- 分支：`feature/fullfile-evident-success-first`。
- 正式版本：`0.4.8`；受测代码：`3c34b165ce8372a404e897b936924bf7d6836495`。
- 正式 Agent 冻结 SHA256：`0586678d29b2c31a0d85cf7c02c32a284c53dfe98ea31ed495b473906f3cd576`。
- 固定 A：`bc0d9a326ef73df7581ff671f811becded196d73`；固定 Case：`launchpad-focal-arm64-amd64-cysignals-efa90da21cf9`，实际目标架构为 `x86_64`。

已有候选且无 open gap 时，拒绝反馈指向单独 `apply_edits` 或 `finish`。补证纠错只列已登记目标；同一目标与问题的计数封顶，换 ID 或文字不刷新。相同引用、重复已回答 gap、等价范围拆并和 create 不适用字段不再制造进展或恢复读窗口。范围规范化只作用于内部签名，不扩充可见源码或编辑权限。

最后一次可用调用只公布并允许 `finish`，各压缩层提示一致，运行时在执行读写之前拒绝未公布动作。候选、过期诊断和 `unverified` 状态保留；继续诊断或编辑仍需当前可见源码。软预留计入当前实际请求，并受剩余调用数约束；Token 硬上限、未知 usage 预留、原生协议与修改事务保护保持。

宿主验证器、原 Case、原测试、知识库和基线 A 未改。演示 Agent 不代表正式比赛 Agent。

## 离线、冻结与冒烟

本轮新增 28 项回归，RED/GREEN 与独立审查记录保留。停止修改后重新执行四套全量，均退出 0：

| 环境 | 正式 Agent | 宿主验证器 |
| --- | --- | --- |
| Windows Python 3.11.7 | 289，跳过 4 | 58，跳过 1 |
| Docker Python 3.11.9 | 289，跳过 1 | 58，无跳过 |

测试时 Git HEAD 为 `06bcf3b`，最终修改字节已在工作树中。完整文件 SHA 映射、前后测量和原日志将四套结果绑定到最终提交 `3c34b16`；没有把较早版本结果冒充最终新回归。中间 `195546` 代次只初始化准备，实际 0 HTTP、0 完整构建、0 定向，未冻结或实测；已保留并标记冻结前替代。两个代次属于同一次授权，不增加额度。

实际 `bb check` 和 `bb package` 均退出 0。ZIP 为 50 文件、160502 字节，逐文件匹配冻结 B；SHA256 为 `31914efa79668c89a4eac5cd9ee0d49f08df3c90abbef4e5e77cd78fbc7348ca`。官方 `bb ready` 本轮未运行，此前仍未通过，不能据此宣称正式包已就绪。

同 B 的真实 DeepSeek 合成冒烟通过：6 HTTP、48631 已知 Token、保守计费 0.109952 元、未知 usage 0。第 2 次形成有效候选计划，第 5 次实际执行 `before` → `after`，第 6 次独立调用 `finish`；实际只公布 `finish`，未来调用预留为 0。`interface_passed=true`、`disk_check=true`，没有协议、截断或传输错误。该合成测试没有目标构建，候选仍为 `unverified`，收尾正文和全部工具回执保留供审计。

## 原树控制与真实 A/B

bare/pari × 有/无观察器的固定四行定向各执行一次，原五文件全部通过。两份独立可信原树完整构建分别用时 116.473 秒和 99.325 秒，原 bare/pari doctest/example 通过，随后均复现 help2man 无法从 `cysignals-CSI --help` 取得信息的初始故障，目标构建退出 2。

两次全过程最大 wall/monotonic 增量差为 93.569 和 93.741 毫秒，均满足固定 100 毫秒门槛，清理已确认。这是有限观察条件下的通过；周期校时及其组件归因仍有局限，不宣称永久消除跳变。未追加第三次原树控制。

生产 case-ready 实际退出 0，`local_case_tests_can_start=true`。随后执行生产 prepare、freeze、A、B 和 validate；每个固定 Case 只运行一次：

| 版本 | HTTP | 已知 Token | 保守费用/元 | 停止时剩余 Token | 下一请求所需预留 | 干净重放 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| A | 7 | 62190 | 0.130518 | 17810 | 18931 | `no_candidate` |
| B 0.4.8 | 6 | 53419 | 0.121166 | 26581 | 29858 | `no_candidate` |

两版均以 `next_request_reservation_insufficient` 停止，未发送预算不满足的下一请求。没有净修改、没有候选完整构建，`real_AB_status=executed_no_candidate`、`real_candidate_verified=false`。A 的旧工作流阶段指标不可用，不据此推断有效诊断时间。

B 的真实轨迹仍暴露阻塞：前三轮重复枚举/日志，未读到源码；第 4 轮诊断的 gap 缺少必填 `expected_discriminator`、`status`，整体被拒；第 5 轮使用未登记 gap ID 被拒；第 6 轮才登记只有日志依据的补证诊断，随后预检停止。源码成功读取量为 0，未形成有效源码诊断、候选计划或编辑。此时还有 6 次 Case 调用额度，最后一次调用才启用的 `finish` 约束尚未触发，真实 Case 没有独立 finish。

取证另记录了阶段切换后期望动作未同步、复用 gap ID 时旧观察仍显示的问题。它们没有被算成源码证据或有效进展，尚未在本轮冻结版本中修复。

## 封顶、账本与停止

授权保持准备 6 HTTP/3 元、A/B 30 HTTP/3 元、完整构建合计 4（原树 2、候选最多 2）。候选 BuildMeter 实际收紧为 2，连同已运行原树 2 次共同封顶 4；生产宿主未改，额外证据闭合与候选时钟裁决由本轮外部核对提供。

本轮增量为 19 HTTP、164240 已知 Token、保守计费 0.361636 元、2 次完整构建、4 次定向，未知 usage 0。关联正式历史从 47 HTTP/7 次完整构建/0.886334 元累计到 **66 HTTP/9 次完整构建/1.247970 元**。其他任务的历史补丁诊断不混入这份账本。

准备 HTTP 已用满。A/B 全局剩余 17 HTTP 和 2 次候选构建额度不能恢复已结束的 Case 预算，也不能借给新 B 冒烟。本轮在固定 A/B 无候选的停止条件处结束，不追加实测或改动已冻结正式版本。

旧失败、旧账本、零消耗中间代次和全部新原始证据保留。两目录精确 SHA 索引、历史绑定哈希、冻结字节、受控凭据扫描和请求结算/构建清理均核验通过。本轮未 push、未合并 main、未官方上传。

## 尚未实施的下一步

先离线重放真实重复枚举、缺字段纠错、gap ID 边界、日志补证后的源码读取窗口及 Token 先耗尽的收尾。优先让已知合法路径转入首次源码读取，补齐诊断字段和登记动作，再同步阶段与 gap 观察。评估按实际最小 `finish` 请求容量提前收尾；保持准确失败反馈、可见原文、协议检查和硬预算。新正式修改需要重新回归、冻结与同 B 冒烟，不能复用本轮真实冒烟或恢复本轮 Case。

## 证据入口

- [本轮脱敏摘要](agent-finish-recovery-20261010T201021-summary.json)
- [准备与门禁原始摘要](D:/竞赛/build-bench/测试结果/schema-cysignals-stability-20261010T201021/summary.json)
- [准备证据 SHA 索引](D:/竞赛/build-bench/测试结果/schema-cysignals-stability-20261010T201021/evidence-index.json)
- [A/B 明确停止记录](D:/竞赛/build-bench/测试结果/deepseek-repair-workflow-20261010T201021/stop-condition.json)
- [B 逐轮诊断与后续问题](D:/竞赛/build-bench/测试结果/deepseek-repair-workflow-20261010T201021/B-diagnosis.json)
- [A/B 证据 SHA 索引](D:/竞赛/build-bench/测试结果/deepseek-repair-workflow-20261010T201021/evidence-index.json)
