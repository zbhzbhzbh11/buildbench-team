"""Structured, auditable results for local RPM builds."""

from __future__ import annotations

import hashlib
from pathlib import Path


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def initial_result(output_dir: Path, *, source_sha256: str | None, platform: str | None,
                   image_id: str | None, profile: str) -> dict:
    return {
        "status": "environment_error",
        "exit_code": None,
        "log_path": str(output_dir / "build.log"),
        "log_sha256": None,
        "source_sha256": source_sha256,
        "image_id": image_id,
        "platform": platform,
        "artifacts": [],
        "artifacts_checked": False,
        "validation_profile": profile,
        "reason": "",
    }


def checked_artifacts(output_dir: Path, target_arch: str) -> tuple[list[dict], str | None]:
    manifest = output_dir / "artifacts.tsv"
    artifacts_dir = output_dir / "artifacts"
    if not manifest.is_file():
        return [], "RPM artifact manifest was not produced"
    artifacts: list[dict] = []
    for line in manifest.read_text(encoding="utf-8").splitlines():
        fields = line.split("\t")
        if len(fields) != 4:
            return [], "Malformed RPM artifact manifest"
        relative, name, arch, source_tag = fields
        candidate = Path(relative)
        if candidate.is_absolute() or ".." in candidate.parts or not relative.endswith(".rpm"):
            return [], "Unsafe RPM artifact path"
        path = artifacts_dir / candidate
        if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(artifacts_dir.resolve()):
            return [], f"RPM artifact is missing or unsafe: {relative}"
        if path.stat().st_size == 0:
            return [], f"RPM artifact is empty: {relative}"
        if source_tag not in {"1", "0", "(none)"}:
            return [], f"Unexpected SOURCEPACKAGE tag: {source_tag}"
        is_source = source_tag == "1"
        if is_source and candidate.parts[0] != "SRPMS":
            return [], f"Source RPM outside SRPMS: {relative}"
        if not is_source and candidate.parts[0] != "RPMS":
            return [], f"Binary RPM outside RPMS: {relative}"
        if not is_source and arch not in {target_arch, "noarch"}:
            return [], f"Unexpected RPM architecture {arch}: {relative}"
        artifacts.append({"path": str(path), "name": name, "arch": arch,
                          "source_package": is_source, "sha256": file_sha256(path)})
    if not any(item["source_package"] for item in artifacts):
        return artifacts, "No source RPM was produced"
    if not any(not item["source_package"] for item in artifacts):
        return artifacts, "No target-architecture or noarch RPM was produced"
    return artifacts, None
