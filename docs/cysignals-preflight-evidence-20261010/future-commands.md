# 后续命令和额度

本轮没有 case-ready.json，准备门禁实测拒绝。以下是已通过 CLI help 核对的命令形式，不能用本轮失败的 20261010T113220 运行来授权 A/B。必须先在新授权范围内解决稳定性并获得同 B 的真实冒烟，生成可验证的 case-ready.json。

后续独立 A/B 的额外额度：3 元保守预留；A 最多 12 HTTP、B 最多 12 HTTP，各 80000 Token、600 秒、输出 4096。现有全局账本硬上限 30 HTTP，A/B 阶段实际合计最多 24；新账本保留与前置证据关联。候选完整构建最多 2 次、并发 1、各 1800 秒，分别先干净重放和源包往返。复用已绑定两次原树控制，不复用候选产物。

在 WSL han 中，批准的新前置运行 ID 由调用者填入 approved_preflight_run_id。下面赋值没有在本轮执行。ab_run_id 必须是当时的新时间戳。

```bash
cd /mnt/d/竞赛/build-bench/buildbench-team
ab_run_id=$(date +%Y%m%dT%H%M%S)
# 设置 approved_preflight_run_id 为新通过且冻结的前置运行 ID。
python3 -B -m tools.deepseek_repair_workflow_experiment prepare --run-id "$ab_run_id" --prepared-from "$approved_preflight_run_id"
python3 -B -m tools.deepseek_repair_workflow_experiment freeze --run-id "$ab_run_id"
python3 -B -m tools.deepseek_repair_workflow_experiment A --run-id "$ab_run_id"
python3 -B -m tools.deepseek_repair_workflow_experiment B --run-id "$ab_run_id"
python3 -B -m tools.deepseek_repair_workflow_experiment validate --run-id "$ab_run_id"
```

prepare --prepared-from 校验两次控制、当前源码/输入/配置、同 B 冒烟、离线回归、包一致性与所有证据摘要。freeze/A/B/validate 持续检查同一准备清单。接口 freeze 或旧 delivery-freeze 不能替代这些门禁。A 固定 bc0d9a326ef73df7581ff671f811becded196d73；B 来自批准准备清单，禁止静默切换 HEAD。

本轮第二次冒烟未执行：6 HTTP 已耗尽；剩余第二个运行槽和 2.874772 元不能恢复请求额度。下一轮若修正式 schema 或纠错反馈，必须新授权范围和独立账本，不更改本轮限额或抹掉失败。
