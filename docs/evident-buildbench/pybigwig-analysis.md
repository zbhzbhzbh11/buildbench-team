# Pybigwig 六问：免费只读证据审计

审计日期：2026-10-25。审计代码目录 HEAD：`9cfd4c9f5ab29b2c957e92e1a254e1687a734bc2`。

结论：R1 的 `-Wl,-z,notext` 确实进入候选源包与独立构建的真实链接命令，但外部 `libBigWig.a(bwValues.o)` 的 PC32 重定位仍使共享链接失败。R2 正确接收了 R1 候选和完整真实失败日志；Agent 有明确意图与成功工具回执地撤销了自己的方案，最终交回原树。Runner 按“无净修改”停止，未运行 R3。没有官网验收结论。

本次只读旧证据。没有运行 Agent、调用外部模型、构建、安装包、SSH 或访问官网。仅新建本目录内的审计报告、静态证明脚本及其 JSON/log 回执。没有修改旧报告、旧实验、原候选或仓库代码。

## 路径与引用约定

以下别名均为绝对路径；后文的 `别名/相对文件:行号` 与 JSON 指针均从这里解析。JSON 数组下标从 0 开始。

- `NEW`：`D:\竞赛\build-bench\测试结果\runner-posix-return-20261025T105148Z`
- `RUN`：`D:\竞赛\build-bench\测试结果\pilot-live-20261025T073614Z`
- `R1`：`D:\竞赛\build-bench\测试结果\pilot-live-20261025T073614Z\vm-agent\pybigwig\round-1\download\workspace`
- `R2`：`D:\竞赛\build-bench\测试结果\pilot-live-20261025T073614Z\vm-agent\pybigwig\round-2\download\workspace`
- `V1`：`D:\竞赛\build-bench\测试结果\pilot-live-20261025T073614Z\vm-agent\pybigwig\round-1\download\workspace\independent-final-workspace\output\vm-2012d66bedf34b44b9ce0fc97a1c479a`
- `CASE`：`D:\竞赛\build-bench\数据集\buildbench-local-development-v1\cases\launchpad-resolute-arm64-amd64-pybigwig-56ac842288ce`
- `ORIGLOG`：`D:\竞赛\build-bench\数据集\buildbench-development-cases-v0.1-full\buildbench-development-cases-v0.1\cases\aarch64-to-x86_64\launchpad-resolute-arm64-amd64-pybigwig-56ac842288ce\logs\target-failure.log`
- `REPO`：`D:\竞赛\build-bench\tmp\evident-vm-pilot-20261025T065507Z`
- `POLICY`：`D:\竞赛\build-bench\tmp\local-success-scoring\agent.md`
- `PROOF`：`D:\竞赛\build-bench\测试结果\runner-posix-return-20261025T105148Z\receipts\pybigwig-static-proof.json`

本次先读的历史资料：`D:\竞赛\build-bench\测试结果\evident-seven-pilot-20261025T065507Z\reports\最终报告.md`、同目录根下 `receipts\Pybigwig-R2-input-chain.json` 及 `POLICY`。以下结论另以源文件、tar/DEB 内容、轨迹与日志独立核实，没有只引用旧结论。

## 1. 报错对象、静态库由谁构建？

**事实：报错的 `bwValues.o` 是 `libbigwig-dev` 依赖 DEB 内已有的预编译对象，不是本轮 Pybigwig 构建新编译的对象。**

- `R1/work/repo/setup.py:9` 只列 `srcs = ["pyBigWig.c"]`；`:11` 通过 `libs=["BigWig", "m", "z"]` 消费外部库。
- `R1/work/repo/debian/control:10` 声明构建依赖 `libbigwig-dev`。
- `V1/build.log:1639` 编译 `pyBigWig.c`；`:1644` 通过 `-lBigWig` 链接；`:1645` 指明报错对象来自 `/usr/lib/x86_64-linux-gnu/libBigWig.a(bwValues.o)`。
- `CASE/config/dependency-lock.json#/dependencies/111` 锁定 `libbigwig-dev_0.4.8+dfsg-2_amd64.deb`。实包 SHA256 与锁一致。
- 静态读取该 DEB 的 `control.tar.zst!./control`，字段为 `Package: libbigwig-dev`、`Source: libbigwig`、`Version: 0.4.8+dfsg-2`、`Architecture: amd64`。这能确定包归属，不能把 Maintainer 字段当成实际执行编译的人或机器。

精确身份如下：

|对象|字节数|SHA256|
|---|---:|---|
|`CASE/dependencies/ubuntu-resolute-amd64/libbigwig-dev_0.4.8+dfsg-2_amd64.deb`|40740|`9dded6e4b0c09ed8eaae9532e01f32307e1f64f7e0b9bf23ab5632a8b65af0a5`|
|DEB 的 `data.tar.zst!./usr/lib/x86_64-linux-gnu/libBigWig.a`|90006|`c8608c1ab620f4a029d8a7fefd427e58704e03430ad4d01cf9a9abb4bf2d3612`|
|该 archive 的 `bwValues.o`|18560|`3f13a9f716aefb5b9cf51661188bb5f97077bc157f25b724b3f47f78205ad589`|

**事实：**`bwValues.o` 是 ELF64、小端、`ET_REL=1`、`EM_X86_64=62`。其 `.rela.text` 有 11 项针对 `stderr` 的 `R_X86_64_PC32`（type 2），addend 全部为 -4。重定位偏移为 `0x50b, 0x7ac, 0xca3, 0x112b, 0x1338, 0x1373, 0x13d3, 0x141e, 0x1855, 0x18c9, 0x1902`。

机器证据：`PROOF#/dependencies/0` 记录 DEB 的 ar 成员、tar 成员、control 原文、archive 各成员及 ELF 解析；其中 `static_library/members` 内 `name=bwValues.o` 的条目记录完整重定位。

**缺证：**现有材料没有这个依赖对象的原始编译命令。该对象也没有 `.comment` 或调试编译参数节。不能据此声称查明了原编译器版本、原 `CFLAGS` 全文或原构建机；可以确定的是预编译对象及包来源。

## 2. 修改是否实际进入源包和编译/链接命令？

**事实：R1 修改进入了候选源包、R2 输入和真实链接命令；失败不是 Runner 漏带修改。**

- `R1/output/case-result.json#/changed_paths` 仅有 `debian/rules`。
- `R1/work/repo/debian/rules:19` 为 `export DEB_LDFLAGS_MAINT_APPEND = -Wl,-z,notext`。
- 候选树 SHA256：`9f85996b686708e18a633d6c42c71818895de49a2c24a9e2f17cb7acc029d697`。
- 交付 DSC SHA256：`9efa8e93f0f4ffd39c5bcb76abce3b515d4db2f82ec624f5fe090e6e82bcf40c`。
- `R1/output/case-result.json#/agent_delivery` 与 `V1/receipt.json` 的 `/candidate_hash`、`/dsc_sha256` 和 `/source_files` 绑定相同交付。
- `V1/build.log:1644` 的真实共享链接命令含 `-Wl,-z,notext`；完整命令已逐行保存在 `PROOF#/R1/build_lines`。
- R2 的 `input/source` 三件源包与 R1 `output/agent-delivery` 三件源包逐字节相等。
- 静态读取 R2 的输入 `*.debian.tar.xz!debian/rules`，SHA256 为 `0074faa4c0fb4a7edb497be97a15045bfcaa27a51cec16cbf78347a07c4d7074`，包含该选项。见 `PROOF#/R2/input_rules_tar`。

**事实：**`-z notext` 进入的是消费者的链接命令，没有重编译已存在的 `libBigWig.a`。给 Pybigwig 追加编译/链接参数，不会追溯改变 DEB 内对象的生成方式。

## 3. 失败具体归因是什么？

**事实：R1 在 Python 3.14 扩展共享链接阶段失败。直接失败点是外部静态 archive 中针对 `stderr` 的 PC32 重定位。**

- `V1/build.log:1639`：`pyBigWig.c` 编译命令已含 `-fPIC`。
- `:1640–1643`：只有 const 限定符警告，没有终止编译。
- `:1644`：链接 Python 3.14 扩展 `.so`，其中包含 `-Wl,-z,notext` 和 `-lBigWig`。
- `:1645`：`libBigWig.a(bwValues.o)` 的 `R_X86_64_PC32` 不能用于该共享对象。
- `:1646–1654`：链接器、wheel backend、pybuild、`debian/rules binary` 依次失败。
- `V1/artifacts/build-result.json`：`/build_exit_code=1`、`/timed_out=false`、`/artifact_validation_passed=false`，`/message` 说明没有匹配到必需的 `*.deb`。
- `V1/artifacts/build-diagnostics.json`：`/dependency_preflight/passed=true`、`/execution/reached_real_build=true`、`/execution/resolver_unresolved_count=0`。

本次失败不能归为 `pyBigWig.c` 少了 `-fPIC`、构建超时、依赖求解未完成或正常测试失败。正常测试、Python 3.13 后续构建与二进制打包没有在这次验收中完成。源包和 JSON 诊断不是 DEB 软件包产物。

### 冻结依赖内容：不能泛称“Debian/Ubuntu 静态 only”

**事实：dev DEB 同时带静态库与共享库入口符号链接。**其准确成员为：

- `data.tar.zst!./usr/lib/x86_64-linux-gnu/libBigWig.a`：常规文件。
- `data.tar.zst!./usr/lib/x86_64-linux-gnu/libBigWig.so`：符号链接，目标 `libBigWig.so.0`。

**事实：冻结的 runtime DEB 没有共享库实体。**`CASE/config/dependency-lock.json#/dependencies/112` 锁定的 `libbigwig0t64_0.4.8+dfsg-2_amd64.deb` 实包为 3066 字节，SHA256 为 `8bbeaf09e48ade38cc2a830e9b77478e1f62d92c8aa08bb9c573e7c82bf238d4`，与锁一致。其 `data.tar.zst` 只有文档目录、`changelog.Debian.gz` 与 `copyright`，没有 `libBigWig.so.0` 或其他 `.so` 实体。完整成员列表见 `PROOF#/dependencies/1/tar_members`。

因此，这两个冻结依赖包合在一起，dev 包的 `.so` 符号链接没有相应 runtime 实体；实际采用静态库由失败日志直接证明。

**推测及边界：**冻结依赖缺少共享库实体，可以解释 `-lBigWig` 最终采用静态 archive。没有本轮链接器 `--trace` 输出或完整安装后文件系统清单，不能声称逐项排除了所有搜索目录和其他因素。更不能仅凭这个包内容就断言是本机新造的环境错误或官方平台错误。

### 原 Case 同样选择静态库并报同错

**事实：**从 `D:\竞赛\build-bench\数据集\buildbench-development-cases-v0.1.zip` 静态读取对应 `logs/target-failure.log`，与 `ORIGLOG` 及 R1 `input/initial-build.log` 逐字节相同：105262 字节，SHA256 为 `1eb040afceeb5dc1203e220d056a7bf0988b81c3904c2b01dd60ecaffbaed723`。见 `PROOF#/original_log`。

- `ORIGLOG:547–548` 下载 `libbigwig0t64`、`libbigwig-dev`，均为 `0.4.8+dfsg-2`，大小分别为 3066B、40.7kB。
- `:824–828` 解包同版本。
- `:1358` 的 `pyBigWig.c` 编译已含 `-fPIC`。
- `:1363–1365` 在 Python 3.14 链接 `-lBigWig`，实际采用 `.a(bwValues.o)`，报相同 PC32 错误。
- `:1433` 的 Python 3.13 编译同样含 `-fPIC`；`:1438–1440` 再次静态链接并报同错。

**边界：**原日志没有依赖 DEB 的完整哈希与解包文件树，不能声称原构建环境和本地冻结依赖所有字节均已证明相同。证据支持“原 Case 与本次独立验收有相同依赖版本、大小及静态链接失败点”，不支持直接给本机环境、官方材料或整个平台定责。

`R1/output/local-build-feedback.json#/failure_attribution="source"` 是 Runner 分类字段，不能代替上述细分归因，也不能证明 Pybigwig 在允许范围内一定可修或一定不可修。

**技术措辞修正：**R2 自述“这些不是 `.text` 中的 text relocations”不准确。实包的 11 项重定位确实位于 `.rela.text`。可下的结论是：`-z notext` 并未让这里针对 `stderr` 的 PC32 重定位成为合法共享对象重定位，R1 的放行假设已被真实验收否定。

## 4. R2 输入和关键日志是否完整？

**事实：R2 正确接收 R1 候选、同候选完整反馈和前轮轨迹。没有发现 Runner 把启动输入重置成原包。**

`R2/input/external-history.json`：

- `/number=2`、`/max_rounds=3`。
- `/original_hash=444d5d285f0ea54b7a450dfe80fc561d250b2aee9873f811d50b11ac85cc621a`。
- `/round_start_hash=9f85996b686708e18a633d6c42c71818895de49a2c24a9e2f17cb7acc029d697`。
- `/history` 只有一项 R1；`/history/0/candidate_hash`、`/history/0/delivery` 绑定 R1。
- `/history/0/trajectory` 与 R1 的 63 项 trajectory 解析后完全相等；其 `trajectory_sha256` 为 `eb9145ac22f70b23edf52a060121f8ce93d61a7cd0bd834bb09e36859671c42d`。

其他独立校验：

- R2 三件源包逐字节等于 R1 交付，见 `PROOF#/R2/source_files`。
- R2 第一次读取 `debian/rules` 就返回 R1 最终 SHA `0074faa4…`，见 `R2/output/trajectory.json#/2/result/sha256`。
- R2 `input/initial-build.log` 与 `V1/build.log` 逐字节相同：82645 字节、1658 行、SHA256 `c66a0442bacc2e5167546d8c271f1fced6ea28bed1814aa12e7f4de680f80a3f`。
- `R2/output/trajectory.json#/4/result` 实际读取日志 `1544–1658`，已包含修改进入链接命令及最终错误，不是只收到摘要。
- `RUN/vm-agent/pybigwig/round-1/guest-feedback-bundle.json` 所列 42 个 staged 反馈文件，本次逐一核对大小与 SHA256，全部相符。
- R2 的 `/history/0/feedback` 与该 staging 内 `output/local-build-feedback.json` 解析后完全相等。

**两份日志不能混淆：**`V1/artifacts/build.log` 为 81684 字节、1634 行、SHA256 `b6a236f00a3a29bc8009a12df28dfb8bc47b5ad96e185735be2c980e74019f05`；R2 接收的是外层完整 `V1/build.log`，不是这份内层日志。

**反馈 JSON 哈希差异有可核解释：**宿主路径转换成来宾路径，JSON 字节及引用哈希随之改变。`REPO/tools/evident_eval/vm_experiment.py:203–235` 实现路径重映射及重算哈希。R2 引用的 feedback SHA `25361e7c03daf5ef9053d86c605e41602c272060af4f7d683fed02b622458fbc` 与 R1 实际 staged 文件一致。宿主版 feedback SHA 是 `01b318647e94d74663ecd8dd6bd8c5a09c6e3db1c13965453da498b8d14442d5`。不能只因两者哈希不同就断言反馈不完整。

**缺证：**输入链完整不等于当时 Agent 已能读取依赖 DEB 内部成员。其现有工具主要面向源码与日志；R2 的 finish 仍把依赖内容列为缺证。本次静态 DEB 检查补足了审计材料，不能倒填为当时 Agent 已知。

## 5. R2 为什么交回原树？

**事实：是主动撤销，有意图陈述及成功工具回执；不是已证的 Runner 重置或超时丢树。**

`R2/output/trajectory.json` 的关键 JSON 指针：

|指针|事实|
|---|---|
|`/21/result`|先写了不解决问题的 rules 改动。|
|`/22/output/0/content/0/text`|明确承认该编辑错误，override 没有意义。|
|`/23/result`|成功恢复 R1 rules 字节。|
|`/35/result`|试图新建 `buildBundledLibBigWig.patch`，被只替换已有文件的工具以 `FileNotFoundError` 拒绝。这是局部工具失败，不是整轮崩溃。|
|`/39/result`|改写已有 patch，尝试恢复 bundled 源码编译。|
|`/43/result`|删除无效 `-z notext`，并写入 bundled 方案说明。|
|`/62/output/0/content/0/text`|依据 `debian/copyright:4` 的 `Files-Excluded: libBigWig` 否定方案，明确要撤销。|
|`/63/result`|成功把 patch 恢复到原 SHA `f8e11c45cc4c7135c73c738a29c0024e50b80d6da8b3c49daaa15805faa084e2`。|
|`/66/output/0/content/0/text`|明确要把 `debian/rules` 恢复原始内容，因为没有证据支持的因果修复。|
|`/67/result`|成功把 rules 写回原 SHA `2a849f31b45b81b456d452d123fff5aa1ba6cbd1a9fd5af6106fb60bde881631`。|
|`/69/result/summary`|明确写 `deliberately delivered NO net change`。|

本次另核：R2 `original-source` 与最终 `work/repo`，除 transport inventory 文件外，39 个常规文件全部逐字节一致。累计干净 replay 的 `repair.diff` 为空，SHA256 为 `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`。见 `PROOF#/R2/regular_tree_comparison` 和 `/R2/cumulative_diff`。

**事实：bundled 源码确实不在输入包。**R2 输入 orig tar 共 21 个成员，没有任何 `libBigWig` 路径；这与 `debian/copyright:4` 吻合。不能仅凭旧 `debian/README.source` 关于 upstream 曾导入 libBigWig 的描述，就假设当前 DFSG 重包仍带这些源码。撤销这一方案有事实依据。

`R2/output/case-result.json` 显示 `stop_reason=model_finish`、进程退出 0、`watchdog_timeout=false`、187.137 秒，低于 1200 秒；30 个请求均完成，transport 错误 0、inflight 0。没有证据支持“1200 秒超时导致树丢失”或“模型传输未完成”。

**边界：**主动撤销和诚实无修复可以确认，但不能由此推导所有允许方案都无解。该轮也确实消耗到了 30 个请求，最后 turn29 调用 finish；不能写成还有无限工具轮可继续。

## 6. 为何没有 R3？停止规则是什么？

**事实：模型结束本轮与 Runner 结束该 Case 是两个动作。**模型在第 30 次请求调用 finish、主动交付无净修改。Runner 将其标为 `unchanged`，不重复构建原包，也不继续 R3。

- `RUN/local-rounds.json#/cases/launchpad-resolute-arm64-amd64-pybigwig-56ac842288ce/1/status`：`unchanged`。
- 同行 `/reason`：`original_candidate_reuses_prior_calibration_no_build`。
- 同行 `/quality/net_modified=false`、`/quality/valid_repair=false`。
- Case 记录只有两行，磁盘没有 `round-3`。
- `REPO/tools/evident_eval/vm_experiment.py:500–502`：无净修改交付标为 unchanged。
- `REPO/tools/evident_eval/local_rounds.py:65–72`：只允许 delivered 或 quality_failed 且有相应可行动反馈的状态续轮；unchanged 不满足。
- `POLICY:43–44`：未修改单列，重复已知失败且无新证据停止机械重跑。
- `POLICY:56–63`：最多三轮是上限，no_fix 不构成无限重试理由。

因此，不跑 R3 符合当前冻结停止逻辑和项目规范。不是“必须跑满三轮但漏跑”，也不是“官网已经判失败”。应保留“第三轮额度未使用”的事实，不把本次停止写成 Pybigwig 绝对不可修。

## 最小通用 Agent 改进建议（本次不实施）

1. **编辑前确定对象归属。**从错误定位失败阶段、对象绝对路径、源码编译产物或依赖包成员，以及当前真实命令已有参数。预编译 archive 报错时，不默认给消费者追加 `-fPIC` 就能重编译依赖。
2. **提供只读的冻结依赖内容查询。**查询 DEB control、tar 成员、符号链接、archive/ELF 重定位时回显包哈希与成员路径；不安装、不替换依赖、不执行构建。读取真实包内容及链接实际选择，避免假设 static-only。
3. **先验证方案前提再编辑。**引用 bundled 目录、patch、可创建文件时，先核真实存在性、Files-Excluded 和工具能力。当前已能看到目录不存在，应避免先写依赖该目录的方案说明，再花多轮证明其不存在。
4. **保留失败候选的否定证据。**结构化记下 `-z notext` 已进入真实链接仍失败，带候选、日志 SHA 与行号，避免后续重提同一假设。
5. **保留主动撤销，但缩小无解表述。**写清“允许范围与现有证据内没有可验证候选”，避免泛化成 Debian 永远静态 only 或 amd64 不可能修复。
6. **保留去重停止。**无新候选、无新证据时停止。将本次新增的包内容证据正式纳入 Agent 输入，应另立冻结实验；不回填旧轨迹、不修改原候选、不强行补 R3。

## 机器证明、复核方法和范围

- 脚本：`NEW/scripts/pybigwig-static-proof.py`。
- JSON：`NEW/receipts/pybigwig-static-proof.json`。
- log：`NEW/receipts/pybigwig-static-proof.log`。

本次实际运行仅为该免费静态脚本。21 项检查全部为 true，脚本退出 0。JSON 保存原始 target 日志的 ZIP 成员身份、关键原日志行、R1 完整编译/链接行、输入三件比对、R2 主动回退轨迹条目、42 文件反馈链、DEB ar/tar 元数据及 ELF 重定位。

脚本用 Python 标准库与本机已安装的 `zstandard` 在内存中读取 ar、zstd tar、ELF，不解包落盘，不启动子进程或网络。默认仅以独占创建方式写本新目录内两个 receipt；`--stdout` 可重新计算而不写任何文件，例如：

```powershell
python -X utf8 'D:\竞赛\build-bench\测试结果\runner-posix-return-20261025T105148Z\scripts\pybigwig-static-proof.py' --stdout
```

证明成功意味着列明的静态证据链自洽，不意味着 Pybigwig 修复成功、正式 Agent 就绪或官网通过。没有新增构建和官网任务，也没有改变旧实验结果。