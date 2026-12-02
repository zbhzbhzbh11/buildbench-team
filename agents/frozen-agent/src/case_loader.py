from __future__ import annotations

import os
import platform
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path

from .common import AgentError, strict_json, write_json, digest
from .policy_guard import checked_file, checked_source_file, inventory, no_links, read_text

MARKER = "development-workspace.json"


@dataclass
class Workspace:
    root: Path
    repo: Path
    log: Path
    metadata: dict
    baseline: dict
    prefix: str
    development: bool
    patch_policy: dict | None = None
    manifest_sha256: str | None = None

    @classmethod
    def load(cls, root: Path, development: bool = True) -> "Workspace":
        root = no_links(root)
        repo = no_links(root / "work" / "repo")
        if not repo.is_dir():
            raise AgentError("Missing work/repo directory")
        log = checked_file(root / "input", "initial-build.log")
        metadata = {}
        if (root / "input" / "case.json").is_file():
            metadata = strict_json(read_text(root / "input", "case.json")[1])
        if not isinstance(metadata, dict):
            raise AgentError("Case metadata must be an object")
        if development:
            marker = strict_json(read_text(root, MARKER)[1])
            if not isinstance(marker, dict) or marker.get("schema_version") != "dev-workspace.1":
                raise AgentError("Invalid development workspace marker")
            if marker.get("root") != str(root) or marker.get("mode") != "development":
                raise AgentError("Workspace marker does not match this location")
            baseline = marker.get("baseline")
            if not isinstance(baseline, dict) or not baseline:
                raise AgentError("Missing baseline inventory")
            if inventory(repo) != baseline:
                raise AgentError("Workspace differs from baseline; prepare a fresh workspace")
            prefix = ""
        else:
            prefix = "input"
            baseline = inventory(repo, prefix)
            if (root / "input" / "task.json").is_file():
                task = strict_json(read_text(root / "input", "task.json")[1])
                if not isinstance(task, dict):
                    raise AgentError("Task metadata must be an object")
                metadata = {**task, **metadata}
        patch_policy=None
        manifest_sha256=None
        manifest=repo/'manifest.json'
        if not development and (manifest.exists() or manifest.is_symlink()):
            from .patch_policy import validate_policy
            raw,text=read_text(repo,'manifest.json')
            manifest_sha256=digest(raw)
            data=strict_json(text)
            if not isinstance(data,dict):raise AgentError('Invalid workspace manifest')
            patch_policy=validate_policy(data.get('patch_policy'))
            metadata={**metadata,'build':data.get('build',{}),'package_type':data.get('package_type'),
                      'patch_policy':patch_policy,'workspace_layout':'starter_kit_task'}
        return cls(root, repo, log, metadata, baseline, prefix, development,patch_policy,manifest_sha256)

    def output_run(self) -> Path:
        output = no_links(self.root / "output")
        output.mkdir(exist_ok=True)
        run = output / ("run-" + uuid.uuid4().hex[:12])
        run.mkdir(mode=0o700)
        return run


def prepare(source: Path, log: Path, root: Path, metadata: Path | None = None) -> Workspace:
    source, log, root = no_links(source), no_links(log), no_links(root)
    if root.exists() or root.is_relative_to(source) or source.is_relative_to(root):
        raise AgentError("Use a new workspace outside the source tree")
    if not source.is_dir() or not log.is_file() or log.stat().st_nlink != 1:
        raise AgentError("Source directory and ordinary failure log are required")
    if log.stat().st_size > 256 * 1024 * 1024:
        raise AgentError("Initial log exceeds 256 MiB MVP limit")
    original = inventory(source)
    if not original:
        raise AgentError("Source tree is empty")
    meta = {}
    if metadata:
        metadata = no_links(metadata)
        meta = strict_json(read_text(metadata.parent, metadata.name)[1])
        if not isinstance(meta, dict):
            raise AgentError("Case metadata must be an object")
    root.mkdir(parents=True, exist_ok=False)
    (root / "input").mkdir()
    repo = root / "work" / "repo"
    repo.mkdir(parents=True)
    (root / "output").mkdir()
    for relative, info in original.items():
        if 'link' in info:
            continue
        target = repo / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(checked_source_file(source, relative), target)
    for relative, info in original.items():
        if 'link' in info:
            target = repo / relative
            no_links(target.parent).mkdir(parents=True, exist_ok=True)
            no_links(target).symlink_to(info['link'])
    shutil.copyfile(log, root / "input" / "initial-build.log")
    write_json(root / "input" / "case.json", meta)
    copied = inventory(repo)
    if inventory(source) != original or copied != original:
        raise AgentError("Source changed during preparation; discard incomplete workspace")
    write_json(root / MARKER, {"schema_version": "dev-workspace.1", "mode": "development",
                              "root": str(root), "source": str(source), "baseline": copied,
                              "execution_arch": platform.machine()})
    return Workspace.load(root)
