# EvidenT 0.1.3 LongCat fixed-24 run

This run keeps the repaired EvidenT 0.1.3 logic and the frozen 24-case input. Only provider selection, endpoint, model name, and token billing rates are adapted.

## Baseline

- Baseline commit: `8056ca4e78f1dd1fe65016e9621db643bcb63bbc`.
- Baseline Agent package: 0.1.3, SHA-256 `5dc5bf60502f12272d6b3045667b165fc825bbc9c41303481013466e10e3e62d`.
- Fixed-24 manifest SHA-256: `77a362fc75f94fa6c8e4b2c00693dee273c189da70d201ad60182ee75eeca591`.
- Dataset archive SHA-256: `94372a28dbd81ece8f5007b83ec4b4ff1b0590de43a528be4461ae7f2bbd675d`.
- The 24 case IDs, repair controller, prompts, tool schemas, build limits, and evaluation criteria remain unchanged.

## LongCat adapter

- Provider: LongCat-2.0, Responses API, reasoning effort `none`.
- Endpoint: `https://api.longcat.chat/openai/v1/responses`.
- The official Responses API documents function tool calls and the same `input_tokens`, `output_tokens`, and cached-input usage fields used by the existing EvidenT provider. The run does not fall back to DeepSeek.
- Local reservations charge every request at the uncached-input and output rates before HTTP. Missing usage leaves the reservation open. Current documented limited-time rates checked 2026-10-15: ¥2 / million uncached input tokens, ¥0.04 / million cached input tokens, and ¥8 / million output tokens. The platform billing record is authoritative.

## Interface smoke

- Status: passed with the real LongCat endpoint and the packaged 0.1.3 Agent.
- Synthetic repair: changed `message()` from `Helo` to `Hello`, then returned a legal `finish` call.
- Requests: 6. Tokens: 11,540 input (8,832 cached), 321 output, 11,861 total.
- Local usage estimate: ¥0.00833728; reserved after settlement: ¥0; remaining under the separate ¥30 LongCat limit: ¥29.99166272.
- Package SHA-256: `e5c3533c39b2ee38a12fb5ebbe6b0e26bf87c66886084d77fecc506a1f1d2016`.
- This synthetic smoke is interface evidence, not a fixed-case result. The later fixed-24 results are recorded below.

## Preselected pilot

- Status: 3/3 preselected pilot cases completed with candidate changes, clean replay, source export verification, target build, and artifact identity checks all passing.
- Cases: `launchpad-focal-arm64-amd64-cysignals-efa90da21cf9`, `launchpad-jammy-arm64-amd64-libbpp-raa-dbef5d241db0`, and `launchpad-mantic-amd64-arm64-r-cran-digest-7a42effc961f`. These match the prior fixed-24 run contract and cover both build directions.
- Each pilot used 12 HTTP calls. Case-local usage estimates were ¥0.04118944, ¥0.09959640, and ¥0.02392568.
- Cumulative LongCat usage including the six-call smoke: 42 HTTP calls; 291,026 input tokens (245,120 cached), 8,929 output tokens, 299,955 total tokens; ¥0.17304880 estimated, no open reservations, ¥29.82695120 remaining.
- Pilot results remain in the independent experiment directory and are not included in `fixed24-results.json`.

## Fixed-24 local results

- Status: all 24 cases reached a terminal state. 17/24 (70.8%) passed the local target-build and artifact checks; 7 did not. This is a local result, not an official Development Validation result.
- Failure categories: 2 model errors, 3 runs without a legal `finish`, and 2 target-build failures. The unchanged 24-case manifest, Agent repair logic, prompts, tools, and evaluation criteria were kept fixed.
- Fixed-24 stage: 678 HTTP requests and ¥12.31553240 settled usage estimate. Five requests with missing trustworthy usage remain reserved at ¥2.999846 across `libbpp-popgen` and `libbpp-seq`; those reservations are not counted as settled spend.
- Cumulative smoke + pilot + fixed-24: 720 HTTP requests; 38,275,261 input tokens (33,873,280 cached), 291,211 output tokens, 38,566,472 total tokens. The local ledger records ¥12.48858120 settled and ¥2.999846 reserved, for a worst-case tracked estimate of ¥15.48842720 and ¥14.51157280 remaining under the separate ¥30 limit. This is a local estimate; the provider billing record is authoritative.
- All requests used LongCat-2.0. No DeepSeek fallback occurred.

| Case | Result | HTTP | Settled estimate (CNY) | Failure reason or note |
|---|---|---:|---:|---|
| `launchpad-focal-arm64-amd64-cysignals-efa90da21cf9` | Pass | 22 | 0.11855888 | Target build and artifacts verified. |
| `launchpad-jammy-arm64-amd64-libbpp-raa-dbef5d241db0` | Pass | 11 | 0.14153736 | Target build and artifacts verified. |
| `launchpad-jammy-arm64-amd64-libbpp-popgen-cce52e93a824` | Model error | 10 | 0.12450144 | Four request timeouts; no candidate change. Usage for four requests is still reserved because the response usage was unavailable. |
| `launchpad-jammy-arm64-amd64-libbpp-seq-3d3d20403502` | Model error | 13 | 0.40637872 | `modify_file_tool` received two concatenated JSON argument objects, so argument parsing failed with `ValueError`; no candidate change. One request remains reserved. |
| `launchpad-focal-arm64-amd64-libgnomecanvasmm2-6-4f638ef38203` | Pass | 8 | 0.04660576 | Target build and artifacts verified. |
| `launchpad-focal-arm64-amd64-pyfftw-f9b533c96808` | Pass | 8 | 0.09402744 | Target build and artifacts verified. |
| `launchpad-focal-arm64-amd64-python-pysam-d67bcf3d58a4` | Pass | 19 | 0.06735704 | Target build and artifacts verified. |
| `launchpad-jammy-arm64-amd64-libbpp-core-13069fd09280` | Pass | 34 | 1.52308744 | Passed after one retry; final target build and artifacts verified. |
| `launchpad-jammy-arm64-amd64-pyml-d615cc69fb95` | Stalled | 62 | 1.35710976 | No legal `finish` returned; no candidate change or target build. |
| `launchpad-jammy-arm64-amd64-python-reportlab-515b47bcdcf3` | Pass | 21 | 0.26315928 | Passed after one retry; final target build and artifacts verified. |
| `launchpad-mantic-amd64-arm64-python-reportlab-719ab3a7184a` | Pass | 12 | 0.07307184 | Target build and artifacts verified. |
| `launchpad-noble-arm64-amd64-eegdev-d0b87ba3dd17` | Pass | 36 | 0.26911312 | Target build passed after retry; final candidate tree had no net source change. |
| `launchpad-kinetic-arm64-amd64-golang-github-evanw-esbuild-65a347bd1290` | Pass | 18 | 0.24668928 | Target build and artifacts verified. |
| `launchpad-jammy-amd64-arm64-golang-v2ray-core-1791221b1f30` | Stalled | 31 | 0.25541184 | No legal `finish` returned; no candidate change or target build. |
| `launchpad-jammy-amd64-arm64-rust-blake3-56acd64f65be` | Pass | 11 | 0.08072688 | Target build and artifacts verified. |
| `launchpad-jammy-amd64-arm64-node-re2-836a739b9d33` | Pass | 10 | 0.01742752 | Target build and artifacts verified. |
| `launchpad-mantic-amd64-arm64-lib2geom-a9e4a4a637b3` | Build failed | 58 | 1.37637920 | Three target-build attempts failed the same upstream `EllipseTest.EllipseIntersection` assertion at `tests/ellipse-test.cpp:231` (`xs.size() > 0`, actual 0); 23/24 tests passed on each attempt. |
| `launchpad-mantic-amd64-arm64-r-cran-digest-7a42effc961f` | Pass | 8 | 0.05689072 | Target build and artifacts verified. |
| `launchpad-noble-amd64-arm64-ocaml-sedlex-8b683e125b12` | Build failed | 78 | 0.78616424 | `test/dune` declares public package `jane-street-headers`, which is not defined in the `sedlex` Dune scope; terminal build failure after one attempt. |
| `launchpad-noble-amd64-arm64-python-jellyfish-ae2ffe394736` | Pass | 27 | 0.16228840 | Passed after one retry; target build and artifacts verified. |
| `launchpad-oracular-amd64-arm64-lua-struct-2548b9062e0d` | Pass | 31 | 0.49110744 | Agent returned `finish`; source export, clean replay, target build, and artifact checks passed. |
| `launchpad-plucky-amd64-arm64-libunwind-f18b55e03a91` | Pass | 28 | 1.21774976 | Target build and artifacts verified. |
| `launchpad-questing-amd64-arm64-kdsoap-95149c86d1d7` | Pass | 29 | 0.25631096 | Target build and artifacts verified. |
| `launchpad-resolute-amd64-arm64-xsimd-d8f9ebb3c889` | Stalled | 93 | 2.88387808 | No legal `finish` returned; no candidate change or target build. |

## Comparison and next stage

- The historical DeepSeek official result used Agent 0.1.2 and recorded 16/24 passed, 7 failed, and 1 timeout. This run used local Agent 0.1.3 and LongCat-2.0 and passed 17/24 locally. Because Agent version, provider, and local-vs-official evaluation context differ, the one-case difference is not evidence of a causal success-rate improvement.
- Bundle prepared and checked offline: `evident-longcat-fixed24-20261015T040040Z.zip`, 24 Cases, 24 DSCs, 51 source attachments, 19,637,575 bytes, SHA-256 `c51948e0781b92a64ab7853db88ca85cd96ba72929571bc5cde3355ed67ca44c`. Its manifest suite is `development-recommended-v1`, and its Case IDs exactly match the frozen manifest.
- Official task [DV-20261015T105533Z-54379012](https://matrix.cstcloud.cn/build-bench/development-validation-run.html?run=DV-20261015T105533Z-54379012&lang=zh) was created once on 2026-10-15 at 18:55 Asia/Shanghai for team “西电构智”. Before final submission, all eight historical tasks were terminal, the selected suite was `development-recommended-v1`, and the selected 24 IDs exactly matched the bundle manifest, with 12 cases in each direction. The page displayed the expected bundle name and 18.7 MiB; its local size and SHA-256 were rechecked. The page did not display a SHA-256 field.
- The first official snapshot at 2026-10-15 18:58:47 Asia/Shanghai contained 8 building and 16 waiting cases, with no passed or failed cases yet. All 24 official IDs matched the frozen input. The displayed 0.0% is an in-progress value, not a final success rate. The page reported queue position 1 and an estimated wait of 2 hours; this is not a completion guarantee.
- The receipt, screenshots, pre-submit checks, and first per-case status remain outside Git in `测试结果/evident-longcat-fixed24-20261015T040040Z/monitoring/`. [The sanitized submission index](development-validation.json) records metadata and evidence hashes.
- Final official result: **14/24 (58.3%) passed, 9 failed, 1 timed out**. All 24 are terminal. The participant-visible log fragments and local/official comparison are archived below; no task was resubmitted, cancelled, or modified.
- `bb ready` has not been run. This development evaluation does not establish competition readiness.

## Sources

- [LongCat Responses API](https://longcat.chat/platform/docs/api/responses)
- [LongCat-2.0 pricing](https://longcat.chat/platform/docs/Pricing/LongCat-2.0.html)


## 官方最终结果与逐例对照（10月15日终态，10月16日归档）

### 已完成

23:12检查确认官方任务已完成，页面显示运行4小时：**14/24通过（58.3%）、9失败、1超时**。本地为17/24（70.8%）。两者的通过/未通过判定在21例上一致；3例是本地通过、官方未通过，未出现本地未通过而官方通过的案例。两个方向官方分别为aarch64→x86_64通过6/12（5失败、1超时），x86_64→aarch64通过8/12（4失败）。这不是正式排行榜成绩。

24例最终状态与24份参赛者可见构建日志片段均已归档到实验目录的 `monitoring/official-archive/`。每例有独立来源、大小和SHA索引。两例页面日志与下载文件已按字节/SHA核对一致；长日志按页面正文分段保存，避免工具字符串截断。9份片段正好为262,144字节，可能受到平台片段边界限制，**不声称拥有完整后台日志**。归档中误标与加载占位文本已排除，并以Case ID和文件SHA完成校正核验。原始日志、评测数据、模型请求和ZIP均留在Git外。

完整脱敏逐例索引见 [official-results.json](official-results.json)，回执及哈希索引见 [development-validation.json](development-validation.json)。按冻结清单顺序：

| Case | 本地 | 官方 | 官方原因或说明 |
| --- | --- | --- | --- |
| `launchpad-focal-arm64-amd64-cysignals-efa90da21cf9` | 通过 | 通过 | 官方目标构建及产物验证通过。 |
| `launchpad-jammy-arm64-amd64-libbpp-raa-dbef5d241db0` | 通过 | 通过 | 官方目标构建及产物验证通过。 |
| `launchpad-jammy-arm64-amd64-libbpp-popgen-cce52e93a824` | 未通过 | 失败 | 编译后dpkg-gensymbols报告符号消失，dh_makeshlibs失败。 |
| `launchpad-jammy-arm64-amd64-libbpp-seq-3d3d20403502` | 未通过 | 失败 | 共享库符号表仍与实际导出不一致，dpkg-gensymbols/dh_makeshlibs失败。 |
| `launchpad-focal-arm64-amd64-libgnomecanvasmm2-6-4f638ef38203` | 通过 | 通过 | 官方目标构建及产物验证通过。 |
| `launchpad-focal-arm64-amd64-pyfftw-f9b533c96808` | 通过 | 超时 | FFT测试仍在推进时达到官方4小时含环境准备的构建时限；随后出现shm/工作目录清理警告。 |
| `launchpad-focal-arm64-amd64-python-pysam-d67bcf3d58a4` | 通过 | 通过 | 官方目标构建及产物验证通过。 |
| `launchpad-jammy-arm64-amd64-libbpp-core-13069fd09280` | 通过 | 通过 | 官方目标构建及产物验证通过。 |
| `launchpad-jammy-arm64-amd64-pyml-d615cc69fb95` | 未通过 | 失败 | pyml_tests在run file with filename测试中SIGSEGV；日志显示qemu target signal11。 |
| `launchpad-jammy-arm64-amd64-python-reportlab-515b47bcdcf3` | 通过 | 通过 | 官方目标构建及产物验证通过。 |
| `launchpad-mantic-amd64-arm64-python-reportlab-719ab3a7184a` | 通过 | 通过 | 官方目标构建及产物验证通过。 |
| `launchpad-noble-arm64-amd64-eegdev-d0b87ba3dd17` | 通过 | 失败 | gcc不接受-fno-cf-protection，configure判定C编译器不能生成可执行文件并退出77。 |
| `launchpad-kinetic-arm64-amd64-golang-github-evanw-esbuild-65a347bd1290` | 通过 | 失败 | Go1.18在go构建阶段触发lfstack.push invalid packing致命错误；更深层原因尚未证实。 |
| `launchpad-jammy-amd64-arm64-golang-v2ray-core-1791221b1f30` | 未通过 | 失败 | TestLongRequestHeader在HTTP头解析测试中发生空指针panic。 |
| `launchpad-jammy-amd64-arm64-rust-blake3-56acd64f65be` | 通过 | 通过 | 官方目标构建及产物验证通过。 |
| `launchpad-jammy-amd64-arm64-node-re2-836a739b9d33` | 通过 | 通过 | 官方目标构建及产物验证通过。 |
| `launchpad-mantic-amd64-arm64-lib2geom-a9e4a4a637b3` | 未通过 | 失败 | EllipseTest.EllipseIntersection断言失败；24个CTest测试中23个通过。 |
| `launchpad-mantic-amd64-arm64-r-cran-digest-7a42effc961f` | 通过 | 通过 | 官方目标构建及产物验证通过。 |
| `launchpad-noble-amd64-arm64-ocaml-sedlex-8b683e125b12` | 未通过 | 失败 | test/dune声明的公共包jane-street-headers不在sedlex作用域定义。 |
| `launchpad-noble-amd64-arm64-python-jellyfish-ae2ffe394736` | 通过 | 通过 | 官方目标构建及产物验证通过。 |
| `launchpad-oracular-amd64-arm64-lua-struct-2548b9062e0d` | 通过 | 通过 | 官方目标构建及产物验证通过。 |
| `launchpad-plucky-amd64-arm64-libunwind-f18b55e03a91` | 通过 | 通过 | 官方目标构建及产物验证通过。 |
| `launchpad-questing-amd64-arm64-kdsoap-95149c86d1d7` | 通过 | 通过 | 官方目标构建及产物验证通过。 |
| `launchpad-resolute-amd64-arm64-xsimd-d8f9ebb3c889` | 未通过 | 失败 | doctest的343项测试中10项失败，8814项断言中49项失败，包含expand/shuffle结果不匹配。 |

三项差异的证据边界：

- **pyfftw**：本地候选在测试比较前主动计算Dask数组，未放宽数值容差。本地构建/产物校验通过；官方片段在14,399秒仍执行FFT测试，之后进入timeout。当前只能确认测试未在官方4小时限制内完成，不能据此断言候选逻辑正确或错误，也不能保证延长时间便会通过。
- **esbuild**：本地候选处理了不同Go Wasm shim中的字符串兼容，本地构建通过；官方先在Go1.18运行时出现 `lfstack.push invalid packing` 致命错误，后续构建退出。片段未证明深层原因，不能直接归为Agent补丁缺陷或平台缺陷。
- **eegdev**：本地第二次构建通过时最终树与原输入完全相同，不能把它算作已证明的修复贡献。官方仍因 `-fno-cf-protection` 不被GCC接受而configure失败。两边工具链/硬化选项环境差异需要另行复现；保留本地评测器17/24的原始指标，不改写历史。

其他未通过案例中，popgen和seq是符号表检查失败，pyml是测试段错误，v2ray-core是HTTP头测试空指针panic，lib2geom是ellipse交点测试断言，sedlex是Dune包声明，xsimd是10项测试/49项断言失败。日志中出现qemu并不能单独证明模拟器是根因；本报告只把可见错误作为已证实事实。

本轮LongCat已报告用量与费用（接口冒烟、预选样本、固定24例合计）：720次HTTP，715条已结算；输入38,275,261 token（缓存33,873,280），输出291,211，总计38,566,472。5次请求没有可信用量，未计入已知token总量，继续保留¥2.999846预留。已结算费用估算¥12.48858120，保守占用¥15.48842720，独立¥30上限下余额¥14.51157280。官网监控和本次归档未发起模型请求；金额仍以供应商账单为准。该账本与DeepSeek已授权¥60账本独立。

### 进行中

本轮LongCat官方任务与日志归档已经结束；正在提交报告和索引并普通push，完成后停止 `evident-longcat-24`。独立DeepSeek60元续测由另一条监控负责，本报告不改动其进程、预算或结果。

### 未完成

- 官方只提供参赛者可见日志片段；未取得或声称拥有完整后台日志。三项本地/官方差异的更深层复现尚未进行。
- `bb ready`尚未执行，不能称比赛就绪。没有启动200例。
- 旧DeepSeek官方16/24使用Agent0.1.2；本轮是Agent0.1.3 + LongCat-2.0，官方14/24。版本、模型与环境同时变化，不能将成绩差异作为某一个因素的因果证据，也不能保证修复必然提高成功率。

### 下一步

按本轮授权完成报告推送后停止此条LongCat监控，保留唯一官方Run与全部证据。先围绕三项差异与已有未修复案例做针对性的复现和修复评估，再决定是否进行更大规模实验；当前不启动200例。正式比赛就绪仍须单独执行并通过 `bb ready`。
