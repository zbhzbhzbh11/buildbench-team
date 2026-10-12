# FullFile-EvidenT 0.4.11 诊断纠错离线验收

继续 feature/fullfile-evident-success-first，起始 e14d668，工作树干净。
本轮新增真实HTTP=0，目标完整构建=0。历史累计84HTTP/10构建/保守1.586818元只读保留。

## 已完成

确认完整调用链：原生Provider拒绝risks数组，只留下合法edits的recovery_decision用于失败计数；controller将这次未执行的解析拒绝标为protocol。workflow.observe原先无差别加入pending_recovery，planner随后放弃诊断纠错范围。拒绝本身没有执行源码事务。

- agent/src/repair_workflow.py按可信的执行阶段区分：protocol解析拒绝不新增源码恢复路径，结构化纠错、失败计数、已有恢复集合及事务锁存保持。未知或真正tool/事务失败仍保守遵守原恢复规则，未按错误文案或整个request类别猜分类。
- agent/src/request_planner.py将本次序列化上下文的expected_next_actions与实际wire和allowed_tools对齐。合法范围仍是record_diagnosis、apply_edits、finish；没有缩成两工具，没有强制编辑。
- 新增原生集成测试及脱敏六动作fixture。使用新临时账本，经过Provider解析、controller、observe、level2重建/压缩和实际请求序列化。覆盖非法诊断未接受/未写入、三工具一致、合法纠正后编辑和独立finish、先有真实恢复再schema拒绝、版本/原文/可见性补读、最后请求与Token不足收尾。
- 正式版本0.4.11。agent.yaml、src/__init__.py与README一致；Tool schema、risks类型、安全策略、预算、时钟服务、Validator和构建配置未改。

## 进行中

本轮离线验收已完成，结果报告和代码本地提交后核对。所有测试输出、原始RED、中间RED及额外环境失败均保留，未使用历史通过记录代替本轮重跑。

| 本轮实际回归 | 数量 | 跳过 | 退出码 |
| --- | ---: | ---: | ---: |
| 原始集成RED | 12 | 0 | 1：5失败、0错误 |
| 修复恢复分类后的中间RED | 12 | 0 | 1：4条上下文提示不一致 |
| 定向GREEN | 12 | 0 | 0 |
| Windows Python3.11.7正式Agent | 358 | 4 | 0 |
| Linux managed Python3.11.9正式Agent | 358 | 1 | 0 |
| WSL Python3.12.3正式Agent兼容回归 | 358 | 1 | 0 |
| Windows受影响宿主 | 82 | 3 | 0 |
| WSL受影响宿主 | 82 | 0 | 0 |

Windows跳过四项Linux已执行的链接权限/POSIX模式测试；Linux跳过Windows junction测试。Windows宿主跳过Linux shell行为及两项Linux实际采样测试，WSL宿主全部执行。实际命令、Python/平台/镜像身份及逐项跳过理由见离线证据的attempted/result与完整日志。

额外在managed Agent镜像中尝试宿主82项时，两项报FileNotFoundError: git：test_clean_replay_checks_full_source_and_file_creation、test_replay_preserves_executable_mode_and_refuses_links。该镜像用于Agent，缺少宿主Git。原失败保留，实际宿主WSL完整82项已通过，没有安装Git、改镜像或改Validator。

实际bb check与bb package均退出0，只验证与打包，未运行ready。原生快照、五份最终回归记录的代码映射、当前工作树及ZIP的57文件逐字节一致；manifest/程序/README为0.4.11。ZIP SHA256为6d799e6ad4c552b19ae3887010ea92b8e41a9bcc675c1da4a074e6191188ec9f。不包含密钥、运行账本、缓存或历史实验目录；六动作测试fixture只由测试读取，不注入正式任务指令。

离线原件为tmp/inline-diagnosis-offline-20261012T120616Z，已闭合封存到测试结果/inline-diagnosis-offline-20261012T120616Z，80个索引条目/82文件，来源和副本逐字节相同。索引SHA为a5c2dba4896f5f65b0c41058073d24d3a669352cfde4317a592ba52fa395e92e。原始RED为tmp/inline-schema-recovery-red-20261012T115756Z，同时完整复制到本轮封存。旧停止索引、旧账本和累计在本轮前后SHA相同。独立代码审查未发现阻断问题；新增12项及相关既有87项独立验证通过。

## 未完成

本版未运行真实DeepSeek、新实验世代/冻结/生产计时门禁、三例case-ready或候选目标构建。离线通过不是冒烟通过，不是Case修复成功，也不是比赛就绪。未运行bb ready、三例、24例、官方上传，未push、PR或合并main。

## 下一步

下一次真实冒烟需另行授权：“允许新增一次独立 DeepSeek 冒烟，最多 6 HTTP、3 元；须新冻结并通过计时门禁，失败即停止，三例预算不增加。”

本次已耗尽准备6次不复用、不借三例预算。新版本需要新实验世代及新冻结，保持100ms门禁；旧原树是否可继承须按原协议重新核验，不默认沿用。新真实冒烟通过后才考虑原定三例，24例另行确认。
