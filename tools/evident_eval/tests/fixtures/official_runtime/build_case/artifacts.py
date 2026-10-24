"""Safe collection and validation of RPM build artifacts."""

from __future__ import annotations

import fnmatch
import hashlib
import os
import stat
import subprocess
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Iterator

from build_case.manifest import Manifest
from build_case.result import ArtifactRecord


_RPM_QUERY_TIMEOUT_SECONDS = 30
_MAX_MESSAGE_LENGTH = 2048
_MAX_ISSUES = 12
_MAX_ISSUE_LENGTH = 240


@dataclass(frozen=True)
class ArtifactOutcome:
    records: tuple[ArtifactRecord, ...]
    validation_passed: bool
    message: str


@dataclass(frozen=True)
class _Candidate:
    kind: str
    path: Path
    relative_path: str


def _bounded_issue(issue: str) -> str:
    if len(issue) <= _MAX_ISSUE_LENGTH:
        return issue
    return issue[: _MAX_ISSUE_LENGTH - 3] + "..."


def _outcome_message(issues: list[str], record_count: int) -> str:
    if not issues:
        return f"validated {record_count} RPM artifact(s)"

    unique_issues = list(dict.fromkeys(issues))
    displayed = [_bounded_issue(issue) for issue in unique_issues[:_MAX_ISSUES]]
    omitted = len(unique_issues) - len(displayed)
    if omitted:
        displayed.append(f"{omitted} additional issue(s) omitted")
    message = "; ".join(displayed)
    if len(message) > _MAX_MESSAGE_LENGTH:
        message = message[: _MAX_MESSAGE_LENGTH - 3] + "..."
    return message


def _ensure_physical_directory(path: Path, *, create_parents: bool) -> None:
    try:
        entry_mode = path.lstat().st_mode
    except FileNotFoundError:
        path.mkdir(parents=create_parents)
        entry_mode = path.lstat().st_mode

    if not stat.S_ISDIR(entry_mode):
        raise OSError(f"refusing non-directory or symlink at {path.name!r}")


def _discover_candidates(root: Path, kind: str, issues: list[str]) -> list[_Candidate]:
    label = f"{kind} RPM root"
    try:
        root_mode = root.lstat().st_mode
    except FileNotFoundError:
        issues.append(f"{label} is missing")
        return []
    except OSError:
        issues.append(f"{label} could not be inspected")
        return []

    if not stat.S_ISDIR(root_mode):
        issues.append(f"{label} is not a physical directory")
        return []

    candidates: list[_Candidate] = []

    def visit(directory: Path, relative_directory: Path) -> None:
        try:
            with os.scandir(directory) as iterator:
                entries = sorted(iterator, key=lambda entry: entry.name)
        except OSError:
            location = relative_directory.as_posix() or "."
            issues.append(f"{label} could not inspect {location!r}")
            return

        for entry in entries:
            relative_path = relative_directory / entry.name
            try:
                if entry.is_symlink():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    visit(Path(entry.path), relative_path)
                elif entry.is_file(follow_symlinks=False) and entry.name.endswith(
                    ".rpm"
                ):
                    candidates.append(
                        _Candidate(
                            kind=kind,
                            path=Path(entry.path),
                            relative_path=relative_path.as_posix(),
                        )
                    )
            except OSError:
                issues.append(
                    f"{label} entry {relative_path.as_posix()!r} "
                    "could not be inspected"
                )

    visit(root, Path())
    return sorted(candidates, key=lambda item: item.relative_path)


def _read_flags() -> int:
    flags = os.O_RDONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    return flags


@contextmanager
def _open_regular(path: Path) -> Iterator[BinaryIO]:
    descriptor = os.open(path, _read_flags())
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise OSError(f"not a regular file: {path.name}")
        with os.fdopen(descriptor, "rb") as stream:
            descriptor = -1
            yield stream
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def _same_contents(left: Path, right: Path) -> bool:
    with _open_regular(left) as left_stream, _open_regular(right) as right_stream:
        while True:
            left_chunk = left_stream.read(1024 * 1024)
            right_chunk = right_stream.read(1024 * 1024)
            if left_chunk != right_chunk:
                return False
            if not left_chunk:
                return True


def _write_source_to_destination(source: BinaryIO, destination: BinaryIO) -> None:
    while True:
        chunk = source.read(1024 * 1024)
        if not chunk:
            return
        destination.write(chunk)


def _remove_created_file(path: Path, identity: tuple[int, int] | None) -> None:
    if identity is None:
        return
    try:
        status = path.lstat()
        if stat.S_ISREG(status.st_mode) and (status.st_dev, status.st_ino) == identity:
            path.unlink()
    except OSError:
        pass


def _copy_exclusive(source: Path, destination: Path) -> tuple[int, int]:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW

    identity: tuple[int, int] | None = None
    with _open_regular(source) as source_stream:
        descriptor = os.open(destination, flags, 0o644)
        try:
            status = os.fstat(descriptor)
            identity = (status.st_dev, status.st_ino)
            with os.fdopen(descriptor, "wb") as destination_stream:
                descriptor = -1
                _write_source_to_destination(source_stream, destination_stream)
                destination_stream.flush()
                os.fsync(destination_stream.fileno())
        except Exception:
            if descriptor >= 0:
                os.close(descriptor)
            _remove_created_file(destination, identity)
            raise
    assert identity is not None
    return identity


def _hash_and_size(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with _open_regular(path) as stream:
        while True:
            chunk = stream.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def _materialize(
    candidate: _Candidate, destination: Path, issues: list[str]
) -> tuple[str, int] | None:
    created_identity: tuple[int, int] | None = None
    try:
        destination_mode = destination.lstat().st_mode
    except FileNotFoundError:
        try:
            created_identity = _copy_exclusive(candidate.path, destination)
        except FileExistsError:
            try:
                destination_mode = destination.lstat().st_mode
            except OSError:
                issues.append(
                    f"output artifact {destination.name!r} appeared unsafely"
                )
                return None
        except OSError:
            issues.append(f"artifact {destination.name!r} could not be copied")
            return None
        else:
            destination_mode = stat.S_IFREG
    except OSError:
        issues.append(f"output artifact {destination.name!r} could not be inspected")
        return None

    if created_identity is None:
        if not stat.S_ISREG(destination_mode):
            issues.append(
                f"output artifact {destination.name!r} is an unsafe existing entry"
            )
            return None
        try:
            identical = _same_contents(candidate.path, destination)
        except OSError:
            issues.append(
                f"output artifact {destination.name!r} could not be compared safely"
            )
            return None
        if not identical:
            issues.append(
                f"output artifact {destination.name!r} conflicts with collected bytes"
            )
            return None

    try:
        return _hash_and_size(destination)
    except OSError:
        issues.append(f"output artifact {destination.name!r} could not be hashed")
        _remove_created_file(destination, created_identity)
        return None


def _rpm_query_ok(path: Path, executable: Path, issues: list[str]) -> bool:
    command = [os.fspath(executable), "-qp", "--", os.fspath(path)]
    try:
        completed = subprocess.run(
            command,
            shell=False,
            capture_output=True,
            text=True,
            timeout=_RPM_QUERY_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        issues.append(f"RPM query for {path.name!r} timed out")
        return False
    except (OSError, UnicodeError, subprocess.SubprocessError):
        issues.append(f"RPM query for {path.name!r} could not be executed")
        return False

    if completed.returncode != 0:
        issues.append(
            f"RPM query for {path.name!r} exited with code {completed.returncode}"
        )
        return False
    return True


def _record_for_group(
    candidates: list[_Candidate],
    artifact_dir: Path,
    rpm_executable: Path,
    issues: list[str],
) -> ArtifactRecord | None:
    canonical = candidates[0]
    filename = canonical.path.name
    kinds = {candidate.kind for candidate in candidates}
    if len(kinds) > 1:
        issues.append(
            f"artifact {filename!r} is ambiguous between binary and source roots"
        )

    different_contents = False
    comparison_failed = False
    for candidate in candidates[1:]:
        try:
            if not _same_contents(canonical.path, candidate.path):
                different_contents = True
        except OSError:
            comparison_failed = True
    if different_contents:
        issues.append(
            f"artifact filename collision for {filename!r} has different bytes"
        )
    if comparison_failed:
        issues.append(
            f"artifact filename collision for {filename!r} could not be compared"
        )

    destination = artifact_dir / filename
    details = _materialize(canonical, destination, issues)
    if details is None:
        return None
    sha256, size_bytes = details
    query_ok = _rpm_query_ok(destination, rpm_executable, issues)
    return ArtifactRecord(
        kind=canonical.kind,
        path=f"artifacts/{filename}",
        size_bytes=size_bytes,
        sha256=sha256,
        rpm_query_ok=query_ok,
    )


def _check_expected_patterns(
    manifest: Manifest, candidates: list[_Candidate], issues: list[str]
) -> None:
    names_by_kind = {
        "binary": {
            candidate.path.name
            for candidate in candidates
            if candidate.kind == "binary"
        },
        "source": {
            candidate.path.name
            for candidate in candidates
            if candidate.kind == "source"
        },
    }
    configured = {
        "binary": manifest.expected_artifacts.binary,
        "source": manifest.expected_artifacts.source,
    }
    for kind in ("binary", "source"):
        for pattern in configured[kind]:
            if not any(
                fnmatch.fnmatchcase(name, pattern) for name in names_by_kind[kind]
            ):
                issues.append(
                    f"expected {kind} artifact pattern {pattern!r} was not matched"
                )


def collect_artifacts(
    manifest: Manifest,
    build_root: Path,
    output_dir: Path,
    rpm_executable: Path = Path("/usr/bin/rpm"),
) -> ArtifactOutcome:
    """Collect flat RPM outputs and validate their expected names and metadata."""

    issues: list[str] = []
    artifact_dir = output_dir / "artifacts"
    try:
        _ensure_physical_directory(output_dir, create_parents=True)
        _ensure_physical_directory(artifact_dir, create_parents=False)
    except OSError:
        issues.append("artifact output directory could not be created safely")
        return ArtifactOutcome(
            records=(),
            validation_passed=False,
            message=_outcome_message(issues, 0),
        )

    rpm_base = build_root / "home" / "abuild" / "rpmbuild"
    candidates = _discover_candidates(rpm_base / "RPMS", "binary", issues)
    candidates.extend(_discover_candidates(rpm_base / "SRPMS", "source", issues))
    candidates.sort(key=lambda item: (item.path.name, item.kind, item.relative_path))

    _check_expected_patterns(manifest, candidates, issues)

    groups: dict[str, list[_Candidate]] = {}
    for candidate in candidates:
        groups.setdefault(candidate.path.name, []).append(candidate)

    records: list[ArtifactRecord] = []
    for filename in sorted(groups):
        record = _record_for_group(
            groups[filename], artifact_dir, rpm_executable, issues
        )
        if record is not None:
            records.append(record)

    if not candidates:
        issues.append("no physical RPM artifacts were collected")

    records.sort(key=lambda record: record.path)
    return ArtifactOutcome(
        records=tuple(records),
        validation_passed=not issues,
        message=_outcome_message(issues, len(records)),
    )
