# POSIX archive return and saved-R1 recovery plan

> **For agentic workers:** Execute inline using superpowers:executing-plans and TDD. Independent evidence audits run in parallel, followed by one whole-change code review. The user explicitly authorized continuous execution without repeated stage approvals.

**Goal:** Return native Linux source evidence without creating Windows symlinks; recover exactly the saved Ectrans R1 independent validation with zero model requests, and audit Pybigwig from saved evidence.

**Architecture:** Add an explicit archive-only VMLink API. Windows retains validated tar, receipt, index and flat DSC attachments; Linux retains and verifies real source trees using existing delivery, cumulative-quality and clean-replay checks. A dedicated no-model recovery entry uses the existing VMBridge build/receipt gates without pretending a Windows source tree exists. Core/Digest default mirror path remains unchanged.

**Tech Stack:** Existing Python, pinned SSH UbuntuVM/Engine, standard tar/JSON/POSIX lstat, existing ARM64 Validator route and canonical serial locks.

**Spec:** User's current Runner/Ectrans/Pybigwig request; old final report at D:/竞赛/build-bench/测试结果/evident-seven-pilot-20261025T065507Z/reports/最终报告.md; latest agent.md SHA c1897d700cd5a2747b4df110f550e2b0c496ab9f1a484d3366ac22cdac90e8cd.

## Global constraints

- New independent D checkout from clean latestmain26b5725, feature/vm-posix-return. Import prior9cfd4c9 Runner/Agent bytes; never modify old checkout, frozen run/book/STOP, receipts or candidates.
- Agent42b3326893e0652e641293b78d571880548af097 and ZIPbc95ed4118513c4415fcbcc05d9e74934ba68dee5f04da151dfbf80f78a22769 remain unchanged. No Agent/model/website operations, no credential loading, no ledger writes.
- Ectrans only: CIDlaunchpad-noble-amd64-arm64-ectrans-50e45e72102d; saved R1 candidate53483ef3d2b7b54247581793627ee8bb3bab45fde58cbfdfe81796895fd3a339. One recovered independent build, notR2. Image59301332..., originalrun.sh218dbd8f..., jobs2/internal3600, existing outer4200.
- Preserve link type/text, dangling links/chains, regular bytes/exec modes and directory structure. No dereference, dropping links, fake inventories, privileged Windows symlink workaround or global security changes.
- Raw old receipt/tar omitted directories. Preserve it unchanged; a new native capture records current full directory metadata and explicitly cannot prove historical empty-dir/mode state at R1 end.
- Native transfer qualification may use existing Libmceliece source only; no Agent or full build. RISC-V material preaudit may run read-only; registration and Case builds wait until this task finishes, then a separate branch/freeze.
- All scratch, cache, tar, logs and new outputs D or D-backedVHDX. Preserve backups, old WSL/Desktop and Core/Digest official task.

## Approaches and ruling

1. Windows privileged symlinks: rejected; requires a security/global workaround and does not remove host POSIX assumptions.
2. Virtual Windows source tree: rejected for this recovery; expands inventory/copy/quality/replay semantics and risks claiming a nonexistent tree.
3. Explicit archive-only return and Linux audit: selected as the smallest interface for saved-R1 recovery. Existing full mirrored Agent-round flow is not silently converted or claimed qualified for linked source trees.

## Review focus

- Duplicate/aliased names, absolute or traversing names, special/hardlink entries, sparse payloads, symlink parents and chain escape must fail before derived writes.
- Safe relative ../, dangling links, link chains, directory links and safe internal cycles remain literal POSIX links; do not use WindowsPath.resolve or tar order for semantics.
- Byte, size, mode, link text, receipt bytes/hash and source-inventory projection must all be verified.
- Linux audit binds original request/receipt/archive, unchanged three source inventories, DSC attachments, clean replay and cumulative quality; host does not bypass old identity checks or fake workspace roots.
- Recovered build is at-most-once after committed/pushed Runner+new freeze, idle/resources/serial guards and exact saved R1 identities; no model or hidden whole-build retry.

## Tasks

### Task1: Reproduce and safe archive boundary

Files: tools/evident_eval/vm_posix_archive.py; tests/test_vm_posix_archive.py; vm_link.py; tests/test_vm_link.py.

- [x] Read original call chain and protected evidence; native idle/resources, rawR1 files/modes/links verified. Minimal real Windows symlink creation reproduced WinError1314 in a fresh D directory. Both original links are relative and currently non-dangling.
- [x] Baseline explicit guarded166 tests; add RED archive-only tests for files/dirs/exec/relative/dangling/chains/directory links/cycles and refusal cases above.
- [x] Implement validate/index/import with no Windows tree materialization; shared archive export factor preserves default mirror semantics, archive-only additionally verifies mode/duplicates/receipt identity.
- [x] GREEN applicable suite; preserve errors, no broad legacy discovery.

### Task2: Native tree audit and real return

Files: tools/evident_eval/vm_posix_recovery.py; tests/test_vm_posix_recovery.py; native capture/restore functions in vm_posix_archive.py.

- [x] RED proof binding and no-model/one-case/one-attempt guards; native POSIX roundtrip tests, include empty dirs and modes.
- [x] Linux creates new audit/output directories, checks oldR1 delivery, quality and clean replay using current functions, captures full source trees and checks native restore. Host stores archives/index/proofs/flatDSC only and verifies all bindings.
- [x] Real EctransR1 return and Libmceliece2215-link material return tests; original candidate and old receipts unchanged. No full build yet.
- [x] Relevant Core/Digest host mirror, bridge, worker, source/mode, ledger-no-write and archive regressions; independent code review; fix Important findings before freeze.
- [x] Update external Chinese progress; commit/push Runner repair, record exact new SHA and new recovery freeze. Original run remains stopped.

### Task3: Recover one independent EctransR1 build

Files: no-model recovery orchestration and separate receipt/report outputs; original official inputs/scripts untouched.

- [x] Fresh identity/resources/idle/locks; freeze minimum disk host20GiB/guest15GiB, hostmem4GiB/guestMemAvailable2GiB, jobs2/inner3600/outer4200. Stage committed helper inventory.
- [x] Existing VMBridge executes one originalR1 candidate independent build. Store full check/build stdout/stderr, JSON/events, exits/timings and formal artifacts separately from diagnostics.
- [x] Pass: local pass/pending website. Source fail: bound feedback usable for futureR2, no Agent now. Environment/delivery fault: diagnose and preserve, no mechanical full retry.

### Task4: Pybigwig audit and final report

- [x] Read-only parallel audit of DEB/control/ar/ELF, exactcommands, R1 candidate inclusion, R2 source/log/trajectory and active revert, stop rule. Separate facts/inferences/missing data; no source/model/build changes.
- [x] Verify old protected files and canonical ledger SHA unchanged/newmodelcost0; final VM idle; update own handoff namespace and externalprogress, reports and ordinary docs push.
- [x] Continue queued RISC-V task only after current recovery terminal; use material preaudit as evidence, separate implementation/freeze and sequential VM mutation/build.

## Ledger

- Workspace ruling: native worktree API cannot specify D placement, so user-required D storage uses a new isolated D clone; old checkout remains clean9cfd4c9. No WSL/bash setup or installs needed.
- Workflow ruling: user opts out of repeated questions/stage approvals; the detailed constraints authorize normal design/testing decisions. No additional design gate requested.
- Evidence boundary: initial WinError occurs in Windows Python VMLink.fetch_job→Path.symlink_to after complete rawtar download; old tar has zero directory entries. Native oldR1 link bytes/modes match receipt; canonical ledger SHA473863b8... unchanged.

- Verification ledger: native28 tests (27 pass, one Windows-only skip); host guarded223 tests initially220 pass/3 native-only skips. Added frozen-baseline tamper regression RED then GREEN; final guarded suite224 tests:221 pass/3 native-only skips. Real Ectrans869 nodes and Libmceliece2732 nodes/2215 links roundtrip identical.
- Review: four Important archive/recovery findings fixed with RED/GREEN tests (repeated link expansion, completed-delivery gates, explicit quality state, old-cache read-only behavior); operator review found baseline-freeze binding, also fixed with RED/GREEN. No Critical finding.
- Repair boundaries: preserve default mirrored flow for Core/Digest; new archive-only saved-R1 recovery is explicit. Future linked-source Agent multi-round orchestration is not claimed qualified by this recovery.
- Preserved diagnostic failures: host tar reads changed Windows access time; stable identity excludes access time and additionally hashes before/after. Working-tree identity and DSC roundtrip identity differ only by existing permitted quilt export metadata and are independently bound. Neither correction changes saved candidate bytes.

- Terminal recovery: check0/build1, Validator1726s/host1775s, nottimedout, CMake fiat path matches exact original log. No normal source build/tests/DEB. Static339 package audit supports dependency-export mismatch, not newly proven Runner failure. FutureR2 rawfeedback available; human static guidance must be labeled. NoAgent/model/website.
