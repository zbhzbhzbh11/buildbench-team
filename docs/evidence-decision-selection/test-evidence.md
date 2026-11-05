# 免费检查与失败证据

仅使用标准库、合成源码/日志和脚本Provider。没有调用真实模型、连通性探测或Case构建。

## 基线

修改前执行：test_058_context、test_060_hypotheses、test_060_projection_allocation、test_060_projection_boundaries、test_060_edit_reason_retention。
结果：67项，全部通过（123.099秒）。

## 先失败再实现

- 证据压力夹具先发现预算6500下原算法偶然仍能塞入短源码；将测试改为实际复现缺口的4500字节，并在原算法上确认关键early.c缺失。这是夹具校准，不是实测修复率。
- 新策略6项初次运行：5项因project不接受decision_evidence_selection而报TypeError；夹具校准后同接口缺失仍可复现。实现后6项全部通过。
- 配置3个测试方法先因缺字段、非法值未拒绝和入口未传参失败；实现后与既有配置检查共14项通过。
- 控制器4项初次运行：run不接受decision_evidence_selection，5个子场景报TypeError。接入后2项夹具因本地回执使用inquiry_probe.evidence_ids而非hosted顶层evidence_ids报KeyError；修正夹具同时兼容两种既有回执结构。
- 原文可见性初次计算早于投影JSON刷新，日志明明已选择却报omitted；直接以实际log_evidence与完整原生组计算，6项变绿。
- 首次综合新检查：13项全部通过（45.730秒）。恢复后只发一次脚本finish，已提交编辑不重复执行；配置切换和启用后的预算变化拒绝旧checkpoint。

## 复检

从独立工作树根目录运行 `python tools/run_decision_selection_checks.py`。
该脚本将TEMP/TMP固定在本工作树D盘目录，并通过Python审计hook禁止socket连接、DNS及真实子进程。
最终结果与额外边界RED/GREEN记录将在提交前补充。

`bb check`、`bb ready`、Smoke、软件包完整构建、真实修复成功率：本轮未运行/未测。没有就绪或修复成功声明。

## 额外边界与审阅RED/GREEN

- 独立7项边界测试初次5项通过，2项（3个子场景）失败：完整原生组日志被重复展示；当前问题关联旧理由未优先。修正后13项选择/边界测试通过。
- 独立代码审阅发现实际read_file/read_lines缺end_offset，新回归先产生4个KeyError；历史原文审计缺raw_visibility产生1个KeyError。修正后15项纯选择/边界测试通过。
- 开发CLI启动测试完全mock，启用时漏传开关的断言先失败；修正后2项通过，关闭字典仍与基线相同。
- 首次受控相关回归242项：233通过、3个Windows/POSIX跳过、6项被runner禁止所有子进程的审计hook拦截。完整输出保存在regression-harness-blocked.txt。6项是既有进程崩溃、junction和OS探测测试，未运行其子进程，不视作产品失败或通过。最终有界复检显式跳过这6项，继续保持禁止子进程。

## 最终结果

最终执行python tools/run_decision_selection_checks.py：246项，237通过、9跳过、0失败，243.089秒。输出保存在regression-output.txt。9项包括6项明确排除的既有子进程/平台检查及3项Windows/POSIX限制；不声称这些已验证。
独立执行python tools/offline_decision_comparison.py：32组，15改善、13相同、4退步；关闭32/32精确相同，硬检查0失败。
compileall静态编译和git diff --check通过。没有运行真实接口、Case构建或Smoke。
