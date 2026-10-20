# Knowledge flow implementation plan

**Goal:** Implement the four improvements approved by the user on a new branch based on 0.1.7 (`ddf1718`), retaining the old branch and corpus bytes.

**Architecture:** Keep the existing single repair loop. The controller performs one local architecture/history retrieval before a model can edit, publishes the results in the real request, and refreshes this boundary after build feedback. History expansion and edit provenance use the existing library identities. The provider exposes its existing conservative budget calculation; the controller closes optional retrieval and saves an honest result when funds run out.

**Tech stack:** Python standard library, unittest, existing packaged main-entrypoint acceptance.

## Tasks

- [x] Add failing behavioral tests for automatic pre-edit retrieval and model visibility; disabled/unavailable libraries; refreshed feedback; unknown and stale adoption IDs; bounded history continuation; budget closure and validation after exhaustion.
- [x] Extend `history.py` with explicit truncation fields and versioned, policy-preserving 4000-character continuation. Keep library bytes and exclusions unchanged.
- [x] Add controller preflight using latest log and package/version metadata. Reject direct edits before preflight delivery. Record lookup events, query/log hashes and model-visible reference identities.
- [x] Extend `modify_file_tool` with `knowledge_ids` and `knowledge_reason`. Validate against delivered references, snapshot provenance into the actual edit receipt with file/tree hashes and diff. Empty IDs require an explicit source-only reason.
- [x] Expose provider budget status using the same reservation calculation as actual requests. Close optional retrieval below a two-request reserve (minimum 0.5 CNY); preserve source reads/edit/finish/validation. On exhausted budget, validate a changed candidate in development when possible, persist a controller closure without claiming model finish or repair success.
- [x] Update prompt, version to 0.1.8, README and packaged acceptance. Run full Agent tests, host tests with known platform boundaries, packaged six-direction runs, budget and policy-negative checks. Review diff and preserve all old branches.

Validation: 104 Agent tests, 103 passed and one Windows link-permission skip. Six packaged direction workers plus three packaged budget workers passed. Host tests: 25 passed, 12 skipped, four environment errors reproduced unchanged on 0.1.7. Independent review findings concerning post-settlement budget closure and metadata-independent package exclusions were fixed and regression-tested. No real model API calls or native package builds were used.

## Review focus

Search plus edit in the same model response must not treat unseen results as adopted evidence. New build feedback must invalidate current reference eligibility while retaining old edit history. Expansion must enforce exclusions, method hiding and library versions. Budget closure must not allow stale calls to bypass it or turn missing build evidence into success. Offline acceptance proves controller behavior and data delivery, not autonomous model quality or real package repair rates.
