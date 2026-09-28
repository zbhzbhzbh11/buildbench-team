from __future__ import annotations

import heapq
import re
from collections import deque
from pathlib import Path

from .common import AgentError
from .failure_signature import describe


def lines(path: Path, limit: int = 4096):
    """Bound memory even for a multi-megabyte line; preserve physical line numbers."""
    with path.open("rb") as stream:
        number = 0
        while True:
            first = stream.readline(limit + 1)
            if not first:
                return
            number += 1
            truncated = len(first) > limit
            part = first
            while part and not part.endswith(b"\n"):
                part = stream.readline(limit + 1)
            text = first[:limit].decode("utf-8", errors="replace").rstrip("\r\n")
            yield number, text + (" [line truncated]" if truncated else "")


def rank(text: str, stage: str) -> int:
    value = text.lower()
    if re.search(r'(?:\b0 failed\b|\b0 tests failed\b|\(ignored\))', value):
        return 0
    if re.search(r"bad exit status.*\(%(?:prep|build|install|check|files)\)", value):
        return 90
    if re.search(r"assertion.*fail|assert.*failed|assertionerror|segmentation fault|got signal (?:segv|sigsegv)|^fail: ", value):
        return 100
    if 'traceback (most recent call last):' in value:
        return 70
    if re.search(r'cannot find.*debian/|missing operand|modulenotfounderror|importerror|no module named', value):
        return 95
    if re.search(r"help2man: can't get|undefined reference|fatal error:", value):
        return 95
    if re.search(r"^failed \(failures=|^failed: ", value):
        return 85
    if re.search(r"undefined reference|fatal error:|error:|cannot find -l|no rule to make", value):
        if re.search(r"dpkg-buildpackage:|dh_auto_|returned exit|subprocess", value):
            return 15
        if stage == "configure" and not "configure: error:" in value:
            return 25
        return 85
    if re.search(r"\*\*\*.*error|exit(?:ed)? (?:code|status)|error [1-9]", value):
        return 10
    if re.search(r"failed|failure", value):
        return 35
    return 0


def analyze(path: Path) -> dict:
    if path.stat().st_size > 256 * 1024 * 1024:
        raise AgentError("Log exceeds MVP scan limit")
    best, records, ignored = [], {}, []
    head, tail = [], deque(maxlen=8)
    stage = "unknown"
    count = 0
    recent = deque(maxlen=32)
    for number, text in lines(path):
        count = number
        if len(head) < 8:
            head.append([number, text[:400]])
        tail.append([number, text[:400]])
        recent.append((number, text))
        if '(ignored)' in text.lower():
            for n, event in records.items():
                if number - 8 <= n < number and event['stage'] == stage:
                    event['ignored'] = True
        rpm = re.search(r"(?:Executing\(|bad exit status.*\()%(prep|build|install|check|files)\)", text, re.I)
        if rpm:
            stage = {"prep": "prepare", "build": "build", "install": "install",
                     "check": "test", "files": "package"}[rpm.group(1).lower()]
        elif re.search(r"undefined reference|cannot find -l|collect2: error:|ld: .*error", text, re.I):
            stage = "link"
        elif re.search(r"\boverride_dh_(?:prep|install|sphinxdoc|compress|builddeb|gencontrol)|"
                       r"(?:^|\s)dh_(?:prep|install\S*|sphinxdoc|compress|builddeb|gencontrol|makeshlibs)|^dh binary\b|dpkg-gensymbols", text):
            stage = "package"
        elif re.search(r"dh_auto_test|ctest|pytest|running.*tests", text, re.I):
            stage = "test"
        elif re.search(r"dh_auto_configure|checking |\./configure", text):
            stage = "configure"
        elif re.search(r"dh_auto_build|\b(?:gcc|g\+\+|clang)\b", text):
            stage = "compile"
        score = rank(text, stage)
        if score:
            entry = (score, -number, number)
            records[number] = {'line': number, 'text': text[:800], 'stage': stage, 'score': score,
                               'ignored': False, **describe(text, '\n'.join(t for _, t in recent))}
            heapq.heappush(best, entry)
            if len(best) > 60:
                _, _, old = heapq.heappop(best)
                records.pop(old, None)
    # Bounded second pass obtains nearby identities (symbols-file headers follow errors).
    windows = {n: [] for n in records}
    for number, text in lines(path):
        for n in records:
            if n - 12 <= number <= n + 48:
                windows[n].append(text)
    for n, event in records.items():
        event.update(describe(event['text'], '\n'.join(windows[n])))
    selected, seen = [], set()
    events = sorted(records.values(), key=lambda e: (not e['ignored'], e['score'], -e['line']), reverse=True)
    for event in events:
        if event['ignored']:
            continue
        fingerprint = event['message_signature']
        if fingerprint not in seen:
            selected.append(event)
            seen.add(fingerprint)
        if len(selected) == 3:
            break
    return {"total_lines": count, "candidates": selected, "head": head, "tail": list(tail),
            'events': events[:30], 'ignored_events': [e for e in events if e['ignored']][:8]}


def window(path: Path, start: int, count: int = 40) -> dict:
    if type(start) is not int or type(count) is not int or start < 1 or not 1 <= count <= 100:
        raise AgentError("Invalid log window")
    selected, size, end, more, truncated = [], 0, start - 1, False, False
    for number, text in lines(path):
        if number < start:
            continue
        if number >= start + count:
            more = True
            break
        rendered = f"{number}: {text}\n"
        size += len(rendered.encode("utf-8"))
        if size > 12000:
            more, truncated = True, True
            break
        selected.append(rendered)
        end = number
    return {"kind": "log", "path": "input/initial-build.log", "line_start": start,
            "line_end": end, "requested_count": count, 'has_more': more,
            'next_start': end + 1 if more else None, 'truncated': truncated,
            'truncation_reason': 'window_bytes' if truncated else None,
            'line_truncated': any('[line truncated]' in x for x in selected),
            "text": "".join(selected)}
