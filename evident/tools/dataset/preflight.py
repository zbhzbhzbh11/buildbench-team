"""Conservative preflight checks for EvidenT's local RPM data set.

This does not ask RPM to evaluate a spec and does not claim build readiness.
Unknown macros and absent Source/Patch files require materialization first.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
from pathlib import Path
from urllib.parse import urlsplit


_FIELD = re.compile(r"^\s*(Source|Patch)\d*\s*:\s*(\S+)", re.IGNORECASE)
_MACRO_DEF = re.compile(r"^\s*%(?:global|define)\s+([A-Za-z_][\w]*)\s+(.+)$")
_MACRO = re.compile(r"%\{([^{}]+)\}|%([A-Za-z_][\w]*)")


def _files(package_dir: Path) -> list[Path]:
    if not package_dir.is_dir() or package_dir.is_symlink():
        raise ValueError(f"Not a regular package directory: {package_dir}")
    files: list[Path] = []
    for current, dirs, names in os.walk(package_dir, followlinks=False):
        for name in dirs + names:
            path = Path(current) / name
            if path.is_symlink():
                raise ValueError(f"Symlink is not allowed in package input: {path}")
        for name in names:
            path = Path(current) / name
            if not path.is_file():
                raise ValueError(f"Not a regular input file: {path}")
            files.append(path)
    return sorted(files, key=lambda p: p.relative_to(package_dir).as_posix())


def _tree_sha256(package_dir: Path, files: list[Path]) -> str:
    digest = hashlib.sha256()
    for path in files:
        rel = path.relative_to(package_dir).as_posix().encode("utf-8")
        digest.update(len(rel).to_bytes(8, "big"))
        digest.update(rel)
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
    return digest.hexdigest()


def _spec_macros(text: str) -> dict[str, str]:
    macros: dict[str, str] = {}
    for line in text.splitlines():
        definition = _MACRO_DEF.match(line)
        if definition:
            macros[definition.group(1).lower()] = definition.group(2).strip().split()[0]
            continue
        for key in ("Name", "Version", "URL"):
            if line.lower().startswith(key.lower() + ":"):
                macros[key.lower()] = line.split(":", 1)[1].strip().split()[0]
    return macros


def _expand(value: str, macros: dict[str, str]) -> str:
    for _ in range(8):
        updated = _MACRO.sub(
            lambda m: macros.get((m.group(1) or m.group(2)).lower(), m.group(0)),
            value,
        )
        if updated == value:
            return value
        value = updated
    return value


def _declared_filename(value: str) -> str:
    parsed = urlsplit(value)
    if parsed.scheme and parsed.fragment.startswith("/"):
        return Path(parsed.fragment).name
    if parsed.scheme:
        return Path(parsed.path).name
    return Path(value).name


def inspect_package(package_dir: Path) -> dict:
    package_dir = Path(package_dir)
    result = {
        "name": package_dir.name,
        "status": "invalid_input",
        "spec_path": None,
        "source_files": [],
        "reason": "",
        "input_sha256": None,
    }
    try:
        files = _files(package_dir)
        result["input_sha256"] = _tree_sha256(package_dir, files)
    except (OSError, ValueError) as exc:
        result["reason"] = str(exc)
        return result

    specs = sorted(path for path in files if path.parent == package_dir and path.suffix == ".spec")
    if not specs:
        result.update(status="missing_spec", reason="No top-level .spec file")
        return result
    if len(specs) > 1:
        result["reason"] = "Multiple top-level .spec files require an explicit selection"
        return result

    spec = specs[0]
    result["spec_path"] = spec.name
    try:
        text = spec.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        result["reason"] = f"Cannot read spec: {exc}"
        return result

    macros = _spec_macros(text)
    missing: list[str] = []
    unresolved: list[str] = []
    declared: list[str] = []
    for line in text.splitlines():
        match = _FIELD.match(line)
        if not match:
            continue
        expanded = _expand(match.group(2), macros)
        if _MACRO.search(expanded):
            unresolved.append(expanded)
            continue
        filename = _declared_filename(expanded)
        if not filename or filename in {".", ".."} or "/" in filename or "\\" in filename:
            unresolved.append(expanded)
            continue
        declared.append(filename)
        if not (package_dir / filename).is_file():
            missing.append(filename)
    result["source_files"] = sorted(set(declared))
    problems = []
    if missing:
        problems.append("Missing Source/Patch: " + ", ".join(sorted(set(missing))))
    if unresolved:
        problems.append("Unresolved Source/Patch macro or path: " + ", ".join(unresolved))
    if problems:
        hint = " (_service or _link present)" if (package_dir / "_service").exists() or (package_dir / "_link").exists() else ""
        result.update(status="needs_materialization", reason="; ".join(problems) + hint)
    else:
        result.update(status="ready", reason="Declared Source/Patch files are present; build not checked")
    return result


def inspect_dataset(root: Path) -> list[dict]:
    root = Path(root)
    if not root.is_dir():
        raise FileNotFoundError(f"Dataset root not found: {root}")
    return [inspect_package(package) for package in sorted(root.iterdir()) if package.is_dir()]


def snapshot_package(package_dir: Path, run_dir: Path) -> Path:
    package_dir = Path(package_dir).resolve(strict=True)
    run_dir = Path(run_dir).resolve()
    if run_dir == package_dir or run_dir.is_relative_to(package_dir):
        raise ValueError("Run directory must be outside the source package")
    _files(package_dir)
    destination = run_dir / "origin"
    if destination.exists():
        raise FileExistsError(f"Snapshot already exists: {destination}")
    run_dir.mkdir(parents=True, exist_ok=True)
    shutil.copytree(package_dir, destination)
    return destination
