# 原包构建的重启中断恢复

此入口只收尾已有、未修改原包的免费构建验收任务，不启动模型、Agent 或新构建。普通终态仍使用原有恢复接口。缺少回执或宿主 PID 消失本身不允许释放占用。

## 必需证据

- 原冻结批次、构建配置、请求、候选及原执行 Runner 的文件和提交保持一致。
- 同一 canonical 串行历史中已有成功的原生源码准备回执，绑定原树及旧 guest boot ID。
- 新鲜探测确认 VM/Engine 身份相同，当前 boot 不同，原声明创建时间早于本次 guest 启动；原 PID/start token 已失效。
- 既有 guest 两把串行锁均可取得，相关进程和活动容器为空，没有终态回执。
- 原脚本、依赖、镜像、QEMU、输入及已存在日志的身份再次核验通过。

无法取得证据时保留未知和占用。已有终态回执、仍有进程、版本或身份不匹配时拒绝此入口。此版本不支持 paid/Agent 任务的强制清理。

## 命令

在干净、已提交的新恢复 Runner 目录内执行。路径是占位参数；原请求与新恢复版本分别记录，不能热换原运行目录。

```powershell
python -X utf8 -B -m tools.evident_eval.vm_build_interruption prepare ORIGINAL_BATCH --vm-config ORIGINAL_CONFIG --attempt EXISTING_ATTEMPT --out NEW_RECOVERY_DIRECTORY --host VERIFIED_CURRENT_IPV4 --guest-audit PINNED_READONLY_AUDIT
python -X utf8 -B -m tools.evident_eval.vm_build_interruption recover NEW_RECOVERY_DIRECTORY
python -X utf8 -B -m tools.evident_eval.vm_build_interruption recover NEW_RECOVERY_DIRECTORY --commit
```

`prepare` 仅冻结本地证据。第二条默认只读：可以上传独立的核查 helper 和冻结计划，不修改任务声明。第三条保存原声明、追加中断审计，在原锁内把 guest claim 原子移入原有 `serial/completed/<attempt>.json`，再经新鲜探测更新宿主串行记录。不会制造 `receipt.json`。保留的 guest 历史仍参与旧 worker 的重复 attempt/candidate 检查，旧 worker 不会被缺失回执的 active claim 卡住。

新审计和原声明快照保留 root 所有权及 `0600` 权限。helper 在既有认证通道中返回这两份文件的原始字节和摘要，宿主校验后存档；不放宽权限以迁就 SFTP。若曾在 guest 归档后回传失败，用新恢复版本和新计划接续，保留旧版本、失败日志与既有审计。

DHCP 变化仅作为带 SSH 指纹和原 VM 身份的连接覆盖记录，不改原配置。计划绑定恢复代码的提交和文件；计划创建后保留该代码目录。若代码变化，应重新审查并发布新恢复版本，不能修改已发布计划。

相同命令可重复执行。guest 归档后宿主保存前、guest active 更新后归档前的中断均可接续；不会重复启动，也不会重复追加 completed 记录。恢复期间若另一个任务已经占用共享通道，则拒绝当前操作。

## 数据格式和含义

- `buildbench-build-interruption-plan-v1`：原执行版本、恢复版本、请求/原候选、证据引用和连接覆盖。
- `buildbench-build-interruption-guest-v1`：旧/新 boot、原声明身份、现场文件摘要和新鲜环境核验。
- `buildbench-build-interruption-evidence-v1`：原声明原文、guest 审计、已取回文件的绝对路径和 SHA256。
- `buildbench-build-interruption-result-v1`：恢复动作结果及上述证据引用。

结果示例的状态为 `infrastructure_interrupted`，`returncode` 为 `null`，`model_calls`、`new_Agent_runs` 和 `new_builds` 均为 0；不代表原包编译失败或成功。`complete_build_log: false` 表示只保存了中断时已存在的日志字节。没有终态回执，不编造退出码。计分工具只读消费已发布证据；未知 schema 和证据不足保持待定，单次基础设施中断不作为 Agent 修复失败。

```json
{"schema":"buildbench-build-interruption-result-v1","status":"infrastructure_interrupted","returncode":null,"original_raw_receipt":"absent_not_fabricated","new_builds":0,"new_Agent_runs":0,"model_calls":0}
```

此示例省略身份和证据字段，不能作为真实恢复记录导入。真实记录由命令生成。

## 免费回归

```powershell
python -X utf8 -B tools/runner_free_check.py
```

该检查禁止真实网络和未许可外部进程，使用隔离夹具和临时账本。故障注入不等于真实 VM 中断恢复。实际恢复须另存真实探测、声明、日志与最终共享状态。原十例 STOP、旧成绩和共享费用账本不由此入口修改。
