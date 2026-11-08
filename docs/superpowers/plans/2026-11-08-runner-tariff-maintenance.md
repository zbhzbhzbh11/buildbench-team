# Runner Tariff Maintenance Implementation Plan

> **For agentic workers:** Use superpowers:subagent-driven-development. The user explicitly authorized implementation, free tests and activation without another design approval.

**Goal:** Keep the existing fixed200 R1 workflow progressing after short tariff evidence expires, while preserving every financial and process safeguard.

**Architecture:** Preserve the immutable child execution epoch and Native75. Add one exclusive maintenance owner that may adopt the current child, refresh public tariff metadata ahead of expiry, and create a successive immutable epoch only after the previous child, workers, claims, requests and original locks are reconciled. It never schedules individual Cases or overlaps children. Original paid stages are observation only.

**Tech Stack:** Existing Python3.11/Linux han, flock, atomic JSON, subprocess child bootstrap, official GET-only price/account helpers.

**Spec:** Explicit user instructions in this chat on 2026-11-08 and the trusted current-user delegation from source chat 01a1393b-288c-75d3-b5f7-ce5ace153e57. Current valid v12 has already restored source9; maintenance implementation must not delay or mutate it.

## Global Constraints

- Same fixed200, Agent/ZIP/model/strategy, original shared200CNY, every original cost/unknown/reserved/sending row, perCase cumulative1200sec and per-request valley gates.
- No new perCase amount, token, request limits or budget pools. No recharge, clearing STOPs, replaying paid stages, official operations or completeCase builds.
- Old request pricing/receipts and old frozen directories are immutable. New quotes are append-only operational metadata.
- Native75 only supports the frozen current tariff .02/1/4 CNY/million; incompatible observed prices must produce a recoverable shared wait with zero paid requests. Dynamic new-price accounting is an explicit limitation, not a claim of this patch.

## Review Focus

- Refresh success with stale/changed model, account, raw hash or incompatible rates must not grant paid admission.
- Four concurrent callers, crash after intent, or restart with a live original child must never create a second child or repeat settlement.
- Unknown or failed GET, real peak, live claim and unknown process identity are separate shared waiting states.
- A preparation failure is not an unclaimed Case; existing validated zero-dispatch proofs retain remaining original time.
- A maintained lifecycle completing its eligible queue is not full200 completion or website coverage.

### Task 1: Durable maintenance lifecycle

Files: `tools/old_route_tariff_maintenance.py`, `tools/tests/test_old_route_tariff_maintenance.py`.

Interface: `MaintenanceController.tick(now, hooks)` with exclusive owner lock, append-only refresh/spawn intents, process reconciliation and recoverable wait/backoff. Hooks observe, refresh, prepare, spawn and reconcile the child intent.

- [ ] Write and run failing tests for preexpiry/expiry refresh, shared single owner, failure/backoff/recovery, peak wait and unknown spawn recovery.
- [ ] Implement the minimal state machine without imports of production credentials/Agent code.
- [ ] Run meaningful multiprocessing fixtures, verify exactly one refresh/spawn and no mutation of historical quotes or costs.

### Task 2: Existing production adapters

Files: `tools/old_route_tariff_adapter.py`, `tools/tests/test_old_route_tariff_adapter.py`.

Interface: CLI adopts an explicitly hash-bound existing launch and its PID/start_ticks/boot_id; uses Task1 hooks to publish an independently frozen successor and run the existing operator as the sole child.

- [ ] Write failing tests for exact refs, dead/unknown/live process identity, all-claims reconciliation, full holds, separate price/account failures and child-intent recovery.
- [ ] Parameterize the already validated current successor sealing and net-cash capture; isolate sealed context loading in short-lived subprocesses.
- [ ] Run isolated mocked-HTTP/temp-ledger tests, including incompatible rates and unchanged200 hard gate.

### Task 3: Review, publish and activate

- [ ] Inspect final diffs and relevant existing regressions; preserve RED/harness failures separately from production diagnostics.
- [ ] Reread and exclusively append external progress before commit; ordinary commit/push only.
- [ ] Freeze the committed maintenance code in a separate runtime, adopt source9 while leaving it untouched, and record the actual maintenance owner identity and original child identity.
- [ ] Bind the latest Runner handoff and existing heartbeat to the maintenance receipt; report actual adoption separately from future rollover evidence.

The initial source9 restoration is already real. Automatic rollover is not claimed until its production receipt exists; free boundary simulations are labelled as such.
