# 0.6.1 发布候选与官网 Smoke（2026-11-06）

**当前阻塞，`ready_for_runner=false`。** 0.6.1 的同一个 ZIP 通过本地和官网静态检查，官网自身 Smoke 为 0/1。官方汇总日志证实初始失败复现，包内入口已执行，Agent 随后以退出码 1 结束。官网没有给出足够的诊断来定位异常或确认模型接入。该候选的小回归在派发前停止。

## 冻结身份

| 项目 | 实际值 |
| --- | --- |
| Agent | `my-agent 0.6.1` |
| 发布源码 | `a39665a4f5a68c011e3dc8565209abd6d5ec4b3e`，基于 `a1c9200` |
| 官网和本地统一入口 | `python -m src.release_061` |
| 包内开关 | 联合预留压缩补救 `1`，新版证据选择 `0` |
| ZIP | `my-agent-0.6.1.zip`，238918 字节，70 文件 |
| ZIP SHA256 | `5e0f08532283bf9b28f34007830e250874a3d1c96b3a5d16621ba74f478ab868` |
| 官网提交 | `20261106T114733Z-088b3cfd`，静态检查有效 |
| 冻结 0.5.9 | `37c306b11f87071e0bafb63a1b6ec446865cbdb9` |

发布只更新版本、包内入口及说明和验证。修复逻辑、提示词、知识资产、依赖和运行限额均保持 a1c9200。正式入口在加载共享运行时前设置两个开关，官网只需注入原协议的三个模型变量。旧实验入口仍保持默认关闭的通用行为。冻结包按正式上传规范排除源码测试、生成物和凭据。其他工作树的提示词外置改动保持原样。

## 本地与官网门禁

- 使用官方 Starter Kit rc.5 的 `bb check`、`bb package` 通过。CLI 复打的 ZIP 与上述 SHA256 一致。解包逐文件核对，拒绝外部网络和子进程的模拟通过。模拟用官方注入形状，执行 `src.release_061` 后生成 `completed` 结果、0.6.1 报告和联合补救配置，模拟发送一次。[官方参赛说明](https://matrix.cstcloud.cn/build-bench/submission.html?lang=zh#model-access)
- `bb ready` 的本地 Example Case 不注入组织方模型。对依赖模型的 Agent，rc.5 使用 `bb check`、`bb package` 和自身 Hosted Smoke。未用离线模拟替代官网资格结论。[官方参赛说明](https://matrix.cstcloud.cn/build-bench/submission.html?lang=zh)
- 官网只上传一次、只启动一次该提交的 Hosted Smoke。日志出现 `my-agent 0.6.1 joint_delivery_projection=1 decision_evidence_selection=0`，之后出现 `Isolated model-enabled Agent execution failed` 和退出码 1。模型接入和最终独立构建没有通过证据。下载的汇总日志、官网失败页面和截图已保存。浏览器阻止了单独的 Agent 日志地址。当前材料未记录 Provider HTTP 状态，无法判定为 502，也无法定位到具体代码路径。没有重复启动或确认最终参赛版本。

## 五例回归与费用

- xsimd、Core、Digest、EEGdev、Node RE2 按原 Case、输入、独立验收合同和 Agent 限制固定。核对五条本地验收路线、当前 Core 原生 boot 和宿主空闲状态。`--check-only` 验证通过，复核七份旧直接终验来源。复用仅接受同 Case、同候选树、相同源包文件和验收合同的完整证据。Runner 与预算等 53 项离线测试通过。新 Runner 首轮每例最多一次。执行冻结为禁用，本轮五例实际启动均为 0。
- 新增个人模型费用为 0 元，无在途或新增未知预留。DeepSeek 账户只做 `/models` 与 `/user/balance` GET，余额 64.42 元，`deepseek-flash` 可用。官方映射版本为 `DeepSeek-V4.1-Flash-1017`。谷价每百万 Token 的输入缓存命中、未命中和输出分别为 0.02、1、4 元。Hosted Smoke 使用组织方注入通道，其调用数和平台用量在此次失败日志中未得到确认。[DeepSeek 费率](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/)
- 新增共享上限 120 元，发布小回归子上限 5 元，均仅谷时。旧项目上限 200 元、旧小实验 1.12182584 元、旧项目历史未知预留 38.901192 元保留。对账后的旧项目约束余量为 23.56219572 元。已建立唯一新预算权威 `evidence-release061-runner200-20261106`，所有者为 `release061`，未交给 Runner200。新请求受共享上限、旧项目余量和实际账户余额共同限制。WSL 锁只串行化新任务，不能替代 Windows 旧账本的锁。旧付费任务仍须保持停止。

D 盘证据目录为 `D:/竞赛/build-bench/测试结果/evidence-061-release-20261106`。`candidate-handoff-v4.json` 是终态交接。`official-smoke-downloaded.log`、`official-smoke-terminal.json`、`budget-authority-snapshot.json` 和 `trial-check-only.json` 可复核资格、预算与本地静态门禁。已保存独立 STOP。当前无 Runner200 付费派发或 200 例上传许可交接。
