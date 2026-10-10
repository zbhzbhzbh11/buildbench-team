# cysignals 前置解阻验证

本轮已按明确停止条件结束，本地真实 A/B 不能启动。代码提交 2d39434cb3b0c21bd8209c543f6bb6fb7a562b44，只改宿主工具和回归。正式 Agent 保持 0.4.4；没有改原树、知识库或数据集，没有 push、A/B、候选构建或官方评测。

## 已完成

宿主增加非缓冲日志、清理前固定测试文件采集、构建配置进入实际环境摘要。采集失败保持原退出码和 verification_status。独立 interface-freeze/smoke 使用正式 controller、Provider、工具与事务，共享 6 HTTP/3 元/最多两次冒烟账本。新的真实准备入口要求不同计量 attempt、不同原树目录的两次因果控制，并持续绑定同 B 冒烟和全部冻结证据。

一次只读终审发现的账本重置、重复控制、生产门禁未接入三项 Important，均完成失败回归和修复。本轮没有遗留 minor。

| 新回归 | 执行 | 通过 | 跳过 | 失败 |
| --- | ---: | ---: | ---: | ---: |
| Windows Python 3.11 正式 | 218 | 214 | 4 | 0 |
| Windows 宿主 | 49 | 48 | 1 | 0 |
| Linux Python 3.11 正式 | 218 | 217 | 1 | 0 |
| Linux Python 3.11 宿主 | 49 | 49 | 0 | 0 |

Windows 的平台跳过由 Linux 覆盖。Linux 首轮宿主因镜像缺少 git 出现两项环境错误，已保留；仅在隔离测试容器补齐 git 后通过。未重新安装完整目标包依赖来跑单元测试。

实际 bb check/package 通过。41 文件、127224 字节，逐字节匹配受测快照，SHA-256 为 33712e8ba01374541912490596d3fc0678014e4042d1a5af3ce2f2948e0db5ec。正式代码未改，因此与上一交付包相同。首个 package 失败是输出路径未挂载进官方工具容器；保留退出 2 后使用工具正常挂载的 dist 独立文件打包，再复制到新结果目录。没有修改 Runner/bb。受控凭据字节扫描覆盖全部新原始证据和 ZIP，未发现泄漏。

## 真实冒烟与控制结果

DeepSeek profile 为 deepseek-flash、https://api.deepseek.com、Responses native、reasoning.effort=none、非流式。[官方价格](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/) 于 2026-10-10 核对，按高峰非缓存输入 2 元/百万 token、输出 8 元/百万 token 保守计量。

本轮真实合成冒烟 1 次，6 HTTP 全部已发送并有 usage：输入 50906、输出 2927，共 53833 Token；费用估算 0.125228 元，未知用量 0。模型实际读取 probe 和初始日志，但三次 apply_edits 均被拒绝，磁盘仍为 before，没有独立 finish。终止为 case_http_limit_exhausted，interface_passed=false；不能把离线成功或口头候选算真实通过。

首个候选诊断 stage 不合法；下一次修改 stage 后漏掉 candidate_plan；随后完整候选触发 edit_correction_limit。当前工具 schema 的 stage 只有 string，没有运行时八个可选值。离线捕获动作回放复现同样拒绝链；在新离线 fixture 中使用同一个完整合法候选，可经真实事务把 before 改为 after 并 finish。这个 scripted Provider 回归实际 HTTP 为 0，不是新冒烟。调查 fixture 曾将运行上限设为 3，提前触发收敛读取门禁，失败记录也保留；恢复与真实运行相同的 6 次上限后两项离线回放通过。

3 次完整原树构建均计量并清理。诊断构建与 final-1 通过前序 doctest/example 后复现初始 help2man；final-2 在 pari pselect.pyx:98 的时间窗口断言失败，实际 2.069555759 秒，期望 0.9–1.9。两次最终控制的输入、配置、镜像、依赖与环境身份相同但停止阶段不同，触发不稳定复现停止条件。[根因证据](cysignals-preflight-evidence-20261010/root-cause.md) 区分已证实断言失败、输出丢失与未证实的调度/信号原因。

## 账本与终态

| 运行 | HTTP | 完整构建 | 费用估算（元） |
| --- | ---: | ---: | ---: |
| 历史 20261009T221525 | 16 | 1 | 0.250018 |
| 历史 20261010T100514 | 0 | 1 | 0 |
| 本轮 20261010T113220 | 6 | 3 | 0.125228 |

两个历史账本及证据 SHA 仍匹配；关联累计 22 HTTP、5 构建。不是重置旧预算。定向测试 7/8，含一次无效观察器假失败；正式根因修复方案 0/3。剩余 HTTP 0、费用预留 2.874772 元、构建 1、定向测试 1，停止条件优先，未继续消耗。

```text
root_cause_status = unresolved
initial_failure_reproduced_twice = false
deepseek_synthetic_smoke_passed = false
local_case_tests_can_start = false
real_AB_status = not_run
real_candidate_verified = false
official_ready = not_checked_this_run
```

case-ready 的实际 CLI 检查退出 1，未生成许可清单。官方 rc.3 旧 ready 退出 5 的证据及禁网/缺少受支持配置注入限制未变，本轮不重跑、不称 ready。

原始证据为 D:/竞赛/build-bench/测试结果/cysignals-preflight-unblock-20261010T113220；WSL 独立目录为 /home/han/cysignals-preflight-unblock-20261010T113220。[摘要及 SHA 索引](cysignals-preflight-evidence-20261010/summary.json) 保留全部成功、失败与历史关联。

下一轮需要用户决定是否扩大到正式工具 schema/纠错反馈，并授权新的受限模型与资源判别预算。建议先原树不改、单变量调查 CPU 限额/宿主调度与时间断言，再通过同 B 的真实冒烟和两次控制。[后续 A→B→验证命令和额外额度](cysignals-preflight-evidence-20261010/future-commands.md) 已列出，本轮均未执行。
