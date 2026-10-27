# EvidenT 0.1.21 Integration Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan in this session.

**Goal:** Merge completed Agent, Runner and reporting changes into one traceable development release and main.
**Architecture:** Keep canonical component snapshots, resolve add/add conflicts by component ownership, change the release label, then validate the combined checkout and exact packaged Agent.
**Tech Stack:** Git, Python standard library/unittest, official local starter-kit static checker and packager.
**Spec:** docs/evident-buildbench/integrated-0.1.21.md

## Global Constraints

- Base origin/main 26b5725; Agent 2884268; Runner 5873941; reporting 6b3fd73.
- Agent behavior and host behavior unchanged except release identification; preserve all source histories.
- Keep paused experiments, frozen ZIP, STOP, ledgers and live configuration unchanged.
- Preserve unfinished budget work; no real model, Case build or website action.
- Produce local Agent 0.1.21 ZIP with unchanged knowledge data and exact source/hash binding.

## Review Focus

- No older Agent implementation may overwrite current tools/prompts during add/add resolution.
- Runner hash, filename, symlink and recovery guards must remain intact.
- Package must include log_search and knowledge resources without host code or secrets.
- Reporting must preserve evidence/quality distinctions and identity boundaries.
- Existing timing/environment limits must remain explicit instead of being hidden by skips.

### Task 1: Merge and verify the release

**Files:** Agent manifest/README, root README, integration report and provenance manifest; existing components retained.
**Interfaces:** Existing Agent entrypoint and tools; existing controlled runtime and source delivery; existing results CLI.

- [x] Create clean integration worktree from freshly fetched main and merge canonical Agent/Runner snapshots; resolve conflicts and confirm byte identity.
- [x] Merge reporting source; set Agent version to 0.1.21 and document inclusion/exclusion boundaries.
- [x] Run full Agent and reporting offline suites; rerun Runner affected contracts and generous-deadline synthetic delivery.
- [x] Stage package from tracked Agent files plus unchanged pinned knowledge resources; run official static validation/packaging and exact-ZIP checks.
- [x] Independently review the integration and record tests, source identities and any unresolved limitations.
- [x] Update external progress before commits, complete merges, fast-forward main and verify normal push without changing live experiment state. Integrated release 916adfa was pushed to main and the integration branch; final receipts preserve package/source identities and the deferred nonblocking test enhancement.
