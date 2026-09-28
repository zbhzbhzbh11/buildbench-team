# 0.4.3 旧环境复用与真实 Case 验收

日期：2026-09-27。用户授权恢复旧环境、复用原有模型和构建镜像。真实验收结果为 `verified_success`：原始失败已复现，第 1 轮模型候选构建成功，4 个必需软件包的名称、目标架构及哈希检查通过。

项目内已保存 [最终报告](validation-evidence/cysignals-20260927/loop-result.json)、[实际补丁](validation-evidence/cysignals-20260927/cumulative.diff)、[原始构建日志](validation-evidence/cysignals-20260927/baseline-build.log) 和 [修复后构建日志](validation-evidence/cysignals-20260927/repaired-build.log)。

## 复用对象

- 恢复入口：Windows 项目 `文档/启动或修复BuildBench环境.ps1`。
- WSL：Ubuntu-22.04；原生工作目录 `/home/wzy/buildbench/`。
- Docker Engine：27.3.1；恢复后 WSL 集成与 Starter Kit doctor 通过。
- 模型：原 `/home/wzy/.config/buildbench/novacode-env.sh`，独立密钥文件权限 0600。未更换服务或模型，未将密钥写入代码、文档、构建容器或 ZIP。
- 公开 Case：`launchpad-focal-arm64-amd64-cysignals-efa90da21cf9`，目标 Ubuntu Focal amd64。
- 构建镜像：`sha256:b20cacee80089bc861c3d36b02de52698e8dce47cc2b942dac50b3abe7d21cd3`。
- 原有解包镜像：`sha256:eda3eb239d3be9c44e68dddffde482235abf0332124b0d6ea20516eddc98754a`。
- 镜像来源报告：`/home/wzy/buildbench/local-validation-runs/20260923T064024Z-launchpad-focal-arm64-amd64-cysignals-efa90da21cf9-108462/report/validation-result.json`。

没有从历史 repaired/source 取代码。公开 `.dsc` 及相关归档按校验清单检查后重新解包，构建使用独立副本。所有依赖均来自已有镜像，没有重新构建环境或在线安装软件包。

恢复入口按既有机制备份两次已知失效 Socket，并正常重启 Desktop 一次恢复集成。备份后缀为 `20260927-122235` 和 `20260927-122421`；没有强制结束进程、重置 Docker 或删除旧镜像/卷。

## 接线发现及处理

1. 首次运行 `043-cysignals-20260927` 已真实复现 help2man 失败，但官方 `/<<BUILDDIR>>/包名/` 与本地 `/build/source/` 被比较器误判为不同。模型尚未调用。已修正通用构建根路径归一化，仍保留相对文件名和诊断，低分包装错误不能掩盖不同根因。
2. 第二次 `043-cysignals-20260927-r2` 接通真实模型，4 次请求尝试、9 次读取工具后触发默认全局保守预算，未修复。旧配置单轮已有 1,000,000 保守单位，而新版全局默认只有 240,000。该次是接线/预算探测，不是正式对比实验；未来固定预算评测中，预算耗尽必须计为未修复。
3. 第三次 `043-cysignals-20260927-r3` 显式使用旧配置已有的 1,000,000 保守单位，由全部轮次共享；最多 30 次请求、3 轮，时间上限不变。已修正 stdout/stderr 合并顺序和打包阶段识别，显式保留测试开启及原有 OMP 线程参数；Docker 命令禁止拉取镜像。

三个运行目录均保留，不覆盖前两次记录，不把对接中断报告为 Agent 修好。

第三次构建本身退出码已为 0，但制品检查容器的 `/tmp` 位于只读根文件系统，导致 `dpkg-deb` 检查报错。已为此检查增加独立 tmpfs。通过 `tools/finalize_pending_verification.py` 查询同一已结束任务补齐检查：只允许这一项检查器差异，冻结控制器及 Agent 源码必须完全一致，原实现摘要、候选、环境和预算校验仍保留。没有再次调用模型或提交构建；审计见 [制品检查恢复记录](validation-evidence/cysignals-20260927/artifact-verification-recovery.json)。普通恢复仍禁止实现变更。

## 真实结果

| 项目 | 结果 |
|---|---|
| 原始源码构建 | 退出码 2，help2man 错误与公开日志匹配 |
| 模型修复 | 1 轮，10 次请求尝试，21 次读取工具 |
| 修改文件 | `debian/adhoc/wrappers/cysignals-CSI`，改为显式 python3 启动原脚本并正确引用参数 |
| 候选干净构建 | 退出码 0；没有跳过测试或伪造产物 |
| 必需制品 | 4 个 .deb；两个 amd64，两个 all；名称及 SHA-256 检查通过 |
| 最终源码 SHA-256 | `6e32c6a4cb349f1f25503464322bc391842f695a0427c3fa0f081ba52fda4b81` |
| 保守预算用量 | 503,884 单位，不是实际计费 Token |
| 结果墙钟 | 467.193 秒，含制品检查修复/恢复等待，不可直接用于性能对比 |
| 凭证泄漏检查 | 运行目录与最终代码副本通过原有已配置密钥扫描 |
| 官方评测 | 未执行，official_score=false |

本次首轮成功，所以没有真实触发“候选失败后进入第 2 轮”的分支；该分支仍以离线测试为证据，不把首次成功冒充多轮失败重试已经真实验收。

## 最终运行位置

- 冻结实现副本：`/home/wzy/buildbench/my-agent-0.4.3-live-20260927-r3`。
- 最终可复用代码副本：`/home/wzy/buildbench/my-agent-0.4.3-verifier-20260927`，包含制品检查 tmpfs 修复；新运行应使用这一份。
- 校验/解包输入：`/home/wzy/buildbench/local-validation-runs/043-cysignals-20260927-inputs`。
- 真实运行：`/home/wzy/buildbench/local-validation-runs/043-cysignals-20260927-r3`。
- 完整结果：该目录 `final/loop-result.json`。
- 实际构建日志：该目录 `builds/000/build.log`、`builds/001/build.log` 等。
- 下一轮输入：该目录 `rounds/002/input-state.json` 等；不存在即未进入对应轮次。

WSL 和缓存镜像、冻结代码副本已经存在时，可用以下命令另开一次运行。运行目录必须是新的，不要覆盖已有验收记录。

此命令已按用户要求更新为 200 万全局上限；原 cysignals 验收的实际预算仍是 100 万。历史冻结代码副本不覆盖，新预算代码使用新的原生 WSL 副本。

```bash
cd /home/wzy/buildbench/my-agent-0.4.3-budget2m-20260927
set +u
source /home/wzy/.config/buildbench/novacode-env.sh
set -u
export BB_DEV_LOOP_MODEL_TOKEN_BUDGET=2000000
bash tools/run-iterative-development-case.sh \
  --source /home/wzy/buildbench/local-validation-runs/043-cysignals-20260927-inputs/source \
  --log /home/wzy/buildbench/local-validation-runs/043-cysignals-20260927-inputs/target-failure.log \
  --case-json /home/wzy/buildbench/local-validation-runs/043-cysignals-20260927-inputs/case.json \
  --build-profile /home/wzy/buildbench/local-validation-runs/043-cysignals-20260927-inputs/build-profile.json \
  --run-dir /home/wzy/buildbench/local-validation-runs/043-cysignals-another-new-run
```

Python 3.11.9 的已有官方 Agent 镜像内已通过 54 项宿主/数据测试与 57 项原有 Agent 测试，共 111 项。该回归不是官方 Example Case 验收，也不是修复率实验。

后续 200 万预算修改增加了 4 项测试，当前总计 115 项通过；这只是配置回归，不改变上述历史真实验收结果，也没有再次调用模型。

## 结论边界

本次只验收一个公开 Case 的开发闭环。即便本地构建成功，也不代表隐藏集得分或总体修复率提高。正式 ZIP 入口仍保持单轮协议，宿主真实构建循环不进入提交包。
