"""Offline development statistics, independent of Agent execution and scoring.

Callers supply identity-verified evidence and a review of the *current cumulative*
diff against pristine source. Historical flags are retained by callers as audit
evidence, never treated here as a permanent verdict on a later candidate.
No model, validator, upload, workspace or ledger operations occur in this module.
"""


def classify_pass(row):
    """Partition an observed development pass; never rewrite its official status."""
    if row.get('official_passed') is not True:
        return None
    if (row.get('candidate_bound') is not True
            or row.get('source_comparison_verified') is not True
            or type(row.get('cumulative_modified')) is not bool):
        return 'unverified_pass'
    if not row['cumulative_modified']:
        return 'unchanged_pass'
    review = row.get('current_review') or {}
    if review.get('candidate_identity_matches') is not True:
        return 'unverified_pass'
    status = review.get('status')
    if status == 'not_passed':
        return 'modified_local_rejected'
    if status == 'pending':
        return 'modified_quality_pending'
    if status != 'passed':
        return 'unverified_pass'
    execution = row.get('agent_completed'), row.get('delivery_verified')
    if any(value is False for value in execution):
        return 'modified_local_rejected'
    if any(value is not True for value in execution):
        return 'unverified_pass'
    return 'local_confirmed_fix'


def summarize(case_ids, records, through_round):
    """Count each Case once, using its latest successful candidate through N.

    Nonpassing later observations do not erase an earlier real development pass.
    A newer successful candidate gets a fresh cumulative quality classification.
    An unexecuted requested round is explicitly incomplete, not a final score.
    """
    if len(set(case_ids)) != len(case_ids) or through_round not in (1, 2, 3):
        raise ValueError('invalid_case_list_or_round')
    known = set(case_ids)
    seen = set()
    eligible = []
    for row in records:
        key = row.get('case_id'), row.get('round')
        if (key[0] not in known or type(key[1]) is not int
                or key[1] not in (1, 2, 3) or key in seen):
            raise ValueError('duplicate_foreign_or_invalid_case_round')
        seen.add(key)
        if key[1] <= through_round:
            eligible.append(row)
    latest, passed = {}, {}
    for row in sorted(eligible, key=lambda value: value['round']):
        cid = row['case_id']
        latest[cid] = row
        if row.get('official_passed') is True:
            passed[cid] = row
    mapping = {'unchanged_pass': 'unchanged_passes',
               'local_confirmed_fix': 'local_confirmed_fixes',
               'modified_quality_pending': 'modified_quality_pending',
               'modified_local_rejected': 'modified_local_rejected',
               'unverified_pass': 'unverified_passes'}
    counts = dict.fromkeys(mapping.values(), 0)
    selections = []
    states = {}
    for cid in case_ids:
        state = latest.get(cid, {}).get('local_state', 'not_run')
        states[state] = states.get(state, 0) + 1
        if cid in passed:
            row = passed[cid]
            category = classify_pass(row)
            counts[mapping[category]] += 1
            selections.append({'case_id': cid, 'round': row['round'],
                               'candidate_id': row.get('candidate_id'), 'category': category})
    assert sum(counts.values()) == len(passed)
    executed = any(row['round'] == through_round for row in eligible)
    round_runs = sum(row['round'] == through_round for row in eligible)
    terminal = {'passed', 'source_failed', 'build_failed', 'environment_issue', 'timeout',
                'delivery_failed', 'official_failed'}
    return {'through_round': through_round, 'denominator': len(case_ids),
            'official_passes': len(passed), **counts,
            'passed_candidates': selections,
            'local_states': {**dict.fromkeys(('passed', 'build_failed', 'environment_issue',
                'timeout', 'delivery_failed', 'building', 'queued', 'not_run', 'unknown'), 0), **states},
            'unrun_cases': states.get('not_run', 0),
            'unrun_cases_scope': 'no episode at any round through N',
            'requested_round_run_cases': round_runs,
            'requested_round_not_run_cases': len(case_ids) - round_runs,
            'requested_round_executed': executed,
            'complete': executed and len(latest) == len(case_ids)
                        and all(state in terminal for state in states)}
