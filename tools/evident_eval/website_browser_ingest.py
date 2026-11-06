"""Publish verified local browser observations to the file-based official adapter."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import parse_qs

from . import case_catalog as catalog
from .official_validation import _intent_identity, _write, digest
from .platform_rounds import official_url, writer
from .validation_feedback import MAX_LOG_BYTES, SOURCE_KINDS


JSON_LIMIT = 8 * 1024 * 1024
TERMINAL_CASES = (
    'succeeded', 'failed', 'invalid_worktree', 'invalid_patch', 'timeout',
    'infrastructure_error', 'system_error', 'cancelled',
)
TERMINAL_RUNS = ('completed', 'cancelled', 'system_error')


def _bytes(path, limit):
    path = catalog.plain(path)
    catalog.need(path.is_file(), 'browser_observation_file_required')
    with path.open('rb') as stream:
        data = stream.read(limit + 1)
    catalog.need(0 < len(data) <= limit, 'browser_observation_size_limit')
    return data


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _archive(path, data):
    """Each member is replace-once under the receipt writer lock."""
    path = catalog.plain(path)
    if path.exists():
        catalog.need(_bytes(path, len(data)) == data, 'browser_observation_archive_changed')
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.ingest-', delete=False) as stream:
            temporary = Path(stream.name)
            try:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            except BaseException:
                stream.close()
                temporary.unlink(missing_ok=True)
                raise
        try:
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
    return dict(path=str(path), bytes=len(data), sha256=_sha(data))


def _api_url(value, task_id, suffix, query):
    parsed = official_url(value, f'api/development-validations/{task_id}/{suffix}')
    catalog.need(not parsed.fragment and parse_qs(parsed.query, keep_blank_values=True) == query,
                 'browser_evidence_url_query_mismatch')


def _intent(intent_path):
    intent_path = catalog.plain(intent_path)
    value = json.loads(_bytes(intent_path, JSON_LIMIT))
    payload = {key: field for key, field in value.items() if key not in ('intent_id', 'intent_sha256')}
    identity = _intent_identity(payload)
    catalog.need(value['schema'] == 'buildbench-official-intent-v1' and value['simulation'] is False
                 and identity == value['intent_id'] and digest(payload) == value['intent_sha256']
                 and intent_path.name == identity[:24]+'.json', 'browser_intent_identity_mismatch')
    return value


def _validate_run(intent, run, cases, case_source_url):
    catalog.need(run.get('schema_version') == cases.get('schema_version') == '0.1',
                 'browser_observation_schema_mismatch')
    task_id = run.get('run_id', '')
    catalog.need(isinstance(task_id, str) and re.fullmatch(r'DV-[A-Za-z0-9_-]{1,90}', task_id)
                 and run.get('development_only') is True and run.get('leaderboard_impact') == 'none'
                 and isinstance(run.get('status'), str) and run['status'], 'browser_run_identity_required')
    _api_url(case_source_url, task_id, 'cases', {'limit':['200'], 'offset':['0']})
    bundle = run.get('bundle') or {}
    catalog.need(bundle.get('sha256') == intent['bundle_sha256']
                 and type(bundle.get('size_bytes')) is int
                 and all(row['bundle']['bytes'] == bundle['size_bytes'] for row in intent['candidates']),
                 'browser_bundle_identity_mismatch')
    catalog.need((run.get('suite') or {}).get('suite_id') == intent['suite'], 'browser_suite_identity_mismatch')
    ids = [row['case_id'] for row in cases['cases']]
    expected = {row['case_id'] for row in intent['candidates']}
    catalog.need(len(ids) == len(expected) and set(ids) == expected and cases.get('total') == len(ids)
                 and (run.get('progress') or {}).get('total') == len(ids), 'browser_case_set_mismatch')
    return task_id


def _case_row(raw, candidate, task_id):
    status = raw.get('status')
    platform_attempt = raw.get('attempt')
    catalog.need(isinstance(status, str) and status and type(platform_attempt) is int
                 and platform_attempt >= 0, 'browser_case_status_or_attempt_invalid')
    steps = raw.get('steps')
    catalog.need(isinstance(steps, list) and all(isinstance(step.get('name'), str)
                 and isinstance(step.get('status'), str) for step in steps), 'browser_case_steps_invalid')
    by_name = {step['name']: step['status'] for step in steps}
    catalog.need(len(by_name) == len(steps), 'browser_case_steps_invalid')
    target = by_name.get('Target build')
    row = {key: candidate[key] for key in ('case_id', 'round', 'candidate_sha256', 'original_sha256')}
    if 'attempt' in candidate:
        row['attempt'] = candidate['attempt']
    row.update(status=status, raw_status=status, platform_attempt=platform_attempt, steps=steps,
               message=raw.get('message'), duration_seconds=raw.get('duration_seconds'),
               log_available=(raw.get('log') or {}).get('available') is True,
               phase='target_build' if target == 'failed' else 'unknown')
    if status == 'succeeded' and target == by_name.get('Artifact verification') == 'succeeded':
        row['artifact_evidence'] = dict(verified=True, task_id=task_id, candidate_sha256=row['candidate_sha256'])
    return row


def _case_log(entry, row, task_id, archive):
    _api_url(entry['source_url'], task_id, f"cases/{row['case_id']}/log", {'download':['1']})
    path = catalog.plain(entry['path'])
    on_wsl_data_drive = archive.is_relative_to(Path('/mnt/d'))
    catalog.need((os.name != 'nt' or path.drive.lower() == 'd:')
                 and (not on_wsl_data_drive or path.is_relative_to(Path('/mnt/d'))),
                 'browser_log_data_drive_required')
    data = _bytes(path, MAX_LOG_BYTES)
    scope = entry.get('completeness')
    catalog.need(row['log_available'] and scope in ('public_excerpt', 'truncated')
                 and type(entry.get('bytes')) is int and entry['bytes'] == len(data)
                 and entry.get('sha256') == _sha(data), 'browser_log_identity_mismatch')
    analyst = entry.get('source_failure')
    if analyst is not None:
        fields = ('phase', 'kind', 'location', 'excerpt', 'reason')
        catalog.need(isinstance(analyst, dict) and all(isinstance(analyst.get(key), str)
                     and analyst[key].strip() for key in fields)
                     and analyst['phase'] != 'unknown' and analyst['kind'] in SOURCE_KINDS
                     and row['raw_status'] == 'failed' and row['phase'] == 'target_build'
                     and analyst['location'] in analyst['excerpt']
                     and analyst['excerpt'] in data.decode('utf-8', errors='replace'),
                     'browser_source_failure_evidence_invalid')
        row.update(category='source_failure', phase=analyst['phase'],
                   structured_evidence=dict(kind=analyst['kind'], source='official',
                                            location=analyst['location'], phase=analyst['phase']),
                   evidence_context=dict(excerpt=analyst['excerpt'], reason=analyst['reason']))
    archived = _archive(archive/(digest(row['case_id'])[:16]+'.log'), data)
    row['log'] = dict(archived, completeness=scope, source_url=entry['source_url'])


def _check_previous(path, intent, task_id, run, rows):
    previous = json.loads(_bytes(path, JSON_LIMIT))
    catalog.need(previous.get('task_id') == task_id
                 and all(previous.get(key) == intent[key] for key in ('intent_id', 'intent_sha256')),
                 'browser_previous_receipt_identity_mismatch')
    catalog.need(previous['status'] not in TERMINAL_RUNS or previous['status'] == run['status'],
                 'browser_terminal_run_changed')
    prior_cases = {row['case_id']: row for row in previous['cases']}
    for row in rows:
        prior = prior_cases.get(row['case_id'], {})
        prior_status = prior.get('raw_status', prior.get('status'))
        if prior_status in TERMINAL_CASES:
            catalog.need(prior_status == row['raw_status']
                         and prior.get('platform_attempt', row['platform_attempt']) == row['platform_attempt']
                         and (not prior.get('artifact_evidence') or row.get('artifact_evidence')),
                         'browser_terminal_case_changed')
        if (not row.get('log') and prior.get('log') and prior_status == row['raw_status']
                and prior.get('platform_attempt') == row['platform_attempt']):
            catalog.check_ref(prior['log'], [path.parent])
            for key in ('log', 'category', 'phase', 'structured_evidence', 'evidence_context'):
                if key in prior:
                    row[key] = prior[key]


def ingest(intent_path, run_path, cases_path, receipts_root, *, case_source_url, logs_path=None):
    """Verify an operator's browser capture and publish a canonical local receipt."""
    intent = _intent(intent_path)
    raw_run, raw_cases = (_bytes(path, JSON_LIMIT) for path in (run_path, cases_path))
    run, cases = (json.loads(data) for data in (raw_run, raw_cases))
    task_id = _validate_run(intent, run, cases, case_source_url)
    candidates = {row['case_id']: row for row in intent['candidates']}
    rows = {raw['case_id']: _case_row(raw, candidates[raw['case_id']], task_id) for raw in cases['cases']}
    raw_logs = _bytes(logs_path, JSON_LIMIT) if logs_path is not None else None
    logs = json.loads(raw_logs)['logs'] if raw_logs else []
    catalog.need(isinstance(logs, list), 'browser_log_manifest_invalid')
    log_ids = [entry['case_id'] for entry in logs]
    catalog.need(len(log_ids) == len(set(log_ids)) and set(log_ids) <= set(rows), 'browser_log_case_set_mismatch')
    root = catalog.plain(receipts_root)
    root.mkdir(parents=True, exist_ok=True)
    identity = intent['intent_id']
    snapshot = digest(dict(run=_sha(raw_run), cases=_sha(raw_cases), logs=_sha(raw_logs) if raw_logs else None,
                           cases_url=case_source_url, intent=identity))
    archive = root/'observations'/identity[:16]/snapshot[:24]
    path = catalog.plain(root/(identity+'.json'))
    with writer(root):
        for peer in root.glob('*.json'):
            if peer != path and re.fullmatch(r'[0-9a-f]{64}\.json', peer.name):
                catalog.need(json.loads(_bytes(peer, JSON_LIMIT)).get('task_id') != task_id,
                             'browser_task_already_bound_to_other_intent')
        for entry in logs:
            _case_log(entry, rows[entry['case_id']], task_id, archive)
        if path.exists():
            _check_previous(path, intent, task_id, run, rows.values())
        observation = dict(case_source_url=case_source_url,
                           run=_archive(archive/'run.json', raw_run), cases=_archive(archive/'cases.json', raw_cases))
        if raw_logs is not None:
            observation['log_manifest'] = _archive(archive/'logs.json', raw_logs)
        receipt = {key: intent[key] for key in ('intent_id', 'intent_sha256', 'bundle_sha256', 'experiment_id')}
        receipt.update(task_id=task_id, status=run['status'], cases=list(rows.values()), observation=observation)
        if not path.exists() or json.loads(_bytes(path, JSON_LIMIT)) != receipt:
            _write(path, receipt)
    return dict(receipt_path=str(path), task_id=task_id, case_count=len(rows))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('intent', 'run', 'cases', 'receipts', 'case-source-url'):
        parser.add_argument('--'+option, required=True)
    parser.add_argument('--logs')
    args = parser.parse_args(argv)
    result = ingest(args.intent, args.run, args.cases, args.receipts,
                    case_source_url=args.case_source_url, logs_path=args.logs)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
