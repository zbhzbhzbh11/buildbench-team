"""Persistent original source and deterministic replay of committed transactions.

The tree digest binds relative paths, exact bytes and ordinary file modes. It is
an audit identity, not evidence of a successful target build.
"""
from __future__ import annotations

import difflib
import json
import stat
from pathlib import Path

from .common import AgentError, atomic_write, digest, strict_json, write_json
from .policy_guard import (checked_file, checked_source_file, inventory, no_links,
                           relative_path, source_relative_path, protected_path, source_link)


def tree_sha256(entries: dict) -> str:
    return digest(json.dumps(entries, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))


def checked_target(root: Path, relative: str) -> Path:
    """Resolve a possibly absent destination without following any link."""
    p = relative_path(relative)
    target = no_links(root.joinpath(*p.parts))
    if not target.is_relative_to(no_links(root)):
        raise AgentError("Destination escapes source directory")
    if target.exists():
        return checked_file(root, relative)
    return target


def _snapshot_target(root: Path, relative: str) -> Path:
    """Replay original opaque bytes; never authorize model access or an edit."""
    source_relative_path(relative)
    target = no_links(root / relative)
    if not target.is_relative_to(no_links(root)):
        raise AgentError('Snapshot destination escapes workspace')
    return checked_source_file(root, relative) if target.exists() else target


def load_json(path: Path) -> dict:
    result = strict_json(checked_file(path.parent, path.name).read_text(encoding="utf-8"))
    if not isinstance(result, dict):
        raise AgentError("Invalid source state record")
    return result


class CandidateStore:
    def __init__(self, repo: Path, output: Path, prefix: str = ""):
        self.repo, self.output, self.prefix = repo, output, prefix
        self.state = no_links(output / "source-state")
        self.state.mkdir(exist_ok=True)
        self.baseline_dir = no_links(self.state / "baseline")
        self.transactions = no_links(self.state / "transactions")
        self.transactions.mkdir(exist_ok=True)
        manifest = self.state / "baseline.json"
        if manifest.exists():
            record = load_json(manifest)
            if record.get("workspace") != str(repo) or record.get("prefix") != prefix:
                raise AgentError("Source state belongs to another workspace")
            self.baseline = record.get("entries")
            if not isinstance(self.baseline, dict) or record.get("baseline_sha256") != tree_sha256(self.baseline):
                raise AgentError("Invalid baseline inventory")
        else:
            self.baseline = inventory(repo, prefix)
            self.baseline_dir.mkdir(exist_ok=True)
            # A manifest is published only after every immutable original blob.
            for index, (relative, info) in enumerate(sorted(self.baseline.items())):
                if 'link' in info:
                    if source_link(repo, relative, prefix) != info:
                        raise AgentError("Source link changed during baseline snapshot")
                    continue
                content = checked_source_file(repo, relative).read_bytes()
                if digest(content) != info["sha256"]:
                    raise AgentError("Source changed during baseline snapshot")
                atomic_write(no_links(self.baseline_dir / f"{index}.bin"), content)
            if inventory(repo, prefix) != self.baseline:
                raise AgentError("Source changed during baseline snapshot")
            write_json(manifest, {"schema_version": "source-baseline.1", "workspace": str(repo), "prefix": prefix,
                                  "entries": self.baseline, "baseline_sha256": tree_sha256(self.baseline)})
        self.baseline_sha256 = tree_sha256(self.baseline)
        self.links = {path: info for path, info in self.baseline.items() if 'link' in info}
        self.git_markers = {path: info for path, info in self.baseline.items() if Path(path).name == '.git'}
        self.opaque = {path: info for path, info in self.baseline.items() if protected_path(path)}
        if self.links or self.git_markers or self.opaque:
            self.check_links()

    def check_links(self, current=None):
        current = inventory(self.repo, self.prefix) if current is None else current
        if {path: info for path, info in current.items() if 'link' in info} != self.links:
            raise AgentError("Source links are immutable; creation, deletion or replacement is not allowed")
        if {path: info for path, info in current.items() if Path(path).name == '.git'} != self.git_markers:
            raise AgentError('Original Git markers are immutable')
        if {path: info for path, info in current.items() if protected_path(path)} != self.opaque:
            raise AgentError('Protected original source is immutable')

    def baseline_content(self, relative: str) -> bytes:
        if 'link' in self.baseline[relative]:
            raise AgentError("Source link snapshots contain targets, not file contents")
        index = sorted(self.baseline).index(relative)
        content = checked_file(no_links(self.baseline_dir), f"{index}.bin").read_bytes()
        if digest(content) != self.baseline[relative]["sha256"]:
            raise AgentError("Original source snapshot is corrupt")
        return content

    def journals(self):
        no_links(self.transactions)
        records = []
        for directory in self.transactions.iterdir():
            no_links(directory)
            if not directory.is_dir():
                raise AgentError("Invalid transaction directory")
            if not (directory / "journal.json").exists():
                continue  # Only staging data exists; no publication was allowed.
            record = load_json(directory / "journal.json")
            if (record.get("schema_version") != "source-transaction.1" or
                    record.get("workspace") != str(self.repo) or not isinstance(record.get("created_ns"), int) or
                    not isinstance(record.get("entries"), list)):
                raise AgentError("Invalid transaction journal")
            records.append((record["created_ns"], directory.name, directory, record))
        return [(directory, record) for _, _, directory, record in sorted(records)]

    def blob(self, directory: Path, entry: dict, side: str) -> bytes | None:
        info = entry.get(side)
        if info is None:
            return None
        if not isinstance(info, dict) or type(info.get("mode")) is not int or not 0 <= info["mode"] <= 0o7777:
            raise AgentError("Invalid transaction file mode")
        content = checked_file(no_links(directory), info["blob"]).read_bytes()
        if digest(content) != info.get("sha256"):
            raise AgentError("Transaction staging data is corrupt")
        return content

    def expected_inventory(self) -> dict:
        entries = {path: dict(info) for path, info in self.baseline.items()}
        for directory, journal in self.journals():
            if journal["status"] != "committed":
                continue
            for op in journal["entries"]:
                relative_path(op["path"])
                self.blob(directory, op, "after")
                before = op.get("before")
                current = entries.get(op["path"])
                if (before is None and current is not None) or (before is not None and current != {
                        "sha256": before["sha256"], "mode": before["mode"]}):
                    raise AgentError("Committed transaction history is inconsistent")
                entries[op["path"]] = {"sha256": op["after"]["sha256"], "mode": op["after"]["mode"]}
        return entries

    def candidate(self) -> dict:
        current = inventory(self.repo, self.prefix)
        self.check_links(current)
        modified, changes, chunks = [], [], []
        for relative in sorted(set(self.baseline) | set(current)):
            old, new = self.baseline.get(relative), current.get(relative)
            if old == new:
                continue
            modified.append(relative)
            changes.append({"path": relative, "before": old, "after": new,
                            "kind": "create" if old is None else "delete" if new is None else "modify"})
            before = self.baseline_content(relative) if old else b""
            after = checked_file(self.repo, relative).read_bytes() if new else b""
            try:
                old_text, new_text = before.decode("utf-8"), after.decode("utf-8")
            except UnicodeDecodeError:
                chunks.append(f"Binary difference: {relative}\n")
            else:
                chunks.extend(difflib.unified_diff(old_text.splitlines(keepends=True), new_text.splitlines(keepends=True),
                                                 fromfile="a/" + relative if old else "/dev/null",
                                                 tofile="b/" + relative if new else "/dev/null"))
            if (old or {}).get("mode") != (new or {}).get("mode"):
                chunks.append(f"mode {relative}: {(old or {}).get('mode')} -> {(new or {}).get('mode')}\n")
        return {"baseline_sha256": self.baseline_sha256, "candidate_sha256": tree_sha256(current),
                "modified_paths": modified, "changes": changes, "diff": "".join(chunks),
                "verification_status": "unverified"}

    def replay(self, destination) -> dict:
        current = inventory(self.repo, self.prefix)
        self.check_links(current)
        expected = self.expected_inventory()
        if current != expected:
            raise AgentError("Working source differs from committed operations; replay cannot verify it")
        destination = no_links(Path(destination))
        if (destination.is_relative_to(self.repo) or self.repo.is_relative_to(destination) or
                destination.is_relative_to(self.output) or self.output.is_relative_to(destination)):
            raise AgentError("Replay directory must be outside source and audit state")
        if destination.exists() and (not destination.is_dir() or any(destination.iterdir())):
            raise AgentError("Replay requires a clean empty directory")
        destination.mkdir(parents=True, exist_ok=True)
        for relative, info in sorted(self.baseline.items()):
            if 'link' in info:
                continue
            target = _snapshot_target(destination, relative)
            target.parent.mkdir(parents=True, exist_ok=True)
            content = self.baseline_content(relative)
            atomic_write(_snapshot_target(destination, relative), content, info["mode"])
        # Create aliases only after ordinary files, never materialize through one.
        for relative, info in sorted(self.links.items()):
            target = checked_target(destination, relative)
            target.parent.mkdir(parents=True, exist_ok=True)
            checked_target(destination, relative).symlink_to(info['link'])
        if inventory(destination, self.prefix) != self.baseline:
            raise AgentError("Replay baseline bytes or modes do not match")
        replayed = 0
        for directory, journal in self.journals():
            if journal["status"] != "committed":
                continue
            for op in journal["entries"]:
                target = checked_target(destination, op["path"])
                before = op.get("before")
                if before is None:
                    if target.exists():
                        raise AgentError("Replay create precondition failed")
                elif not target.exists() or digest(target.read_bytes()) != before["sha256"] or stat.S_IMODE(target.stat().st_mode) != before["mode"]:
                    raise AgentError("Replay edit precondition failed")
                target.parent.mkdir(parents=True, exist_ok=True)
                content = self.blob(directory, op, "after")
                atomic_write(checked_target(destination, op["path"]), content, op["after"]["mode"])
            replayed += 1
        actual = inventory(destination, self.prefix)
        if actual != expected:
            raise AgentError("Replayed bytes or file modes do not match candidate")
        return {"status": "replayed", "candidate_sha256": tree_sha256(actual),
                "baseline_sha256": self.baseline_sha256, "transactions": replayed,
                "verification_status": "unverified"}
