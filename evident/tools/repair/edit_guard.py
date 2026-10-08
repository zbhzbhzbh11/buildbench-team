"""Targeted checks for observed unsafe edits; this is not a semantic verifier."""
import hashlib
import re
from collections import Counter
from pathlib import PurePosixPath


class EditRejected(ValueError):
    pass


def is_test_path(name: str) -> bool:
    path = PurePosixPath(name.replace('\\', '/'))
    return (any(part in {'test', 'tests', 'testing'} for part in path.parts)
            or path.name.startswith('test_') or path.name.endswith('_test.py'))


def review_change(name: str, before: str, after: str) -> None:
    if before == after:
        return
    if is_test_path(name):
        # A narrow compatibility update retaining arguments and test inputs.
        legacy = r'\.assertEquals\b'
        if (re.sub(legacy, '.assertEqual', before) != re.sub(legacy, '.assertEqual', after)
                or len(re.findall(legacy, after)) >= len(re.findall(legacy, before))):
            raise EditRejected('review_required: test changes need review; inputs and assertions must remain covered')
    path = PurePosixPath(name)
    added = Counter(after.splitlines()) - Counter(before.splitlines())
    new_lines = '\n'.join(added.elements())
    if re.search(r'(?m)^\+\+\+\s+.*(?:/tests?/|test_)', before + '\n' + after):
        raise EditRejected('review_required: patch modifies tests')
    dangerous = r'(?:--ignore(?:=|\s)|--deselect|\bIGNORED_CHECKS\b|\bskip_python313\b|\bpytest\.skip\b|\bpytest\.mark\.(?:skip|xfail)\b|@(?:unittest\.)?skip|\|\|\s*(?:true|:)|\bpytest\b[^\n]*\s-k\s)'
    if re.search(dangerous, new_lines):
        raise EditRejected('policy_rejected: new test skipping or ignored failures')
    if path.suffix in {'.spec', '.patch'} or path.name in {'setup.py', 'setup.cfg', 'pyproject.toml', 'tox.ini'} or path.name.startswith('requirements'):
        if re.search(r'python(?:3\.(?:11|12)|311|312)\b', new_lines):
            raise EditRejected('policy_rejected: changing to an older Python runtime')
        if path.suffix == '.spec':
            runtime = r'(?m)^\s*%(?:define|global)\s+(?:pythons|python_flavors|skip_python\w*)\s+.*$'
            if [line.strip() for line in re.findall(runtime, before)] != [line.strip() for line in re.findall(runtime, after)]:
                raise EditRejected('policy_rejected: Python flavor configuration is fixed')
            if '%check' in before and '%check' not in after:
                raise EditRejected('policy_rejected: removing %check')
            def test_commands(text):
                text = '\n'.join(line for line in text.splitlines() if not line.lstrip().startswith('#'))
                match = re.search(r'(?ms)^\s*%check\b(.*?)(?=^\s*%(?:prep|build|install|files|changelog|clean|package|description|generate_buildrequires)\b|\Z)', text)
                return set(re.findall(r'(?:%pytest\w*|\bpytest\b|\bpy\.test\b|\bunittest\b|\bctest\b|\btox\b|\bmeson\s+test\b)', match.group(1))) if match else set()
            if not test_commands(before).issubset(test_commands(after)):
                raise EditRejected('policy_rejected: original test command removed or disabled')
        # Deliberately limited to added dependency upper bounds, not all '<' operators.
        if re.search(r'(?:BuildRequires|Requires|pytest|install_requires|dependencies)[^\n]*<\s*=?\s*\d', new_lines):
            raise EditRejected('review_required: new dependency upper bound may force a downgrade')
    if len(before.splitlines()) >= 100 and len(after.splitlines()) < len(before.splitlines()) / 5:
        raise EditRejected('review_required: severe file truncation')


def edited_text(original: str, expected_sha256: str, edits: list[dict]) -> str:
    if hashlib.sha256(original.encode('utf-8')).hexdigest() != expected_sha256:
        raise EditRejected('File SHA-256 changed; read a new snapshot')
    if not edits:
        raise EditRejected('No edits supplied')
    ranges = []
    for edit in edits:
        if set(edit) != {'old_text', 'new_text'} or not all(isinstance(v, str) for v in edit.values()):
            raise EditRejected('Each edit requires only old_text and new_text strings')
        old = edit['old_text']
        if not old or original.count(old) != 1:
            raise EditRejected('old_text must match exactly once')
        start = original.index(old)
        ranges.append((start, start + len(old), edit['new_text']))
    ranges.sort()
    if any(a[1] > b[0] for a, b in zip(ranges, ranges[1:])):
        raise EditRejected('Overlapping edits')
    if len(original.splitlines()) >= 100 and any(a == 0 and b == len(original) for a, b, _ in ranges):
        raise EditRejected('Whole-file replacement is disabled; use a local edit')
    result = original
    for start, end, replacement in reversed(ranges):
        result = result[:start] + replacement + result[end:]
    return result
