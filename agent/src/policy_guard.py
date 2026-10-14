from __future__ import annotations

import os
import re
import stat
import ast
from collections import Counter
from pathlib import Path, PurePosixPath

from .common import AgentError, digest

MAX_FILE_BYTES = 1024 * 1024
MAX_TREE_BYTES = 64 * 1024 * 1024
MAX_FILES = 20000
FORBIDDEN = {".git", ".env", ".ssh", "__pycache__", "node_modules", ".venv"}


def no_links(path: Path) -> Path:
    path = path.absolute()
    for part in [*reversed(path.parents), path]:
        try:
            info = part.lstat()
        except FileNotFoundError:
            continue
        if (stat.S_ISLNK(info.st_mode) or
                getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)):
            raise AgentError("Symbolic links and reparse points are not allowed")
    return path.resolve()


def relative_path(value: str) -> PurePosixPath:
    if not isinstance(value, str) or not value or len(value) > 512:
        raise AgentError("Invalid relative path")
    p = PurePosixPath(value)
    if (p.is_absolute() or value != p.as_posix() or "\\" in value or ":" in value
            or any(ord(c) < 32 for c in value) or any(x in {".", "..", ""} for x in p.parts)):
        raise AgentError("Path escapes or is not canonical")
    if any(x.lower() in FORBIDDEN or x.lower().startswith(".env") for x in p.parts):
        raise AgentError("Protected path")
    if any(x.endswith((".", " ")) or re.fullmatch(r"(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?", x, re.I)
           for x in p.parts):
        raise AgentError("Non-portable or aliased path")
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


def _link_identity(info):
    # readlink may update atime. Keep mutation/identity fields, not access time.
    return tuple(getattr(info, name, None) for name in (
        'st_dev', 'st_ino', 'st_mode', 'st_nlink', 'st_uid', 'st_gid', 'st_size',
        'st_mtime_ns', 'st_ctime_ns', 'st_file_attributes', 'st_reparse_tag'))


def source_alias(root: Path, relative: str, prefix: str = "") -> Path | None:
    """Resolve source aliases for inspection only; never authorize file access."""
    root = no_links(root)
    parts = list(relative_path(relative).parts)
    boundary = list(relative_path(prefix).parts) if prefix else []
    if parts[:len(boundary)] != boundary:
        raise AgentError("Source alias escapes permitted source directory")
    no_links(root.joinpath(*boundary))
    resolved, pending, seen = boundary[:], parts[len(boundary):], set()
    while pending:
        part = pending.pop(0)
        if part == '.':
            continue
        if part == '..':
            if len(resolved) <= len(boundary):
                raise AgentError("Source alias escapes permitted source directory")
            resolved.pop()
            continue
        relative_path('/'.join([*resolved, part]))
        path = root.joinpath(*resolved, part)
        no_links(path.parent)
        try:
            info = path.lstat()
        except FileNotFoundError:
            resolved.append(part)
            continue
        if getattr(info, 'st_file_attributes', 0) & 0x400:
            raise AgentError("Source reparse points are not allowed")
        if stat.S_ISLNK(info.st_mode):
            if path in seen or len(seen) >= 40:
                raise AgentError("Source alias cycle or excessive indirection")
            seen.add(path)
            target = os.readlink(path)
            if (not target or len(target) > 4096 or PurePosixPath(target).is_absolute()
                    or '\\' in target or ':' in target or any(ord(c) < 32 for c in target)):
                raise AgentError("Source aliases must have safe relative targets")
            if _link_identity(path.lstat()) != _link_identity(info) or os.readlink(path) != target:
                raise AgentError("Source alias changed during inspection")
            pending[:0] = PurePosixPath(target).parts
        elif stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode):
            resolved.append(part)
        else:
            raise AgentError("Only ordinary source entries are allowed")
    target = no_links(root.joinpath(*resolved))
    if not target.is_relative_to(root.joinpath(*boundary)):
        raise AgentError("Source alias escapes permitted source directory")
    return target if seen else None


def source_link(root: Path, relative: str, prefix: str = "") -> dict:
    """Capture a validated link's text, without hashing its target contents."""
    path = root.joinpath(*relative_path(relative).parts)
    no_links(path.parent)
    info = path.lstat()
    if not stat.S_ISLNK(info.st_mode):
        raise AgentError("Source link changed during inspection")
    target = os.readlink(path)
    if (source_alias(root, relative, prefix) is None
            or _link_identity(path.lstat()) != _link_identity(info) or os.readlink(path) != target):
        raise AgentError("Source link changed during inspection")
    return {'link': target}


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
        no_links(Path(directory))
        for name in dirs:
            path = Path(directory) / name
            if path.is_symlink():
                rel = path.relative_to(root).as_posix()
                result[rel] = source_link(root, rel, prefix)
            else:
                no_links(path)
        dirs[:] = sorted(d for d in dirs if not (Path(directory) / d).is_symlink()
                         and d.lower() not in FORBIDDEN and not d.lower().startswith(".env"))
        for name in sorted(files):
            rel = (Path(directory) / name).relative_to(root).as_posix()
            relative_path(rel)
            if len(result) >= MAX_FILES:
                raise AgentError("Repository exceeds MVP inventory limit")
            if (Path(directory) / name).is_symlink():
                result[rel] = source_link(root, rel, prefix)
                continue
            path = checked_file(root, rel)
            size = path.stat().st_size
            total += size
            if total > MAX_TREE_BYTES or size > MAX_TREE_BYTES or len(result) >= MAX_FILES:
                raise AgentError("Repository exceeds MVP inventory limit")
            result[rel] = {"sha256": digest(path.read_bytes()), "mode": stat.S_IMODE(path.stat().st_mode)}
        if len(result) > MAX_FILES:
            raise AgentError("Repository exceeds MVP inventory limit")
    return result


def editable(relative: str, prefix: str) -> None:
    p = relative_path(relative)
    if prefix and not relative.startswith(prefix + "/"):
        raise AgentError("Edit is outside the adapter's allowed prefix")
    if p.name.lower() in {"manifest.json", "task.json", "case.json", "agent-result.json", "build-result.json",
                          "development-workspace.json"}:
        raise AgentError("Metadata is read-only")
    if p.suffix.lower() in {".log", ".zip", ".gz", ".xz", ".bz2", ".tar", ".patch", ".diff"}:
        raise AgentError("Logs, archives and patch containers are read-only in this MVP")


def reject_bypass(old: str, new: str) -> None:
    reject_noop_overrides(old, new)
    patterns = (r"\|\|\s*(?:true|:)", r"\b(?:nocheck|skip_tests|skiptests|disable-tests)\b",
                r"\b(?:exit\s+0|set\s+\+e)\b", r"\b(?:NDEBUG|pytest\.(?:skip|xfail)|unittest\.skip)\b",
                r"\bpytest\.mark\.(?:skip|skipif|xfail)\b", r"\b(?:skipTest|expectedFailure)\b",
                r"\b(?:BUILD_TESTING|BUILD_TESTS|ENABLE_TESTS)\s*(?:=|:)\s*(?:OFF|FALSE|0)\b")
    if any(len(re.findall(p, new, re.I)) > len(re.findall(p, old, re.I)) for p in patterns):
        raise AgentError("Potential build/test bypass rejected")


def reject_noop_overrides(old: str, new: str) -> None:
    pattern = re.compile(r'^(override_dh_auto_(test|build|configure)(?:-(?:arch|indep))?)[^:\n]*:[ \t]*([^\n]*)\n((?:[ \t].*(?:\n|$)|\n)*)', re.M)
    previous = {(m.group(1), m.group(3), m.group(4)) for m in pattern.finditer(old)}
    test_command = re.compile(r'(?:[A-Za-z_]\w*=\S+\s+)*(?:dh_auto_test\b|pytest\b|py\.test\b|nosetests\w*\b|ctest\b|prove\b|python\d*(?:\.\d+)?\s+-m\s+(?:pytest|unittest)\b|(?:make|\$\(MAKE\))\s+.*\b(?:check|tests?)\b)')
    build_command = re.compile(r'(?:[A-Za-z_]\w*=\S+\s+)*(?:dh_auto_(?:build|configure)\b|make\b|\$\(MAKE\)|ninja\b|cmake\b|meson\b|cargo\b|python\d*(?:\.\d+)?\s+setup\.py\s+(?:build|configure)\b)')
    for match in pattern.finditer(new):
        if (match.group(1), match.group(3), match.group(4)) in previous:
            continue
        lines = [match.group(3).lstrip(';'), *match.group(4).splitlines()]
        commands = [line.split('#', 1)[0].strip().lstrip('@+').strip() for line in lines]
        allowed = test_command if match.group(2) == 'test' else build_command
        inactive = re.compile(r"(?:^|[\s'\"])(?:--(?:collect-only|co|show-only|help|version|dry-run|no-act)(?:=\S+)?|-(?:N|h|V))(?=$|[\s'\"])")
        if not any(command and not command.startswith('-') and allowed.match(command) and not inactive.search(command) for command in commands):
            raise AgentError('Build/test override must retain an actual supported build/test command')


def test_source(relative: str) -> bool:
    parts = [part.lower() for part in relative_path(relative).parts]
    return any(part.startswith("test") or part in {"testing", "spec", "specs"} or
               part.endswith(("_test.py", "_test.c", "_test.cpp", ".test.js", ".spec.js")) for part in parts)


def reject_test_weakening(relative: str, old: str, new: str) -> None:
    """Allow compatibility changes while retaining test discovery and checks.

    This is a conservative static guard, not a proof that arbitrary source code
    preserves semantics. Python assertions, their control-flow context and test
    parametrization are retained exactly; imports and setup can still change.
    """
    reject_bypass(old, new)
    if not test_source(relative):
        return
    disable_patterns = (r"\b__test__\s*=\s*(?:False|0)\b", r"^\s*#\s*if\s+0\b",
                        r"\bif\s*\(\s*(?:0|false)\s*\)", r"^\s*#\s*(?:undef|define)\s+(?:assert|ASSERT_\w+|EXPECT_\w+)\b")
    if any(len(re.findall(pattern, new, re.M)) > len(re.findall(pattern, old, re.M)) for pattern in disable_patterns):
        raise AgentError("Test discovery or assertion execution would be disabled")
    if relative.endswith(".py"):
        def contract(text):
            tree = ast.parse(text, filename=relative)
            assertions, tests, transfers = Counter(), Counter(), Counter()
            def visit(node, context=()):
                nested = context
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    nested += ((type(node).__name__, node.name),)
                    if node.name.startswith("test") or (isinstance(node, ast.ClassDef) and node.name.startswith("Test")):
                        tests[(nested, tuple(ast.dump(d, include_attributes=False) for d in node.decorator_list))] += 1
                elif isinstance(node, (ast.If, ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith, ast.Try)):
                    fields = [ast.dump(getattr(node, attr), include_attributes=False) for attr in ("test", "iter")
                              if hasattr(node, attr)]
                    nested += ((type(node).__name__, tuple(fields)),)
                if isinstance(node, ast.Assert) or (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                                                  and node.func.attr.startswith("assert")):
                    assertions[(context, ast.dump(node, include_attributes=False))] += 1
                if isinstance(node, (ast.Return, ast.Raise, ast.Break, ast.Continue)):
                    transfers[(context, ast.dump(node, include_attributes=False))] += 1
                for field, value in ast.iter_fields(node):
                    children = value if isinstance(value, list) else [value]
                    for child in children:
                        if isinstance(child, ast.AST):
                            branch = nested + (("branch", field),) if field in {"body", "orelse", "finalbody", "handlers"} and nested != context else nested
                            visit(child, branch)
            visit(tree)
            return assertions, tests, transfers
        try:
            before, after = contract(old), contract(new)
        except (SyntaxError, ValueError) as exc:
            raise AgentError("Test source must remain valid Python") from exc
        if before[0] - after[0] or before[1] - after[1] or after[2] - before[2]:
            raise AgentError("Test assertions or coverage would be weakened")
    else:
        # Retain recognizable assertion/check and discovery lines in other text
        # test ecosystems. Unsupported semantic changes fail conservatively.
        checks = r"\b(?:assert\w*|EXPECT_\w+|ASSERT_\w+|CHECK\w*|test_\w+|TEST\w*)\b"
        before = Counter(line.strip() for line in old.splitlines() if re.search(checks, line))
        after = Counter(line.strip() for line in new.splitlines() if re.search(checks, line))
        if before - after:
            raise AgentError("Test assertions or coverage would be weakened")
        # Existing transfers retain their order relative to the checks. This
        # catches a main() early-return that keeps assertion text unreachable.
        control = re.compile(checks + r"|\b(?:return|break|continue|throw)\b|^\s*#\s*(?:if|ifdef|ifndef|else|elif|endif)\b")
        before_flow = [line.strip() for line in old.splitlines() if control.search(line)]
        after_flow = [line.strip() for line in new.splitlines() if control.search(line)]
        if before_flow != after_flow:
            raise AgentError("Test assertion control flow would change")
