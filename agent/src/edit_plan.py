"""Prepare disjoint replacements against one immutable observed source version."""
from dataclasses import dataclass

from .common import AgentError, digest


@dataclass(frozen=True)
class PreparedLocalEdit:
    content: str
    changed_ranges: tuple[tuple[int, int], ...]


class LocalEditError(AgentError):
    def __init__(self, message, code, *, offset=0, end_offset=None, matches=None):
        super().__init__(message)
        self.code, self.offset, self.matches = code, offset, matches
        self.end_offset = end_offset


def prepare_local_edit_group(content: str, version: str, observed_ranges: list[tuple[int, int]],
                             edits: list[dict]) -> PreparedLocalEdit:
    """Observation ranges are caller-owned state, never model-supplied authority."""
    if digest(content.encode('utf-8')) != version:
        raise AgentError('Source SHA-256 precondition is stale')
    if not isinstance(edits, list) or not edits:
        raise AgentError('Expected a nonempty group of local edits')
    spans = []
    for edit in edits:
        if not isinstance(edit, dict) or edit.get('expected_sha256') != version:
            raise AgentError('Source SHA-256 precondition is stale')
        old, new = edit.get('old_text'), edit.get('new_text')
        start = content.find(old) if isinstance(old, str) and old else -1
        second = content.find(old, start + 1) if start >= 0 else -1
        if start < 0 or second >= 0 or not isinstance(new, str):
            matches = int(start >= 0)
            cursor = second
            while cursor >= 0:
                matches += 1
                cursor = content.find(old, cursor + 1)
            raise LocalEditError('Local edit requires one exact unique nonempty match',
                                 'source_edit_match_not_unique', offset=max(0, start), matches=matches)
        end = start + len(old)
        if not any(left <= start and right >= end for left, right in observed_ranges):
            raise LocalEditError('Local edit lacks observation of matching current source',
                                 'source_edit_range_unobserved', offset=start, end_offset=end)
        spans.append((start, end, new))
    spans.sort(key=lambda item: item[0])
    if any(left[1] > right[0] for left, right in zip(spans, spans[1:])):
        raise AgentError('Local edit ranges must not overlap')
    pieces, cursor = [], 0
    for start, end, new in spans:
        pieces.extend((content[cursor:start], new))
        cursor = end
    pieces.append(content[cursor:])
    return PreparedLocalEdit(''.join(pieces), tuple((start, end) for start, end, _ in spans))
