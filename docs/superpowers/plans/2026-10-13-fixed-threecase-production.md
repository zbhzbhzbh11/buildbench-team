# Fixed three-case production evaluation implementation plan

> **For agentic workers:** Use TDD for host integration and independent review before real requests. Do not modify the formal Agent.

**Goal:** Measure fixed Agent 0.4.12 once on each of the three preselected Cases, then make an evidence-based expansion decision.

**Architecture:** A new serial host consumes the sealed startup-ready contracts and pinned original controls. Production executes the existing main module with transparent host transport recording, preseeded canonical ledgers and a persistent registry. Candidate validation reuses the unchanged formal validator, clean replay and source roundtrip; complete Windows/WSL/Docker/resource clocks remain mandatory.

**Tech Stack:** Python stdlib, PowerShell, WSL Ubuntu24.04, cached Docker target images, existing formal validation helpers.

**Spec:** User's 2026-10-13 fixed-version three-case evaluation instruction; immutable prior report `测试结果/fullfile-startup-acceptance-20261012/report.md` and entry audit `tmp/fullfile-startup-loop-20261012T134244Z/future-threecase-command-audit.md`.

## Global constraints

- Continue feature/fullfile-evident-success-first. Agent commit572af2c9e216b8c53479d2d823f92e991368ceca and ZIP SHA301a202c73dde32b1ef116d92284f5b13a847d6be4c2743de3812f4959bd608f are fixed. Agent61files, SYSTEM, RAG and Provider may not change.
- Experiment root `tmp/formal-threecase-eval-20261013-6bbfc5d0`; native root `/home/han/formal-threecase-eval-20261013-6bbfc5d0`. Root alone launches actual phases, requests, Docker and target builds.
- History94HTTP/797917Token/1.769378CNY/12targetbuilds. Shared preparation loop retains old identity and counter4/60, cost.076540/30. One new smoke only, <=6HTTP and original local3CNY ceiling; no reset.
- Canonical three-case ledgers each12HTTP/1CNY/deepseek12; aggregate36/3; persistent CaseBudget12/80000/600, max output4096. No balance transfer or restart.
- Build meter preserves exact prior3baseline prefix, cap6, at most1candidate per Case. No original target builds.
- Models receive only original input/log/metadata, frozen knowledge and SYSTEM. Production instruction=None. No validation feedback, old patches or cross-Case data.
- Ordinary model/patch/build failures close and continue. Clock>100ms, identity/account/budget/host defects stop all. No Agent repairs after an evaluation starts.
- Local host/report commits allowed, progress document updated first. No automatic push, PR, main merge, official upload, ready or24 execution.

## Review focus

- Default main Ledger90 does not loosen preseed12/1; deletion/migration cannot reseed or refund.
- Transparent recorder preserves original Provider request/response behavior and captures actual attempts including errors; unknown usage remains reserved.
- Preflight must not start canonical600second deadline or register a paid request.
- Native paths, package namespaces and UTF-8 cross-process JSON must match actual files, not saved boolean flags.
- Partial candidates after model error retain separate statuses; replay/build success alone cannot become verified end-to-end success.

## Task1: Runtime entry and durable model budget integration

Files: `tools/threecase_evaluation_runtime.py`, `tools/tests/test_threecase_evaluation_runtime.py`.
Interface: `run_official(workspace, agent_snapshot, evidence, *, environment, registry_path, case_index, mode='case', shared_loop=None, deadline=600)` returns execution/ledger/wire/report metadata. `run_smoke(...)` may use pinned Controller.run with stage smoke to preserve existing SharedLoopBudget adapter, clearly separate from production.

- [ ] RED actual main-module fixture with preseed12/1, canonical registry, no-send preflight, unmodifiedSYSTEM/RAG/provider/output parity.
- [ ] RED timeout/connection error/unknown usage/partial write/missing ledger/restart/moved path/duplicated attempt transport fixtures.
- [ ] GREEN minimal transparent transport capture and registry checks. Production command remains real `python -B -m src.main`; credentials memory only.
- [ ] Windows/WSL offline regression, report explicit commands/results. No actual paid request or Docker by worker.

## Task2: Original inheritance and candidate validation

Files: `tools/threecase_evaluation_validation.py`, `tools/tests/test_threecase_evaluation_validation.py`.
Interfaces: `check_original_material(control,row,configuration)` strict pure binding; `probe_dependencies(row,control,configuration,output,host_clock,docker_clock)` runs only original BUILD_SCRIPT prefix before build marker; `validate_candidate(original_workspace,modified_workspace,row,control,configuration,output,meter,host_clock,docker_clock)` returns patch/replay/roundtrip/target/artifact outcome.

- [ ] RED original result/file mismatch, metadata/toolchain/image/resource drift and source contamination.
- [ ] RED no candidate uses0build; invalid patch/replay/roundtrip skip target; valid candidate uses1build with all required artifacts; model error remains independent.
- [ ] GREEN reuse original validation APIs unchanged. One current dependencies-only probe per Case verifies exact original installed toolchain and image; cannot silently inherit drift.
- [ ] RED/GREEN full-clock nested launch/resource binding and no duplicate candidate reservation.
- [ ] Offline Windows/WSL tests. No actual Docker, source roundtrip or target build by worker.

## Task3: Parent host, clocks and fixed-case contracts

Files: `tools/formal_threecase_evaluation.py`, `tools/tests/test_formal_threecase_evaluation.py`, `tools/run_formal_threecase_phase.ps1`, necessary docs.

- [ ] RED frozen package/Agent61/initial input/source/original/meter/registry/context wire consistency and one-time phase rules.
- [ ] GREEN phase CLI prepare/pre-freeze/freeze/post-freeze/startup/smoke/deps/model/candidate/close/report with root-owned serial launch, complete raw100ms clocks and bounded Windows proxy cleanup.
- [ ] Production model starts once perCase only after all predecessors are closed, irrespective of previous Case success. Never apply legacy prior-success gate.
- [ ] Source code/host tests + fresh independent review; fix host issues before real model only. Local host commit after progress update, then freeze same host code.
- [ ] Explicit smoke ruling: new host entry differs from old frozen host; preserve old successful interface evidence but require one fresh <=6 preparation smoke on shared remaining counter before production.

## Task4: Actual fixed-version evaluation and delivery

- [ ] Verify registered source seed ledgers, prior3-build prefix and Agent/host commit distinction; fresh pre/post complete clocks and production startup0HTTP.
- [ ] One actual preparation smoke, read/diagnosis/edit/independentfinish/disk/usage/clock acceptance, failure stops evaluation.
- [ ] EachCase: current dependency/image/original binding, one main module model run, full closure; no candidate skips build; net candidate audited/replayed/roundtrip/once target + artifact audit.
- [ ] OrdinaryCase failure continue; hardstop records not_run_due_to_stop for all remaining entries. No sameCase repeats or Agent updates.
- [ ] Full3-row result, preparation/Case/history totals, unknown reservations, exact commands, evidence and independent audit. Decide go_24/no_go_24/blocked autonomously. No24 paid execution.
- [ ] External progress update, local host/report commit, verify finalAgent61andZIP unchanged, no push.
