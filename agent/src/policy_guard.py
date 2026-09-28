from __future__ import annotations

import os
import re
import stat
from pathlib import Path, PurePosixPath

from .common import AgentError, digest

MAX_FILE_BYTES = 1024 * 1024
MAX_TREE_BYTES = 64 * 1024 * 1024
MAX_FILES = 20000
FORBIDDEN = {".git", ".env", ".ssh", "__pycache__", "node_modules", ".venv"}


def no_links(path: Path) -> Path:
    path = path.absolute()
    for part in [*reversed(path.parents), path]:
        if part.is_symlink():
            raise AgentError("Symbolic links are not allowed")
    return path.resolve()


def relative_path(value: str) -> PurePosixPath:
    if not isinstance(value, str) or not value or len(value) > 512:
        raise AgentError("Invalid relative path")
    p = PurePosixPath(value)
    if (p.is_absolute() or value != p.as_posix() or "\\" in value or ":" in value
            or any(ord(c) < 32 for c in value) or any(x in {".", "..", ""} for x in p.parts)):
        raise AgentError("Path escapes or is not canonical")
    if any(x in FORBIDDEN or x.startswith(".env") for x in p.parts):
        raise AgentError("Protected path")
    return p


def checked_file(root: Path, relative: str) -> Path:
    p = relative_path(relative)
    target = no_links(root.joinpath(*p.parts))
    if not target.is_relative_to(root.resolve()):
        raise AgentError("Path escapes workspace")
    info = target.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise AgentError("Only ordinary non-linked files are allowed")
    return target


def read_text(root: Path, relative: str) -> tuple[bytes, str]:
    path = checked_file(root, relative)
    if path.stat().st_size > MAX_FILE_BYTES:
        raise AgentError("File exceeds 1 MiB text limit")
    data = path.read_bytes()
    if len(data) > MAX_FILE_BYTES or b"\0" in data:
        raise AgentError("Unsupported binary or oversized file")
    try:
        return data, data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise AgentError("Only UTF-8 source edits are supported") from exc


def inventory(root: Path, prefix: str = "") -> dict[str, dict]:
    root = no_links(root)
    scan_root = no_links(root / prefix) if prefix else root
    if prefix:
        relative_path(prefix)
    if not scan_root.is_relative_to(root) or not scan_root.is_dir():
        raise AgentError("Missing permitted source directory")
    result = {}
    total = 0
    for directory, dirs, files in os.walk(scan_root, followlinks=False):
        for name in dirs:
            if (Path(directory) / name).is_symlink():
                raise AgentError("Repository contains a linked directory")
        dirs[:] = sorted(d for d in dirs if d not in FORBIDDEN)
        for name in sorted(files):
            rel = (Path(directory) / name).relative_to(root).as_posix()
            relative_path(rel)
            path = checked_file(root, rel)
            size = path.stat().st_size
            total += size
            if total > MAX_TREE_BYTES or size > MAX_TREE_BYTES or len(result) >= MAX_FILES:
                raise AgentError("Repository exceeds MVP inventory limit")
            result[rel] = {"sha256": digest(path.read_bytes()), "mode": stat.S_IMODE(path.stat().st_mode)}
    return result


def classify_path(relative: str, prefix: str = '') -> dict:
    p = relative_path(relative)
    if prefix and not relative.startswith(prefix + "/"):
        return {'editable': False, 'category': 'outside_prefix', 'reason': "Edit is outside the adapter's allowed prefix"}
    lower = [x.lower() for x in p.parts]
    if any(x.startswith("test") or x in {"tests", "testing", "spec", "specs"} or x.endswith("_test.py") for x in lower):
        return {'editable': False, 'category': 'test', 'reason': "Test files are read-only in this MVP"}
    if p.name in {"manifest.json", "task.json", "case.json", "agent-result.json", "build-result.json"}:
        return {'editable': False, 'category': 'platform_metadata', 'reason': "Metadata is read-only"}
    if p.suffix.lower() in {".log", ".zip", ".gz", ".xz", ".bz2", ".tar", ".patch", ".diff"}:
        return {'editable': False, 'category': 'container', 'reason': "Logs, archives and patch containers are read-only in this MVP"}
    if p.suffix.lower() in {'.o', '.so', '.deb', '.ddeb', '.pyc'}:
        return {'editable': False, 'category': 'artifact', 'reason': 'Generated artifacts are read-only'}
    category = 'package_build_file' if 'debian' in p.parts or p.suffix == '.spec' or p.name in {'Makefile', 'CMakeLists.txt'} else 'source'
    return {'editable': True, 'category': category, 'reason': 'File type permitted; content safety and current evidence still required'}


def editable(relative: str, prefix: str) -> None:
    result = classify_path(relative, prefix)
    if not result['editable']:
        raise AgentError(result['reason'])


def describe_edit_contract() -> str:
    examples = ['case.json', 'manifest.json', 'tests/test_example.py', 'debian/rules',
                'debian/control', 'debian/example.symbols.amd64', 'example.c', 'fix.patch']
    return ('Host file-type contract (all paths still must be inside allowed_prefix):\n' +
            '\n'.join(f"{p}: {'type-permitted' if classify_path(p)['editable'] else 'read-only'} ({classify_path(p)['category']})" for p in examples) +
            '\nType-permitted does NOT authorize arbitrary edits. Preserve functionality, ABI and checks. '
            'Never blindly delete missing ABI symbols or reduce symbol-check strictness. '
            'file_sha256 is SHA-256 of the ENTIRE CURRENT file; content_sha256 hashes the evidence record only. '
            'Use file_sha256 with an observed unique old_text for a local replacement; no whole-file read or replacement is required.')


def reject_bypass(old: str, new: str) -> None:
    patterns = (r"\|\|\s*(?:true|:)", r"\b(?:nocheck|skip_tests|skiptests|disable-tests)\b",
                r"\b(?:exit\s+0|set\s+\+e)\b", r"\b(?:NDEBUG|pytest\.skip|unittest\.skip)\b")
    if any(len(re.findall(p, new, re.I)) > len(re.findall(p, old, re.I)) for p in patterns):
        raise AgentError("Potential build/test bypass rejected")
