# 0.6.0 knowledge refinement implementation plan

Completion note: the original no-commit/no-push restriction applied during development. On2026-11-03 the user explicitly confirmed manual official smoke PASS for knowledge-r2 and authorized updating the existing feature/knowledge-repair-agent-0.6.0 branch. Agent files remain byte-identical to the tested package; release documentation records user-confirmed smoke without fabricating a submission ID.

> **For agentic workers:** Use superpowers:executing-plans inline, task by task. The user has approved these three changes. Do not commit or push this work.

**Goal:** Retain the most relevant knowledge, improve evidence-based retrieval/applicability, and trace knowledge to hypotheses and candidate edits.

**Architecture:** Keep the reviewed 17-entry seed and offline standard-library retrieval. Share deterministic ranking between KnowledgeContext and evidence projection. Normalize technical log queries conservatively, expose applicability status, and reject known mismatches. Optional structured knowledge_refs bind model judgments to real hypotheses/current evidence and committed candidates; actual request exposure requires matching full returned knowledge fields, not ID substring presence.

**Tech Stack:** Python3.11 standard library, existing unittest/Hosted read-edit-finish protocol.

**Spec:** User instruction2026-11-03 approving the three improvement points from this chat; version remains0.6.0, changes local only.

## Global constraints

- Keep version0.6.0; no Git commit/push, no platform upload, no paid model/Case runs.
- Do not change knowledge entries or add Case-specific patches/matching rules.
- Preserve current source/log receipt validation, edit transactions, budget accounting and external-build boundary.
- Knowledge references remain untrusted advice; a model relation or successful build is not independent proof of causality.
- Published b858f49/old smoke package remain immutable evidence for the old snapshot; new checkpoint revision and separate local package distinguish this work.

## Review focus

- High-ranked guidance must survive byte-budget projection; caller mutation, cache eviction and resume must not reorder it accidentally.
- Whitespace/quote/plural variants may match, but flags/symbols, known ecosystem/backend/version mismatches and unknown constraints stay distinguishable.
- Source text or an ID mention alone must not be counted as full canonical guidance exposure.
- Unknown/undelivered knowledge refs must not mutate a hypothesis or source; optional refs cannot grant source permissions.
- Hypothesis revisions, rejected guidance and candidate associations must remain auditable, bounded and not misreported as verified use.

### Task1 — deterministic priority and budget retention

Files: src/knowledge_context.py, new src/knowledge_selection.py, src/evidence_context.py; tests src/tests/test_060_knowledge_refinement.py.

- [x] Reproduce score8/score2 reversed retention under10000-byte projection; regression red.
- [x] Implement one ordering function and use it for search retention, packet selection and projection. Preserve byte/item limits and omission metadata. Test stale low-ranked additions/caller mutation/resume.
- [x] Run focused tests green; record change/evidence in local report.

### Task2 — technical query and applicability

Files: src/retrieval.py, new src/knowledge_query.py, src/knowledge_context.py, src/direct_controller.py.

- [x] Red: quote/whitespace variants, plural technical diagnostics; exact flags remain distinct; stage=None cannot silently mean a confirmed compile stage; unknown required environment does not become confirmed.
- [x] Implement bounded technical-query normalization without speculative root-cause expansion. Preserve strict known environment filters; surface unknown applicability as deferred metadata. Deduplicate equivalent automatic diagnostic queries; keep six automatic probes/no extra model calls.
- [x] Test positive/negative queries and actual-controller delivery; do not loosen backend/architecture/version checks to improve apparent hit rate.

### Task3 — structured use and actual exposure audit

Files: src/knowledge_context.py, src/hypothesis_ledger.py, src/direct_controller.py, src/hosted_delivery.py, tests.

- [x] Red: ID-only and partial-text false exposure, unknown/undelivered refs, used/rejected links, source-overlap candidate association, revision/resume, no-read permission escalation.
- [x] Add optional bounded knowledge_refs{id,relation,reason} to record_hypothesis/apply_edits. Validate complete prior exposure and current source evidence before mutation. Distinguish model relations, textual citations, hypothesis/candidate links and execution results. No mandatory new form/tool.
- [x] Preserve exact canonical guide fields for exposure checks, audit new fields and checkpoint identity. Run focused and full offline suite/entrypoint loopback, review changes.
- [x] Write local change report and separately named local package with version0.6.0. No new official smoke claim, commit or push.
