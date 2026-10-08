# RISC-V RPM Runtime Recovery Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make EvidenT's `linux/riscv64` Docker validator pass nested tar extraction, then run an auditable local RPM baseline batch and repair only if a comparable case exists.

**Architecture:** Keep the released RPM dataset read-only while repairing the host's RISC-V execution path. Replace only the `riscv64` binfmt emulator first; update Docker Desktop only if the nested tar probe still fails. If a rolling repository conflicts with the preheated toolchain, build a derived image and pin its ID. Reject successful OBS snapshots before local rebuilding. Treat each layer's result as evidence, not a reason to bypass the strict gate.

**Tech Stack:** Windows 11, Docker Desktop/WSL2, QEMU binfmt, openSUSE RISC-V image, EvidenT Python CLI.

**Spec:** `docs/superpowers/specs/2026-09-29-riscv-local-validation-design.md`

## Global Constraints

- Never modify the released 219-package dataset or count an unreproduced failure as a repair.
- Preserve the existing non-EvidenT Docker workloads; record their running state before host changes and check it afterward.
- Pin one image ID per `strict-docker` batch and reuse that same ID for candidate builds.
- Do not print or commit model credentials.
- A successful `uname -m` is insufficient; the nested tar extraction gate must pass.

## Review Focus

- New binfmt still returns `ENOSYS` or changes it to `EINVAL`: keep the strict gate closed.
- Host-wide emulator changes disrupt other architectures: install only `riscv64`, inspect active containers afterward.
- Docker Desktop upgrade restarts services: compare the saved container inventory and restart policy.
- Dataset coverage includes missing inputs: report coverage separately from build success.
- Model repair is ineligible without a comparable original failure: do not force a model run.

---

### Task 1: Preserve and verify the failure evidence

**Files:** Create ignored `runs/local/runtime-recovery-20260929/` evidence files.

- [x] Record Docker Desktop/Engine versions, image ID, running containers, and current strict batch result.
- [x] Rerun the nested tar probe with `QEMU_STRACE=1`; record the `437/openat2` and tar error lines.
- [x] Record a concise baseline JSON without secrets.

### Task 2: Repair the targeted RISC-V emulator

**Files:** Create ignored runtime evidence files; do not edit the image or dataset.

- [x] Pull the maintained `tonistiigi/binfmt` image and record its QEMU version.
- [x] Install only the `riscv64` emulator with the documented privileged installer.
- [x] Rerun the exact nested tar probe and the EvidenT environment gate.
- [x] Check the pre-existing running containers still have their previous state; if the probe fails, proceed to Task 3.

### Task 3: Fallback Docker Desktop upgrade

**Files:** Create ignored runtime evidence files.

- [x] Evaluate the upgrade condition: Task 2 passed, so do not restart Docker Desktop or its other workloads.
- [x] Verify the existing container IDs remain running after the binfmt change and RPM experiments.
- [x] Keep `osc-local` as an optional route; it has no configured OBS project for this run.

Task 3 was not triggered: the targeted binfmt update passed the nested tar gate.

### Task 3a: Keep the rolling repository toolchain coherent

- [x] Diagnose the GCC 15/GCC 16 zypper solver conflict in a disposable RISC-V container.
- [x] Build `docker/validator-riscv64-strict.Dockerfile` and pin the resulting image ID.
- [x] Fix bootstrap dependency failures so they are reported as `environment_error`.
- [x] Verify the strict nested tar gate with the derived image.
- [x] Normalize Windows CRLF spec lines only in a temporary container copy after a real `%prep` failure exposed them.

### Task 4: RPM validation and repair

**Files:** Create a new ignored `runs/local/` batch output; no dataset writes.

- [x] Screen all 219 released package directories and inspect OBS failure provenance.
- [x] Reject locally downloaded successful OBS snapshots before running expensive builds.
- [x] Run strict Docker baselines for both bundled failed RISC-V package examples.
- [x] Inspect input coverage, environment errors, and original-failure match separately.
- [x] Reproduce `failed_python-stomper` at `%check` with matching errors and the pinned image ID.
- [x] Attempt model repair for that eligible case. The initial API call returned HTTP 401 before any candidate edit or rebuild because the NovaCode key was sent to the SDK's default OpenAI endpoint. The key was confirmed valid after setting the NovaCode base URL. The separate NovaCode repair run reproduced the failure and locally verified one repaired package on its third candidate build (`runs/local/repair-novacode-20260930-02/report.json`).
- [x] Rebuild the public known-fixed `python-stomper` snapshot separately and verify one binary RPM, one SRPM, and both SHA-256 hashes. Do not count it as a model repair.
- [x] Record `failed_postquantumcryptoengine` as `environment_error`: the current RISC-V repository has no `bctoolbox-devel >= 5.3.7` provider.
- [x] Skip model runs for the 219 archive because its OBS snapshots do not record original failures.

### Task 5: Final verification and report

- [x] Run the locked-environment regression suite (84 passed, 2 skipped) and `git diff --check`.
- [x] Save an auditable local report with runtime gates, batch outcomes, remaining external blockers, and evidence paths.
