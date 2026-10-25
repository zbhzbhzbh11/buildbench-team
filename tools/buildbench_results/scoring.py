"""Independent local and official reducers. Unknowns never become successes."""
from collections import Counter, defaultdict
from urllib.parse import parse_qs, urlparse

from .identity import digest, identity_digest, is_sha, timestamp, validate_config

CHECKS = ('allowed_change', 'delivery', 'clean_replay', 'clean_build', 'recipe', 'artifacts', 'required_checks', 'policy')
BLOCKERS = {'environment', 'materials', 'infrastructure'}
FAILURES = {'source_build', 'source_test', 'artifact', 'policy', 'agent', 'delivery', 'no_fix'}
OFFICIAL_FAILURES = {'failed', 'unresolvable', 'no_fix', 'agent_error', 'timeout', 'invalid_patch'}
OFFICIAL_PENDING = {'queued', 'pending', 'running', 'not_uploaded', 'unknown', 'infrastructure_error'}


def _issue(issues, code, event=None, **details):
    item = {'code': code, **details}
    if isinstance(event, dict):
        item.update({k: event[k] for k in ['case_id', 'round', 'receipt_id', 'raw_status', '_source'] if k in event})
    if item not in issues:
        issues.append(item)


def _check(row, name, snapshot):
    check = row.get('checks', {}).get(name, {})
    if not isinstance(check, dict) or not snapshot.verify(check.get('evidence')):
        return 'unknown'
    return check.get('status') if check.get('status') in {'passed', 'failed', 'unknown'} else 'unknown'


def _round_result(row, snapshot, issues):
    candidate = row.get('candidate')
    if not isinstance(candidate, dict):
        candidate = {}
    checks = {name: _check(row, name, snapshot) for name in CHECKS}
    legal = candidate.get('legal_delivery') is True and checks['delivery'] == 'passed' and is_sha(candidate.get('tree_sha256')) and is_sha(candidate.get('dsc_sha256'))
    build_bound = legal and row.get('build_candidate_sha256') == candidate.get('tree_sha256')
    if not build_bound and row.get('build_candidate_sha256'):
        _issue(issues, 'build_candidate_identity_mismatch', row)
    origin = candidate.get('origin') == 'current_agent'
    all_passed = all(v == 'passed' for v in checks.values())
    unmodified = build_bound and origin and candidate.get('net_modified') is False and all(checks[k] == 'passed' for k in ('clean_build','recipe','artifacts','required_checks'))
    passed = build_bound and origin and candidate.get('net_modified') is True and all_passed
    failure = row.get('failure')
    trustworthy_failure = isinstance(failure, dict) and failure.get('category') in BLOCKERS | FAILURES and snapshot.verify(failure.get('evidence'))
    if passed and trustworthy_failure:
        _issue(issues, 'contradictory_local_evidence', row)
        passed = False
        trustworthy_failure = False
    missing = [k for k, v in checks.items() if v == 'unknown']
    if not passed and not unmodified and not trustworthy_failure:
        _issue(issues, 'required_local_evidence_pending', row, missing_checks=missing,
               candidate_origin=candidate.get('origin'), legal_delivery=legal)
    return {'event': row, 'checks': checks, 'legal': legal, 'passed': passed,
            'unmodified': unmodified, 'failure': failure if trustworthy_failure else None}


def _official(rows, selected, snapshot, issues):
    history = sorted({digest(r): r for r in rows}.values(), key=lambda r: (r.get('observed_at',''), r.get('receipt_id',''), digest(r)))
    valid = []
    for row in history:
        candidate = selected['event'].get('candidate', {}) if selected else {}
        if not selected or row.get('candidate_sha256') != candidate.get('tree_sha256') or row.get('dsc_sha256') != candidate.get('dsc_sha256'):
            _issue(issues, 'official_candidate_not_selected_or_unbound', row)
            continue
        parsed = urlparse(row.get('source_url', ''))
        task = row.get('task_id')
        if not isinstance(task, str) or not task or (parsed.scheme, parsed.netloc, parsed.path) != ('https', 'matrix.cstcloud.cn', '/build-bench/development-validation-run.html') or parse_qs(parsed.query).get('run') != [task]:
            _issue(issues, 'official_source_task_mismatch', row)
            continue
        if not isinstance(row.get('receipt_id'), str) or not row['receipt_id'] or type(row.get('revision')) is not int or row['revision'] < 1 or not snapshot.verify(row.get('evidence')):
            _issue(issues, 'official_receipt_evidence_pending', row)
            continue
        valid.append(row)
    if not valid:
        return {'status': 'unknown' if rows else 'not_uploaded', 'raw_status': None, 'history': history, 'latest': None}
    by_id = defaultdict(list)
    for row in valid:
        by_id[row['receipt_id']].append(row)
    if any(len(v) != 1 for v in by_id.values()):
        _issue(issues, 'official_receipt_id_conflict', valid[0])
        return {'status': 'unknown', 'raw_status': None, 'history': history, 'latest': None}
    by_id = {k: v[0] for k, v in by_id.items()}
    replaced = set()
    bad_chain = False
    for row in valid:
        parent_id = row.get('supersedes')
        if parent_id is None:
            continue
        parent = by_id.get(parent_id)
        if not parent or row['revision'] <= parent['revision'] or timestamp(row['observed_at']) < timestamp(parent['observed_at']):
            bad_chain = True
        if parent_id in replaced:
            bad_chain = True
        replaced.add(parent_id)
    leaves = [row for row in valid if row['receipt_id'] not in replaced]
    if bad_chain or len(leaves) != 1:
        _issue(issues, 'official_correction_chain_conflict', valid[0])
        return {'status': 'unknown', 'raw_status': None, 'history': history, 'latest': None}
    latest = leaves[0]
    raw = latest.get('raw_status')
    status = raw if raw in OFFICIAL_FAILURES | OFFICIAL_PENDING | {'succeeded'} else 'unknown'
    if status == 'unknown':
        _issue(issues, 'unknown_official_raw_status', latest)
    return {'status': status, 'raw_status': raw, 'history': history, 'latest': latest}


def summarize(config, events, snapshot):
    validate_config(config)
    issues = []
    scope = {c['case_id']: c for c in config['cases']}
    identity = identity_digest(config)
    grouped = defaultdict(list)
    rejected = []
    cutoff = timestamp(config['statistics_cutoff'])
    for row in {digest(e): e for e in events}.values():
        code = None
        if not isinstance(row, dict) or row.get('schema_version') != 'buildbench.result-event.v1' or row.get('kind') not in {'round','case','official','environment'}:
            code = 'unknown_event_schema_or_kind'
        elif row.get('experiment_id') != config['experiment_id'] or row.get('identity_sha256') != identity:
            code = 'event_experiment_identity_mismatch'
        elif row.get('case_id') not in scope:
            code = 'event_case_outside_frozen_set'
        elif row.get('source_sha256') != scope[row['case_id']]['source_sha256']:
            code = 'event_original_source_mismatch'
        else:
            try:
                if timestamp(row.get('observed_at')) > cutoff:
                    code = 'event_after_cutoff'
            except (ValueError, TypeError):
                code = 'event_time_unknown'
        if code:
            _issue(issues, code, row)
            rejected.append(row)
        else:
            grouped[row['case_id']].append(row)
    case_results = []
    for cid, case in sorted(scope.items()):
        rows = grouped[cid]
        raw_rounds = [r for r in rows if r['kind'] == 'round']
        per_round = defaultdict(list)
        bad_round = False
        for row in raw_rounds:
            n = row.get('round')
            if type(n) is not int or not 1 <= n <= config['identity']['round_limit'] or row.get('original_tree_sha256') != case['original_tree_sha256']:
                _issue(issues, 'round_identity_or_limit_mismatch', row)
                bad_round = True
                continue
            per_round[n].append(row)
        if any(len(v) > 1 for v in per_round.values()):
            _issue(issues, 'conflicting_round_observations', {'case_id': cid})
            bad_round = True
        evaluated = [_round_result(v[0], snapshot, issues) for _, v in sorted(per_round.items())]
        if evaluated:
            numbers = sorted(per_round)
            if numbers != list(range(1, max(numbers)+1)):
                _issue(issues, 'round_history_gap', {'case_id': cid})
                bad_round = True
            for previous, current in zip(evaluated, evaluated[1:]):
                expected = previous['event'].get('candidate', {}).get('tree_sha256')
                if current['event'].get('previous_candidate_sha256') != expected:
                    _issue(issues, 'round_previous_candidate_unbound', current['event'])
                    bad_round = True
        selected = next((r for r in evaluated if r['passed']), None)
        if selected is None:
            selected = next((r for r in reversed(evaluated) if r['legal']), None)
        if selected and selected['passed'] and any(r['failure'] is None and not r['unmodified'] and not r['passed'] for r in evaluated if r['event']['round'] < selected['event']['round']):
            _issue(issues, 'earlier_selection_evidence_pending', selected['event'])
            bad_round = True
        lifecycle = [r for r in rows if r['kind'] == 'case' and snapshot.verify(r.get('evidence'))]
        latest_lifecycle = max(lifecycle, key=lambda r: r['observed_at'], default={})
        ended = latest_lifecycle.get('lifecycle') == 'ended'
        if evaluated and evaluated[-1]['event']['round'] == config['identity']['round_limit']:
            ended = True
        last = evaluated[-1] if evaluated else None
        category, reasons = 'Q', []
        if bad_round:
            reasons = ['轮次身份、历史或观察冲突，待核对']
        elif selected and selected['passed']:
            category = 'L'
            reasons = ['全部必需本地计分证据通过']
        elif last and last['failure'] and last['failure']['category'] in BLOCKERS:
            category = 'B'
            reasons = [last['failure']['category']+': '+str(last['failure'].get('reason', ''))]
        elif last and ended and (last['failure'] or last['unmodified']):
            category = 'F'
            reasons = ['未修改构建通过' if last['unmodified'] else last['failure']['category']+': '+str(last['failure'].get('reason', ''))]
        else:
            reasons = ['仍可续轮或尚未结束' if last and last['failure'] else '未运行、运行中或必需证据待定']
        official = _official([r for r in rows if r['kind'] == 'official'], None if bad_round else selected, snapshot, issues)
        env_rows = [r for r in rows if r['kind'] == 'environment' and snapshot.verify(r.get('evidence'))]
        env = max(env_rows, key=lambda r: r['observed_at'], default={})
        usable = env.get('usable') is True and env.get('route_kind') in {'official_exact', 'local_substitute', 'uncalibrated'} and env.get('route_kind') != 'uncalibrated'
        case_results.append({**case, 'local_category': category, 'reasons': reasons,
                             'selected_round': selected['event']['round'] if selected and not bad_round else None,
                             'selected_candidate': selected['event']['candidate'] if selected and not bad_round else None,
                             'rounds': sorted(raw_rounds, key=lambda r: (r.get('round', 0), digest(r))),
                             'checks': selected['checks'] if selected else {},
                             'unmodified_passed': any(r['unmodified'] for r in evaluated) and not bad_round,
                             'environment_usable': usable, 'environment_route': env.get('route_kind', 'unknown'),
                             'official_status': official['status'], 'official_raw_status': official['raw_status'],
                             'official_history': official['history'], 'official_latest': official['latest'],
                             'lifecycle_observations': lifecycle})
    categories = Counter(c['local_category'] for c in case_results)
    counts = {'N': len(scope), **{k: categories[k] for k in 'LFBQ'},
              'E': sum(c['environment_usable'] for c in case_results), 'T': categories['L']+categories['F'],
              'S': sum(c['official_status'] == 'succeeded' for c in case_results),
              'unmodified_passed': sum(c['unmodified_passed'] for c in case_results)}
    assert counts['L']+counts['F']+counts['B']+counts['Q'] == counts['N']
    official_counts = dict(sorted(Counter(c['official_status'] for c in case_results).items()))
    progress = bool(counts['B'] or counts['Q'] or any(c['official_status'] in OFFICIAL_PENDING for c in case_results))
    return {'schema_version': 'buildbench.summary.v1', 'experiment_id': config['experiment_id'],
            'identity_sha256': identity, 'frozen_identity': config['identity'], 'case_set_sha256': config['case_set_sha256'],
            'statistics_cutoff': config['statistics_cutoff'], 'simulation': config['simulation'],
            'report_status': '当前进度' if progress else '固定开发集合统计', 'counts': counts,
            'official_counts': official_counts, 'cases': case_results, 'rejected_records': rejected,
            'issues': sorted(issues+snapshot.issues, key=lambda x: digest(x))}
