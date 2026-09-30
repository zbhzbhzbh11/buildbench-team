# Build-bench Full-File（比赛适配版）阶段评估

更新：2026-09-30。对象：公开 Development Cases v0.1 的固定 200 例。当前结果是可复核的离线与协议结果，**不是论文成功率复现，也不是 200 例真实模型成功率**。

## 输入与实现

```mermaid
flowchart LR
  A[公开 ZIP / manifest / .dsc] --> B[SHA-256 与 200 例清单审计]
  B --> C[Linux 原生文件系统隔离工作区]
  C --> D[dpkg-source -x → work/repo]
  D --> E[动态架构提示词 + 失败日志]
  E --> F[模型选择列表 / 读取 / 完整文件写入 / 结束]
  F --> G[控制器校验路径和预算、记录证据]
  G --> F
  G --> H[最终 work/repo + agent-result.json]
  H --> I[外部目标架构构建 / Development Validation]
```

论文 [arXiv:2511.00780v2](https://arxiv.org/abs/2511.00780) 用 268 个包、MCP 工具和 OBS 构建反馈多轮修复；公开 `client.py` 和 `server.py` 也包含打包、上传 OBS、检查构建结果。比赛当前 v0.1 协议的 Agent 每 Case 运行一次，直接交付 `/workspace/work/repo`，托管构建反馈仍是未来功能。本实现保留模型选择工具、执行、反馈、完整文件写入的核心循环；源包解包、重新打包及目标构建都放在 Agent 运行前后。论文目录无明确源码许可证，因此参考设计并独立编写。论文模板固定 x86_64→aarch64 的描述也改为按 Case 元数据生成；仅官方 Hello 类无架构元数据时使用未指定方向。提示词版本 `paper-fullfile-competition.1`，模板 SHA-256 `2b7ec3d9b030af13fa39ea29a5e27ff36e00ab1e6f3b63efdfa04bf29176e6dc`；每例最终渲染提示词 SHA-256 写入结果。

官方 [提交规范](https://aiops-lab-nku.github.io/BuildBench/submission.html) 要求提交可运行 Agent ZIP、`work/repo` 最终状态及 `agent-result.json`；`bb check` 不是构建成功。Development Validation 页面当前要求 ZIP 根目录 `manifest.json`，每例 `cases/<id>/worktree/input/`，可用展开源码树或完整重建 .dsc；ZIP 不支持源码符号链接，此时必须用源包格式。平台验证与 Agent 内 OBS 工具不是同一反馈机制。官网页面为 `development-recommended-v1`，上传授权尚未建立。

## 数据与固定样本

- ZIP SHA-256：`94372a28dbd81ece8f5007b83ec4b4ff1b0590de43a528be4461ae7f2bbd675d`；manifest SHA-256：`375ce50f7a7ea1ae2d6ff868d0b82ff4564c447db05abbdcb2b24d6aec9351c3`。`fixed_regression.py validate --verify-source` 校验源归档内容通过。
- 真实 200 例：x86_64→aarch64 100 例，aarch64→x86_64 100 例。`regression/full_cases.json` 冻结完整清单，其 SHA-256 是 `529fe5fd44be73a2bf2cf076a38b30040b1c8ec2ef6363277d7337ddc55b33f6`。另分支的 24 例清单已选择性移植，两个方向各 12 例；运行器按此固定清单执行，不根据结果换例。
- 两个方向的预选样本定为 `launchpad-focal-arm64-amd64-cysignals-efa90da21cf9`（aarch64→x86_64）与 `launchpad-mantic-amd64-arm64-python-reportlab-719ab3a7184a`（x86_64→aarch64）。最初把 esbuild 误认为正向样本；实际 ID `launchpad-kinetic-arm64-amd64-golang-github-evanw-esbuild-65a347bd1290` 是反向。因此保留 esbuild 已发生的诊断尝试，新增固定正向 reportlab，不按结果替换失败例。三例均已从真实 .dsc 在 WSL 原生文件系统展开。另展开 eegdev 检查源码符号链接，确认 5 个链接保留；离线测试覆盖该类 Case 的完整 .dsc 重新打包。

## 已执行检查与当前结果

| 检查 | 实际结果 | 范围 |
| --- | --- | --- |
| Python 离线测试 | 长日志截取及 Quilt 上游改动测试先失败后修复，现 28/28 通过；真实 reportlab 日志截取后含 `cp` 错误、`debian/rules:46` 和 `dpkg-buildpackage` 错误 | 清单、真实 .dsc 展开、符号链接源包重建及往返解包、路径限制、方向提示词、完整写入、Provider 两种协议、人民币预算、逐例结果、交替调度、Bundle 结构、日志尾部、产物记录 |
| 官方 rc.3 `./bb check` | 最新代码通过，8 文件、28322 字节 | 论文基线包结构和入口 |
| 官方 rc.3 `./bb package` | 最新代码生成 10515 字节 ZIP，SHA-256 `994f6aae1b15ac3e440fe2d697d965a53d9c8d7a7098bcc5b27411a79005c097`；另存为 `submissions/paper-fullfile-baseline-0.1.0-log-tail-unready.zip` | 仅打包，尚未 ready；旧包保留 |
| 官方 rc.3 `./bb test` | Hello 0/1；缺 Provider/费用配置，Agent 退出 1 | 无模型修复验证 |
| 官方 rc.3 `./bb ready` | 2026-09-30 最新代码再执行，Hello 0/1，Agent 退出 1；`missing_provider_configuration` | **不能称为已就绪**；Summary 见下文 |
| 固定 24 例模型试跑 | 24/24 已执行，两个方向各 12 例；本地构建成功 2、待验证补丁 11、模型错误 11；总调用 193 次、已返回 3832456 token | 仍有 11 份补丁没有目标构建证据；逐例 JSON 摘要见下文 |
| 源包重建审计 | 13 份有补丁的工作树全部 `dpkg-source` 重建、往返解包、改动文件哈希一致；11 例无补丁而跳过 | 只验证源码包结构，不代表目标构建 |
| Development Validation | 两例各生成 1 份 Bundle；另生成合并的 `development-validation-fixed-two.zip`，`bundle-check` 核对 2 例通过，SHA-256 `0d69a46a4c4cf45289ccd15b28cf819174bd2e8e6920c524b9790a4a595e4295`；未上传 | 尚无平台授权和官方反馈 |
| 目标架构本地构建 | cysignals：Ubuntu 20.04 amd64 `dpkg-buildpackage -B` 退出 0，两份 amd64 `.deb`；reportlab：Ubuntu 23.10 ARM64 `dpkg-buildpackage -b` 退出 0，两份 arm64 `.deb` 与两份 `all` `.deb`；两例 `.changes` 中全部产物 SHA-256、大小和架构核对通过 | WSL Docker / QEMU 本地构建；与原始冻结环境和平台结果分别记录 |

`bb test` 原始 Summary 在 `工具/官方基线-rc3-source/starter-kit/runs/tests/paper-fullfile-baseline/20260929T081910Z-150255/summary.json`；最新代码再次执行 `bb ready` 的 Summary 在同目录的 `20260930T033853Z-171255/summary.json`。后者在 Hello 示例中报 `missing_provider_configuration`，因为 rc.3 Runner 不传模型变量。这些记录在仓库外，不作为 Agent 包的一部分。固定 24 例逐例结果是 `/home/han/buildbench-fullfile-runs/daily-case-results.json`，SHA-256 `627d84265a3b59ee6c98b0180029389943c1065af2b37784423990f3a66149dd`；源包审计是同目录的 `source-check-daily.json`，SHA-256 `e2ac17f70e85c4d51c41a6058eab883140b21855a9d793d1626d8fe98c5cd40d`。

| 方向 | 成功 / 固定分母 | 待验证补丁 | 模型错误 | 环境错误 | 无修复 | 无效补丁 | 构建失败 | 尚未运行 | token / 费用 / 模型耗时 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| x86_64→aarch64 | 本地成功 1 / 100 | 6 | 5 | 0 | 0 | 0 | 0 | 88 | 已返回 2329413 token，115 次调用 / 计量估算 ¥1.511436 + 预留 ¥0.439544 / 2337.647 秒 |
| aarch64→x86_64 | 本地成功 1 / 100 | 5 | 6 | 0 | 0 | 0 | 0 | 88 | 已返回 1503043 token，78 次调用 / 计量估算 ¥0.999415 + 预留 ¥0.308946 / 1933.923 秒 |

两方向的 95% 成功率置信区间均**暂不计算**：上表是固定 24 例完成时的快照，176 例当时尚未运行，不能推算完整 200 例成功率。两例本地成功均有目标架构构建和产物检查证据；`completed`、补丁生成、`bb check` 或打包本身均不计成功。193 次调用中部分失败响应未计入实际 token；累计计量估算 ¥2.510851，预留估算 ¥0.748490，均非服务商账单。`report` 的状态按最终 Case 去重，调用、token、费用估算与耗时包含全部尝试。每例独立工作树、`events.jsonl`、模型及参数、提示词哈希、代码提交、数据集版本、工具调用、差异、token、费用、耗时与错误均保留。

完整批次第一次启动时按原 manifest 顺序处理了 3 个新增反向 Case，均为模型错误。随后发现清单把两个方向各 100 例分组排列；在累计 1000 次调用上限下，这会使正向覆盖不足，因此暂停并改用两方向交替调度，方向内部仍按原顺序，200 个 ID 不变。新的顺序 SHA-256 为 `0bd4c68a7a8dad0346468d235127f82b02f8c63df18c724623525b7ba07db759`。暂停时 `python-biopython` 有一次尚未返回的模型调用，已写入独立 `attempt-001.json`，保守预留 ¥0.10，原工作树和 `events.jsonl` 保留；没有最终 `result.json`，续跑时会新建第二次尝试。这个调度中断不计为模型修复失败。完整批次仍按累计 ¥200 与 1000 次调用上限执行。

论文的 103/163（63.19%）与 31/105（29.52%）仅作背景参照。论文集规模、OBS 环境、反馈循环和比赛公开 200 例不同，无法公平比较。

## 阻塞与下一步

原有 WSL 终端配置了 `BB_DEV_MODEL_BASE_URL=https://ai.novacode.top/v1`、`BB_DEV_MODEL_NAME=gpt-5.6-luna` 和 Codex-Plus Key；新启动的 WSL shell 看不到这些变量。现已由原终端创建私有 tmux 会话，确认三个变量均存在，本任务可直接在该会话执行模型试跑，密钥不写入文件或仓库。按 NovaCode [协议说明](https://docs.novacode.top/reference/compatibility)使用 Responses 后，真实响应显示模型有时在单次请求中返回一串 JSON 动作。控制器只执行首条动作，给模型真实工具反馈后继续。第七次 reportlab 尝试因 160000 token 上限终止；提高到 500000 token、16 轮后，第八次完成 16 轮但没有写文件。进一步查明真实构建日志为 193757 字节，原控制器只传开头 32000 字节，末段的 `cp` 失败未交给模型。改为开头约 4 KB 加末尾约 26 KB 后，第九次即定位 `debian/rules` 并产出补丁。两例固定样本已通过本地目标构建。Quilt 上游文件更改的重打包还需 `--auto-commit`；打包器现在只在临时副本执行它，固定 24 例的 13 份补丁均通过往返解包。NovaCode [模型目录](https://docs.novacode.top/reference/models-and-pricing)列出 Codex-Plus 高上下文价输入 ¥0.6／百万 token、输出 ¥2.7／百万 token；预算脚本按此估算。用户授权试跑 20 美元、200 例最多 200 美元和 1000 次调用；实现采用更紧的人民币累计上限 ¥20、¥50、¥200，分别对应试跑、24 例、200 例，调用上限 64、240、1000，单例 ¥10。服务商账单仍是实际收费证据。固定 24 例完成后已启动完整 200 例断点续跑，达到预算上限时须记录未生成工作树的原因。**官方 rc.3 的 `runner/run-agent-case.sh` 仅向容器传入 `BB_WORKSPACE` 与 `PYTHONPATH`，不透传模型变量；本地 tmux 配置不能使原版 `bb test/ready` 获得密钥。** 还须官方认可的运行时密钥注入与联网方式，不能将密钥打包。两例合并 Bundle 已生成并通过结构检查，但无平台授权，Development Validation 尚未上传。当前线上 Agent 没有 OBS 回环。
