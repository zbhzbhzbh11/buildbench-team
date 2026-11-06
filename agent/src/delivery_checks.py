"""Bounded source-only delivery checks, independent of package identities."""
import re
from collections import defaultdict
from difflib import SequenceMatcher
from pathlib import PurePosixPath

from .build_contracts import relevant
from .common import AgentError, digest
from .recipe_context import recipe_dialect, scoped_recipe_rows

OPTION = re.compile(r'(?<![\w-])-(?:m|f|W)[A-Za-z][A-Za-z0-9_=+.,-]*')
REJECTED = re.compile(r'unrecognized|unknown (?:(?:warning|command[- ]line) )?(?:argument|option)|unsupported|not supported', re.I)


def check_options(prepared, tools, log_rows, guides, prior_modified_paths=()):
    """An option needs independent observed support before entering a recipe.

    Presence is a necessary provenance check, never proof of compiler support.
    Candidate-authored text cannot bootstrap its own option evidence.
    """
    wanted = []
    previous_options = set()
    for change in prepared:
        path = change['path']
        if not relevant(path):
            continue
        previous = defaultdict(list)
        before = (change['before_bytes'] or b'').decode('utf-8')
        after = change['after_bytes'].decode('utf-8')
        for _, _, _, code, conditions in scoped_recipe_rows(path, before):
            for option in OPTION.findall(code):
                previous[option].append(frozenset(conditions))
        previous_options.update(previous)
        for line, _, _, code, conditions in scoped_recipe_rows(path, after):
            scope = frozenset(conditions)
            for option in set(OPTION.findall(code)):
                if not any(old <= scope for old in previous[option]):
                    wanted.append((option, path, line, conditions))
    if not wanted:
        return

    # A prior transaction may have removed the original declaration. Preserve
    # that scope history even when the current candidate no longer has the flag.
    original_scopes = defaultdict(list)
    for path in set(prior_modified_paths) | {change['path'] for change in prepared}:
        if relevant(path) and path in tools.store.baseline:
            original = tools.store.baseline_content(path).decode('utf-8')
            for _, _, _, code, conditions in scoped_recipe_rows(path, original):
                for option in OPTION.findall(code):
                    previous_options.add(option)
                    original_scopes[path, option].append(frozenset(conditions))
    supporting = set()
    rejected = set()
    scoped_support = defaultdict(list)
    for text in log_rows:
        options = set(OPTION.findall(text))
        (rejected if REJECTED.search(text) else supporting).update(options)
    for path, observed in tools._observed.items():
        original = tools.store.baseline.get(path, {})
        if original.get('sha256') != observed['sha256']:
            continue
        _, text, version = tools._text(path)
        if version != observed['sha256']:
            continue
        dialect = recipe_dialect(path)
        for _, start, end, code, conditions in scoped_recipe_rows(path, text):
            if not tools._covered(path, version, start, end):
                continue
            options = set(OPTION.findall(code))
            if REJECTED.search(code):
                rejected.update(options)
            elif dialect:
                for option in options:
                    scoped_support[option].append(frozenset(conditions))
            else:
                supporting.update(options)
    for guide in guides:
        supporting.update(OPTION.findall(guide['diagnostic'] + ' ' + ' '.join(guide['symptoms'])))
    missing = set()
    scope_conflicts = []
    for option, path, line, conditions in wanted:
        scope = frozenset(conditions)
        # Restoring an original use on its own path does not expand that use.
        compatible = any(old <= scope for old in original_scopes[path, option])
        compatible = compatible or any(old <= scope for old in scoped_support[option])
        moved = option in previous_options or bool(scoped_support[option])
        if option in rejected or not (compatible or option in supporting and not moved):
            missing.add(option)
            if moved and not compatible:
                scope_conflicts.append({'option': option, 'path': path, 'line': line,
                                        'conditions': [value[:300] for value in conditions[:8]]})
    if missing:
        scope_change = bool(scope_conflicts)
        error = AgentError('Compiler option has no observed support in its proposed scope' if scope_change else
                           'New compiler options require observed support and compatible target-toolchain evidence')
        error.refusal = {
            'error_code': 'build_option_scope_evidence_required' if scope_change else 'build_option_evidence_required',
            'options': sorted(missing), 'contradicted_options': sorted(missing & rejected),
            'scope_conflicts': scope_conflicts[:8], 'retryable': True,
            'suggested_next_action': (
                'Read an original recipe that uses the option under compatible conditions, or preserve the '
                'original guard. A use in a different branch does not support this placement. No edit was applied.'
                if scope_change else
                'Inspect existing compiler configuration or matching offline guidance for the exact option and '
                'target version. Otherwise choose a source-supported repair. No edit was applied.')}
        raise error


def audit_changes(prepared):
    """Expose concrete review questions without authorizing unseen source."""
    findings = []
    review_ranges = []
    for change in prepared:
        path = change['path']
        before = (change['before_bytes'] or b'').decode('utf-8')
        after = change['after_bytes'].decode('utf-8')
        name = PurePosixPath(path).name.lower()
        if name in {'configure', 'config.h', 'config.status', 'makefile.in'} or 'generated' in before[:500].lower():
            findings.append({'path': path, 'kind': 'generated_artifact',
                'check': 'Trace the maintained input, regeneration order and recipe that consumes this file. '
                         'A later build step may overwrite the edit.'})
        if relevant(path):
            findings.append({'path': path, 'kind': 'build_contract',
                'check': 'Check the complete path from configure to compiler macros, generated identity, build, '
                         'and retained post-build assertions. Verify intended outputs and supported architectures.'})
        if relevant(path) or name in {'config.h', 'config.status'}:
            old_rows, new_rows = before.splitlines(True), after.splitlines(True)
            offsets = [0]
            for line in new_rows:
                offsets.append(offsets[-1]+len(line))
            for tag, _, _, start, end in SequenceMatcher(None, old_rows, new_rows).get_opcodes():
                if tag == 'equal':
                    continue
                if start == end:
                    start, end = max(0,start-1), min(len(new_rows),end+1)
                review_ranges.append({'path':path, 'sha256':digest(change['after_bytes']),
                                      'offset':offsets[start], 'end_offset':offsets[end]})
        if re.search(r'#\s*(?:if|ifdef|ifndef)|-D\w+|-U\w+', before + after):
            findings.append({'path': path, 'kind': 'conditional_behavior',
                'check': 'Check both macro branches, actual compile definitions and caller-visible behavior.'})
    return {'findings': findings[:24], 'omitted_findings': max(0, len(findings)-24),
            'review_ranges':review_ranges,
            'target_validation': 'not_run'}


def missing_source_review(checks, tools):
    return [row for row in checks.get('review_ranges',[])
            if not tools._covered(row['path'],row['sha256'],row['offset'],row['end_offset'])]


def review_reads(checks, tools):
    """Plan ordinary version-checked read_file pages for missing review ranges."""
    from .source_tools import MAX_PAGE_CHARS
    pages = []
    for row in sorted(missing_source_review(checks, tools), key=lambda r: (r['path'], r['offset'])):
        start, end = row['offset'], max(row['offset'] + 1, row['end_offset'])
        observed = tools._observed.get(row['path'], {})
        coverage = observed.get('ranges', []) if observed.get('sha256') == row['sha256'] else []
        gaps = []
        for left, right in coverage:
            if left >= end:
                break
            if start < left:
                gaps.append((start, left))
            start = max(start, right)
        if start < end:
            gaps.append((start, end))
        for start, end in gaps:
            if pages and pages[-1]['path'] == row['path']:
                last = pages[-1]
                if end - last['offset'] <= MAX_PAGE_CHARS:
                    last['limit'] = max(last['limit'], end - last['offset'])
                    continue
            for offset in range(start, end, MAX_PAGE_CHARS):
                pages.append({'path': row['path'], 'offset': offset, 'limit': min(MAX_PAGE_CHARS, end - offset)})
    return pages


def candidate_audit(tools, candidate, prepared=()):
    """Audit the net tree, optionally including a transaction before publication."""
    proposed = {change['path']: change['after_bytes'] for change in prepared}
    changes=[]
    for path in dict.fromkeys([*candidate['modified_paths'], *proposed]):
        data = proposed[path] if path in proposed else tools._text(path)[0]
        before=tools.store.baseline_content(path) if path in tools.store.baseline else None
        if before != data:
            changes.append({'path':path,'before_bytes':before,'after_bytes':data})
    return audit_changes(changes)


def delivery_eligibility(candidate, termination):
    if not candidate['modified_paths']:
        reason = 'no_net_source_change'
    elif termination['kind'] != 'model_finished':
        reason = 'generation_not_completed'
    else:
        reason = 'candidate_ready_for_external_validation'
    return {'eligible': reason == 'candidate_ready_for_external_validation',
            'reason': reason, 'candidate_sha256': candidate['candidate_sha256'],
            'target_validation': 'not_run'}
