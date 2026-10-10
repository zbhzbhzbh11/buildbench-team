# Schema 纠错与 cysignals 本地启动门禁

Spec: D:/竞赛/build-bench/文档/Schema纠错与cysignals计时稳定性-DeepSeek自动修复提示词.md

继续 feature/fullfile-evident-success-first；BASE be625ca11e96d172ba1f9ea9fa7481f08a52398e。旧账本只读。本轮 6 HTTP / 3 元、两次 smoke 共享；4 次完整原树构建（至少保留两次最终控制）、12 次定向 doctest、3 个单变量方案。不运行 A/B，不 push。

## Task 1: Schema 与安全反馈

先添加两个诊断入口八值枚举、action-specific plan、Provider call_id 错误回执和压缩可见反馈的失败回归；运行并保留 RED。共享枚举和有限错误合同，不扩大 JSON Schema 子集；保持原 API 和 source 保护。Expected: 所有新增及既有正式回归零失败。

## Task 2: 纯验证与有限纠错

将旧捕获拒绝链缩成脱敏 fixture。先补同补丁逐次合法修订、相同错误限制、四次额度、防 ID/prose/排序刷新、纯验证无副作用与过期/策略负面回归。纯验证在 guard 前，拒绝键包含稳定语义，补丁键仍绑定行为与版本。每补丁四次纠错，上限不刷新。Expected: 真实离线事务只在完整合法候选写入；重复错误有限；正式及宿主全量零失败后进入计时调查。更新正式版本。

## Task 3: 宿主资源合同与计时对照

宿主先补配置与实际 Docker 参数一致、证据变更失效、观察器不污染输出、预算新版本 12、生产持续门禁回归。先外部观察 quota/cpuset/throttle/load，再按预先固定 bare/pari、有/无观察矩阵测量；不修改原测试。只在证据指向时变一个资源变量，保留全矩阵。Expected: 参数、环境摘要、门禁同一配置，未知根因如实记录，有界缓解需对照证据。

## Task 4: 新鲜回归、审核、提交冻结及 DeepSeek

Windows 与 Linux/Python 3.11 正式/宿主零失败；一次新上下文只读终审与一次修复 pass。每次提交前更新仓库外开发进度。提交并冻结 B/schema/知识/输入/模型/预算/账本后，使用实际正式 controller 和 DeepSeek native 真实编辑、独立 finish；失败保留，最多两尝试合计 6 HTTP。Expected: 同 B 真实 smoke 通过；若代码改动无法重测则停止。

## Task 5: 最终控制与生产 case-ready

同最终配置两个独立可信原树固定顺序完整构建；任一提前失败停止，不挑成功对。真实 bb check/package 逐文件匹配并敏感扫描。生产 case-ready 及 prepare --prepared-from/freeze/A/B/validate 持续门禁离线验证；列出固定 A/B 的未来命令与另需预算，本轮不运行。Expected: 同 B smoke、双因果控制、回归/包/账本绑定有效才 local_case_tests_can_start=true。

## Review Focus

错误参数 call_id 配对、压缩后反馈；Provider 拒绝不可恢复执行无效 decision；纯验证不追加记录；四次额度与两次相同拒绝区别；修正不能绕过策略/事务/版本；实际配置与冻结一致；case-ready 不能绕过或复用旧配置 smoke/控制；观察器不改变信号/stdout；历史预算不变。
