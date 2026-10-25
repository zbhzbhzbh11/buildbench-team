# EvidenT 固定 24 例本地与官方评估及诊断

- Run ID：evident-buildbench-20261014T104535Z
- 冻结代码：e190c8b09aa5ef81011b5b0a5f27e6a96e5a11bf；Agent 包 SHA-256：064cb399ea8c2b5ce8ea00d0e9701aec0a53ae531a7c9084f13aa4a94afc7542
- 输入归档 SHA-256：94372a28dbd81ece8f5007b83ec4b4ff1b0590de43a528be4461ae7f2bbd675d
- 模型：已配置 DeepSeek V4.1 Flash（deepseek-flash），Responses 协议，reasoning effort=none
- 执行环境：Linux/WSL + Docker/QEMU + APT；这是本地开发验证环境，不是官方冻结构建环境
- 状态：24/24 已终态；pending 文件全终态；未结算预留为 0

## 结果

| 指标 | 结果 |
| --- | ---: |
| 固定样本 | 24 |
| aarch64-to-x86_64 | 12 |
| x86_64-to-aarch64 | 12 |
| 本地通过历史标签（其中 2 例候选验证证据无效，见下文） | 19 |
| 本地构建失败 | 1 |
| 模型错误、构建未验证 | 4 |
| 候选有净修改 | 21 |
| 源包/DSC 导出审计通过 | 24 |
| Case 模型 HTTP 调用 | 585 |
| 24 例模型费用 | ¥11.01326384 |
| 全共享台账累计 HTTP | 1098 |
| 全共享台账累计费用 | ¥23.03723944 |
| ¥30 上限剩余 | ¥6.96276056 |

完整逐例字段见 cases.json 与 cases.csv；每例源包、DSC 和附件 SHA-256 见 source-index.json。原始运行轨迹、模型请求、构建日志及工作树保存在本机 WSL 运行目录 WSL:/home/han/evident-buildbench-20261014T104535Z，不提交到 Git。

## 失败与解释

- 4 例以模型错误结束，且未进入本地构建；其中候选有修改的 xsimd 最终 Responses 返回 incomplete/max_output_tokens，候选保留但构建未验证。
- v2ray-core 原始本地 Case 记录为失败：第 1、3 次尝试缺少 Go 依赖 github.com/marten-seemann/qtls-go1-18，第 2 次尝试在依赖安装阶段退出。该候选后来在官方环境通过，详见下文。
- 原始记录中有 19 例本地通过标签；后续日志审计确认 core 和 raa 两例未实际验证对应候选，不能把 19 当作有效候选通过数。原始结果保留，不回写为新的实验结果。部分发行版仓库已归档，构建日志会标示切换到官方 old-releases 镜像。
- 24 例都没有同版本、同环境的本地原树对照。现有公开历史失败日志不能证明这些修改的修复贡献，因此本地通过数不等于修复因果成功数，也不等于官方成绩。
- 24 例源包导出均为 candidate 且审计通过；本地通过数与官方 Development Validation 结果分开统计。

## 工作树包与网页状态

- Worktree Bundle 已生成并通过归档完整性校验。包路径：submissions/development-validation/evident-buildbench-20261014T104535Z/evident-buildbench-20261014T104535Z.zip；大小 19,648,767 字节；SHA-256 为 2c238f664332e9a4c060bd9044e2dbb71745ff40d3d73ea30d36e0d83c3acd14。
- Bundle 清单含 24 个固定 Case；24 个 DSC、51 个源附件的哈希及 DSC 内附件引用均核对通过，无重复、额外条目或原始包回退项。校验明细见 bundle-verification.json。
- 2026-10-14 13:46 UTC 检查官方页面时，团队“西电构智”已有 Run DV-20261014T105024Z-853b49de 运行中，平台显示 25%，已完成 3 通过、9 失败、12 排队。页面规定每队同一时间只能运行一个验证任务，创建按钮不可用。该既有任务保留且未修改。
- 当时本轮 Bundle 尚未上传；既有 Run 终止并释放团队任务锁后，已按清单创建本轮唯一验证任务。

## M4 官方开发验证

- 团队“西电构智”于 2026-10-14 17:35:11 UTC 创建 Run [DV-20261014T173511Z-0d496a33](https://matrix.cstcloud.cn/build-bench/development-validation-run.html?run=DV-20261014T173511Z-0d496a33&lang=zh)。使用 `development-recommended-v1`，Bundle SHA-256 为 `2c238f664332e9a4c060bd9044e2dbb71745ff40d3d73ea30d36e0d83c3acd14`，包含 24 个 Case、24 个 DSC 和 51 个源附件。
- 官方任务已完成，24/24 Case 进入终态：16 通过、7 失败、1 超时；平台成功率为 66.7%。方向统计为 aarch64→x86_64 7/12、x86_64→aarch64 9/12。
- 官方逐例终态、时间和尝试次数保存在本机 `测试结果/evident-buildbench-20261014T104535Z/monitoring/official-archive/case-results.json`。24 份可下载官方构建日志均已归档；脱敏 Case 状态和日志 SHA-256/字节数见 `official-case-index.json`，日志正文留在仓库外。
- 固定集 Case ID 与本地 24 例逐项匹配。按原始本地标签交叉统计：15 例记录本地通过且官方通过；3 例记录本地通过而官方失败；1 例记录本地通过而官方超时；4 例本地未验证而官方失败；1 例本地构建失败而官方通过。此处历史标签包含下文已确认无效的 core、raa 两例，不能解读为有效候选验证的交叉统计。官方冻结环境与本地 APT/Docker 环境不同，不能把状态差异归因于 Agent 修复效果。脱敏逐例状态、审计更正和日志哈希见 `official-case-index.json`；完整比较表留在本机官方档案目录。
- Run 页面快照、截图、逐例官方结果及原始日志均保存在 `测试结果/evident-buildbench-20261014T104535Z/monitoring/`，没有加入 Git。

## 本地验证证据更正（2026-10-15）

本地构建器 `tools/evident_eval/validator.py` 使用 `cp -a /source /build/repo`，随后进入 `/build/repo` 构建。缓存镜像 `sha256:c11e84791c9dfe4ef0f19d16a3664319760c28ffb29ed932b495667edac570a3` 已存在旧 `/build/repo`，且其 Source 为 libbpp-core、规则包含 `dh_makeshlibs -a -- -c0`。新的只读候选被复制成旧目录的子目录，构建仍使用旧源码。

- core 本地日志第 2221 行执行 `-c0`，而最终候选 `debian/rules` 没有该参数。其本地成功不能证明本轮候选通过。
- raa 本地产物实际为 `libbpp-core-dev`、`libbpp-core4`，不是 raa 的产物。构建器仅检查有 `.deb` 和 `.changes`，未核对实际 Source/Package 身份，因此接受了错误包。
- 已用禁网临时容器只读检查该镜像内容；cysignals、digest、pyfftw、esbuild 使用的相关镜像没有 `/build/repo` 残留。当前确认受影响的是 core、raa 两例；扣除这两例后剩 17 个历史成功标签，本次没有重新验证它们，不能生成新的“17/24 实测通过”成绩。
- 原始本地结果、官方结果、候选、日志和包均保留。官方 16 通过、7 失败、1 超时不受本地构建器问题影响。本次只诊断并更正文档，没有修复构建器或重跑模型/完整构建。

## 官方未通过用例的逐项诊断（2026-10-15）

以下结论来自归档官方日志、最终候选 diff 和本地轨迹。平台提供的是日志片段；涉及更底层原因而证据不足的地方明确保留未决。

1. **pyfftw：测试阶段达到 4 小时时限。** 官方日志第 3 行明确超时，末尾在 14396 秒仍有 NumPy IFFT2 测试输出 `ok`，随后是 timeout 事件。候选只修改 Dask 测试中的数组转换，本地确实执行了 1337 项测试，测试耗时 1108.138 秒，但没有解决官方环境中的总运行时长。当前没有证据证明死锁或某项断言失败；超时后的 `shm` 清理警告是后续清理失败，不能作为超时原因。
2. **libbpp-core：目标 amd64 的符号表仍不匹配，且本地通过证据无效。** 官方日志第 1949–2095 行记录 12 个 `#MISSING` 符号，`dpkg-gensymbols` 导致 `dh_makeshlibs` 失败。最终补丁仅在非 amd64 时移走 amd64 符号表；本例目标恰为 amd64，实际错误分支未修复。本地旧缓存源码的 `-c0` 放宽了符号检查，解释了此前的假阳性。
3. **libbpp-popgen：符号表差异未修复，模型在生成修改时截断。** 官方日志第 1679–1743 行显示 2 个缺失符号，包括 bpp 的向量除法模板和 `std::vector::emplace_back`，编译后在打包符号检查失败。最终候选没有净修改、没有本地构建。最后一次 Responses 为 `incomplete/max_output_tokens`，输出达到 16000 token；未完成的 `modify_file_tool` 没有执行，因此原问题被带入官方构建。
4. **libbpp-seq：相同的符号表检查问题，候选仍是原树。** 官方日志第 2120–2187 行显示 3 个缺失符号，涉及 deque 初始化、emplace_front 和 vector emplace_back。模型最后输出同样达到 16000 token，被判为未完成；没有净修改或本地验证。直接原因是符号导出与 amd64 符号清单不一致；具体应保留的 ABI 需逐符号核验，不能简单关闭检查。
5. **golang-github-evanw-esbuild：Go 运行时先崩溃，“no Go files”是后续错误。** 官方日志第 1972–1977 行先出现 `lfstack.push invalid packing` 和 `fatal error: lfstack.push`，随后第 2651 行才有 `_build` 目录的 `no Go files`。本地使用 Go 1.19.2，官方冻结依赖为 Go 1.18.2；现有补丁修改的是 WebAssembly JS shim 的 polyfill 兼容性，不是这次 Go 运行时问题。已定位到指针打包/还原检查失败；是否由具体地址布局或执行环境触发，仍需同官方环境复现，不能只改源码搜索路径。
6. **lib2geom：ARM64 椭圆弧求交回归失败，模型没有交付修改。** 官方日志第 1992–1998 行，`EllipticalArcTest.ArcIntersection` 期望 2 个交点，实际为 0；24 个 CTest 项中仅此 1 项失败。编译和依赖准备已通过，不是缺包。模型最后输出 16000 token 后未完成，候选保持原树。具体数值算法/浮点分支原因尚未证实，不能仅凭架构不同就认定为浮点精度问题。
7. **ocaml-sedlex：原生测试链接时拒绝外部 `.cmxa` 文件。** 官方日志第 1537–1544 行中，ocamlopt 报 `jane_street_headers.cmxa is not a compilation unit description`。候选只是为 `test/dune` 显式加入 ppx 依赖；本地与官方均为 OCaml 4.14.1，但本地 jane-street-headers 为 `0.16.0-3build2`，官方为 `0.16.0-3`，Dune 版本也不同。失败已定位到锁定依赖的 native archive/编译器兼容性，文件格式、内容或构建版本的精确原因尚需检查官方依赖产物；后面的 Unicode regression 输出不是这里的报错根源。
8. **xsimd：全文更新被误用为片段替换，破坏了 NEON 实现。** 一次已完成的 `modify_file_tool` 调用把 `xsimd_neon.hpp` 从 3292 行改为仅 57 行，仅留下部分 bool store 实现，其余包含、命名空间和运算重载丢失。官方日志第 221 行起的 eq、broadcast、bitwise_cast 等缺失重载，以及后续 static_assert，是此破坏的直接结果。该调用发生于 attempt 2、turn 27；之后最后一条响应才因 16000 token 截断退出。不能把已写入的片段误认为“执行了截断 JSON”；真正缺陷是已完成的工具调用提交了片段，而现有审计没有阻止大规模删除，且候选未经过本地构建。

4 个模型错误例最后均为 `incomplete/max_output_tokens`，`provider.py` 将非 completed 响应转换为 `ValueError(response_not_completed)`。这属于模型输出/协议交付失败，不等于包本身出现 Python ValueError。下一步应先修复本地候选与产物身份校验、全文编辑完整性保护，再在相同冻结依赖中处理各包错误；本次没有实施这些修复。

## 补充：v2ray-core 本地失败而官方通过

本地第 1、3 次 `build.log` 第 1659 行都在 quic-go 的 `go118.go` 中报找不到 `github.com/marten-seemann/qtls-go1-18`：本地安装 Go 1.18.1，却只有 qtls-go1-17 的依赖包，版本组合不匹配。第 2 次在 `mk-build-deps` 安装阶段退出，反馈为 `environment_error`，不能混称为第三次源码编译失败。

官方日志明确安装 Go 1.17 与 qtls-go1-17，并实际编译后者，最终 Validator exit code 为 0。候选修改的是 HTTP 请求解析中对非公开 `net/http.readRequest` 的 linkname 调用，改用公开 `http.ReadRequest`；这与本地缺失 qtls-go1-18 是两个独立问题。本地失败不能据此判定候选无效；同时，官方通过仍不替代同环境原树对照，不能单独证明修复贡献。

## 证据与限制

- 真实入口冒烟报告：运行目录 smoke-0.1.2-report.json 和 smoke-0.1.2-export-recovery-check-report.json。
- 24 例结果和逐例目录：运行目录 fixed24-results.json、fixed24/<case-id>/；冻结清单：freeze.json。
- 共享费用账本：测试结果/evident-buildbench-20261014T075107Z/model-ledger.json。基线为 513 HTTP / ¥12.02397560，完成后为 1098 HTTP / ¥23.03723944；实际增量 ¥11.01326384。账本为保守计价估算，不是服务商账单。
- bb ready 未执行，不能称为比赛就绪。M4 官方 Development Validation 已完成；官方结果仅用于开发反馈，不代表正式比赛成绩。

## 后续公共修复（2026-10-15）

诊断后已完成独立适配版 0.1.3 的构建隔离、产物身份校验、全文异常缩减保护、输出截断有限恢复及首个错误保留。详见 [公共可靠性修复报告](../reliability-fixes-20261015.md)。Agent 44 项、宿主 24 项和原有正式入口 43 项回归通过，官方 `bb check/package` 通过。本次没有真实模型调用、固定集 Case 重跑或新网页提交；上述 0.1.2 官方成绩和本地证据更正均保持原口径，不能据此宣称成功率已提升。
