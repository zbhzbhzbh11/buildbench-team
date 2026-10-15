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
- This synthetic smoke is interface evidence, not a fixed-case result. Fixed-24 cases run: 0.

## Preselected pilot

- Status: 3/3 preselected pilot cases completed with candidate changes, clean replay, source export verification, target build, and artifact identity checks all passing.
- Cases: `launchpad-focal-arm64-amd64-cysignals-efa90da21cf9`, `launchpad-jammy-arm64-amd64-libbpp-raa-dbef5d241db0`, and `launchpad-mantic-amd64-arm64-r-cran-digest-7a42effc961f`. These match the prior fixed-24 run contract and cover both build directions.
- Each pilot used 12 HTTP calls. Case-local usage estimates were ¥0.04118944, ¥0.09959640, and ¥0.02392568.
- Cumulative LongCat usage including the six-call smoke: 42 HTTP calls; 291,026 input tokens (245,120 cached), 8,929 output tokens, 299,955 total tokens; ¥0.17304880 estimated, no open reservations, ¥29.82695120 remaining.
- Pilot results remain in the independent experiment directory and are not included in `fixed24-results.json`.

## Next stages

- Run all 24 fixed cases in the unchanged manifest order, stopping before any request whose reservation exceeds the remaining ¥30 LongCat budget.
- Build one Development Validation bundle from the 24 final worktrees and submit it once after checking the account, team, suite, case IDs, bundle hash, and active-run lock.
- `bb ready` has not been run. This development evaluation does not establish competition readiness.

## Sources

- [LongCat Responses API](https://longcat.chat/platform/docs/api/responses)
- [LongCat-2.0 pricing](https://longcat.chat/platform/docs/Pricing/LongCat-2.0.html)
