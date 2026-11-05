"""OFFLINE ONLY: minimal raw deduplication transform of pinned 1d135d8.

The transformation changes only `include`: skip a source fragment when its exact
same-version text is fully covered by raw already retained; skip a log row when
the same immutable log SHA, line, and exact text already occur. Native groups,
source order, pin order, quotas, candidate/reason sequence, and markers stay as
in the original. There is no hypothesis input, priority, slicing, or new index.
"""
from __future__ import annotations

import difflib
import json
import re


def source_fully_present(visible, ref):
    start, end = ref["offset"], ref["offset"] + len(ref["content"])
    spans = []
    for old in visible:
        if old.get("path") != ref["path"] or old.get("sha256") != ref["sha256"]:
            continue
        text = old.get("content", old.get("text"))
        if not isinstance(text, str) or type(old.get("offset")) is not int:
            continue
        left, right = max(start, old["offset"]), min(end, old["offset"] + len(text))
        if left < right and text[left - old["offset"]:right - old["offset"]] == ref["content"][left - start:right - start]:
            spans.append((left, right))
    cursor = start
    for left, right in sorted(spans):
        if left > cursor:
            break
        cursor = max(cursor, right)
        if cursor >= end:
            return True
    return False


def native_log_identities(items, log_sha256):
    identities = set()
    if not isinstance(log_sha256, str) or not log_sha256:
        return identities
    names = {item.get("call_id"): item.get("name") for item in items if item.get("type") == "function_call"}
    for item in items:
        for call in item.get("tool_calls", []):
            names[call.get("id")] = call.get("function", {}).get("name")
    for position, item in enumerate(items):
        call_id = item.get("call_id") if item.get("type") == "function_call_output" else item.get("tool_call_id")
        if names.get(call_id) not in {"search_log", "read_log_window"}:
            if item.get("role") != "user" or not position or items[position-1].get("role") != "assistant":
                continue
            try:
                action = json.loads(items[position-1].get("content"))
            except (ValueError, TypeError):
                continue
            if not isinstance(action, dict) or action.get("action") not in {"search_log", "read_log_window"}:
                continue
        raw = (item.get("output") if item.get("type") == "function_call_output" else
               item.get("content") if item.get("role") in {"user", "tool"} else None)
        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            continue
        if not isinstance(data, dict) or data.get("ok") is False:
            continue
        versions = [data[key] for key in ("failure_log_sha256", "log_sha256", "sha256") if key in data]
        if any(version != log_sha256 for version in versions):
            continue
        # Actual paired log-tool output may inherit this attempt's known SHA;
        # arbitrary user messages, hints, and source-tool receipts may not.
        version = log_sha256
        rows = [*data.get("log_evidence", []), *data.get("lines", [])]
        for line in data.get("text", "").splitlines():
            match = re.match(r"^(\d+): (.*)$", line)
            if match:
                rows.append({"line": int(match[1]), "text": match[2],
                             "truncated": match[2].endswith(" [line truncated]")})
        for row in rows:
            if type(row.get("line")) is int and isinstance(row.get("text"), str):
                identities.add((version, row["line"], row["text"], bool(row.get("truncated"))))
    return identities


def transform(original):
    text = original.decode("utf-8")
    before = """        used=size()
        def include(container,value):
            nonlocal used
"""
    after = """        used=size()
        _offline_log_seen=_offline_native_log_identities(selected,self.initial.get('failure_log_sha256'))
        def include(container,value):
            nonlocal used
            if container is initial['source_evidence'] and _offline_source_fully_present(visible,value):return False
            _offline_log_key=None
            if container is initial['log_evidence']:
                _offline_log_key=(self.initial.get('failure_log_sha256'),value['line'],value.get('text',''),bool(value.get('truncated')))
                if _offline_log_key in _offline_log_seen:return False
"""
    before_append = "            container.append(value);used+=cost;return True\n"
    after_append = """            container.append(value);used+=cost
            if _offline_log_key is not None:_offline_log_seen.add(_offline_log_key)
            return True
"""
    if text.count(before) != 1 or text.count(before_append) != 1:
        raise AssertionError("pinned original include function no longer matches")
    transformed = text.replace(before, after).replace(before_append, after_append)
    diff = "".join(difflib.unified_diff(text.splitlines(True), transformed.splitlines(True),
                                        fromfile="A_pinned_1d135d8", tofile="C_offline_dedup_only"))
    return transformed, diff


def self_checks():
    ref = {"path": "input/a.c", "sha256": "version1", "offset": 0, "content": "甲bcdef"}
    left = {**ref, "content": "甲bc"}
    right = {**ref, "offset": 3, "content": "def"}
    checks = {
        "full_identical_source": source_fully_present([ref], ref),
        "union_exact_ranges": source_fully_present([left, right], ref),
        "partial_is_not_removed": not source_fully_present([left], ref),
        "different_version_is_not_removed": not source_fully_present([{**ref, "sha256": "version2"}], ref),
        "different_path_is_not_removed": not source_fully_present([{**ref, "path": "input/b.c"}], ref),
        "mismatched_text_is_not_removed": not source_fully_present([{**ref, "content": "Xbcdef"}], ref),
    }
    call = {"type": "function_call", "call_id": "log-call", "name": "search_log"}
    item = {"type": "function_call_output", "call_id": "log-call", "output": json.dumps({"sha256": "log1", "lines": [{"line": 9, "text": "error"}]})}
    identities = native_log_identities([call, item], "log1")
    checks.update({
        "same_log_identity_matches": ("log1", 9, "error", False) in identities,
        "different_log_sha_preserved": ("log2", 9, "error", False) not in identities,
        "different_log_line_preserved": ("log1", 8, "error", False) not in identities,
        "different_log_text_preserved": ("log1", 9, "ERROR", False) not in identities,
        "truncated_not_full": ("log1", 9, "error", True) not in identities,
        "unknown_context_log_sha_preserved": not native_log_identities([call, item], None),
        "empty_context_log_sha_preserved": not native_log_identities([call, item], ""),
        "unpaired_hint_preserved": not native_log_identities([{"role": "tool", "content": '{"lines":[{"line":9,"text":"error"}]}'}], "log1"),
        "explicit_mismatch_preserved": not native_log_identities([call, item], "log2"),
        "paired_log_inherits_attempt_sha": ("log1", 9, "error", False) in native_log_identities([
            call, {**item, "output": '{"lines":[{"line":9,"text":"error"}]}'}], "log1"),
        "paired_json_log_inherits_attempt_sha": ("log1", 9, "error", False) in native_log_identities([
            {"role":"assistant","content":'{"action":"search_log"}'},
            {"role":"user","content":'{"lines":[{"line":9,"text":"error"}]}'}], "log1"),
        "failed_receipt_not_deduplicated": not native_log_identities([
            call, {**item, "output": '{"ok":false,"lines":[{"line":9,"text":"error"}]}'}], "log1"),
    })
    if not all(checks.values()):
        raise AssertionError(checks)
    return checks
