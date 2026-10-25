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

Task 4 verification: Linux 174 tests OK; Windows 174 tests with identical 14 baseline failures and 12 skips, no new failures (windows-comparison.json). 13 protected source modules verified by Git blob IDs. Final artifact from source commit aa23e19a3c08ad2c11c8409edddcaa7d08b8f27e: SHA256 93c157b503b69951d5a0c4ba7a96818ce4315c030ac061ad65bf80152aee3b5c, 43772 bytes, official checker valid (19 files), extracted ZIP formal-entry tests 8 OK.
Hosted: Uploaded exact artifact, platform hash prefix matches. Submission 20261025T155537Z-77d953ff; platform static check passed. Hosted Smoke started; currently preparation/initial failure reproduction, official model/Agent/final build not yet run. Final confirmation untouched.

Hosted run c8562ac187c6 failed before model initialization: workspace_initialization/ValueError. Current official runner/run-agent-case.sh emits task.json, not legacy case.json; work/repo holds Case envelope with allowed repair input/. The baseline fixture only modeled case.json, so synthetic acceptance missed this boundary. Official hello is RPM; legacy prompt is Debian-only.
Ruling: Narrowly expand input adapter scope (case_adapter.py) to support task.json while retaining legacy precedence. Add task-only provider prompt context describing Case envelope and actual package format. Controller, prompt.txt and editing/feedback/runtime remain unchanged. This is necessary official input adaptation, not a repair-loop capability rewrite. Import smallest a43fb11 case adapter and task tests; preserve failed artifact and publish 0.1.5-official.2 after RED/GREEN and full regression.

Task 5: task.json loading and task-only format context implemented from a43fb11. Linux 185 OK; .2 pre-review candidate SHA 6d938779... checked and packaged but NOT uploaded. Follow-up independent review found task-only input/ write boundary was prompt-only. Added four formal negative tests (both edit tools against manifest/config), all four RED; new OfficialWorkspaceFiles subclass guards common _save commit point and is installed only for task input. Task tests15 GREEN (one Windows POSIX skip); controller/native file tools untouched. Final .2 release will be built in a separate folder after full regression.
