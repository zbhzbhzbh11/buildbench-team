# Patch delivery guard implementation plan

> **For agentic workers:** use subagent-driven-development for the shared write guard; the root implements host diagnostics and performs the final review.

**Goal:** Reject malformed edited patches before write and preserve actionable, sanitized source-delivery failures.

**Architecture:** Add one syntax check at `Files._replace`, shared by both existing edit tools. Reuse existing controller error feedback, deadlines, tool limits, and transactional writes. Enrich only the host `_export_candidate` exception receipt; leave dpkg-source export and independent acceptance unchanged.

**Tech stack:** Existing Python standard library, unittest, offline dpkg-source fixtures.

**Spec:** User's core delivery requirements, recorded in the external `evident-prompt-clarity-local3-20261022/user-steering-core-delivery.json` and its immutable failed patch evidence.

## Global constraints

- Explicit user baseline is `398ca0415e8d87a767a6a4a690ad66582285fc5e`; no main/other-branch changes are imported.
- Current initial5 closed first; report-only commit `9ab8af5393eaf886aa89c7f9ef51f7affe4b19fc` is separate. Original worktrees, uncommitted files, candidates and failures remain intact.
- No prompt/provider/repair-loop/finish/permissions change. Keep output16000, tools30, Agent1200 seconds and shared cumulative200 CNY budget.
- Never recount a patch, choose ABI flags, apply patches against an already applied tree, or bypass dpkg-source.
- Syntax success is neither applicability nor build/ABI/functional acceptance. Corrected fixtures are mechanism tests only.
- Full24 remains paused; no LongCat work or automation changes.

## Review focus

- Both edit tools must refuse the actual12-versus13 hunk before any bytes or mode change.
- Valid multi-file/multi-hunk patches, DEP-3/mail headers, context, omitted/zero counts, and no-newline markers must remain usable.
- Patch identity must cover suffix and active extensionless quilt paths without treating ordinary source `@@` as a patch; destroying the original patch markers must not evade validation.
- Existing hash, unique-match, UTF-8, protected-file, cumulative shrink and atomic-write guarantees stay effective.
- Delivery errors must expose stage, safe category/summary and an in-output log identity without arbitrary exception/log secrets or path escape.

## Task1 — Shared write guard

- [x] Red: external real failed-patch test against untouched398 failed both whole/partial refusal assertions; old implementation accepted both malformed writes (2 expected failures).
- [x] Add focused generic tests in `agents/evident-buildbench/tests/test_patch_format.py`, then implement syntax-only checking in `src/file_tools.py` before `_atomic_write`.
- [x] Use a fake Provider to show bad edit → ordinary existing error feedback → corrected fixture → finish, with ordinary tool budget/deadline and no internal build.
- [x] Run existing edit/recovery/policy regressions; no forced model strategy or production Case answers.

## Task2 — Host delivery receipt

- [x] Write failing tests for known export errors and safe log binding, unknown errors, symlinks/escape and synthetic secret-bearing content.
- [x] Enrich `_export_candidate` only in `tools/evident_eval/controlled_runtime.py`; preserve status semantics and existing export invocation count.
- [x] Verify current candidate delivery/deadline paths and real dpkg-source export plus clean unpack of isolated legal fixtures. Do not change `source.py` export strategy.

## Task3 — Acceptance and identity

- [x] Rerun the immutable real bad-patch tests; save both red and green logs outside Git.
- [x] Run full relevant Agent and host suites, archive replay of existing successful samples, and real isolated source export; report actual failures/skips separately.
- [ ] Independent review, minimal scope diff, external progress update, ordinary commit/push and remote SHA check.
- [ ] Freeze own source/ZIP identity and scan package; own Hosted Smoke before any separately authorized paid targeted evaluation. No final contest confirmation or automatic24 expansion.

Native worktree creation returned `Not a git repository` for this app's parent workspace; Git worktree fallback created the explicitly requested isolated branch. Latest origin/main was fetched and remains26b5725, but the user's explicit398 continuation determines this branch base. No changes were made in the frozen or primary worktree.
