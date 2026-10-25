# Baseline Official Adaptation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement task-by-task. Steps use checkbox syntax for tracking.

**Goal:** Adapt baseline 0.1.5-feedback.1 to official model access while preserving its repair behavior, then validate and package for Hosted Smoke.

**Architecture:** Translate Chat requests/responses only at the provider boundary. Keep the native controller, internal history representation and private provider implementations.

**Tech Stack:** Python standard library, unittest, Git worktree, official Starter Kit rc.5.

**Spec:** `docs/superpowers/specs/2026-10-25-baseline-official-design.md`

## Global Constraints

- Source baseline: 476e647f5a51377b109875bf5bcf19a3432e94ea; new branch evident-baseline-official-20261025.
- No changes to controller.py, managed.py, file_tools.py, prompt.txt, feedback.py, runtime.py. case_adapter.py is narrowly extended for official task.json input after first Hosted Smoke exposed the missing contract.
- No merging newer investigation/planning/layered-evidence behavior.
- Official only: injected BB_MODEL_BASE_URL/NAME/TOKEN_FILE; Chat, store=false, n=1, output<=32768, payload<=16MiB, retries=0, serial.
- Preserve private provider behavior; no secrets/cases/tests/runtime artifacts in ZIP.
- Distinguish local static/synthetic checks from Hosted Smoke and final confirmation.

## Review Focus

1. Partial official configuration plus valid personal settings must fail, not fall back (Task 2).
2. Assistant text plus tool calls and subsequent tool results must preserve history and call IDs (Task 2).
3. Failed/partial replies must not execute tools or permit another official HTTP request (Task 2/3).
4. Imported adapter diagnostics/ledger signatures must match this baseline without replacing its private provider logic (Task 2).
5. Formal packaged entry must retain supervision and leave real edits in work/repo with independent build pending (Task 3).

## Task 1: Isolate and measure baseline

Files: this design/plan; external evidence directory `文档/baseline官方接口核查-20261025`.
Interfaces: baseline commit -> unchanged Agent and recorded original-suite result.

- [ ] Create independent worktree/branch; record native-tool fallback and baseline SHA.
- [ ] Run `python -B -m unittest discover -s tests -q` in the Agent directory, record all failures/skips.
- [ ] Commit design and plan using configured Git identity 1243234.

## Task 2: Reuse official boundary adapter

Files: create src/official_provider.py and tests/test_official_provider.py; modify src/provider.py; only add narrowly required helpers if baseline interfaces require them.
Interfaces: `provider_from_environment(ledger, trace, environ=None)` -> `Provider`-compatible official provider; `request(items, tools, stage, force=None)` -> native completed response with output/usage.

- [ ] Select and pin the smallest existing adapter revision and its tests; document dependency differences.
- [ ] Import tests first. Run targeted unittest discovery; expected RED is missing official configuration/Chat support.
- [ ] Import adapter and add official-config dispatch before the existing private-provider branches. Retain internal representation and existing ledger unpriced APIs.
- [ ] Verify exact Chat payload, token-file priority, missing config rejection, tools/history/usage translation, 16MiB/32768 limits, no concurrency/retry, terminal errors and redaction.
- [ ] Run targeted adapter tests and original suite; expected PASS with no additional original failures. Commit implementation and tests.

## Task 3: Formal entry and diagnosis

Files: tests/test_official_integration.py; src/main.py only if safe stage reporting is needed; tests for any new reporting behavior.
Interfaces: actual `python -m src.main` from whitelist package -> worktree changes, agent-result.json, safe nonzero failures.

- [ ] Import formal-entry synthetic HTTP tests before implementation. Expected: no regression in actual module entry, edits, read-only inputs or no-retry behavior.
- [ ] Cover success read/edit/check-unverified/finish, truncation, refusal, missing usage, 429 and blocked request deadline; reject partial tools before edits.
- [ ] Add a failing test for initialization-stage diagnosis if baseline hides the official error code; implement only safe known code and exception-type logging.
- [ ] Run formal-entry and full Agent suite on Linux, plus Windows where supported. Commit tests and minimal diagnostics.

## Task 4: Package and qualification

Files: agent.yaml version 0.1.5-official.1, README.md; release/verification notes. Generated evidence and ZIP outside source worktree.
Interfaces: immutable checked source -> whitelist directory -> official ZIP/hash -> hosted run.

- [ ] Verify protected repair modules byte-for-byte against baseline; review complete diff and run final regression.
- [ ] Whitelist agent.yaml, requirements.lock, README.md, src; use unmodified rc.5 `bb check` and `bb package`; preserve exact ZIP/SHA256.
- [ ] Re-extract final ZIP and run formal synthetic entry tests against it.
- [ ] Obtain a fresh whole-branch review, address material findings with RED/GREEN tests, commit final changes and update verification notes.
- [ ] Open My Submissions; if authenticated upload exact ZIP and run Hosted Smoke. Monitor with bounded waits. Record submission/run IDs and qualification/build evidence. If login is absent, request user login, retaining ready ZIP and honest pending state. Do not confirm final entry.

## Execution decisions

- User authorized plan then immediate execution; no additional plan-review pause.
- Native create_worktree returned `Not a git repository` because chat cwd is the repository's parent. Fallback: git worktree add in actual buildbench-team repository; sibling workspace preserves all existing worktrees.
- Execute inline. Skill requires one independent whole-branch reviewer at the end; no parallel implementation agents.

## Task 5: Real hosted input correction (2026-10-26)

First Hosted Smoke for .1 failed at workspace initialization: official Runner emits input/task.json and full Case envelope, while the legacy fixture supplied case.json/extracted sources.

- [x] Read unmodified rc.5 run-agent-case.sh and model-hello edit.py to establish task.json fields, Case envelope and RPM example format.
- [x] Import standalone a43fb11 case adapter and task input tests, observe RED against old loader; implement task parsing with legacy precedence and no invented architecture.
- [x] Add task-only context at the official provider boundary (input/ repair paths, actual package format); keep controller and original prompt file unchanged.
- [x] Test actual module entry with Case envelope, input/ edits and preserved manifest, malformed task reason/no model request; observe RED/GREEN.
- [ ] Run final full Linux suite, narrow independent review, official check/package, and actual task/legacy entry acceptance against final .2 ZIP.
- [ ] Upload new immutable .2 version and rerun Hosted Smoke; retain .1 failed submission and evidence.
