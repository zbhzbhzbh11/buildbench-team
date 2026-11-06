# 联合预留压缩补救的离线验证（2026-11-06）

旧控制器的提前收尾已复现。单次普通请求能容纳时，旧投影循环就会结束。随后普通请求加 `finish` 的联合预留不足，控制器直接发仅含 `finish` 的请求。新接线在锁定收尾前试原有投影档位。xsimd 和 Core 的两个历史 D 状态均能在原预算下组装可发送的普通请求。两例都没有有效假设，`decision-evidence.2` 均回退，**接线得到验证，证据关联选择收益仍未测到**。

## 接线与边界

- `BB_AGENT_JOINT_DELIVERY_PROJECTION=1` 只启用 direct delivery 的联合预留补救，默认关闭，和 `BB_AGENT_DECISION_EVIDENCE_SELECTION` 独立。启用身份 `joint-delivery-projection.1` 绑定上下文容量。启用与关闭的 checkpoint 不能互相恢复，启用时保留已锁定的收尾。关闭时保留旧请求及旧 checkpoint 格式。
- 普通和 `finish` 单次均可容纳，且联合 Token 或金额预留不足时，才考虑补救。复用 1、0.6、0.3 和最近 2、1、0 组的既有档位及 2048 字节下界。跳过本轮已试档位，旧投影和补救合计最多试三档。原 120000 字节门槛、模型输出上限、预算估算、30 轮和 1200 秒配置沿用原值。
- 试算复制上下文、可见证据和 Hosted Provider 的原生调用 ID 去重状态。只有当前候选版本中实际出现在序列化历史里的原文可授权编辑。同步假设可见性后，重新完整序列化普通和 `finish` 请求，再核对联合余量。全部失败、剩余调用不足或时间紧时，保留原 `finish` 报文和正式观察状态。真正的证据或预算状态错误仍报告错误。
- 派发前复查确切报文、联合费用和调用余量，再走原有实际预留和期限检查。实际预留失败时停止，已取得的未发送单边预留按原路径取消，试算权限不会提交。审计分别记录试算、选中、采用和开始发送。试算不记模型调用或费用。
- 本地计费账本按两条各自合法的请求合计原费用公式。普通输出上限 16000 与 `finish` 上限 1024 可同时预览，单次上限没有变化。

## 固定状态回放

P0 为旧收尾和旧选择。P1 开新接线并继续旧选择。P2 开新接线并启用 `.2`。每组三版共用一个归档状态，使用当时的时间字段、原生工具、消息前缀、剩余 Token 和冻结序列化。六个末轮 P0 的原发送体 SHA256、输出上限和联合预留字段全部重现。原请求、上游请求及响应和代理结算记录逐条绑定。共 225 项回放来源与两份封存归档逐字节相同。

| 固定状态 | P0 | P1 模拟 | P2 模拟 |
| --- | --- | --- | --- |
| xsimd D 第 10 次，剩 208258 Token | 普通体 112024 B，联合差 25451，只发 `finish` | 第 2 档通过。普通体 92215 B，联合余 14199，保留 319/370 行 | 第 1 档通过。普通体 97643 B，联合余 3343，保留 370/370 行。`no_hypotheses` |
| Core D 第 13 次，剩 155689 Token | 普通体 89982 B，联合差 33935，只发 `finish` | 第 3 档通过。普通体 57401 B，联合余 31259，保留 94/194 行 | 与 P1 报文字节相同。`no_hypotheses` |
| Digest D 七条 | 联合均足够 | 逐条原报文相同，无试算 | 逐条原报文相同，无试算 |
| EEGdev D 七条 | 联合均足够 | 逐条原报文相同，无试算 | 逐条原报文相同，无试算 |
| Node RE2 D 五条 | 联合均足够 | 逐条原报文相同，无试算 | 逐条原报文相同，无试算 |
| Core A 第 9 次，附加历史对照 | 旧投影历史 119419 B，实发 133949 B 的 `finish`。投影前普通体保守下界 162579 B | 投影前假设可见性不足以精确重建 | 有原记录 H1，缺活动焦点及问题关联，未用于 P2 比较 |

| 补救样本和模式 | 历史上限 / 最近组 | 历史 / 普通体 / finish 体（B） | 普通 / finish 预留（Token） | 联合余量 | 结果 |
| --- | --- | --- | --- | ---: | --- |
| xsimd P1 | 120000 / 2 | 78468 / 99796 / 91377 | 116308 / 92913 | -963 | 继续试算 |
| xsimd P1 | 72000 / 1 | 70636 / 92215 / 83796 | 108727 / 85332 | 14199 | 采用普通工具 |
| xsimd P2 | 120000 / 2 | 76315 / 97643 / 89224 | 114155 / 90760 | 3343 | 采用普通工具 |
| Core P1、P2 | 120000 / 2 | 54561 / 76119 / 67701 | 92631 / 69237 | -6179 | 继续试算 |
| Core P1、P2 | 72000 / 1 | 51936 / 73634 / 65216 | 90146 / 66752 | -1209 | 继续试算 |
| Core P1、P2 | 36000 / 0 | 35561 / 57401 / 48981 | 73913 / 50517 | 31259 | 采用普通工具 |

采用的四个试算均保留两例各自的三个初始错误日志锚点。xsimd 的 11 个当前源码路径和 15722 个已观察字符、Core 的 7 个路径和 8291 个字符仍有精确源码依据。原生调用与输出配对通过校验。成功对照的 19 条实际发送均在原联合容量内，正文、工具表及输出上限逐条字节相同。补救分支未运行，可见性沿用原请求路径。较早请求缺逐轮权限快照，兼容性核对以原始报文和原生回执为依据。

P1 对 P0 证明这两个状态可以避免本次容量型强制收尾。P2 对 P1 显示 xsimd 在 `no_hypotheses` 回退下的报文和日志保留差异，以及 Core 的完全相同结果。后续模型响应会因请求变化而变化，离线回放在分歧点停止。若要测关联排序效果，需要自然触发压缩且有真实、当前版本匹配的假设引用。五例历史分数仍见 [原续接报告](real-validation-continuation-20261106.md)。

## 测试和重现

用实际冻结 A/D 控制器跑两个定向用例，分别重现普通工具只剩 `finish` 和旧投影后没有尝试更紧档位。修复后新增定向用例 23 项，涵盖三档失败原字节收尾、无需补救的成功路径、末轮及时间限制、缺假设和焦点回退、脱敏原文与编辑权限、同步后报文变大、预算变化和 checkpoint 配置身份。最终受保护回归 341 项，332 通过、9 明确跳过，包含新增用例、预算和直接交付回归。测试和回放禁止网络及外部执行。

```powershell
Set-Location 'D:/竞赛/build-bench/测试结果/evidence-decision-real-had-20261106/publish'
python -B tools/run_decision_v2_checks.py
@'
from runpy import run_path
import unittest
run_path("tools/run_decision_v2_checks.py")
unittest.main(module="src.tests.test_joint_delivery_projection", verbosity=2)
'@ | python -B -
wsl.exe -d Ubuntu-24.04 -u han --exec /usr/bin/python3 -B '/mnt/d/竞赛/build-bench/测试结果/evidence-decision-real-had-20261106/publish/tools/replay_joint_delivery_projection.py' --base-root /home/han/buildbench-evidence-real-had-20261106 --continuation-root /home/han/buildbench-evidence-real-had-20261106-continuation-after-readback
```

H 仍冻结于 `37c306b11f87071e0bafb63a1b6ec446865cbdb9`，运行包 SHA256 为 `b919fc08590fbc63a97c5212835a22fb044732e64848dd9917e02c07fa081452`。历史 A/D 运行包 SHA256 为 `a5cb068da3b306ac47349ad0289f6f55d7e311a2ba393ee2ceca640679fe0133`，来自 `5aa6a48`，其 Agent 树与算法提交 `b5bfcd5` 和报告提交 `7509e73` 相同。历史控制器 SHA256 为 `eb3dfc5d91fbdc13b78dcb32edacca8d546216db7fac1770b2fde26b2134177f`。本轮不修改 `decision-evidence.2`、证据投影实现、提示词和预算公式。

D 盘 `测试结果/evidence-joint-delivery-projection-20261106` 保存 `source-identity.json`、`sealed-input-identity.json`、`frozen-red.log` 和 `protected-full-final.log`。逐档与逐请求结果为 `archive-replay-final.json`，SHA256 `9b45e6477ebb3d9f415616d916ef154a212d43e2c22b57d6f63843a88bb95b33`。

本轮真实模型请求、真实 Case 构建、官网操作和费用均为 0。实验开关维持默认关闭。
