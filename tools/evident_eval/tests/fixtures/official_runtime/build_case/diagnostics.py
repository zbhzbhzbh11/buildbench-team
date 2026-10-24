"""Structured, additive diagnostics for build-case evaluations."""

from __future__ import annotations

import json
import os
import re
import stat
import datetime
from dataclasses import dataclass
from pathlib import Path

from build_case.manifest import Manifest
from build_case.preflight import DependencyPreflight
from build_case.statuses import Status, dependency_resolution_lines


_REAL_BUILD_MARKERS = {
    "rpm": re.compile(
        r"(?:Executing\(%(?:prep|build|install|check)\)|rpmbuild\b|RPM build errors)",
        re.IGNORECASE,
    ),
    "deb": re.compile(
        r"(?:dpkg-buildpackage\b|dh_auto_(?:configure|build|test|install))",
        re.IGNORECASE,
    ),
}


def append_event(log_path: Path, event: str, **fields: object) -> bool:
    """Append one timestamped JSON event beside ``build.log``."""

    payload = {
        "timestamp": datetime.datetime.now(datetime.timezone.utc)
        .isoformat()
        .replace("+00:00", "Z"),
        "event": event,
        **fields,
    }
    encoded = (
        json.dumps(payload, separators=(",", ":"), sort_keys=True) + "\n"
    ).encode("utf-8")
    event_path = log_path.with_name("build-events.jsonl")
    flags = os.O_WRONLY | os.O_APPEND
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    descriptor = -1
    try:
        descriptor = os.open(event_path, flags)
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise OSError("event log is not a regular file")
        os.write(descriptor, encoded)
        return True
    except OSError:
        return False
    finally:
        if descriptor >= 0:
            try:
                os.close(descriptor)
            except OSError:
                pass


@dataclass
class DiagnosticsState:
    case_id: str
    backend: str = "unknown"
    package_type: str = "unknown"
    target_arch: str = "unknown"
    stage: str = "manifest_validation"
    launched: bool = False
    reached_real_build: bool = False
    resolver_unresolved_count: int = 0
    dependency_preflight: DependencyPreflight | None = None
    manifest: Manifest | None = None

    def apply_manifest(self, manifest: Manifest) -> None:
        self.manifest = manifest
        self.case_id = manifest.case_id
        self.backend = manifest.build.backend
        self.package_type = manifest.package_type
        self.target_arch = manifest.build.architecture

    def inspect_log(self, log_text: str) -> None:
        marker = _REAL_BUILD_MARKERS.get(self.package_type)
        self.reached_real_build = bool(marker and marker.search(log_text))
        self.resolver_unresolved_count = len(dependency_resolution_lines(log_text))

    def finish(self, status: Status, *, build_exit_code: int | None) -> None:
        if status is Status.SUCCEEDED:
            self.stage = "completed"
        elif status is Status.INVALID_PATCH:
            self.stage = "patch"
        elif status is Status.TIMEOUT:
            self.stage = "timeout"
        elif status is Status.UNRESOLVABLE:
            self.stage = "dependency_resolution"
        elif status is Status.INFRASTRUCTURE_ERROR:
            if self.launched:
                self.stage = "build_infrastructure"
        elif self.reached_real_build:
            self.stage = "package_build"
        elif build_exit_code == 0:
            self.stage = "artifact_validation"
        elif self.launched:
            self.stage = "build_setup"

    def to_dict(self, status: Status) -> dict[str, object]:
        environment: dict[str, object] | None = None
        if self.manifest is not None and self.manifest.environment is not None:
            identity = self.manifest.environment
            environment = {
                "distribution": identity.distribution,
                "release": identity.release,
                "provider": identity.provider,
                "pockets": list(identity.pockets),
                "source_architecture": identity.source_architecture,
                "snapshot_id": identity.snapshot_id,
            }
        dependency = (
            self.dependency_preflight.to_dict()
            if self.dependency_preflight is not None
            else {
                "lock_declared": False,
                "lock_path": None,
                "passed": False,
                "expected_count": None,
                "actual_count": 0,
                "missing_count": 0,
                "unexpected_count": 0,
                "checksum_mismatch_count": 0,
                "architecture_mismatch_count": 0,
                "transition_conflict_count": 0,
                "bootstrap_missing_count": 0,
                "problems": ["dependency preflight did not run"],
            }
        )
        return {
            "schema_version": "1.0",
            "case_id": self.case_id,
            "status": status.value,
            "backend": self.backend,
            "package_type": self.package_type,
            "target_arch": self.target_arch,
            "environment": environment,
            "execution": {
                "stage": self.stage,
                "launched": self.launched,
                "reached_real_build": self.reached_real_build,
                "resolver_unresolved_count": self.resolver_unresolved_count,
            },
            "dependency_preflight": dependency,
        }


def write_diagnostics(
    output_dir: Path, state: DiagnosticsState, status: Status
) -> Path:
    """Atomically write ``build-diagnostics.json`` with private permissions."""

    output_dir.mkdir(parents=True, exist_ok=True)
    final_path = output_dir / "build-diagnostics.json"
    temp_path = output_dir / ".build-diagnostics.json.tmp"
    try:
        temp_path.unlink(missing_ok=True)
    except IsADirectoryError:
        temp_path.rmdir()
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    descriptor = os.open(temp_path, flags, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise OSError("diagnostics temporary path is not a regular file")
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            descriptor = -1
            json.dump(
                state.to_dict(status),
                stream,
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_path, final_path)
        return final_path
    except Exception:
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    finally:
        if descriptor >= 0:
            os.close(descriptor)
