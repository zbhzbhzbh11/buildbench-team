"""Evidence-qualified comparisons; never convert missing validation into failure.

Callers must establish grade and same_candidate from package, upload association,
source roundtrip and executed input evidence. This module does not infer identity
from Case names, Agent versions, or matching outcomes.
"""
from collections import Counter

COMBINATIONS = ('local_pass_official_pass', 'local_pass_official_fail',
                'local_fail_official_pass', 'local_fail_official_fail')
LOCAL = {'success': True, 'build_failed': False, 'timeout': False}
OFFICIAL = {'passed': True, 'failed': False, 'timeout': False}


def assess_pair(record):
    result = dict(record, eligible=False, combination=None)
    if record.get('evidence_grade') != 1 or record.get('same_candidate') is not True:
        reason = 'candidate_identity_not_verified'
    elif not record.get('source_fingerprint') or not record.get('run_id'):
        reason = 'missing_source_or_task_identity'
    elif record.get('local_status') not in LOCAL:
        reason = 'local_not_build_verdict'
    elif record.get('official_status') not in OFFICIAL:
        reason = 'official_not_build_verdict'
    else:
        local = 'pass' if LOCAL[record['local_status']] else 'fail'
        official = 'pass' if OFFICIAL[record['official_status']] else 'fail'
        result.update(eligible=True, combination=f'local_{local}_official_{official}')
        reason = None
    result['exclusion'] = reason
    return result


def summarize(records):
    rows = [assess_pair(row) for row in records]
    paired = [row for row in rows if row['eligible']]
    counts = Counter(row['combination'] for row in paired)
    denominator = len(paired)
    agreed = counts['local_pass_official_pass'] + counts['local_fail_official_fail']
    return {'observations': len(rows), 'eligible_observations': denominator,
            'excluded_observations': len(rows)-denominator,
            'unique_paired_candidates': len({(r['case_id'],r['source_fingerprint']) for r in paired}),
            'unique_paired_cases': len({r['case_id'] for r in paired}),
            'matrix': {key: counts[key] for key in COMBINATIONS},
            'agreement_fraction': None if not denominator else f'{agreed}/{denominator}',
            'exclusions': dict(Counter(r['exclusion'] for r in rows if not r['eligible'])),
            'denominator_note': 'Historical task-candidate observations, not independent trials or current-validator accuracy. Repeated candidates and unique Cases are counted separately.'}
