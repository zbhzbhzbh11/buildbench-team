# FullFile 可靠性修复版 .2 离线证据

日期：2026-10-09。方法编号 `paper-fullfile-reliability.2`。这次工程验收不属于历史 Luna 或 DeepSeek 的模型实验。

本目录记录离线工程验收。后续另行授权的真实接口检查与最新配置状态见 [2026-10-09 接口记录](../fullfile-live-checks-20261009/README.md)，不能将本目录的合成通路当作真实型号实测。

开发基点为 main `26b5725e8e04652ce8f78d9ce29bfcf862f29b82`。主仓库、参考工作树均先核对为干净；main 快进成功。新分支为 `feature/fullfile-protocol-reliability`。

从正式受测提交 `8bd515ec83b0f6b56de79a110592daa2b3820236` 选择导入 `baselines/paper-fullfile`，以及 `tools/fixed_regression.py`、`fullfile_eval.py`、`fullfile_validate.py`、`fullfile_report.py`、对应测试和两份 `regression` 元数据。没有合并历史分支，没有导入上传包或修改正式 Agent。导入的 README/提示词/协议测试已改为新方法要求，历史结果文档仍在原分支。

## 证据

- [证据审计](evidence-audit.md)：96 个官方日志/反馈、48 条结果、48 条轨迹 start 和 315 条最终证据索引均已核对。官方日志是片段，不能当成完整内部构建日志。
- [协议依据](protocol-evidence.md)：四家官方协议，访问日期和型号差异。文档声明不是本项目真实接口验证。
- [兼容矩阵](compatibility.json)：按供方、协议、模式、显式合成模型、请求参数和版本分别标记。12 个合成离线通路；四家均有原生和 JSON 往返。LongCat 托管原生字段仍待核验。Qwen Responses、LongCat Responses、Claude Messages、Gemini 原生均未实现。
- `tools/tests/fixtures/fullfile/sources.json`：三个真实非法响应的来源与 SHA256。保留非法正文和原用量，去除凭据、私人路径与无关字段。Luna fixture 是早期诊断尝试，不是选定的固定 24 例终态。
- [Windows 离线结果](offline-windows.json) 与 [Linux 离线结果](offline-linux.json)：列明执行数、失败、错误与排除清单。

## 测试和复现

仓库根目录执行 `python tools/fullfile_offline_check.py`。可用 `--json` 写新结果到自选路径。该入口阻止联网与构建子进程，仅允许临时链接检查和离线 git diff/apply。

九项历史测试会构建或解包 Debian 包，按本轮零构建边界排除，测试原文保留。Windows 另排除四项 POSIX 权限测试，Linux 则执行它们。不能把排除数当成通过数。初始扩大回归曾发现旧 first/JSON fallback 契约、缺失直接元数据、Windows fcntl/权限及 dpkg 依赖失败；旧契约已更新，平台专属部分用 Linux 验证，构建依赖未运行。没有已启动的目标构建。

首轮新协议测试在旧实现上运行 17 项，出现 10 个失败和 25 个错误（含子场景），暴露首项丢弃、JSON 回退、缺失原生历史、错误不计量、无纠错与撤回仍算净变化。文件测试和配置测试也先确认红，再独立实现并转绿。新测试断言控制器结果、实际文件、序列化下一请求、ID 配对和账本，而非只断言 mock 方法被调用。

存档回放只重放已经存在的非法响应，发出纠错后的下一请求可序列化检查，但没有虚构后续模型回复或计算回放成功率。正常 read/write/finish 测试使用明确标注的合成响应，两种证据不能互换。

## 限制

本轮离线验收未调用真实 API。后续已单独检查 NovaCode Luna、官方 DeepSeek 和 LongCat 的具体接口配置，详见接口记录；模型修复能力、目标软件包构建、官方验证、功能保持和成功率变化仍未验证。未知模型上下文/参数能力标为未知；保守预留可能更早终止，不说明原模型更差。没有增加原默认预算。只读和分页有明确上限，大文件上下文不足是能力限制。

完整文件替换只支持已经完整读取的现有 UTF-8 文件；新文件、二进制、patch 和部分编辑未实现。版本/hash 校验和替换前安全打开减少误覆盖；最后一次检查与 os.replace 间没有操作系统原子 CAS，不能声称防御任意并发恶意目录替换。保守检查和资产引用规则可能拒绝合理修复，也不能证明所有语义退化均被捕获。

结果区分模型正常结束、净修改、历史写入、协议失败、预算终止、工具错误、语义待审和后续构建。历史 fixed24 分母、标签、轨迹和上传包保持不变。正式 Agent 仍不可称为 ready；本轮没有运行 bb ready。

中文最终报告与开发进度保存在仓库外 `文档/`。离线交付后的小规模真实接口检查另行记录了型号、模式、预算和验证范围；后续修复实验仍需单独确定范围。
