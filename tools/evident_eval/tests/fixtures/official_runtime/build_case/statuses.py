"""Build status values and deterministic classification."""

from __future__ import annotations

import re
from enum import Enum


class Status(str, Enum):
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    UNRESOLVABLE = "unresolvable"
    TIMEOUT = "timeout"
    INVALID_PATCH = "invalid_patch"
    INFRASTRUCTURE_ERROR = "infrastructure_error"


_DEPENDENCY_RESOLUTION_EVIDENCE = re.compile(
    r"(?:\bunresolvable\b"
    r"|\bnothing\s+provides\b"
    r"|\bfailed\s+to\s+resolve\s+(?:(?:(?:build|package)\s+)?(?:dependencies|packages)|(?:the\s+)?request)\b"
    r"|\bcannot\s+install\s+the\s+best\s+candidate\b"
    r"|\bthe\s+following\s+packages\s+have\s+unmet\s+dependencies\b"
    r"|\bdepends:\s*[^\n]+(?:not\s+installable|but\s+it\s+is\s+not\s+going\s+to\s+be\s+installed)\b"
    r"|\bconflicts:\s*[^\n]+\bbut\b[^\n]+\b(?:installed|to\s+be\s+installed)\b"
    r"|\bunable\s+to\s+correct\s+problems,\s+you\s+have\s+held\s+broken\s+packages\b"
    r"|\bpackage\s+'?[^'\n]+'?\s+has\s+no\s+installation\s+candidate\b"
    r"|\bmk-build-deps:[^\n]*unable\s+to\s+install"
    r"|\bunable\s+to\s+install\s+all\s+build-dep\s+packages\b"
    r"|\bexpansion\s+error\b"
    r"|\bpreinstalls?:[^\n]*(?:conflicts\s+with|have\s+choice\s+for)\b)",
    re.IGNORECASE,
)

_INFRASTRUCTURE_FAILURE_EVIDENCE = re.compile(
    r"(?:cannot\s+connect\s+to\s+the\s+docker\s+daemon"
    r"|permission\s+denied[^\n]*docker(?:\.sock|\s+daemon)"
    r"|no\s+space\s+left\s+on\s+device"
    r"|preinstalling\s+filesystem[\s\S]{0,512}/bin:\s+is\s+a\s+directory"
    r"|chroot:\s+can't\s+execute\s+'?/\.build/build'?:\s+no\s+such\s+file"
    r"|mount:[^\n]*(?:operation\s+not\s+permitted|permission\s+denied)"
    r"|(?:no\s+such|cannot\s+find\s+(?:a\s+)?)\s+debootstrap\s+script"
    r"|no\s+such\s+script:\s*/usr/share/debootstrap/scripts/[^\s]+"
    r"|/usr/share/debootstrap/scripts/[^\s:]+:\s+no\s+such\s+file"
    r"|debootstrap:\s+(?:command\s+not\s+found|not\s+found)"
    r"|failed\s+to\s+setup\s+debootstrap\s+chroot"
    r"|/sbin/debootstrap:[^\n]*\bgrep:\s+not\s+found"
    r"|chroot:[^\n]*(?:apt-cache|/bin/sh)[\"']?:\s+"
    r"(?:no\s+such\s+file|not\s+found)"
    r"|can't\s+exec\s+[\"']?unzstd[\"']?:\s+no\s+such\s+file"
    r"|unzstd:\s+no\s+such\s+file"
    r"|(?:qemu-[^\s:]+:\s+not\s+found|exec\s+format\s+error))",
    re.IGNORECASE,
)


def dependency_resolution_lines(log_text: str) -> tuple[str, ...]:
    """Exclude the known nonfatal plugin-link warning from solver evidence."""
    return tuple(
        line for line in log_text.splitlines()
        if not re.search(
            r"dpkg-shlibdeps:\s*warning:.*\bunresolvable reference to symbol\b",
            line, re.IGNORECASE,
        ) and _DEPENDENCY_RESOLUTION_EVIDENCE.search(line)
    )


def classify_status(
    *,
    patch_error: bool,
    timed_out: bool,
    infrastructure_error: bool,
    build_exit_code: int | None,
    log_text: str,
    finished_marker: bool,
    artifact_validation_passed: bool,
) -> Status:
    """Return the first matching status in the public priority order."""

    if patch_error:
        return Status.INVALID_PATCH
    if timed_out:
        return Status.TIMEOUT
    if infrastructure_error:
        return Status.INFRASTRUCTURE_ERROR
    if _INFRASTRUCTURE_FAILURE_EVIDENCE.search(log_text):
        return Status.INFRASTRUCTURE_ERROR
    if dependency_resolution_lines(log_text):
        return Status.UNRESOLVABLE
    if not (
        type(build_exit_code) is int
        and build_exit_code == 0
        and finished_marker
        and artifact_validation_passed
    ):
        return Status.FAILED
    return Status.SUCCEEDED
