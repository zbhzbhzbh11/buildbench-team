"""Deterministic checks for a Case's frozen dependency snapshot."""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from build_case.manifest import Manifest


_MAX_PROBLEMS = 20
_ARCH_ALIASES = {
    "amd64": "x86_64",
    "x86_64": "x86_64",
    "arm64": "aarch64",
    "aarch64": "aarch64",
    "riscv64": "riscv64",
    "noarch": "noarch",
    "all": "noarch",
}
_DEB_TRANSITION_PAIRS = (
    ("libmd0", "libmd0t64"),
    ("libssl3", "libssl3t64"),
)
_BUILDCONFIG_PACKAGE_FIELDS = {
    "preinstall",
    "vminstall",
    "required",
    "support",
}


@dataclass(frozen=True)
class DependencyPreflight:
    """Summary of dependency input checks performed before a build starts."""

    lock_declared: bool
    lock_path: str | None
    passed: bool
    expected_count: int | None
    actual_count: int
    missing_count: int
    unexpected_count: int
    checksum_mismatch_count: int
    architecture_mismatch_count: int
    problems: tuple[str, ...]
    transition_conflict_count: int = 0
    bootstrap_missing_count: int = 0

    def to_dict(self) -> dict[str, object]:
        return {
            "lock_declared": self.lock_declared,
            "lock_path": self.lock_path,
            "passed": self.passed,
            "expected_count": self.expected_count,
            "actual_count": self.actual_count,
            "missing_count": self.missing_count,
            "unexpected_count": self.unexpected_count,
            "checksum_mismatch_count": self.checksum_mismatch_count,
            "architecture_mismatch_count": self.architecture_mismatch_count,
            "transition_conflict_count": self.transition_conflict_count,
            "bootstrap_missing_count": self.bootstrap_missing_count,
            "problems": list(self.problems),
        }


class DependencyPreflightError(ValueError):
    """A declared dependency lock is malformed or cannot be verified."""


def _package_suffix(manifest: Manifest) -> str:
    return ".deb" if manifest.package_type == "deb" else ".rpm"


def _normal_arch(value: object) -> str:
    if not isinstance(value, str) or not value:
        return ""
    return _ARCH_ALIASES.get(value.lower(), value.lower())


def _load_lock(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except UnicodeDecodeError:
        raise DependencyPreflightError(
            "dependency lock must contain valid UTF-8 text"
        ) from None
    except json.JSONDecodeError as error:
        raise DependencyPreflightError(
            "dependency lock is not valid JSON "
            f"(line {error.lineno}, column {error.colno})"
        ) from None
    except OSError:
        raise DependencyPreflightError(
            "dependency lock could not be read"
        ) from None
    if not isinstance(value, dict):
        raise DependencyPreflightError("dependency lock must be a JSON object")
    return value


def _dependency_files(
    manifest: Manifest, case_root: Path
) -> tuple[dict[str, Path], tuple[str, ...]]:
    suffix = _package_suffix(manifest)
    files: dict[str, Path] = {}
    problems: list[str] = []
    for directory in manifest.build.dependency_dirs:
        try:
            candidates = sorted(directory.rglob(f"*{suffix}"))
        except OSError:
            problems.append(f"dependency directory could not be read: {directory.name}")
            continue
        for candidate in candidates:
            try:
                resolved = candidate.resolve(strict=True)
            except (OSError, RuntimeError):
                problems.append(
                    f"dependency file could not be resolved: {candidate.name}"
                )
                continue
            if not resolved.is_relative_to(case_root):
                problems.append(
                    f"dependency file resolves outside the Case: {candidate.name}"
                )
                continue
            if not resolved.is_file():
                problems.append(
                    f"dependency entry is not a regular file: {candidate.name}"
                )
                continue
            if candidate.name in files and files[candidate.name] != resolved:
                problems.append(
                    f"duplicate dependency filename: {candidate.name}"
                )
                continue
            files[candidate.name] = resolved
    return files, tuple(problems)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _deb_package_names(files: dict[str, Path]) -> set[str]:
    names: set[str] = set()
    for filename in files:
        package_name, separator, _remainder = filename.partition("_")
        if separator and package_name:
            names.add(package_name)
    return names


def _buildconfig_package_names(path: Path) -> set[str]:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return set()
    names: set[str] = set()
    for line in text.splitlines():
        field, separator, value = line.partition(":")
        if (
            not separator
            or field.strip().lower() not in _BUILDCONFIG_PACKAGE_FIELDS
        ):
            continue
        for token in value.split():
            package_name = token.split(":", 1)[0].strip()
            if package_name:
                names.add(package_name)
    return names


def _inspect_deb_snapshot(
    manifest: Manifest, actual: dict[str, Path]
) -> tuple[tuple[str, ...], int, int]:
    if manifest.package_type != "deb":
        return (), 0, 0

    snapshot_names = _deb_package_names(actual)
    config_names = _buildconfig_package_names(manifest.build.buildconfig)
    problems: list[str] = []
    transition_conflicts = 0
    for legacy, t64 in _DEB_TRANSITION_PAIRS:
        locations: list[str] = []
        if {legacy, t64}.issubset(snapshot_names):
            locations.append("dependency snapshot")
        if {legacy, t64}.issubset(config_names):
            locations.append("buildconfig")
        if not locations:
            continue
        transition_conflicts += 1
        problems.append(
            "Debian transition conflict: "
            f"{legacy} and {t64} are both selected in "
            f"{' and '.join(locations)}; materialize exactly one package "
            "family member for the Case release"
        )

    bootstrap_missing = 0
    if (
        "debootstrap" in snapshot_names
        and "apt" in config_names
        and "grep" not in snapshot_names
    ):
        bootstrap_missing += 1
        problems.append(
            "missing bootstrap package: grep is required by debootstrap "
            "but is absent from the frozen dependency snapshot"
        )
    return tuple(problems), transition_conflicts, bootstrap_missing


def inspect_dependencies(
    manifest: Manifest, case_root: Path
) -> DependencyPreflight:
    """Inspect frozen package files and, when declared, verify their lock."""

    resolved_case_root = case_root.resolve(strict=True)
    actual, file_problems = _dependency_files(manifest, resolved_case_root)
    (
        deb_snapshot_problems,
        transition_conflict_count,
        bootstrap_missing_count,
    ) = _inspect_deb_snapshot(manifest, actual)
    lock_path = manifest.build.dependency_lock
    if lock_path is None:
        problems = (*file_problems, *deb_snapshot_problems)
        return DependencyPreflight(
            lock_declared=False,
            lock_path=None,
            passed=not problems,
            expected_count=None,
            actual_count=len(actual),
            missing_count=0,
            unexpected_count=0,
            checksum_mismatch_count=0,
            architecture_mismatch_count=0,
            problems=problems[:_MAX_PROBLEMS],
            transition_conflict_count=transition_conflict_count,
            bootstrap_missing_count=bootstrap_missing_count,
        )

    relative_lock = lock_path.relative_to(resolved_case_root).as_posix()
    problems = [*file_problems, *deb_snapshot_problems]
    lock = _load_lock(lock_path)
    entries = lock.get("dependencies")
    if not isinstance(entries, list):
        raise DependencyPreflightError(
            "dependency lock field 'dependencies' must be an array"
        )

    declared_count = lock.get("dependency_count", len(entries))
    if type(declared_count) is not int or declared_count < 0:
        raise DependencyPreflightError(
            "dependency lock field 'dependency_count' must be a nonnegative integer"
        )
    if declared_count != len(entries):
        problems.append(
            "dependency_count does not match the number of lock entries"
        )
    lock_case_id = lock.get("case_id")
    if lock_case_id is not None and lock_case_id != manifest.case_id:
        problems.append("dependency lock case_id does not match manifest")
    lock_target_arch = lock.get("target_arch")
    if (
        lock_target_arch is not None
        and _normal_arch(lock_target_arch)
        != _normal_arch(manifest.build.architecture)
    ):
        problems.append(
            "dependency lock target_arch does not match manifest architecture"
        )

    expected: dict[str, dict[str, Any]] = {}
    architecture_mismatches = 0
    target_arch = _normal_arch(manifest.build.architecture)
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            raise DependencyPreflightError(
                f"dependency lock entry {index} must be an object"
            )
        filename = entry.get("filename")
        if (
            not isinstance(filename, str)
            or not filename
            or Path(filename).name != filename
            or "\x00" in filename
        ):
            raise DependencyPreflightError(
                f"dependency lock entry {index} has an invalid filename"
            )
        if filename in expected:
            problems.append(f"duplicate dependency lock filename: {filename}")
        expected[filename] = entry
        entry_arch = _normal_arch(entry.get("arch"))
        if entry_arch and entry_arch not in {target_arch, "noarch"}:
            architecture_mismatches += 1
            problems.append(
                f"dependency architecture mismatch: {filename} ({entry_arch})"
            )

    missing = sorted(set(expected) - set(actual))
    unexpected = sorted(set(actual) - set(expected))
    problems.extend(f"missing dependency: {name}" for name in missing)
    problems.extend(f"unexpected dependency: {name}" for name in unexpected)

    checksum_mismatches = 0
    for filename in sorted(set(expected) & set(actual)):
        expected_sha = expected[filename].get("sha256")
        if expected_sha is None:
            continue
        if (
            not isinstance(expected_sha, str)
            or len(expected_sha) != 64
            or any(character not in "0123456789abcdef" for character in expected_sha)
        ):
            raise DependencyPreflightError(
                f"dependency lock entry for {filename} has an invalid sha256"
            )
        try:
            actual_sha = _sha256(actual[filename])
        except OSError:
            checksum_mismatches += 1
            problems.append(f"dependency could not be hashed: {filename}")
            continue
        if actual_sha != expected_sha:
            checksum_mismatches += 1
            problems.append(f"dependency checksum mismatch: {filename}")

    return DependencyPreflight(
        lock_declared=True,
        lock_path=relative_lock,
        passed=not problems,
        expected_count=declared_count,
        actual_count=len(actual),
        missing_count=len(missing),
        unexpected_count=len(unexpected),
        checksum_mismatch_count=checksum_mismatches,
        architecture_mismatch_count=architecture_mismatches,
        problems=tuple(problems[:_MAX_PROBLEMS]),
        transition_conflict_count=transition_conflict_count,
        bootstrap_missing_count=bootstrap_missing_count,
    )
