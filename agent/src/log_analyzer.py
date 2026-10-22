from __future__ import annotations

import heapq
import re
from collections import deque
from pathlib import Path

from .common import AgentError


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


def analyze(path: Path) -> dict:
    if path.stat().st_size > 256 * 1024 * 1024:
        raise AgentError("Log exceeds MVP scan limit")
    best = []
    head, tail = [], deque(maxlen=8)
    stage = "unknown"
    count = 0
    for number, text in lines(path):
        count = number
        if len(head) < 8:
            head.append([number, text[:400]])
        tail.append([number, text[:400]])
        if re.search(r"\b(?:dh_(?:auto_install|makeshlibs|shlibdeps|gencontrol|builddeb)|dpkg-(?:gensymbols|shlibdeps|deb))\b", text):
            stage = "package"
        elif re.search(r"dh_auto_test|ctest|pytest|running.*tests", text, re.I):
            stage = "test"
        elif re.search(r"dh_auto_configure|checking |\./configure", text):
            stage = "configure"
        elif re.search(r"dh_auto_build|\b(?:gcc|g\+\+|clang)\b", text):
            stage = "compile"
        score = rank(text, stage)
        if score:
            entry = (score, -number, number, text[:800], stage)
            heapq.heappush(best, entry)
            if len(best) > 30:
                heapq.heappop(best)
    selected, seen = [], set()
    for score, _, number, text, stage in sorted(best, reverse=True):
        fingerprint = re.sub(r"\d+", "#", text)
        if fingerprint not in seen:
            selected.append({"line": number, "text": text, "stage": stage, "score": score})
            seen.add(fingerprint)
        if len(selected) == 3:
            break
    return {"total_lines": count, "candidates": selected, "head": head, "tail": list(tail)}


def window(path: Path, start: int, count: int = 40) -> dict:
    if type(start) is not int or type(count) is not int or start < 1 or not 1 <= count <= 100:
        raise AgentError("Invalid log window")
    selected, size = [], 0
    for number, text in lines(path):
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
