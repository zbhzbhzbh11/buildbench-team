"""Strict parsing, policy validation, and application of repair patches."""

from __future__ import annotations

import fnmatch
import re
import stat
import subprocess
import unicodedata
from pathlib import Path, PurePosixPath

from build_case.manifest import PatchPolicy


class PatchError(ValueError):
    """Raised when a repair patch is invalid, unsafe, or cannot be applied."""


_WINDOWS_DRIVE_PREFIX = re.compile(r"^[A-Za-z]:")
_HUNK_HEADER = re.compile(
    r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(?: .*)?$"
)
_BINARY_FILE_MARKER = re.compile(r"^(?:Binary files|Files) .+ differ$")
_INDEX_METADATA = re.compile(
    r"^index [0-9A-Fa-f]+\.\.[0-9A-Fa-f]+(?: 100[0-7]{3})?$"
)
_MODE_METADATA = re.compile(
    r"^(?:new file mode|deleted file mode|old mode|new mode) 100[0-7]{3}$"
)
_SIMILARITY_METADATA = re.compile(
    r"^(?:similarity|dissimilarity) index (?:100|[1-9]?\d)%$"
)


def _normalize_path(raw_path: str) -> str:
    if not isinstance(raw_path, str) or not raw_path:
        raise PatchError("patch contains an empty path")
    if any(
        character.isspace()
        or unicodedata.category(character).startswith("C")
        for character in raw_path
    ):
        raise PatchError("patch contains an ambiguous or control path")
    if "\\" in raw_path:
        raise PatchError("patch paths must use POSIX separators")
    if '"' in raw_path or "'" in raw_path:
        raise PatchError("quoted patch paths are not supported")

    if _WINDOWS_DRIVE_PREFIX.match(raw_path):
        raise PatchError("Windows drive paths are not permitted in patches")
    if raw_path.startswith("/"):
        raise PatchError("absolute paths are not permitted in patches")

    components = raw_path.split("/")
    if any(component in ("", ".", "..") for component in components):
        raise PatchError("patch contains an unsafe relative path")
    normalized = PurePosixPath(raw_path).as_posix()
    if normalized != raw_path or normalized == ".":
        raise PatchError("patch path cannot be normalized safely")
    return normalized


def _header_value(line: str, prefix: str) -> str:
    if not line.startswith(prefix):
        raise PatchError("patch contains a malformed path header")
    return line[len(prefix) :]


def _side_header_path(
    raw_path: str, *, synthetic_prefix: str, allow_dev_null: bool
) -> str | None:
    if raw_path == "/dev/null":
        if allow_dev_null:
            return None
        raise PatchError("diff header may not use /dev/null")
    if not raw_path.startswith(synthetic_prefix):
        raise PatchError("patch path has the wrong synthetic side prefix")
    return _normalize_path(raw_path[len(synthetic_prefix) :])


def _file_header_path(
    line: str, *, header_prefix: str, synthetic_prefix: str
) -> str | None:
    return _side_header_path(
        _header_value(line, header_prefix),
        synthetic_prefix=synthetic_prefix,
        allow_dev_null=True,
    )


def _rename_header_path(line: str, prefix: str) -> str:
    return _normalize_path(_header_value(line, prefix))


def _is_valid_metadata(line: str) -> bool:
    return any(
        pattern.fullmatch(line)
        for pattern in (
            _INDEX_METADATA,
            _MODE_METADATA,
            _SIMILARITY_METADATA,
        )
    )


def _parse_diff_header(line: str) -> tuple[str | None, str | None]:
    fields = line.split(" ")
    if len(fields) != 4 or fields[:2] != ["diff", "--git"]:
        raise PatchError("patch contains a malformed diff header")
    old_path = _side_header_path(
        fields[2], synthetic_prefix="a/", allow_dev_null=False
    )
    new_path = _side_header_path(
        fields[3], synthetic_prefix="b/", allow_dev_null=False
    )
    return old_path, new_path


def _coherent_path(
    header_path: str | None,
    diff_path: str | None,
    *,
    other_diff_path: str | None,
) -> bool:
    if header_path is not None:
        return header_path == diff_path
    return diff_path is None or (
        other_diff_path is not None and diff_path == other_diff_path
    )


def _parse_section(lines: list[str]) -> tuple[str, ...]:
    diff_old, diff_new = _parse_diff_header(lines[0])
    file_old: str | None = None
    file_new: str | None = None
    rename_old: str | None = None
    rename_new: str | None = None
    file_old_seen = False
    file_new_seen = False
    rename_old_seen = False
    rename_new_seen = False
    file_old_index = -1
    file_new_index = -1
    has_hunk = False
    has_change_line = False
    in_hunk = False
    remaining_old_lines = 0
    remaining_new_lines = 0
    previous_was_hunk_line = False

    for index, line in enumerate(lines[1:], start=1):
        if line.startswith("@@"):
            hunk_header = _HUNK_HEADER.fullmatch(line)
            if hunk_header is None:
                raise PatchError("patch contains a malformed hunk header")
            if in_hunk and (remaining_old_lines or remaining_new_lines):
                raise PatchError("patch hunk line counts do not agree")
            has_hunk = True
            in_hunk = True
            remaining_old_lines = int(hunk_header.group(2) or 1)
            remaining_new_lines = int(hunk_header.group(4) or 1)
            previous_was_hunk_line = False
            continue

        if in_hunk:
            if line == r"\ No newline at end of file":
                if not previous_was_hunk_line:
                    raise PatchError("patch contains a malformed hunk marker")
                previous_was_hunk_line = False
                continue
            if not line or line[0] not in (" ", "+", "-"):
                raise PatchError("patch contains a malformed hunk")
            if line[0] == " ":
                remaining_old_lines -= 1
                remaining_new_lines -= 1
            elif line[0] == "+":
                remaining_new_lines -= 1
                has_change_line = True
            else:
                remaining_old_lines -= 1
                has_change_line = True
            if remaining_old_lines < 0 or remaining_new_lines < 0:
                raise PatchError("patch hunk line counts do not agree")
            previous_was_hunk_line = True
            continue

        if line.startswith("--- "):
            if file_old_seen:
                raise PatchError("patch contains duplicate file headers")
            file_old = _file_header_path(
                line, header_prefix="--- ", synthetic_prefix="a/"
            )
            file_old_seen = True
            file_old_index = index
        elif line.startswith("+++ "):
            if file_new_seen:
                raise PatchError("patch contains duplicate file headers")
            file_new = _file_header_path(
                line, header_prefix="+++ ", synthetic_prefix="b/"
            )
            file_new_seen = True
            file_new_index = index
        elif line.startswith("rename from "):
            if rename_old_seen:
                raise PatchError("patch contains duplicate rename headers")
            rename_old = _rename_header_path(line, "rename from ")
            rename_old_seen = True
        elif line.startswith("rename to "):
            if rename_new_seen:
                raise PatchError("patch contains duplicate rename headers")
            rename_new = _rename_header_path(line, "rename to ")
            rename_new_seen = True
        elif _is_valid_metadata(line):
            continue
        else:
            raise PatchError("patch contains malformed extended headers")

    if in_hunk and (remaining_old_lines or remaining_new_lines):
        raise PatchError("patch hunk line counts do not agree")
    if file_old_seen != file_new_seen:
        raise PatchError("patch contains an incomplete file-header pair")
    if file_old_seen and file_new_index != file_old_index + 1:
        raise PatchError("patch contains an ambiguous file-header pair")
    if file_old_seen and file_old is None and file_new is None:
        raise PatchError("patch file headers have no affected path")
    if rename_old_seen != rename_new_seen:
        raise PatchError("patch contains an incomplete rename-header pair")
    if has_hunk and (not file_old_seen or not has_change_line):
        raise PatchError("patch contains a malformed or no-change diff")
    if not has_hunk and not rename_old_seen:
        raise PatchError("patch contains no textual change")

    if file_old_seen:
        if not _coherent_path(
            file_old, diff_old, other_diff_path=diff_new
        ) or not _coherent_path(
            file_new, diff_new, other_diff_path=diff_old
        ):
            raise PatchError("patch path headers do not agree")
    if rename_old_seen:
        if (
            rename_old is None
            or rename_new is None
            or rename_old != diff_old
            or rename_new != diff_new
            or rename_old == rename_new
        ):
            raise PatchError("patch rename headers do not agree")

    paths: list[str] = []
    for path in (diff_old, diff_new, file_old, file_new, rename_old, rename_new):
        if path is not None and path not in paths:
            paths.append(path)
    if not paths:
        raise PatchError("patch diff has no affected path")
    return tuple(paths)


def extract_patch_paths(patch_text: str) -> tuple[str, ...]:
    """Return ordered, unique affected paths from a strict unified diff."""

    if not isinstance(patch_text, str) or not patch_text.strip():
        raise PatchError("patch must be a nonempty text unified diff")
    if "\x00" in patch_text:
        raise PatchError("patch contains an invalid NUL character")

    lines = patch_text.splitlines()
    if any(
        line == "GIT binary patch" or _BINARY_FILE_MARKER.fullmatch(line)
        for line in lines
    ):
        raise PatchError("binary patches are not supported")
    if not lines or not lines[0].startswith("diff --git "):
        raise PatchError("patch must start with a diff header")

    section_starts = [
        index
        for index, line in enumerate(lines)
        if line.startswith("diff --git ")
    ]
    affected: list[str] = []
    for section_index, start in enumerate(section_starts):
        end = (
            section_starts[section_index + 1]
            if section_index + 1 < len(section_starts)
            else len(lines)
        )
        for path in _parse_section(lines[start:end]):
            if path not in affected:
                affected.append(path)
    if not affected:
        raise PatchError("patch contains no affected paths")
    return tuple(affected)


def validate_patch_paths(paths: tuple[str, ...], policy: PatchPolicy) -> None:
    """Enforce allowed and forbidden glob patterns for every affected path."""

    if not paths:
        raise PatchError("patch contains no affected paths")
    for raw_path in paths:
        path = _normalize_path(raw_path)
        if any(
            fnmatch.fnmatchcase(path, pattern)
            for pattern in policy.forbidden_paths
        ):
            raise PatchError(f"patch path {path!r} is forbidden")
        if not any(
            fnmatch.fnmatchcase(path, pattern)
            for pattern in policy.allowed_paths
        ):
            raise PatchError(f"patch path {path!r} is not allowed")


def _resolved_workspace_root(workspace_root: Path) -> Path:
    try:
        resolved = Path(workspace_root).resolve(strict=True)
    except (OSError, RuntimeError, TypeError) as error:
        raise PatchError("workspace root could not be resolved safely") from error
    if not resolved.is_dir():
        raise PatchError("workspace root must be a directory")
    return resolved


def _ensure_targets_stay_beneath(
    workspace_root: Path, paths: tuple[str, ...]
) -> None:
    for path in paths:
        parts = PurePosixPath(path).parts
        for component_count in range(1, len(parts) + 1):
            candidate = workspace_root.joinpath(*parts[:component_count])
            try:
                candidate.lstat()
            except FileNotFoundError:
                break
            except OSError as error:
                raise PatchError(
                    f"patch path {path!r} could not be inspected safely"
                ) from error
            try:
                resolved = candidate.resolve(strict=True)
            except (OSError, RuntimeError) as error:
                raise PatchError(
                    f"patch path {path!r} contains an unsafe symlink"
                ) from error
            if not resolved.is_relative_to(workspace_root):
                raise PatchError(
                    f"patch path {path!r} resolves outside the workspace"
                )


def _regular_patch_file(patch_file: Path) -> Path:
    path = Path(patch_file)
    try:
        mode = path.lstat().st_mode
    except (OSError, TypeError) as error:
        raise PatchError("patch path must be an existing regular file") from error
    if not stat.S_ISREG(mode):
        raise PatchError("patch path must be an existing regular file")
    try:
        return path.resolve(strict=True)
    except (OSError, RuntimeError) as error:
        raise PatchError("patch file could not be resolved safely") from error


def _safe_process_diagnostic(completed: subprocess.CompletedProcess[str]) -> str:
    source = completed.stderr or completed.stdout or ""
    printable = "".join(
        character if character.isprintable() else " "
        for character in source
    )
    compact = " ".join(printable.split())
    if not compact:
        compact = f"exit status {completed.returncode}"
    if len(compact) > 300:
        compact = compact[:297] + "..."
    return compact


def _run_git(command: list[str], *, cwd: Path) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            command,
            cwd=cwd,
            text=True,
            capture_output=True,
            check=False,
            shell=False,
        )
    except OSError as error:
        raise PatchError("git could not be started") from error


def apply_patch(
    patch_file: Path, workspace_root: Path, policy: PatchPolicy
) -> tuple[str, ...]:
    """Validate and apply a text patch only within the supplied workspace."""

    absolute_patch = _regular_patch_file(patch_file)
    try:
        patch_text = absolute_patch.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise PatchError("patch file must contain valid UTF-8 text") from None
    except OSError as error:
        raise PatchError("patch file could not be read") from error

    paths = extract_patch_paths(patch_text)
    validate_patch_paths(paths, policy)
    workspace = _resolved_workspace_root(workspace_root)
    _ensure_targets_stay_beneath(workspace, paths)

    patch_argument = str(absolute_patch)
    checked = _run_git(
        ["git", "apply", "--check", patch_argument], cwd=workspace
    )
    if checked.returncode != 0:
        raise PatchError(
            "git apply check failed: " + _safe_process_diagnostic(checked)
        )

    applied = _run_git(["git", "apply", patch_argument], cwd=workspace)
    if applied.returncode != 0:
        raise PatchError("git apply failed: " + _safe_process_diagnostic(applied))
    return paths
