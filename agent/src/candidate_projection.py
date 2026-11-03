"""Budgeted candidate facts and complete diff units; never source authority.

This reads the controller's candidate receipt only. It does not read files or
repair malformed difflib output (notably unterminated input lines).
"""
from copy import deepcopy
import json
import re

from .common import json_bytes


def overview_bytes(value):
    """Exact bytes for this overview as one JSON-encoded user message."""
    return len(json_bytes([{'role': 'user', 'content': json.dumps(value, ensure_ascii=False)}]))


def _changes(candidate):
    records = {}
    for item in candidate.get('changes', []):
        if isinstance(item, dict) and isinstance(item.get('path'), str):
            records.setdefault(item['path'], item)
    paths = dict.fromkeys(path for path in candidate.get('modified_paths', []) if isinstance(path, str))
    paths.update(dict.fromkeys(records))
    result = []
    for path in paths:
        original = records.get(path, {})
        kind = original.get('kind')
        if kind not in ('create', 'delete', 'modify'):
            # A missing field is not the same observation as explicit None.
            if 'before' in original and 'after' in original:
                before, after = original['before'], original['after']
                kind = ('create' if before is None and isinstance(after, dict) else
                        'delete' if after is None and isinstance(before, dict) else
                        'modify' if isinstance(before, dict) and isinstance(after, dict) else 'unknown')
            else:
                kind = 'unknown'
        record = {'path': path, 'kind': kind}
        for side in ('before', 'after'):
            value = original.get(side)
            if side in original and value is None:
                record[side] = None
            elif isinstance(value, dict):
                record[side] = {key: value[key] for key in ('sha256', 'mode') if key in value}
        result.append(record)
    return result


_HUNK = re.compile(r'^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@\n$')
_MODE = re.compile(r'^(?:None|\d+) -> (?:None|\d+)\n$')


def _mode_path(line, paths):
    if line.startswith('mode ') and ': ' in line:
        path, modes = line[5:].rsplit(': ', 1)
        if path in paths and _MODE.fullmatch(modes):
            return path
    return None


def _diff_units(text, paths):
    """Parse only complete producer-shaped units; count unmatched segments.

    Hunk counters determine where file-like source lines belong. Every retained
    hunk carries its own exact file headers. Unsupported text remains omitted.
    """
    headers = {}
    binary = {}
    for path in paths:
        for before, after in ((f'a/{path}', f'b/{path}'), ('/dev/null', f'b/{path}'),
                              (f'a/{path}', '/dev/null')):
            headers[(f'--- {before}\n', f'+++ {after}\n')] = path
        binary[f'Binary difference: {path}\n'] = path
    from_headers = {pair[0] for pair in headers}
    path_set = set(paths)

    def ambiguous_tail(line):
        # difflib omits a missing source LF without inserting a marker. A final
        # context line can therefore swallow the next file/mode/binary record.
        # These suffixes are ambiguous even if they could be literal source.
        start = line.rfind('--- ')
        if start > 0 and line[start:] in from_headers:
            return True
        start = line.rfind('mode ')
        if start > 0 and _mode_path(line[start:], path_set) is not None:
            return True
        start = line.rfind('Binary difference: ')
        return start > 0 and line[start:] in binary

    # Split only at LF: splitlines() also treats source U+2028 as a boundary.
    lines = [line + '\n' for line in text.split('\n')[:-1]]
    if text and not text.endswith('\n'):
        lines.append(text.rsplit('\n', 1)[-1])
    fragments, unparsed = [], 0
    current = None
    pending_header = False
    index = 0
    while index < len(lines):
        line = lines[index]
        pair = tuple(lines[index:index + 2])
        if pair in headers:
            unparsed += pending_header
            current = (headers[pair], ''.join(pair))
            pending_header = True
            index += 2
            continue
        if line in binary:
            unparsed += pending_header
            fragments.append({'path': binary[line], 'kind': 'binary', 'text': line})
            current = None
            pending_header = False
            index += 1
            continue
        mode_path = _mode_path(line, path_set)
        if mode_path is not None:
            unparsed += pending_header
            fragments.append({'path': mode_path, 'kind': 'mode', 'text': line})
            current = None
            pending_header = False
            index += 1
            continue
        match = _HUNK.fullmatch(line)
        if current and match:
            old, new = int(match[2] or 1), int(match[4] or 1)
            # A nonempty range starts at one or later; an empty range may use 0.
            valid = (not old or int(match[1]) > 0) and (not new or int(match[3]) > 0)
            end = index + 1
            while valid and (old or new) and end < len(lines):
                body = lines[end]
                if not body.endswith('\n') or body[:1] not in (' ', '-', '+') or ambiguous_tail(body):
                    valid = False
                    break
                old -= body[0] in (' ', '-')
                new -= body[0] in (' ', '+')
                valid = old >= 0 and new >= 0
                end += 1
            if valid and old == 0 and new == 0:
                fragments.append({'path': current[0], 'kind': 'hunk',
                                  'text': current[1] + ''.join(lines[index:end])})
                pending_header = False
                index = end
                continue
            # Never emit the prefix of a malformed hunk. Require fresh file
            # headers before parsing more hunk text after this loss of framing.
            unparsed += 1
            current = None
            pending_header = False
            index = max(index + 1, end)
            continue
        unparsed += 1 + pending_header
        current = None
        pending_header = False
        index += 1
    return fragments, unparsed + pending_header


def candidate_overview(candidate, byte_limit, patch_history=None):
    """Return complete records within overview_bytes, or None if none fit.

    Paths take priority, then complete historical reasons, diff units and optional
    hash/mode metadata. Historical reasons never authorize current source edits.
    Paths and diff text are never sliced. diff_unparsed counts
    unmatched lines or invalid hunk segments, separately from budget omissions.
    """
    changes = _changes(candidate)
    history=patch_history or {}
    records=history.get('records',[])
    has_history=bool(records or history.get('omitted_records') or history.get('legacy_records'))
    if not changes and not has_history:
        return None
    fragments, unparsed = _diff_units(candidate.get('diff', ''), [item['path'] for item in changes])
    result = {'candidate_sha256': candidate.get('candidate_sha256'), 'target_build': 'unverified',
              'grants_source_observation': False, 'changes': [],
              'modified_paths_total': len(changes), 'omitted_paths': len(changes),
              'diff_fragments': [], 'diff_fragments_omitted': len(fragments), 'diff_unparsed': unparsed}
    if has_history:
        result['edit_history']={'records':[],'retained_records':len(records),'omitted_records':len(records),
            'storage_omitted_records':history.get('omitted_records',0),'legacy_records':history.get('legacy_records',0),
            'scope':'historical_successful_transactions','grants_source_observation':False}
    if overview_bytes(result) > byte_limit:
        return None
    for record in changes:
        result['omitted_paths'] -= 1
        result['changes'].append({'path': record['path'], 'kind': record['kind']})
        if overview_bytes(result) <= byte_limit:
            continue
        result['changes'].pop()
        result['omitted_paths'] += 1
    if has_history:
        for row in reversed(records):
            if len(result['edit_history']['records'])>=4:break
            record=deepcopy({k:v for k,v in row.items() if k!='hypothesis_snapshots'})
            record['omitted_hypothesis_snapshots']=len(row.get('hypothesis_snapshots',[]))
            result['edit_history']['records'].append(record)
            result['edit_history']['omitted_records']-=1
            if overview_bytes(result)>byte_limit:
                result['edit_history']['records'].pop()
                result['edit_history']['omitted_records']+=1
    for fragment in fragments:
        result['diff_fragments'].append(fragment)
        result['diff_fragments_omitted'] -= 1
        if overview_bytes(result) > byte_limit:
            result['diff_fragments'].pop()
            result['diff_fragments_omitted'] += 1
    full_records = {record['path']: record for record in changes}
    for index, minimal in enumerate(result['changes']):
        result['changes'][index] = full_records[minimal['path']]
        if overview_bytes(result) > byte_limit:
            result['changes'][index] = minimal
    return result
