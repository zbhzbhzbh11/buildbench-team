from __future__ import annotations

import fnmatch
from pathlib import Path

from .common import AgentError, digest, json_bytes
from .log_analyzer import window
from .policy_guard import read_text


class EvidenceStore:
    def __init__(self, round_index: int | None = None):
        self.items: list[dict] = []
        self.files: dict[str, dict] = {}
        self.scope = f"R{round_index}" if round_index is not None else ""

    def add(self, data: dict) -> dict:
        item = {**data, "id": f"{self.scope}E{len(self.items) + 1}"}
        item["content_sha256"] = digest(json_bytes(data))
        self.items.append(item)
        if item.get("kind") == "source":
            self.files[item["path"]] = item
        return item

    def current(self, refs: list[str]) -> bool:
        ids = {x["id"] for x in self.items if not x.get("stale")}
        return bool(refs) and all(x in ids for x in refs)

    def context(self, max_bytes: int = 28000) -> list[dict]:
        # Pin the initial failure summary so recent tool results cannot erase it.
        initial = self.items[:1]
        result, size = [], sum(len(json_bytes(item)) for item in initial)
        for item in reversed(self.items[1:]):
            if item.get("stale"):
                continue
            item_size = len(json_bytes(item))
            if size + item_size <= max_bytes:
                result.append(item)
                size += item_size
        return initial + list(reversed(result))


class Inspector:
    def __init__(self, workspace, evidence: EvidenceStore):
        self.ws, self.evidence = workspace, evidence
        self.paths = sorted(workspace.baseline)

    def call(self, tool: str, args: dict) -> dict:
        if tool == "list_files":
            if set(args) != {"pattern"} or not isinstance(args["pattern"], str):
                raise AgentError("list_files requires pattern")
            found = [p for p in self.paths if fnmatch.fnmatchcase(p, args["pattern"])]
            return self.evidence.add({"kind": "file_list", "paths": found[:200], "total": len(found)})
        if tool == "read_file":
            if set(args) != {"path", "start", "count"}:
                raise AgentError("read_file requires path/start/count")
            if not isinstance(args["path"], str) or args["path"] not in self.ws.baseline:
                raise AgentError("File is outside the indexed source tree")
            start, count = args["start"], args["count"]
            if type(start) is not int or type(count) is not int or start < 1 or not 1 <= count <= 160:
                raise AgentError("Invalid source window")
            data, text = read_text(self.ws.repo, args["path"])
            source_lines = text.splitlines(keepends=True)
            excerpt = "".join(source_lines[start - 1:start - 1 + count])
            if len(excerpt.encode("utf-8")) > 16000:
                raise AgentError("Source window too large; request fewer lines")
            return self.evidence.add({"kind": "source", "path": args["path"], "line_start": start,
                                      "line_end": min(start + count - 1, len(source_lines)),
                                      "file_sha256": digest(data), "text": excerpt})
        if tool == "search_text":
            if set(args) != {"query", "pattern"}:
                raise AgentError("search_text requires query/pattern")
            query, pattern = args["query"], args["pattern"]
            if not isinstance(query, str) or not 1 <= len(query) <= 100 or not isinstance(pattern, str):
                raise AgentError("Invalid literal search")
            found, scanned = [], 0
            for path in self.paths:
                if not fnmatch.fnmatchcase(path, pattern):
                    continue
                scanned += 1
                if scanned > 500:
                    break
                try:
                    _, text = read_text(self.ws.repo, path)
                except (AgentError, OSError):
                    continue
                for n, line in enumerate(text.splitlines(), 1):
                    if query in line:
                        found.append({"path": path, "line": n, "text": line[:200]})
                    if len(found) >= 40:
                        break
                if len(found) >= 40:
                    break
            return self.evidence.add({"kind": "search", "matches": found, "bounded_scan": True})
        if tool == "read_log_window":
            if set(args) != {"start", "count"}:
                raise AgentError("read_log_window requires start/count")
            return self.evidence.add(window(self.ws.log, args["start"], args["count"]))
        raise AgentError("Unknown read-only tool")
