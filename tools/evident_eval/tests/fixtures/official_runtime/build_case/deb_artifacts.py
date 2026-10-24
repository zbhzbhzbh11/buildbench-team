"""Safe collection and validation of Debian package build artifacts."""

from __future__ import annotations

import fnmatch
import os
import stat
import subprocess
from email.parser import Parser
from pathlib import Path

from build_case.artifacts import (
    ArtifactOutcome,
    _ensure_physical_directory,
    _materialize,
    _same_contents,
)
from build_case.manifest import Manifest
from build_case.result import ArtifactRecord


_DEB_QUERY_TIMEOUT_SECONDS = 30
_BINARY_SUFFIXES = (".deb", ".udeb", ".ddeb")
_SOURCE_SUFFIXES = (
    ".dsc",
    ".changes",
    ".buildinfo",
    ".diff.gz",
    ".tar.gz",
    ".tar.xz",
    ".tar.bz2",
    ".tar.zst",
)


def check_deb_artifact_tool(
    executable: Path = Path("/usr/bin/dpkg-deb"),
) -> str | None:
    """Return a diagnostic when DEB metadata validation cannot run."""

    try:
        mode = executable.stat().st_mode
    except FileNotFoundError:
        return f"dpkg-deb executable does not exist: {executable}"
    except OSError:
        return "dpkg-deb executable could not be inspected"
    if not stat.S_ISREG(mode):
        return "dpkg-deb executable is not a regular file"
    if not os.access(executable, os.X_OK):
        return "dpkg-deb executable is not executable"
    return None


class _DebCandidate:
    def __init__(self, kind: str, path: Path, relative_path: str) -> None:
        self.kind = kind
        self.path = path
        self.relative_path = relative_path


def _message(issues: list[str], count: int) -> str:
    if not issues:
        return f"validated {count} Debian artifact(s)"
    unique = list(dict.fromkeys(issues))
    displayed = unique[:12]
    if len(unique) > len(displayed):
        displayed.append(f"{len(unique) - len(displayed)} additional issue(s) omitted")
    return "; ".join(displayed)[:2048]


def _kind_for_name(name: str) -> str | None:
    if name.endswith(_BINARY_SUFFIXES):
        return "binary"
    if name.endswith(_SOURCE_SUFFIXES):
        return "source"
    return None


def _discover(root: Path, issues: list[str]) -> list[_DebCandidate]:
    try:
        mode = root.lstat().st_mode
    except FileNotFoundError:
        issues.append("Debian artifact root is missing")
        return []
    except OSError:
        issues.append("Debian artifact root could not be inspected")
        return []
    if not stat.S_ISDIR(mode):
        issues.append("Debian artifact root is not a physical directory")
        return []

    candidates: list[_DebCandidate] = []

    def visit(directory: Path, relative: Path) -> None:
        try:
            with os.scandir(directory) as iterator:
                entries = sorted(iterator, key=lambda entry: entry.name)
        except OSError:
            issues.append(
                f"Debian artifact root could not inspect {relative.as_posix()!r}"
            )
            return
        for entry in entries:
            child_relative = relative / entry.name
            try:
                if entry.is_symlink():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    visit(Path(entry.path), child_relative)
                    continue
                if not entry.is_file(follow_symlinks=False):
                    continue
                kind = _kind_for_name(entry.name)
                if kind is not None:
                    candidates.append(
                        _DebCandidate(
                            kind,
                            Path(entry.path),
                            child_relative.as_posix(),
                        )
                    )
            except OSError:
                issues.append(
                    f"Debian artifact entry {child_relative.as_posix()!r} "
                    "could not be inspected"
                )

    visit(root, Path())
    return sorted(candidates, key=lambda item: item.relative_path)


def _query_binary(path: Path, executable: Path, issues: list[str], manifest: Manifest) -> bool:
    try:
        completed = subprocess.run(
            [os.fspath(executable), "--field", os.fspath(path)],
            shell=False,
            capture_output=True,
            text=True,
            timeout=_DEB_QUERY_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        issues.append(f"DEB query for {path.name!r} timed out")
        return False
    except (OSError, UnicodeError, subprocess.SubprocessError):
        issues.append(f"DEB query for {path.name!r} could not be executed")
        return False
    if completed.returncode != 0:
        issues.append(
            f"DEB query for {path.name!r} exited with code {completed.returncode}"
        )
        return False
    fields = Parser().parsestr(completed.stdout, headersonly=True)
    if any(len(fields.get_all(key, [])) != 1 for key in ("Package", "Version", "Architecture")):
        issues.append(f"DEB identity fields are missing or duplicated for {path.name!r}")
        return False
    package, version, architecture = (fields.get(key, "").strip()
                                      for key in ("Package", "Version", "Architecture"))
    target = {"aarch64": "arm64", "x86_64": "amd64"}.get(
        manifest.build.architecture, manifest.build.architecture)
    if not package or not version or architecture not in {target, "all"}:
        issues.append(f"DEB identity or target architecture mismatch for {path.name!r}")
        return False
    expected_name = f"{package}_{version.split(':', 1)[-1]}_{architecture}{path.suffix}"
    if path.name != expected_name:
        issues.append(f"DEB filename disagrees with internal metadata for {path.name!r}")
        return False
    return True


def _source_metadata_ok(path: Path, issues: list[str]) -> bool:
    try:
        if path.stat().st_size < 1:
            issues.append(f"Debian source artifact {path.name!r} is empty")
            return False
        if path.name.endswith((".dsc", ".changes", ".buildinfo")):
            with path.open("r", encoding="utf-8", errors="strict") as stream:
                text = stream.read(64 * 1024)
            if "Format:" not in text:
                issues.append(
                    f"Debian control artifact {path.name!r} has no Format field"
                )
                return False
    except (OSError, UnicodeError):
        issues.append(f"Debian source artifact {path.name!r} could not be checked")
        return False
    return True


def _check_patterns(
    manifest: Manifest, candidates: list[_DebCandidate], issues: list[str]
) -> None:
    configured = {
        "binary": manifest.expected_artifacts.binary,
        "source": manifest.expected_artifacts.source,
    }
    for kind in ("binary", "source"):
        names = {
            candidate.path.name
            for candidate in candidates
            if candidate.kind == kind
        }
        for pattern in configured[kind]:
            if not any(fnmatch.fnmatchcase(name, pattern) for name in names):
                issues.append(
                    f"expected {kind} artifact pattern {pattern!r} was not matched"
                )


def collect_deb_artifacts(
    manifest: Manifest,
    build_root: Path,
    output_dir: Path,
    dpkg_deb_executable: Path = Path("/usr/bin/dpkg-deb"),
) -> ArtifactOutcome:
    """Collect DEB/source outputs from an obs-build DSC build root."""

    issues: list[str] = []
    artifact_dir = output_dir / "artifacts"
    try:
        _ensure_physical_directory(output_dir, create_parents=True)
        _ensure_physical_directory(artifact_dir, create_parents=False)
    except OSError:
        issues.append("artifact output directory could not be created safely")
        return ArtifactOutcome((), False, _message(issues, 0))

    candidates = _discover(
        build_root / "usr" / "src" / "packages" / "DEBS", issues
    )
    _check_patterns(manifest, candidates, issues)

    groups: dict[str, list[_DebCandidate]] = {}
    for candidate in candidates:
        groups.setdefault(candidate.path.name, []).append(candidate)

    records: list[ArtifactRecord] = []
    for filename in sorted(groups):
        group = groups[filename]
        canonical = group[0]
        for duplicate in group[1:]:
            try:
                if not _same_contents(canonical.path, duplicate.path):
                    issues.append(
                        "artifact filename collision for "
                        f"{filename!r} has different bytes"
                    )
            except OSError:
                issues.append(
                    f"artifact filename collision for {filename!r} could not be compared"
                )
        destination = artifact_dir / filename
        details = _materialize(canonical, destination, issues)
        if details is None:
            continue
        sha256, size_bytes = details
        if canonical.kind == "binary":
            query_ok = _query_binary(destination, dpkg_deb_executable, issues, manifest)
        else:
            query_ok = _source_metadata_ok(destination, issues)
        records.append(
            ArtifactRecord(
                kind=canonical.kind,
                path=f"artifacts/{filename}",
                size_bytes=size_bytes,
                sha256=sha256,
                # Kept for build-result v1.0 compatibility. For a DEB backend
                # this field records the equivalent package metadata check.
                rpm_query_ok=query_ok,
            )
        )

    if not candidates:
        issues.append("no physical Debian artifacts were collected")
    records.sort(key=lambda record: record.path)
    return ArtifactOutcome(tuple(records), not issues, _message(issues, len(records)))
