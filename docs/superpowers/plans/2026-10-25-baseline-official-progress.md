# Execution ledger - plan: docs/superpowers/plans/2026-10-25-baseline-official.md

Base: 476e647f5a51377b109875bf5bcf19a3432e94ea.
Task 1: in progress. Worktree created on evident-baseline-official-20261025. Original regression running; output saved outside repo.
Pre-flight: Task 2 Provider must accept existing Ledger.record_unpriced/attach_unpriced_usage and baseline _diagnostic signature; Task 3 consumes same internal response items. No controller changes permitted.
Ruling: Explicit user instruction to plan then execute overrides the skill's redundant handoff approval. Continue inline.
Ruling: Retain real tests and staging evidence outside the submission; direct Agent source includes tests, so whitelist staging is required.

Task 1: complete. Linux baseline: 147 tests OK, baseline-linux.log. Windows baseline: 147 tests, 14 existing failures, 12 POSIX skips; baseline-regression.log. Linux target environment establishes clean baseline; do not modify existing loop to repair Windows-only assertions.
Task 2: complete. Pinned donor a43fb11; no new ledger/helper dependencies required. Original official tests RED (configuration missing, 17 tests); import adapter plus three dispatch lines -> GREEN. Provider/private branches otherwise unchanged.
Task 3: complete. Added safety tests RED (metadata/initialization stage); minimal metadata traces and safe initialization logging -> GREEN, 26 official tests. Linux entire Agent: 173 tests OK (adapted-linux.log).
Ruling: Use earliest self-contained adapter instead of latest donor; latest depends on ledger/tool_history interfaces absent from baseline. No capability expansion or core-loop modification.
Task 4: in progress. Version 0.1.5-official.1; whitelist packaging and independent whole-branch review next. Official browser opened at login; user selected login then continue smoke.

Review: independent read-only reviewer found one Important/P2: invalid falsy tool_calls shapes accepted via `or []`. Added 4-case regression, observed RED, fixed explicit type validation; official suite 27 OK. No other Critical/Important/Minor findings. No declined behaviors expanded: actual repair rate and Hosted Smoke remain external acceptance.
Ruling: Docker daemon unavailable; bb shell wrappers fail before running checker. Use unchanged rc.5 runner.check_agent and runner.package_agent directly, report this distinction. First candidate 410dbbce... is pre-review only, NOT uploaded; retain and generate a separate final release folder after the fix.
