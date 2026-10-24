"""Strict loading and validation for build-case manifests."""

from __future__ import annotations

import json
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any


class ManifestError(ValueError):
    """Raised when a Case manifest is missing, unreadable, or invalid."""


@dataclass(frozen=True)
class BuildSettings:
    spec: Path
    buildconfig: Path
    dependency_dirs: tuple[Path, ...]
    architecture: str
    timeout_seconds: int
    jobs: int
    vm_type: str
    build_flavor: str | None = None
    backend: str = "obs-rpm"
    dependency_lock: Path | None = None

    @property
    def recipe(self) -> Path:
        """Return the generic build recipe (legacy field name: ``spec``)."""

        return self.spec


@dataclass(frozen=True)
class PatchPolicy:
    allowed_paths: tuple[str, ...]
    forbidden_paths: tuple[str, ...]


@dataclass(frozen=True)
class ExpectedArtifacts:
    binary: tuple[str, ...]
    source: tuple[str, ...]


@dataclass(frozen=True)
class EnvironmentIdentity:
    """Immutable identity of the package environment frozen by the Case."""

    distribution: str
    release: str
    provider: str | None = None
    pockets: tuple[str, ...] = ()
    source_architecture: str | None = None
    snapshot_id: str | None = None


@dataclass(frozen=True)
class Manifest:
    schema_version: str
    case_id: str
    package_type: str
    build: BuildSettings
    patch_policy: PatchPolicy
    expected_artifacts: ExpectedArtifacts
    security_mode: str
    environment: EnvironmentIdentity | None = None


_TOP_LEVEL_KEYS = frozenset(
    {
        "schema_version",
        "case_id",
        "package_type",
        "build",
        "patch_policy",
        "expected_artifacts",
        "security_mode",
    }
)
_TOP_LEVEL_OPTIONAL_KEYS = frozenset({"environment"})
_BUILD_KEYS = frozenset(
    {
        "buildconfig",
        "dependency_dirs",
        "architecture",
        "timeout_seconds",
        "jobs",
        "vm_type",
    }
)
_BUILD_OPTIONAL_KEYS = frozenset(
    {"spec", "recipe", "build_flavor", "backend", "dependency_lock"}
)
_PATCH_POLICY_KEYS = frozenset({"allowed_paths", "forbidden_paths"})
_EXPECTED_ARTIFACT_KEYS = frozenset({"binary", "source"})
_ENVIRONMENT_KEYS = frozenset({"distribution", "release"})
_ENVIRONMENT_OPTIONAL_KEYS = frozenset(
    {"provider", "pockets", "source_architecture", "snapshot_id"}
)
_WINDOWS_DRIVE_PREFIX = re.compile(r"^[A-Za-z]:")
_BACKEND_PACKAGE_TYPES = {
    "obs-rpm": "rpm",
    "koji-rpm": "rpm",
    "deb-obs-build": "deb",
}


class _DuplicateKeyError(ValueError):
    pass


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise _DuplicateKeyError(key)
        result[key] = value
    return result


def _load_json(manifest_path: Path) -> Any:
    try:
        source = manifest_path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise ManifestError("manifest.json must contain valid UTF-8 text") from None
    except OSError:
        raise ManifestError("manifest.json could not be read") from None

    try:
        return json.loads(source, object_pairs_hook=_reject_duplicate_keys)
    except _DuplicateKeyError as error:
        raise ManifestError(
            f"manifest.json contains duplicate field {error.args[0]!r}"
        ) from None
    except json.JSONDecodeError as error:
        raise ManifestError(
            "manifest.json is not valid JSON "
            f"(line {error.lineno}, column {error.colno})"
        ) from None


def _strict_object(
    value: Any,
    *,
    context: str,
    required_keys: frozenset[str],
    optional_keys: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ManifestError(f"{context} must be a JSON object")

    actual_keys = set(value)
    missing = sorted(required_keys - actual_keys)
    unknown = sorted(actual_keys - required_keys - optional_keys)
    if missing:
        raise ManifestError(
            f"{context} has missing field(s): {', '.join(missing)}"
        )
    if unknown:
        raise ManifestError(
            f"{context} has unknown field(s): {', '.join(unknown)}"
        )
    return value


def _nonempty_string(value: Any, *, field: str) -> str:
    if not isinstance(value, str) or not value:
        raise ManifestError(f"{field} must be a nonempty string")
    return value


def _fixed_string(value: Any, *, field: str, expected: str) -> str:
    if value != expected or not isinstance(value, str):
        raise ManifestError(f"{field} must be the supported value {expected!r}")
    return value


def _supported_string(
    value: Any, *, field: str, supported: frozenset[str]
) -> str:
    if not isinstance(value, str) or value not in supported:
        choices = ", ".join(repr(choice) for choice in sorted(supported))
        raise ManifestError(f"{field} must be one of: {choices}")
    return value


def _positive_integer(value: Any, *, field: str) -> int:
    if type(value) is not int or value < 1:
        raise ManifestError(f"{field} must be a positive integer")
    return value


def _nonempty_string_list(value: Any, *, field: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not value:
        raise ManifestError(f"{field} must be a nonempty list")

    result: list[str] = []
    for index, element in enumerate(value):
        if not isinstance(element, str) or not element:
            raise ManifestError(
                f"{field}[{index}] must be a nonempty string"
            )
        result.append(element)
    return tuple(result)


def _relative_posix_path(value: Any, *, field: str) -> PurePosixPath:
    raw_path = _nonempty_string(value, field=field)
    if "\x00" in raw_path:
        raise ManifestError(f"{field} contains an invalid NUL character")
    if "\\" in raw_path:
        raise ManifestError(f"{field} must use POSIX path separators")
    if _WINDOWS_DRIVE_PREFIX.match(raw_path):
        raise ManifestError(f"{field} must not be a Windows drive path")

    path = PurePosixPath(raw_path)
    if path.is_absolute():
        raise ManifestError(f"{field} must be a relative path")
    if ".." in path.parts:
        raise ManifestError(f"{field} must not contain a '..' component")
    return path


def _resolve_beneath(
    case_root: Path, value: Any, *, field: str
) -> Path:
    relative_path = _relative_posix_path(value, field=field)
    candidate = case_root.joinpath(*relative_path.parts)
    try:
        resolved = candidate.resolve(strict=False)
    except (OSError, RuntimeError):
        raise ManifestError(f"{field} could not be resolved safely") from None

    if resolved == case_root or not resolved.is_relative_to(case_root):
        raise ManifestError(f"{field} resolves outside the Case directory")
    return resolved


def _existing_file(case_root: Path, value: Any, *, field: str) -> Path:
    path = _resolve_beneath(case_root, value, field=field)
    try:
        is_file = path.is_file()
    except OSError:
        is_file = False
    if not is_file:
        raise ManifestError(f"{field} must reference an existing regular file")
    return path


def _existing_directory(case_root: Path, value: Any, *, field: str) -> Path:
    path = _resolve_beneath(case_root, value, field=field)
    try:
        is_directory = path.is_dir()
    except OSError:
        is_directory = False
    if not is_directory:
        raise ManifestError(f"{field} must reference an existing directory")
    return path


def _path_patterns(value: Any, *, field: str) -> tuple[str, ...]:
    patterns = _nonempty_string_list(value, field=field)
    for index, pattern in enumerate(patterns):
        _relative_posix_path(pattern, field=f"{field}[{index}]")
    return patterns


def _resolve_case_symlink(case_root: Path, entry: Path) -> Path:
    relative_entry = entry.relative_to(case_root).as_posix()
    try:
        target = entry.resolve(strict=True)
    except FileNotFoundError:
        raise ManifestError(f"Case symlink {relative_entry!r} is broken") from None
    except (OSError, RuntimeError):
        raise ManifestError(
            f"Case symlink {relative_entry!r} could not be resolved safely"
        ) from None
    if not target.is_relative_to(case_root):
        raise ManifestError(
            f"Case symlink {relative_entry!r} resolves outside "
            "the Case directory"
        )
    return target


def _reject_escaping_workspace_symlinks(case_root: Path) -> None:
    visited_directories: set[Path] = set()

    def inspect_directory(directory: Path) -> None:
        try:
            resolved_directory = directory.resolve(strict=True)
        except (OSError, RuntimeError):
            raise ManifestError(
                "A workspace directory could not be resolved safely"
            ) from None
        if not resolved_directory.is_relative_to(case_root):
            raise ManifestError(
                "A workspace directory resolves outside the Case directory"
            )
        if resolved_directory in visited_directories:
            return
        visited_directories.add(resolved_directory)

        try:
            entries = os.scandir(resolved_directory)
        except OSError:
            raise ManifestError(
                "A workspace directory could not be inspected safely"
            ) from None

        try:
            with entries:
                for directory_entry in entries:
                    entry = Path(directory_entry.path)
                    try:
                        is_symlink = directory_entry.is_symlink()
                    except OSError:
                        raise ManifestError(
                            "A workspace entry could not be inspected safely"
                        ) from None

                    if is_symlink:
                        target = _resolve_case_symlink(case_root, entry)
                        try:
                            target_is_directory = stat.S_ISDIR(
                                target.stat().st_mode
                            )
                        except OSError:
                            raise ManifestError(
                                "A Case symlink target could not be inspected safely"
                            ) from None
                        if target_is_directory:
                            inspect_directory(target)
                        continue

                    try:
                        is_directory = directory_entry.is_dir(
                            follow_symlinks=False
                        )
                    except OSError:
                        raise ManifestError(
                            "A workspace entry could not be inspected safely"
                        ) from None
                    if is_directory:
                        inspect_directory(entry)
        except OSError:
            raise ManifestError(
                "A workspace directory could not be inspected safely"
            ) from None

    for workspace_name in ("input", "config"):
        workspace_root = case_root / workspace_name
        try:
            workspace_mode = workspace_root.lstat().st_mode
        except FileNotFoundError:
            continue
        except OSError:
            raise ManifestError(
                "A workspace root could not be inspected safely"
            ) from None
        if stat.S_ISLNK(workspace_mode):
            target = _resolve_case_symlink(case_root, workspace_root)
            try:
                target_is_directory = stat.S_ISDIR(target.stat().st_mode)
            except OSError:
                raise ManifestError(
                    "A workspace symlink target could not be inspected safely"
                ) from None
            if target_is_directory:
                inspect_directory(target)
            continue
        if stat.S_ISDIR(workspace_mode):
            inspect_directory(workspace_root)


def _case_directory(case_root: Path) -> Path:
    try:
        resolved = Path(case_root).resolve(strict=True)
    except (OSError, RuntimeError, TypeError):
        raise ManifestError("Case directory does not exist or cannot be resolved") from None
    if not resolved.is_dir():
        raise ManifestError("Case directory path is not a directory")
    return resolved


def _manifest_path(case_root: Path) -> Path:
    candidate = case_root / "manifest.json"
    try:
        resolved = candidate.resolve(strict=True)
    except FileNotFoundError:
        raise ManifestError("manifest.json is missing from the Case directory") from None
    except (OSError, RuntimeError):
        raise ManifestError("manifest.json could not be resolved") from None

    if not resolved.is_relative_to(case_root):
        raise ManifestError("manifest.json resolves outside the Case directory")
    try:
        is_file = resolved.is_file()
    except OSError:
        is_file = False
    if not is_file:
        raise ManifestError("manifest.json must be a readable regular file")
    return resolved


def load_manifest(case_root: Path) -> Manifest:
    """Load and strictly validate ``case_root/manifest.json``."""

    resolved_case_root = _case_directory(case_root)
    data = _strict_object(
        _load_json(_manifest_path(resolved_case_root)),
        context="manifest",
        required_keys=_TOP_LEVEL_KEYS,
        optional_keys=_TOP_LEVEL_OPTIONAL_KEYS,
    )

    schema_version = _fixed_string(
        data["schema_version"], field="schema_version", expected="1.0"
    )
    case_id = _nonempty_string(data["case_id"], field="case_id")
    package_type = _supported_string(
        data["package_type"],
        field="package_type",
        supported=frozenset(_BACKEND_PACKAGE_TYPES.values()),
    )

    build_data = _strict_object(
        data["build"],
        context="build",
        required_keys=_BUILD_KEYS,
        optional_keys=_BUILD_OPTIONAL_KEYS,
    )
    has_spec = "spec" in build_data
    has_recipe = "recipe" in build_data
    if not has_spec and not has_recipe:
        raise ManifestError("build has missing field(s): spec or recipe")
    if has_spec and has_recipe:
        raise ManifestError("build must not define both spec and recipe")
    spec = _existing_file(
        resolved_case_root,
        build_data["spec"] if has_spec else build_data["recipe"],
        field="build.spec" if has_spec else "build.recipe",
    )
    buildconfig = _existing_file(
        resolved_case_root,
        build_data["buildconfig"],
        field="build.buildconfig",
    )
    dependency_values = _nonempty_string_list(
        build_data["dependency_dirs"], field="build.dependency_dirs"
    )
    dependency_dirs = tuple(
        _existing_directory(
            resolved_case_root,
            dependency_path,
            field=f"build.dependency_dirs[{index}]",
        )
        for index, dependency_path in enumerate(dependency_values)
    )
    architecture = _nonempty_string(
        build_data["architecture"], field="build.architecture"
    )
    timeout_seconds = _positive_integer(
        build_data["timeout_seconds"], field="build.timeout_seconds"
    )
    jobs = _positive_integer(build_data["jobs"], field="build.jobs")
    vm_type = _fixed_string(
        build_data["vm_type"],
        field="build.vm_type",
        expected="docker:privileged",
    )
    build_flavor = None
    if "build_flavor" in build_data:
        build_flavor = _nonempty_string(
            build_data["build_flavor"], field="build.build_flavor"
        )
    backend = _supported_string(
        build_data.get("backend", "obs-rpm"),
        field="build.backend",
        supported=frozenset(_BACKEND_PACKAGE_TYPES),
    )
    expected_package_type = _BACKEND_PACKAGE_TYPES[backend]
    if package_type != expected_package_type:
        raise ManifestError(
            f"build.backend {backend!r} requires package_type "
            f"{expected_package_type!r}"
        )
    dependency_lock = None
    if "dependency_lock" in build_data:
        dependency_lock = _existing_file(
            resolved_case_root,
            build_data["dependency_lock"],
            field="build.dependency_lock",
        )

    patch_data = _strict_object(
        data["patch_policy"],
        context="patch_policy",
        required_keys=_PATCH_POLICY_KEYS,
    )
    allowed_paths = _path_patterns(
        patch_data["allowed_paths"], field="patch_policy.allowed_paths"
    )
    forbidden_paths = _path_patterns(
        patch_data["forbidden_paths"], field="patch_policy.forbidden_paths"
    )

    artifact_data = _strict_object(
        data["expected_artifacts"],
        context="expected_artifacts",
        required_keys=_EXPECTED_ARTIFACT_KEYS,
    )
    binary_artifacts = _path_patterns(
        artifact_data["binary"], field="expected_artifacts.binary"
    )
    source_artifacts = _path_patterns(
        artifact_data["source"], field="expected_artifacts.source"
    )

    security_mode = _fixed_string(
        data["security_mode"],
        field="security_mode",
        expected="privileged",
    )

    environment = None
    if "environment" in data:
        environment_data = _strict_object(
            data["environment"],
            context="environment",
            required_keys=_ENVIRONMENT_KEYS,
            optional_keys=_ENVIRONMENT_OPTIONAL_KEYS,
        )
        pockets: tuple[str, ...] = ()
        if "pockets" in environment_data:
            pockets = _nonempty_string_list(
                environment_data["pockets"], field="environment.pockets"
            )
        environment = EnvironmentIdentity(
            distribution=_nonempty_string(
                environment_data["distribution"],
                field="environment.distribution",
            ),
            release=_nonempty_string(
                environment_data["release"], field="environment.release"
            ),
            provider=(
                _nonempty_string(
                    environment_data["provider"],
                    field="environment.provider",
                )
                if "provider" in environment_data
                else None
            ),
            pockets=pockets,
            source_architecture=(
                _nonempty_string(
                    environment_data["source_architecture"],
                    field="environment.source_architecture",
                )
                if "source_architecture" in environment_data
                else None
            ),
            snapshot_id=(
                _nonempty_string(
                    environment_data["snapshot_id"],
                    field="environment.snapshot_id",
                )
                if "snapshot_id" in environment_data
                else None
            ),
        )

    _reject_escaping_workspace_symlinks(resolved_case_root)

    return Manifest(
        schema_version=schema_version,
        case_id=case_id,
        package_type=package_type,
        build=BuildSettings(
            spec=spec,
            buildconfig=buildconfig,
            dependency_dirs=dependency_dirs,
            architecture=architecture,
            timeout_seconds=timeout_seconds,
            jobs=jobs,
            vm_type=vm_type,
            build_flavor=build_flavor,
            backend=backend,
            dependency_lock=dependency_lock,
        ),
        patch_policy=PatchPolicy(
            allowed_paths=allowed_paths,
            forbidden_paths=forbidden_paths,
        ),
        expected_artifacts=ExpectedArtifacts(
            binary=binary_artifacts,
            source=source_artifacts,
        ),
        security_mode=security_mode,
        environment=environment,
    )
