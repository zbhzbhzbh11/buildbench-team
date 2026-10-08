"""Gate local RPM experiments on a comparable original failure."""

from __future__ import annotations

import re
import json
import subprocess
from pathlib import Path

from tools.validation.docker_build import _cfg


_BAD_STAGE = re.compile(r"Bad exit status.*\((%[A-Za-z]+)\)", re.IGNORECASE)
_EXEC_STAGE = re.compile(r"Executing\((%[A-Za-z]+)\)", re.IGNORECASE)
_OBS_PREFIX = re.compile(r"^\[\s*\d+s\]\s*")
_ERROR_MARKERS = ("attributeerror:", "assertionerror:", "fatal error:", "error:", "failed ", "no such file")
_GENERIC_TOKENS = {"error", "failed", "failure", "build", "test", "tests",
                   "command", "package", "rpm", "rpmbuild", "status", "exit"}
_GENERIC_FAILURE = re.compile(
    r"^(?:failed to execute (?:the )?command|"
    r"(?:(?:command|build|test|tests|package|rpm|rpmbuild)\s+)?"
    r"(?:failed|failure|error|exited)(?:\s+with)?"
    r"(?:\s+(?:exit\s+)?(?:status|code)\s+\d+)?)\.?$"
)


def check_original_failure(obs_log: Path) -> dict:
    """Reject OBS snapshots that record a successful original build."""
    obs_log = Path(obs_log)
    metadata = sorted(obs_log.parent.glob("obs_meta_*.json"))
    if len(metadata) > 1:
        return {"status": "unknown", "reason": "Multiple original OBS metadata files"}
    if metadata:
        try:
            data = json.loads(metadata[0].read_text(encoding="utf-8"))
            code = str(data["@attributes"]["code"]).lower()
        except (OSError, ValueError, KeyError, TypeError) as exc:
            return {"status": "unknown", "reason": f"Cannot read original OBS status: {exc}"}
        if code == "failed":
            return {"status": "ready", "reason": "Original OBS metadata records failure"}
        if code == "succeeded":
            return {"status": "not_failed", "reason": "Original OBS metadata records succeeded"}
        return {"status": "unknown", "reason": f"Unknown original OBS status: {code}"}
    try:
        log = obs_log.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return {"status": "unknown", "reason": f"Cannot read original OBS log: {exc}"}
    if "... saving built packages" in log and re.search(r'\bfinished "build [^\"]+"', log):
        return {"status": "not_failed", "reason": "Original OBS log records a finished successful build"}
    return {"status": "ready", "reason": "No successful original OBS status found"}


def _stage(log: str) -> str | None:
    failed = _BAD_STAGE.findall(log)
    if failed:
        return failed[-1].lower()
    executing = _EXEC_STAGE.findall(log)
    return executing[-1].lower() if executing else None


def _signatures(log: str) -> set[str]:
    signatures = set()
    for raw in log.splitlines():
        line = _OBS_PREFIX.sub("", raw).strip().lower()
        if "bad exit status" in line:
            continue
        if any(marker in line for marker in _ERROR_MARKERS):
            normalized = " ".join(line.split())
            payload = normalized.split(":", 1)[-1]
            if _GENERIC_FAILURE.fullmatch(payload.strip()):
                continue
            words = re.findall(r"[a-z0-9_.+-]+", payload)
            if any(len(word) >= 4 and word not in _GENERIC_TOKENS for word in words):
                signatures.add(normalized)
    return signatures


def compare_baseline(obs_log: Path, local_result: dict) -> dict:
    """Require the same failed RPM phase and at least one specific error line."""
    verdict = {"status": "mismatch", "obs_stage": None, "local_stage": None,
               "shared_errors": [], "reason": ""}
    if local_result.get("status") in {"environment_error", "timeout"}:
        verdict.update(status="environment_error", reason=local_result.get("reason", "Local build environment failed"))
        return verdict
    original_status = check_original_failure(obs_log)
    if original_status["status"] != "ready":
        verdict["reason"] = original_status["reason"]
        return verdict
    if local_result.get("status") != "failed":
        verdict["reason"] = "Original failure was not reproduced as a failed local build"
        return verdict
    try:
        original = Path(obs_log).read_text(encoding="utf-8", errors="replace")
        candidate = Path(local_result["log_path"]).read_text(encoding="utf-8", errors="replace")
    except (KeyError, OSError) as exc:
        verdict.update(status="environment_error", reason=f"Cannot read baseline logs: {exc}")
        return verdict
    verdict["obs_stage"] = _stage(original)
    verdict["local_stage"] = _stage(candidate)
    if not verdict["obs_stage"] or verdict["obs_stage"] != verdict["local_stage"]:
        verdict["reason"] = "RPM failure stage differs"
        return verdict
    common = sorted(_signatures(original) & _signatures(candidate))
    verdict["shared_errors"] = common[:20]
    if not common:
        verdict["reason"] = "No specific error signature is shared"
        return verdict
    verdict.update(status="match", reason="Failure stage and a specific error signature match")
    return verdict


def check_local_environment(config: dict) -> dict:
    """Verify Docker, the pinned RISC-V image and nested tar extraction.

    The tar probe catches older QEMU user emulators that can run `uname` yet
    return ENOSYS for GNU tar's openat2 syscall on nested archive entries.
    """
    image = str(_cfg(config, "image", "evident-opensuse-riscv64:latest"))
    platform = str(_cfg(config, "platform", "linux/riscv64") or "linux/riscv64")
    profile = str(_cfg(config, "profile", "smoke"))
    verdict = {"status": "environment_error", "reason": "", "image": image,
               "image_id": None, "platform": platform, "profile": profile,
               "docker_version": None, "qemu_arch": None}
    if platform != "linux/riscv64":
        verdict["reason"] = f"Expected linux/riscv64, got {platform}"
        return verdict
    if profile == "strict-docker" and (
        not bool(_cfg(config, "install_buildrequires", True))
        or bool(_cfg(config, "rpmbuild_nodeps", False))
    ):
        verdict["reason"] = "strict-docker requires BuildRequires and forbids --nodeps"
        return verdict
    try:
        info = subprocess.run(["docker", "info", "--format", "{{.ServerVersion}}"],
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, encoding="utf-8", errors="replace", timeout=30)
        if info.returncode != 0:
            verdict["reason"] = f"Docker Engine unavailable: {info.stdout}"
            return verdict
        verdict["docker_version"] = info.stdout.strip()
        inspected = subprocess.run(["docker", "image", "inspect", "--format", "{{.Id}}", image],
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   text=True, encoding="utf-8", errors="replace", timeout=30)
        if inspected.returncode != 0:
            verdict["reason"] = f"RISC-V image unavailable: {image}"
            return verdict
        verdict["image_id"] = inspected.stdout.strip()
        probe = "set -e; mkdir -p /tmp/evident-probe/src/sub /tmp/evident-probe/out; printf x > /tmp/evident-probe/src/sub/a; tar -cf /tmp/evident-probe/a.tar -C /tmp/evident-probe/src sub; tar -xf /tmp/evident-probe/a.tar -C /tmp/evident-probe/out; test -f /tmp/evident-probe/out/sub/a; uname -m"
        run = subprocess.run(["docker", "run", "--rm", "--pull", "never", "--platform", platform,
                              verdict["image_id"], "bash", "-lc", probe],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             text=True, encoding="utf-8", errors="replace", timeout=90)
        if run.returncode != 0:
            verdict["reason"] = f"RISC-V nested tar probe failed: {(run.stdout or '').strip()[-500:]}"
            return verdict
        verdict["qemu_arch"] = (run.stdout or "").strip().splitlines()[-1]
        if verdict["qemu_arch"] != "riscv64":
            verdict["reason"] = f"Unexpected architecture: {verdict['qemu_arch']}"
            return verdict
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        verdict["reason"] = f"Local Docker environment unavailable: {exc}"
        return verdict
    verdict.update(status="ready", reason="RISC-V Docker image and nested tar probe passed")
    return verdict
