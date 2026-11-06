# Runner 200 Preparation Implementation Plan

> **For agentic workers:** Use executing-plans or subagent-driven-development to run this plan.

**Goal:** Prepare a fixed public 200-Case experiment with independent Agent and official-batch progress, disabled until a new release, Smoke, and explicit budget and start approval.

**Architecture:** Keep the existing three-round state machine and durable website adapter. Add explicit operator batches as an opt-in policy. Keep native execution selection outside the disabled draft and use preserved historical data for timing and qualification evidence.

**Constraints:** No real Agent, model, build, website write, ledger edit, or old STOP edit. Keep existing local/official/auto contracts and use D: for outputs.

- [ ] Prove a DSC delivery without a prebuilt ZIP waits without stalling later Cases. Add an operator grouping entry that verifies every member and uses the existing write-ahead adapter.
- [ ] Prove waiting for a fresh budget/time admission cannot replay a previous round. Preserve the previous candidate and exact failed feedback for the next Agent stage.
- [ ] Cover an ambiguous submission, busy slot, live long tail, partial receipts/logs and all three rounds with the real fixed IDs and fake services. Read resulting facts with the scoring importer.
- [ ] Publish the disabled single entry, material identity/readiness, historical timings and independently auditable limits. Verify the protected suite before commit and verify remote SHA after ordinary push.
