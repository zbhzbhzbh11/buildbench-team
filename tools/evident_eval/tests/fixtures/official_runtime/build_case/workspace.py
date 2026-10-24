"""Temporary, isolated workspaces for build cases."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import tempfile
import warnings
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterator


@dataclass(frozen=True)
class Workspace:
    root: Path
    build_root: Path


class WorkspaceCleanupError(RuntimeError):
    """Raised when one or more temporary roots cannot be removed."""


def _is_owned_by_current_user(path: Path) -> bool:
    try:
        owner = path.lstat().st_uid
    except OSError:
        return False
    get_effective_user = getattr(os, "geteuid", None)
    return get_effective_user is None or owner == get_effective_user()


def _make_owned_path_writable(path: Path) -> bool:
    if not _is_owned_by_current_user(path):
        return False
    try:
        mode = path.lstat().st_mode
        if stat.S_ISLNK(mode):
            return False
        owner_permissions = stat.S_IRUSR | stat.S_IWUSR
        if stat.S_ISDIR(mode):
            owner_permissions |= stat.S_IXUSR
        os.chmod(path, mode | owner_permissions, follow_symlinks=False)
    except OSError:
        return False
    return True


def _retry_owned_permission(
    function: Callable[[str], object],
    raw_path: str,
    exception_info: tuple[type[BaseException], BaseException, object],
) -> None:
    error = exception_info[1]
    if not isinstance(error, PermissionError):
        raise error

    path = Path(raw_path)
    made_writable = False
    for candidate in (path, path.parent):
        made_writable = _make_owned_path_writable(candidate) or made_writable
    if not made_writable:
        raise error
    function(raw_path)


def _cleanup_temporary_root(path: Path | None) -> None:
    if path is None:
        return
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return

    if stat.S_ISLNK(mode) or not stat.S_ISDIR(mode):
        path.unlink()
    else:
        shutil.rmtree(path, onerror=_retry_owned_permission)

    try:
        path.lstat()
    except FileNotFoundError:
        return
    raise OSError("temporary root still exists after cleanup")


def _bounded_cleanup_text(value: object, limit: int = 180) -> str:
    printable = "".join(
        character if character.isprintable() else " "
        for character in str(value)
    )
    compact = " ".join(printable.split())
    if len(compact) > limit:
        return compact[: limit - 3] + "..."
    return compact


def _cleanup_error(
    failures: list[tuple[str, Path, Exception]],
) -> WorkspaceCleanupError:
    details = []
    for label, path, error in failures:
        reason = f"{type(error).__name__}: {error}"
        details.append(
            f"{label} {_bounded_cleanup_text(path)!r}: "
            f"{_bounded_cleanup_text(reason)!r}"
        )
    message = "temporary workspace cleanup failed: " + "; ".join(details)
    return WorkspaceCleanupError(_bounded_cleanup_text(message, limit=600))


def _cleanup_workspace_roots(
    build_root: Path | None, workspace_root: Path | None
) -> list[tuple[str, Path, Exception]]:
    failures: list[tuple[str, Path, Exception]] = []
    for label, path in (
        ("build root", build_root),
        ("work root", workspace_root),
    ):
        if path is None:
            continue
        try:
            _cleanup_temporary_root(path)
        except Exception as error:
            failures.append((label, path, error))
    return failures


def _warn_without_masking(error: WorkspaceCleanupError) -> None:
    try:
        warnings.warn(str(error), RuntimeWarning, stacklevel=3)
    except RuntimeWarning:
        pass


def _input_directory(case_root: Path) -> Path:
    try:
        resolved_case_root = Path(case_root).resolve(strict=True)
    except (OSError, RuntimeError, TypeError) as error:
        raise OSError("Case directory could not be resolved safely") from error
    if not resolved_case_root.is_dir():
        raise NotADirectoryError("Case path is not a directory")

    try:
        input_root = (resolved_case_root / "input").resolve(strict=True)
    except (OSError, RuntimeError) as error:
        raise OSError("Case input directory could not be resolved safely") from error
    if not input_root.is_relative_to(resolved_case_root):
        raise OSError("Case input directory resolves outside the Case directory")
    if not input_root.is_dir():
        raise NotADirectoryError("Case input path is not a directory")
    return input_root


def _safe_filename(value: object, *, field: str) -> str:
    if not isinstance(value, str) or not value or value in {".", ".."}:
        raise OSError(f"OBS source map {field} must be a non-empty filename")
    if "/" in value or "\\" in value or "\x00" in value:
        raise OSError(f"OBS source map {field} must not contain a path")
    return value


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _materialize_obs_source_names(case_root: Path, input_root: Path) -> None:
    """Restore Windows-safe archived OBS names inside the temporary workspace."""

    map_path = case_root / "evidence" / "source-filename-map.json"
    if not map_path.exists():
        return
    try:
        entries = json.loads(map_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise OSError("OBS source filename map could not be read") from error
    if not isinstance(entries, list):
        raise OSError("OBS source filename map must contain a JSON array")

    for entry in entries:
        if not isinstance(entry, dict):
            raise OSError("OBS source filename map entries must be objects")
        obs_name = _safe_filename(entry.get("obs_name"), field="obs_name")
        packaged_name = _safe_filename(
            entry.get("packaged_name"), field="packaged_name"
        )
        expected_sha256 = entry.get("sha256")
        if not isinstance(expected_sha256, str) or len(expected_sha256) != 64:
            raise OSError("OBS source filename map sha256 must be a 64-character string")

        source = input_root / packaged_name
        if not source.is_file() or source.is_symlink():
            raise OSError(f"archived OBS source is missing or unsafe: {packaged_name}")
        if _sha256(source).lower() != expected_sha256.lower():
            raise OSError(f"archived OBS source checksum mismatch: {packaged_name}")
        if obs_name == packaged_name:
            continue

        destination = input_root / obs_name
        if destination.exists():
            if not destination.is_file() or destination.is_symlink():
                raise OSError(f"restored OBS source path is unsafe: {obs_name}")
            if _sha256(destination).lower() != expected_sha256.lower():
                raise OSError(f"restored OBS source conflicts with archive: {obs_name}")
            continue
        shutil.copy2(source, destination)


@contextmanager
def isolated_workspace(case_root: Path) -> Iterator[Workspace]:
    """Copy Case input into temporary roots that are removed on exit."""

    workspace_root: Path | None = None
    build_root: Path | None = None
    active_error = False
    try:
        workspace_root = Path(
            tempfile.mkdtemp(prefix="build-case-work-")
        )
        source_input = _input_directory(case_root)
        shutil.copytree(
            source_input,
            workspace_root / "input",
            symlinks=True,
        )
        _materialize_obs_source_names(
            Path(case_root).resolve(strict=True), workspace_root / "input"
        )
        build_root = Path(tempfile.mkdtemp(prefix="build-case-root-"))
        os.chmod(build_root, 0o755)
        yield Workspace(root=workspace_root, build_root=build_root)
    except BaseException:
        active_error = True
        raise
    finally:
        failures = _cleanup_workspace_roots(build_root, workspace_root)
        if failures:
            cleanup_error = _cleanup_error(failures)
            if active_error:
                _warn_without_masking(cleanup_error)
            else:
                raise cleanup_error
