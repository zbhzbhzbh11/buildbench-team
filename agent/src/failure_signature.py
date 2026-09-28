"""Conservative cause identities: normalize formatting, never erase all numbers."""
from __future__ import annotations
import re

def normalize(text):
    text = re.sub(r"/(?:<<BUILDDIR>>/[^/\s'\"`]+|<<PKGBUILDDIR>>|build/source|work/source)(?=/|[\s'\"`]|$)", '<source>', text)
    text = re.sub(r"^([\w.+-]+):\s*(?:error|warning):\s*", r'\1: ', text, flags=re.I)
    text = re.sub(r"(\.(?:c|cc|cpp|h|py|rs|java)):\d+(?::\d+)?", r'\1:<line>', text)
    text = text.replace('`', "'").replace('"', "'")
    return re.sub(r'\s+', ' ', text.lower()).strip()

def describe(text, context=''):
    value = text.lower()
    kind, obj = 'diagnostic', ''
    if re.search(r'got signal (?:segv|sigsegv)|segmentation fault', value):
        kind = 'signal_segv'
        # Buffered test output can follow the signal wrapper. Use unfinished test
        # names, not successful version-printing lines or environment timestamps.
        tests = re.findall(r"^Test\s+(['\"][^'\"]+['\"])\s*\.\.\.\s*$", context, re.M)
        obj = tests[-1] if tests else ''
        if not obj:
            obj = re.sub(r'\s*\(got signal.*', '', text).strip()
    elif re.search(r'cannot find.*(?:debian/|[\"\'])|no such file|missing operand|command not found', value):
        kind = 'missing_input'
        paths = re.findall(r'(?:debian/|[\w.-]+/)[\w./+-]+', text)
        # The first path is the missing object; later paths often list search roots.
        obj = paths[0] if paths else normalize(text)
    elif 'some symbols or patterns disappeared' in value or '#missing:' in value:
        kind = 'symbols_mismatch'
        names = re.findall(r'(?:debian/)?[\w.+-]+\.symbols(?:\.[\w-]+)?', context + '\n' + text)
        obj = names[-1] if names else ''
    elif re.search(r'^FAIL: |^ERROR: |assertionerror|assertion.*fail|assert.*failed', text, re.I):
        kind = 'test_assertion'
        tests = re.findall(r'(?:FAIL|ERROR):\s*([^\n]+)', context + '\n' + text)
        obj = tests[-1] if tests else normalize(text)
    elif re.search(r'modulenotfounderror|importerror|no module named', value):
        kind = 'python_import'
        obj = normalize(text)
    elif 'undefined reference' in value or 'cannot find -l' in value:
        kind = 'link'
        obj = normalize(text)
    elif re.search(r'dpkg-buildpackage:|dh_auto_.*(?:error|returned)|subprocess returned|failing due to earlier errors|\*\*\*.*error [1-9]', value):
        kind = 'wrapper'
    elif 'traceback (most recent call last)' in value:
        kind = 'traceback_marker'
    return {'category': kind, 'failure_object': normalize(obj) if obj else '',
            'message_signature': normalize(text)}

def compare(original, current):
    def identities(summary):
        found = set()
        for event in summary.get('events', summary.get('candidates', [])):
            if event.get('ignored') or event.get('score', 0) < 50:
                continue
            info = describe(event['text'])
            kind = event.get('category', info['category'])
            obj = event.get('failure_object', info['failure_object'])
            if kind in {'wrapper', 'traceback_marker'}:
                continue
            if kind == 'symbols_mismatch' and not obj:
                continue
            found.add((kind, normalize(obj) if obj else info['message_signature']))
        return found
    left, right = identities(original), identities(current)
    shared = left & right
    status = 'match' if shared else 'mismatch' if left and right else 'inconclusive'
    return {'status': status, 'reason': 'Same causal failure identity' if shared else
            'Different causal identities' if left and right else 'Insufficient specific causal evidence',
            'original': sorted(left), 'current': sorted(right), 'shared': sorted(shared)}
