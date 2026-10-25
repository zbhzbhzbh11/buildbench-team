from __future__ import annotations

import ast
import difflib
import stat
from pathlib import Path

from .common import AgentError, atomic_write, digest, write_json
from .policy_guard import checked_file, editable, read_text, reject_bypass


class Transaction:
    def __init__(self, workspace, evidence, edits: list[dict], output: Path):
        self.ws, self.output = workspace, output
        self.before: dict[str, bytes] = {}
        self.after: dict[str, bytes] = {}
        self.modes: dict[str, int] = {}
        self.applied = False
        chunks, changed = [], 0
        if not 1 <= len(edits) <= 3:
            raise AgentError("Expected 1-3 edits")
        for edit in edits:
            path = edit["path"]
            editable(path, workspace.prefix)
            if path in self.before:
                raise AgentError("Only one replacement per file per transaction")
            old, new = edit["old_text"], edit["new_text"]
            data, text = read_text(workspace.repo, path)
            observed = [e for e in evidence.items if e.get("kind") == "source" and
                        e.get("path") == path and not e.get("stale") and
                        e.get("file_sha256") == digest(data) and old in e.get("text", "")]
            if not observed or digest(data) != edit["before_sha256"]:
                raise AgentError("Stale file digest or edit lacks observed source evidence")
            if not old or text.count(old) != 1 or old == new:
                raise AgentError("Old text must match exactly once and replacement must change it")
            reject_bypass(old, new)
            replaced = text.replace(old, new, 1)
            if "\r\n" in text and "\n" in new.replace("\r\n", ""):
                raise AgentError("Replacement must preserve CRLF line endings")
            if "\0" in replaced:
                raise AgentError("NUL bytes are forbidden")
            delta = list(difflib.unified_diff(text.splitlines(keepends=True), replaced.splitlines(keepends=True),
                                             fromfile="a/" + path, tofile="b/" + path))
            changed += sum(1 for line in delta if line.startswith(("+", "-")) and not line.startswith(("+++", "---")))
            self.before[path], self.after[path] = data, replaced.encode("utf-8")
            self.modes[path] = stat.S_IMODE(checked_file(workspace.repo, path).stat().st_mode)
            chunks.extend(delta)
        if changed > 150:
            raise AgentError("Edit exceeds 150 changed lines")
        self.diff = "".join(chunks)

    def check(self) -> list[dict]:
        checks = [{"id": "policy", "level": "L0", "status": "passed"}]
        for path, data in self.after.items():
            if path.endswith(".py"):
                try:
                    ast.parse(data.decode("utf-8"), filename=path)
                except (SyntaxError, ValueError):
                    raise AgentError("Candidate fails Python syntax check") from None
                checks.append({"id": "python_ast", "path": path, "level": "L0", "status": "passed"})
        return checks

    def apply(self):
        backup = self.output / "backups"
        backup.mkdir(exist_ok=False)
        for index, (path, content) in enumerate(self.before.items()):
            atomic_write(backup / f"{index}.bin", content)
        write_json(backup / "index.json", {str(i): {"path": p, "mode": self.modes[p]} for i, p in enumerate(self.before)})
        touched = []
        try:
            # Recheck all participants before the first mutation.
            for path, content in self.before.items():
                if checked_file(self.ws.repo, path).read_bytes() != content:
                    raise AgentError("Source changed before transaction")
            for path, content in self.after.items():
                target = checked_file(self.ws.repo, path)
                atomic_write(target, content, self.modes[path])
                touched.append(path)
            self.applied = True
        except BaseException:
            for path in reversed(touched):
                target = checked_file(self.ws.repo, path)
                atomic_write(target, self.before[path], self.modes[path])
            raise

    def rollback(self):
        if self.applied:
            for path, data in self.before.items():
                atomic_write(checked_file(self.ws.repo, path), data, self.modes[path])
            self.applied = False
