"""JSON-friendly build results with atomic persistence."""

from __future__ import annotations

import json
import os
import stat
from dataclasses import dataclass
from pathlib import Path

from build_case.statuses import Status


@dataclass(frozen=True)
class ArtifactRecord:
    kind: str
    path: str
    size_bytes: int
    sha256: str
    rpm_query_ok: bool


@dataclass(frozen=True)
class BuildResult:
    schema_version: str
    case_id: str
    status: Status
    message: str
    build_exit_code: int | None
    duration_seconds: int
    timed_out: bool
    target_arch: str
    patch_applied: bool
    artifact_validation_passed: bool
    artifacts: tuple[ArtifactRecord, ...]
    security_mode: str = "privileged"
    safe_for_untrusted_submission: bool = False

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": self.schema_version,
            "case_id": self.case_id,
            "status": self.status.value,
            "message": self.message,
            "build_exit_code": self.build_exit_code,
            "duration_seconds": self.duration_seconds,
            "timed_out": self.timed_out,
            "target_arch": self.target_arch,
            "patch_applied": self.patch_applied,
            "artifact_validation_passed": self.artifact_validation_passed,
            "artifacts": [
                {
                    "kind": artifact.kind,
                    "path": artifact.path,
                    "size_bytes": artifact.size_bytes,
                    "sha256": artifact.sha256,
                    "rpm_query_ok": artifact.rpm_query_ok,
                }
                for artifact in self.artifacts
            ],
            "security": {
                "mode": self.security_mode,
                "safe_for_untrusted_submission": (
                    self.safe_for_untrusted_submission
                ),
            },
        }


def _remove_temporary_entry(path: Path) -> None:
    """Remove one known-safe entry type without following or recursing."""

    try:
        entry_mode = path.lstat().st_mode
    except FileNotFoundError:
        return

    if stat.S_ISDIR(entry_mode):
        path.rmdir()
        return
    if stat.S_ISREG(entry_mode) or stat.S_ISLNK(entry_mode):
        path.unlink()
        return
    raise OSError(f"refusing to remove unsafe temporary entry: {path}")


def _best_effort_remove_temporary_entry(path: Path) -> None:
    try:
        _remove_temporary_entry(path)
    except OSError:
        pass


def _temporary_open_flags() -> int:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    return flags


def write_result(output_dir: Path, result: BuildResult) -> Path:
    """Atomically write ``result`` without following temporary symlinks."""

    output_dir.mkdir(parents=True, exist_ok=True)
    temporary_path = output_dir / ".build-result.json.tmp"
    final_path = output_dir / "build-result.json"

    descriptor: int | None = None
    try:
        _remove_temporary_entry(temporary_path)
        descriptor = os.open(
            temporary_path, _temporary_open_flags(), 0o600
        )
        try:
            stream = os.fdopen(
                descriptor, "w", encoding="utf-8", newline="\n"
            )
        except Exception:
            try:
                os.close(descriptor)
            except OSError:
                pass
            descriptor = None
            raise
        descriptor = None

        with stream:
            json.dump(
                result.to_dict(),
                stream,
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_path, final_path)
    except Exception:
        if descriptor is not None:
            try:
                os.close(descriptor)
            except OSError:
                pass
        _best_effort_remove_temporary_entry(temporary_path)
        raise

    return final_path
