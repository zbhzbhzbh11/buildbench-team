# 当前 matrix 发布材料复核

2026-10-16。本轮权威是 [matrix 官网](https://matrix.cstcloud.cn/build-bench/index.html?lang=zh)及其链接的版本化材料。worstwoof 预览站只作历史参考。

证据：工作区外 `测试结果/evident-environment-alignment-20261016T082529Z/matrix-protocol-audit.json` 以及 `matrix-current-*` 原始字节快照。当前 environment.json SHA256仍为 `24d2ff3b851a13e248b4751ffcbca7250e27e380eec1978548f93f63af907ba9`，与本轮冻结合同完全相同，不重复生成24份合同。

| 官网入口 | 本轮覆盖 | 结论与限制 |
|---|---|---|
| [下载页](https://matrix.cstcloud.cn/build-bench/data-downloads.html?lang=zh) | 已保存当前HTML及其版本化链接 | 同时检查digest单例、10例环境包、环境说明及协议 |
| [10例环境包说明](https://matrix.cstcloud.cn/build-bench/releases/local-validation/development-v1/README.md) | 完整下载并验证官方整包SHA；只保留选定Case/必要bootstrap/精确匹配依赖 | 清单内libunwind和core；不把其余8例扩入30例。core发布者覆盖timeout，manifest原件SHA不同 |
| [digest单例说明](https://matrix.cstcloud.cn/build-bench/releases/local-validation/rcran-v1/README.md) | 完整下载387,108,329字节；整包SHA为`894e6a5d57acce17b8743d562a4e027c28dd81e549b08b94c3d29d360cac4538` | 当前361个依赖字节全部可用；manifest SHA匹配。buildconfig与lock原始文件SHA不匹配当前JSON；锁内依赖条目相同，不能代替文件身份 |
| [当前环境说明](https://matrix.cstcloud.cn/build-bench/releases/build-environment/v1/environment.html) | HTML及14MB JSON已保存并核对 | 四小时包括环境准备；这是执行上限，不是预计时长。旧补充包manifest可能仍为3600秒，执行必须明确记录差异或派生覆盖 |
| [Agent提交协议](https://matrix.cstcloud.cn/build-bench/submission.html?lang=zh) | 当前HTML与文本归档 | managed python-3.11，protocol 0.1。退出0、output/agent-result.json为completed；work/repo最终状态才是修复。要求bb ready成功、ZIP存在且SHA匹配后才称就绪 |
| [Development Validation](https://matrix.cstcloud.cn/build-bench/development-validation.html?lang=zh) | 当前HTML与文本归档；已核对本轮Bundle实现 | root manifest schema_version 0.1、suite_id development-recommended-v1。input二选一：完整解包树或DSC+全部附件。当前工具使用后者，不混放两种格式 |

digest rcran-v1的runtime为历史image ID `sha256:5d7c27e0ee1e62d90d88e5170f3fa6e6448ad295ef3b87c9f23a15f6393e2967`，与当前effective runtime `sha256:593013328b8b8bfb1a399da4b1b0b68ad979fd289fe3373575cc578e06c9b641`不同。本轮保留该归档，不用其旧runtime覆盖当前合同。runtime-image.tar.gz本身SHA为`6210735fc4ae4bcea834bb5d48334d808a1ec63453ae5c087d74fd080d4480bd`，已核验。

上传Bundle不带Case级manifest、config、dependencies、日志、repair.diff、.git、密钥或构建产物。ZIP符号链接不受支持，因此需保持链接时使用源包输入。必须保留正式包名、版本、source format，上传完整输入。原始数据集ZIP、可运行Agent ZIP、开发验证Worktree Bundle是三个不同交付物。源包打包镜像与构建runtime仍分别记录。

本轮仅核对协议，不重新上传历史包，不创建网站任务。后续新一轮官方验证受环境逐例放行和有效预算约束。

## 后续核对：2026-10-16 13时UTC

最新协议更新及逐例状态见../next30/status.md和../next30/handoff.json。digest锁文件现已精确恢复，buildconfig仍未匹配；popgen共享配置和依赖恢复后已逐例放行。当前环境JSON和两份包README未变。提交页新增rc.4、官方模型接入和Hosted Smoke要求；下载链接/公开发布列表/指南存在不一致，未声称当前Agent已满足新增协议。证据matrix-current-refresh-v1和matrix-protocol-update-v2追加保留，不覆盖本页初始审计。
