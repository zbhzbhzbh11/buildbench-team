from __future__ import annotations

import fnmatch
import re
from pathlib import Path

from .common import AgentError, digest, json_bytes
from .log_analyzer import window
from .policy_guard import read_text, classify_path

CAUSAL = re.compile(r'#MISSING:|undefined reference|fatal error:|missing operand|cannot find|no module named|ModuleNotFoundError|AssertionError|got signal SEGV|some symbols or patterns disappeared', re.I)


class EvidenceStore:
    def __init__(self, round_index: int | None = None):
        self.items: list[dict] = []
        self.files: dict[str, dict] = {}
        self.scope = f"R{round_index}" if round_index is not None else ""
        self.fingerprints = {}
        self.pinned = set()
        self.selection = {}

    def add(self, data: dict) -> dict:
        sha = digest(json_bytes(data))
        previous = self.fingerprints.get(sha)
        if previous and not previous.get('stale'):
            return previous
        item = {**data, "id": f"{self.scope}E{len(self.items) + 1}"}
        item["content_sha256"] = sha
        self.items.append(item)
        if item.get("kind") == "source":
            self.files[item["path"]] = item
        if item.get('kind') == 'log_summary' or (item.get('kind') == 'log' and CAUSAL.search(item.get('text', ''))):
            self.pinned.add(item['id'])
        self.fingerprints[sha] = item
        return item

    def pin(self, refs):
        self.pinned.update(ref for ref in refs if any(e['id'] == ref and not e.get('stale') for e in self.items))

    @staticmethod
    def compact(item, limit=4000):
        if item.get('kind') not in {'log', 'source'} or len(item.get('text', '').encode()) <= limit:
            return item
        lines = item['text'].splitlines(keepends=True)
        if item['kind'] == 'log':
            chosen = {j for i, line in enumerate(lines) if CAUSAL.search(line)
                      for j in range(max(0, i-1), min(len(lines), i+2))}
            if not chosen:
                chosen = set(range(len(lines)))
        else:
            chosen = set(range(len(lines)))
        selected, size = [], 0
        for i in sorted(chosen):
            if size + len(lines[i].encode()) > limit:
                break
            selected.append(lines[i]); size += len(lines[i].encode())
        view = {**item, 'text': ''.join(selected), 'context_excerpt_only': True,
                'context_omitted_lines': len(lines) - len(selected)}
        if item['kind'] == 'source':
            view['line_end'] = view['line_start'] + len(selected) - 1
            view['next_start'] = view['line_end'] + 1
            view['has_more'] = True
        view['context_content_sha256'] = digest(view['text'].encode())
        return view

    def current(self, refs: list[str]) -> bool:
        ids = {x["id"] for x in self.items if not x.get("stale")}
        return bool(refs) and all(x in ids for x in refs)

    def context(self, max_bytes: int = 28000) -> list[dict]:
        current = [e for e in self.items if not e.get('stale')]
        result, size, omitted, covered = [], 0, [], set()
        critical = [e for e in reversed(current) if e['id'] in self.pinned and e.get('kind') != 'log_summary']
        summaries = [e for e in current if e.get('kind') == 'log_summary'][:1]
        ordered = summaries + critical + [e for e in reversed(current) if e['id'] not in self.pinned]
        for item in ordered:
            signals = {line for line in item.get('text', '').splitlines() if CAUSAL.search(line)} if item.get('kind') == 'log' else set()
            if signals and signals <= covered:
                continue
            view = self.compact(item) if item['id'] in self.pinned else item
            item_size = len(json_bytes(view))
            if size + item_size <= max_bytes:
                result.append(view); size += item_size
                covered.update(line for line in view.get('text', '').splitlines() if CAUSAL.search(line))
            elif item['id'] in self.pinned:
                omitted.append(item['id'])
        chosen_ids = {e['id'] for e in result}
        missing_signals = {line for e in current if e['id'] in self.pinned and e.get('kind') == 'log'
                           for line in e.get('text', '').splitlines() if CAUSAL.search(line)} - covered
        missing_refs = [e['id'] for e in current if e.get('kind') == 'log' and
                        any(line in missing_signals for line in e.get('text', '').splitlines())]
        self.selection = {'bytes': size, 'budget_bytes': max_bytes,
                          'omitted_critical_ids': sorted(set(omitted + missing_refs)),
                          'omitted_causal_lines': len(missing_signals),
                          'omitted_ids': [e['id'] for e in current if e['id'] not in chosen_ids][:40],
                          'critical_complete': not omitted and not missing_signals,
                          'excerpt_ids': [e['id'] for e in result if e.get('context_excerpt_only')]}
        return sorted(result, key=lambda e: self.items.index(next(x for x in self.items if x['id'] == e['id'])))


class Inspector:
    def __init__(self, workspace, evidence: EvidenceStore):
        self.ws, self.evidence = workspace, evidence
        self.paths = sorted(workspace.baseline)

    def call(self, tool: str, args: dict) -> dict:
        from .prompts import validate_tool_args
        validate_tool_args(tool, args, "tool.args", self.ws.baseline)
        if tool == "list_files":
            if set(args) != {"pattern"} or not isinstance(args["pattern"], str):
                raise AgentError("list_files requires pattern")
            found = [p for p in self.paths if fnmatch.fnmatchcase(p, args["pattern"])]
            return self.evidence.add({"kind": "file_list", "paths": found[:200], "total": len(found),
                                      'truncated': len(found) > 200, 'result_limit': 200})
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
                                      "file_sha256": digest(data), "text": excerpt,
                                      'hash_scope': 'entire_current_file', 'total_lines': len(source_lines),
                                      'requested_count': count, 'has_more': start + count <= len(source_lines),
                                      'next_start': start + count if start + count <= len(source_lines) else None,
                                      'truncated': False, 'edit_contract': classify_path(args['path'], self.ws.prefix)})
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
            return self.evidence.add({"kind": "search", "matches": found, "bounded_scan": True,
                                      'truncated': len(found) >= 40 or scanned > 500,
                                      'result_limit': 40, 'files_scanned': min(scanned, 500)})
        if tool == "read_log_window":
            if set(args) != {"start", "count"}:
                raise AgentError("read_log_window requires start/count")
            return self.evidence.add({**window(self.ws.log, args["start"], args["count"]),
                                      'log_sha256': digest(self.ws.log.read_bytes())})
        raise AgentError("Unknown read-only tool")
