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
- Next: monitor the existing task every 30 minutes without resubmitting or modifying it. Once all 24 cases are terminal, archive available official logs and results, compare them with the local results, and update this report.
- `bb ready` has not been run. This development evaluation does not establish competition readiness.

## Sources

- [LongCat Responses API](https://longcat.chat/platform/docs/api/responses)
- [LongCat-2.0 pricing](https://longcat.chat/platform/docs/Pricing/LongCat-2.0.html)
