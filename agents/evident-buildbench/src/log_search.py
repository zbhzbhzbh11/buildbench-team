"""Bounded, literal search of a feedback log, independent of summary heuristics."""
import hashlib
import json
import pathlib
import re

from .debian_tools import _display_log_line, _log_identity, _log_lines, _ranges

LOG_SEARCH_CHARS = 16000
LOG_SEARCH_MATCHES = 50
LOG_SEARCH_CONTEXT = 2
LOG_SEARCH_LINE_CHARS = 800


def _preview(number, line, pattern):
    if len(line) <= LOG_SEARCH_LINE_CHARS:
        return line, False
    match = pattern.search(line)
    if match is None:
        return _display_log_line(number, line)[0], True
    marker = f' [... line shortened; use read_log({number},{number}) for exact text ...] '
    room = LOG_SEARCH_LINE_CHARS - len(marker) - 8
    first = max(0, min(match.start() - room // 3, len(line) - room))
    return ('... ' if first else '') + line[first:first + room] + marker, True


def search_log(path, query, start=1):
    """Scan all bytes; paginate matches by original line, never by summary windows."""
    if (not isinstance(query, str) or not query.strip() or len(query) > 256
            or query.splitlines() != [query]):
        raise ValueError('invalid_log_query')
    if type(start) is not int or start < 1:
        raise ValueError('invalid_log_search_start')
    pattern = re.compile(re.escape(query), re.I)
    path = pathlib.Path(path)
    hits = []
    count = total = 0
    sha = hashlib.sha256()
    with path.open('rb') as stream:
        identity = _log_identity(stream)
        for number, line in enumerate(_log_lines(stream, sha), 1):
            total = number
            if number >= start and pattern.search(line):
                count += 1
                if len(hits) <= LOG_SEARCH_MATCHES:
                    hits.append(number)
        if identity != _log_identity(stream):
            raise ValueError('log_changed_during_read')
        if start > total + 1:
            raise ValueError('invalid_log_search_start')
        digest = sha.hexdigest()
        candidates = hits[:LOG_SEARCH_MATCHES]
        wanted = {number for hit in candidates
                  for number in range(max(1, hit - LOG_SEARCH_CONTEXT),
                                      min(total, hit + LOG_SEARCH_CONTEXT) + 1)}
        lines = {}
        if wanted:
            stream.seek(0)
            check = hashlib.sha256()
            for number, line in enumerate(_log_lines(stream, check), 1):
                if number in wanted:
                    lines[number] = _preview(number, line, pattern)
            if digest != check.hexdigest() or identity != _log_identity(stream):
                raise ValueError('log_changed_during_read')

    def result(matched):
        selected = {number for hit in matched
                    for number in range(max(1, hit - LOG_SEARCH_CONTEXT),
                                        min(total, hit + LOG_SEARCH_CONTEXT) + 1)}
        shortened = [number for number in sorted(selected) if lines[number][1]]
        return {'path': str(path), 'sha256': digest, 'total_lines': total,
                'query': query, 'searched_range': [start, total] if start <= total else [],
                'scan_complete': True, 'match_count': count, 'matched_lines': list(matched),
                'matches_omitted': count - len(matched),
                'next_start': hits[len(matched)] if len(matched) < count else None,
                'excerpt': '\n'.join(f'{number}: {lines[number][0]}' for number in sorted(selected)),
                'selected_ranges': _ranges(number - 1 for number in selected),
                'truncated_lines': shortened, 'truncated': bool(shortened or len(matched) < count),
                'selection_note': 'Literal matches, not proven causes. No match does not establish missing logs. '
                                  'Continue at next_start when present; read_log returns exact original lines.'}

    accepted = []
    value = result(accepted)
    if len(json.dumps(value, ensure_ascii=False)) > LOG_SEARCH_CHARS:
        raise ValueError('log_search_response_too_small')
    for hit in candidates:
        trial = result(accepted + [hit])
        if len(json.dumps(trial, ensure_ascii=False)) > LOG_SEARCH_CHARS:
            if not accepted:
                raise ValueError('log_search_response_too_small')
            break
        accepted.append(hit)
        value = trial
    return value
