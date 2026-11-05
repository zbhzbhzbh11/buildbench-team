"""Bounded source-only delivery checks, independent of package identities."""
import re
from difflib import SequenceMatcher
from pathlib import PurePosixPath

from .build_contracts import relevant
from .common import AgentError, digest

OPTION = re.compile(r'(?<![\w-])-(?:m|f|W)[A-Za-z][A-Za-z0-9_=+.,-]*')
REJECTED = re.compile(r'unrecognized|unknown (?:(?:warning|command[- ]line) )?(?:argument|option)|unsupported|not supported', re.I)


def check_options(prepared, tools, log_rows, guides):
    """An option needs independent observed support before entering a recipe.

    Presence is a necessary provenance check, never proof of compiler support.
    Candidate-authored text cannot bootstrap its own option evidence.
    """
    wanted = set()
    for change in prepared:
        if relevant(change['path']):
            before = (change['before_bytes'] or b'').decode('utf-8')
            after = change['after_bytes'].decode('utf-8')
            wanted.update(set(OPTION.findall(after)) - set(OPTION.findall(before)))
    if not wanted:
        return
    supporting = set()
    rejected = set()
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
        for start, end in observed['ranges']:
            for line in text[start:end].splitlines():
                (rejected if REJECTED.search(line) else supporting).update(OPTION.findall(line))
    for guide in guides:
        supporting.update(OPTION.findall(guide['diagnostic'] + ' ' + ' '.join(guide['symptoms'])))
    missing = sorted(wanted - supporting | wanted & rejected)
    if missing:
        error = AgentError('New compiler options require observed support and compatible target-toolchain evidence')
        error.refusal = {
            'error_code': 'build_option_evidence_required', 'options': missing,
            'contradicted_options': sorted(wanted & rejected), 'retryable': True,
            'suggested_next_action': 'Inspect existing compiler configuration or matching offline guidance for '
                'the exact option and target version. Otherwise choose a source-supported repair. '
                'Do not create evidence files or repeat an unsupported option. No edit was applied.'}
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


def missing_source_review(checks, tools, modified_paths):
    return [row for row in checks.get('review_ranges',[])
            if row['path'] in modified_paths
            and not tools._covered(row['path'],row['sha256'],row['offset'],row['end_offset'])]


def candidate_audit(tools, candidate):
    changes=[]
    for path in candidate['modified_paths']:
        data,_,_=tools._text(path)
        before=tools.store.baseline_content(path) if path in tools.store.baseline else None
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
