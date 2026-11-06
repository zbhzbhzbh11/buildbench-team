from __future__ import annotations

import re
from collections import deque
from pathlib import Path

from .common import AgentError

FULL_SCAN_BYTES=256*1024*1024
SAMPLE_BYTES=2*1024*1024


def large_log(path):
    return path.stat().st_size>FULL_SCAN_BYTES


def diagnostic_lines(path):
    if large_log(path):
        from .log_access import log_index
        yield from log_index(path).sample(SAMPLE_BYTES,rank)
    else:
        yield from lines(path)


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
            diagnostic = None
            overlap = b''
            while part and not part.endswith(b"\n"):
                candidate=(overlap+part).decode('utf-8',errors='replace')
                if rank(candidate,'unknown')>=85:diagnostic=candidate[:limit]
                overlap=part[-256:]
                part = stream.readline(limit + 1)
            if part and rank((overlap+part).decode('utf-8',errors='replace'),'unknown')>=85:
                diagnostic=(overlap+part).decode('utf-8',errors='replace')[:limit]
            text = first[:limit].decode("utf-8", errors="replace").rstrip("\r\n")
            if truncated and rank(text,'unknown')<85 and diagnostic:
                text=diagnostic.rstrip('\r\n')
            yield number, text + (" [line truncated]" if truncated else "")


def rank(text: str, stage: str) -> int:
    value = text.lower()
    if re.search(r'\[\s*failed\s*\]|--- fail:|\btest[^\n]*\.\.\.\s*(?:fail|error)|:\s*failure\s*$|\*\*\*failed|\bFAIL\s+\S+',text,re.I):
        return 95
    if re.search(r'panic:|nothing provides|not a compilation unit description|#missing:|hidden symbol.*referenced',value):
        return 90
    if re.search(r"assertion.*fail|assert.*failed|segmentation fault", value) or re.search(r"^\s*traceback \(most recent call last\):", value):
        return 100
    if re.search(r"\b(?:can't|cannot) (?:get|obtain)\b.*--(?:help|version)\b", value):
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


def failure_kind(text):
    value=text.lower()
    if '#missing:' in value:return 'missing_symbol'
    if re.search(r'\[\s*failed\s*\]|--- fail:|:\s*failure\s*$|assert|\*\*\*failed|\bFAIL\s+\S+|test.*\.\.\.\s*(?:fail|error)',text,re.I):return 'test_failure'
    if re.search(r'undefined reference|hidden symbol|undefined symbol',value):return 'link_failure'
    if re.search(r'nothing provides|unmet dependencies|not a compilation unit description',value):return 'dependency_failure'
    return 'diagnostic'


def build_stage(text, current):
    if re.search(r'\b(?:dh_(?:auto_install|makeshlibs|shlibdeps|gencontrol|builddeb)|dpkg-(?:gensymbols|shlibdeps|deb))\b|Executing\(%install\)',text):
        return 'package'
    if re.search(r'dh_auto_test|ctest|pytest|running.*tests|Executing\(%check\)',text,re.I):
        return 'test'
    if re.search(r'dh_auto_configure|^\s*checking |\./configure',text):
        return 'configure'
    if re.search(r'dh_auto_build|Executing\(%build\)|^\s*(?:make\s|ninja\s|cmake\s+--build)',text):
        return 'compile'
    if current!='configure' and re.search(r'\b(?:gcc|g\+\+|clang)\b',text):
        return 'compile'
    return current


def diagnostic_signature(text):
    # Remove source coordinates, retaining numeric API/ISA names and widths.
    return re.sub(r'(?<=\S):\d+(?::\d+)?(?=:|\s|$)',':LINE',text).strip()


def analyze(path: Path) -> dict:
    best = {}
    groups = {}
    head, tail = [], deque(maxlen=8)
    stage = "unknown"
    count = 0
    for number, text in diagnostic_lines(path):
        if number>count+1:stage='unknown'
        count = number
        if len(head) < 8:
            head.append([number, text[:400]])
        tail.append([number, text[:400]])
        stage=build_stage(text,stage)
        score = rank(text, stage)
        if score:
            entry = (score, -number, number, text[:800], stage)
            fingerprint=diagnostic_signature(text[:800])
            if entry>best.get(fingerprint,()):
                best[fingerprint]=entry
                if len(best)>30:del best[min(best,key=best.get)]
            group=(failure_kind(text),stage)
            if entry>groups.get(group,()):groups[group]=entry
    selected,seen,selected_groups=[],set(),set()
    ranked=sorted(set(best.values())|set(groups.values()),reverse=True)
    for diverse in (True,False):
        for score, _, number, text, stage in ranked:
            fingerprint=diagnostic_signature(text)
            group=(failure_kind(text),stage)
            if fingerprint in seen or diverse and group in selected_groups:
                continue
            selected.append({"line":number,"text":text,"stage":stage,"score":score})
            seen.add(fingerprint);selected_groups.add(group)
            if len(selected)==3:break
        if len(selected)==3:break
    complete=not large_log(path)
    if not complete:
        from .log_access import log_index
        count=log_index(path).total_lines
    return {"total_lines": count, "candidates": selected, "head": head, "tail": list(tail),
            'scan_complete':complete,'scan_scope':'full_log' if complete else 'bounded_head_and_tail',
            'sample_bytes_per_end':None if complete else SAMPLE_BYTES}


def window_rows(text):
    """Decode rendered log windows with the same LF framing as the file reader."""
    for line in text.split('\n'):
        number, separator, content = line.partition(': ')
        if separator and number.isascii() and number.isdecimal():
            yield {'line': int(number), 'text': content,
                   'truncated': content.endswith(' [line truncated]')}


def window(path: Path, start: int, count: int = 40) -> dict:
    if type(start) is not int or type(count) is not int or start < 1 or not 1 <= count <= 100:
        raise AgentError("Invalid log window")
    selected, size = [], 0
    if large_log(path):
        from .log_access import log_index
        rows=log_index(path).rows(start)
    else:rows=lines(path)
    for number, text in rows:
        if number < start:
            continue
        if number >= start + count:
            break
        rendered = f"{number}: {text}\n"
        size += len(rendered.encode("utf-8"))
        if size > 12000:
            break
        selected.append(rendered)
    return {"kind": "log", "path": "input/initial-build.log", "line_start": start,
            "text": "".join(selected)}
