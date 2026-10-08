"""Recheck and export the historical GPT-5.6 Luna fixed 24 cases, offline only.

The original evaluation remains on its feature branch. Read its pinned Git blobs
and reuse its evidence verifier without checking out or changing that branch.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import importlib
import json
import subprocess
import sys
import tempfile
import zipfile
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

SOURCE_COMMIT = 'b4ebbdae84be2d670f9451cb128cda3e5c149d2d'
SUITE_SHA256 = '047fffce69666c2d7711acf25180b4675718f16e375a04c7ca9084e1d33570bc'
DIRECTIONS = ('x86_64-to-aarch64', 'aarch64-to-x86_64')


def digest(path: Path) -> str:
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def save_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + '\n',
                    encoding='utf-8')


def git_blob(repo: Path, name: str) -> bytes:
    return subprocess.check_output(['git', '-C', str(repo), 'show', f'{SOURCE_COMMIT}:{name}'])


def bounded(runs: Path, relative: str, case_id: str) -> Path:
    path = (runs / relative).resolve()
    if not path.is_relative_to((runs / case_id).resolve()):
        raise ValueError('evidence_outside_case:' + relative)
    return path


def aggregate(rows: list[dict], attempts: list[dict], wilson) -> dict:
    result = {}
    for direction in (*DIRECTIONS, 'overall'):
        cases = rows if direction == 'overall' else [r for r in rows if r['direction'] == direction]
        ids = {r['case_id'] for r in cases}
        selected = [a for a in attempts if a['case_id'] in ids]
        count = Counter(r['status'] for r in cases)
        cost = sum((Decimal(str(a['usage']['cost'])) for a in selected), Decimal(0))
        reserve = sum((Decimal(str(a['usage']['unmetered_reserved_cost'])) for a in selected), Decimal(0))
        result[direction] = {
            'denominator': len(cases), 'status_counts': dict(count),
            'success_rate': count['success'] / len(cases),
            'success_wilson_95': wilson(count['success'], len(cases)),
            'attempt_count': len(selected),
            **{k: sum(a['usage'][k] for a in selected) for k in
               ('input_tokens', 'output_tokens', 'total_tokens', 'model_calls')},
            'estimated_cost_cny': float(cost),
            'unmetered_reserved_cost_cny': float(reserve),
            'estimated_cost_plus_reservation_cny': float(cost + reserve),
            'attempt_elapsed_seconds': round(sum(a['elapsed_seconds'] for a in selected), 3),
            'final_error_classes': dict(Counter(r['error_class'] for r in cases if r['status'] == 'model_error')),
        }
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archive', type=Path, required=True)
    parser.add_argument('--runs', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    repo = Path(__file__).resolve().parents[1]
    runs, output = args.runs.resolve(), args.output.resolve()
    if output == runs or output.is_relative_to(runs) or runs.is_relative_to(output):
        raise ValueError('output_must_be_separate_from_original_runs')
    suite_bytes = git_blob(repo, 'regression/suite.json')
    if hashlib.sha256(suite_bytes).hexdigest() != SUITE_SHA256:
        raise ValueError('fixed_24_suite_changed')
    suite = json.loads(suite_bytes)
    ids = suite['daily_case_ids']
    if len(ids) != 24 or len(set(ids)) != 24:
        raise ValueError('expected_24_unique_cases')
    archived = json.loads(git_blob(repo, 'docs/fullfile-results-final/cases.json'))
    archived_by_id = {r['case_id']: r for r in archived}
    logs = [r for r in json.loads(git_blob(repo, 'docs/fullfile-results-final/log-index.json'))
            if r['case_id'] in ids]
    # Check frozen bytes before reading or exporting any selected raw record.
    for row in logs:
        path = bounded(runs, row['path'], row['case_id'])
        if path.stat().st_size != row['bytes'] or digest(path) != row['sha256']:
            raise ValueError('original_evidence_changed:' + row['path'])

    with tempfile.TemporaryDirectory(prefix='bb-fixed24-reference-') as temporary:
        snapshot = Path(temporary)
        (snapshot / 'tools').mkdir()
        (snapshot / 'tools/__init__.py').write_text('', encoding='utf-8')
        for name in ('tools/fixed_regression.py', 'tools/fullfile_eval.py', 'tools/fullfile_report.py',
                     'regression/suite.json', 'regression/full_cases.json'):
            path = snapshot / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(git_blob(repo, name))
        sys.path.insert(0, str(snapshot))
        fixed = importlib.import_module('tools.fixed_regression')
        evidence = importlib.import_module('tools.fullfile_report')
        evaluator = importlib.import_module('tools.fullfile_eval')
        loaded_suite, full_cases, by_id = fixed.load(args.archive, snapshot / 'regression/suite.json', False)
        evidence.verify_fixed_case_snapshot(loaded_suite, full_cases,
                                            json.loads((snapshot / 'regression/full_cases.json').read_text()))
        if Counter(by_id[c]['platform']['direction'] for c in ids) != Counter({d: 12 for d in DIRECTIONS}):
            raise ValueError('expected_12_cases_per_direction')
        # Rehash public source inputs for these 24 cases, without unpacking or building.
        with zipfile.ZipFile(args.archive) as archive:
            members = {m.filename: m for m in archive.infolist()}
            for case_id in ids:
                fixed.check_case(archive, members, suite['dataset'] + '/', by_id[case_id], True)

        rows, attempts, selection = [], [], []
        for ordinal, case_id in enumerate(ids, 1):
            row = json.loads(json.dumps(archived_by_id[case_id]))
            case_dir = runs / case_id
            raw_result = json.loads((case_dir / 'result.json').read_text(encoding='utf-8'))
            recorded_status = raw_result.get('final_status') or raw_result.get('baseline_status')
            if recorded_status != row['status']:
                raise ValueError('final_status_changed:' + case_id)
            if row['status'] == 'success':
                verified = evidence.verify_success_evidence(raw_result, by_id[case_id], case_dir)
                if not verified['valid']:
                    raise ValueError('success_evidence_invalid:' + case_id + ':' + verified.get('reason', ''))
                if verified != row['success_evidence']:
                    raise ValueError('success_evidence_changed:' + case_id)
            selected_attempt = int(raw_result['attempt'])
            for old in row['attempt_records']:
                record = bounded(runs, old['record'], case_id)
                raw = json.loads(record.read_text(encoding='utf-8'))
                usage = raw['usage']
                if usage['total_tokens'] != usage['input_tokens'] + usage['output_tokens']:
                    raise ValueError('token_components_mismatch:' + old['record'])
                for key in ('total_tokens', 'model_calls', 'cost', 'unmetered_reserved_cost'):
                    if usage[key] != old[key]:
                        raise ValueError('attempt_usage_changed:' + old['record'])
                if raw.get('model') != 'gpt-5.6-luna':
                    raise ValueError('unexpected_model:' + old['record'])
                event_path = record.parent / ('attempt-' + old['attempt']) / 'output/events.jsonl'
                starts = []
                for line in event_path.read_text(encoding='utf-8').splitlines():
                    event = json.loads(line)
                    if event.get('event') == 'start':
                        starts.append(event)
                if len(starts) != 1:
                    raise ValueError('expected_one_start_event:' + str(event_path))
                parameters = {k: starts[0].get(k) for k in (
                    'code_commit', 'dataset_sha256', 'dataset_version', 'model', 'provider_base_url',
                    'prompt_version', 'prompt_sha256', 'limits', 'model_parameters',
                    'initial_log_bytes', 'initial_log_sha256', 'initial_log_excerpt', 'pricing_basis')}
                attempts.append({'case_id': case_id, 'direction': row['direction'],
                                 'attempt': int(old['attempt']), 'selected_final_attempt': int(old['attempt']) == selected_attempt,
                                 'baseline_status': raw['baseline_status'], 'error_class': old['error_class'],
                                 'elapsed_seconds': raw['elapsed_seconds'], 'usage': usage,
                                 'changed_paths': raw['changed_paths'], 'effective_parameters': parameters,
                                 'attempt_record': old['record'], 'attempt_record_sha256': digest(record),
                                 'start_events': event_path.relative_to(runs).as_posix(),
                                 'start_events_sha256': digest(event_path)})
            case_attempts = [a for a in attempts if a['case_id'] == case_id]
            row.update({'ordinal': ordinal, 'package': by_id[case_id]['package']['name'],
                        'selected_final_attempt': selected_attempt,
                        'input_tokens': sum(a['usage']['input_tokens'] for a in case_attempts),
                        'output_tokens': sum(a['usage']['output_tokens'] for a in case_attempts),
                        'first_attempt_model_status': case_attempts[0]['baseline_status'],
                        'source_arch': by_id[case_id]['platform']['source_arch'],
                        'target_arch': by_id[case_id]['platform']['target_arch']})
            first = case_attempts[0]
            row['first_attempt_local_status'] = (row['status'] if first['selected_final_attempt']
                else first['baseline_status'])
            rows.append(row)
            selection.append({k: row[k] for k in ('ordinal', 'case_id', 'package', 'direction',
                                                  'source_arch', 'target_arch', 'source_input_sha256')})

        totals = aggregate(rows, attempts, evaluator.wilson)

    diagnostics = json.loads(git_blob(repo, 'docs/fullfile-results-final/model-error-analysis.json'))
    errors = [r for r in diagnostics['cases'] if r['case_id'] in ids]
    intermediate = [r for r in diagnostics['intermediate_model_errors_on_other_final_statuses'] if r['case_id'] in ids]
    parameter_profiles = defaultdict(list)
    for a in attempts:
        p = a['effective_parameters']
        signature = json.dumps({k: p[k] for k in ('code_commit', 'prompt_sha256', 'limits', 'model_parameters')}, sort_keys=True)
        parameter_profiles[signature].append({'case_id': a['case_id'], 'attempt': a['attempt']})
    prompt = git_blob(repo, 'baselines/paper-fullfile/src/full_file_prompt.txt')
    summary = {
        'schema_version': 'buildbench.fullfile-fixed24-reference.1', 'analysis_date': '2026-10-08',
        'model': 'gpt-5.6-luna', 'provider_base_url': 'https://ai.novacode.top/v1',
        'scope': 'fixed 24-case subset of historical 200-case experiment; includes explicit retries',
        'validation_scope': 'local clean replay, source rebuild, target build and .changes audit; not official feedback',
        'source_commit': SOURCE_COMMIT, 'suite_sha256': SUITE_SHA256,
        'dataset_archive_sha256': suite['archive_sha256'], 'dataset_manifest_sha256': suite['manifest_sha256'],
        'prompt_template_sha256': hashlib.sha256(prompt).hexdigest(),
        'by_direction': totals,
        'first_attempt_local_status_counts': dict(Counter(r['first_attempt_local_status'] for r in rows)),
        'final_model_error_phase_counts': dict(Counter(e['phase'] for e in errors)),
        'historical_model_error_attempt_count': sum(a['baseline_status'] == 'model_error' for a in attempts),
        'intermediate_model_error_attempt_count': len(intermediate),
        'code_commit_counts': dict(Counter(a['effective_parameters']['code_commit'] for a in attempts)),
        'prompt_hash_counts': dict(Counter(a['effective_parameters']['prompt_sha256'] for a in attempts)),
        'round_limit_counts': dict(Counter(a['effective_parameters']['limits']['rounds'] for a in attempts)),
        'token_limit_counts': dict(Counter(a['effective_parameters']['limits']['tokens'] for a in attempts)),
        'parameter_profile_count': len(parameter_profiles),
        'parameter_profiles': [{'parameters': json.loads(k), 'attempts': v} for k, v in sorted(parameter_profiles.items())],
        'evidence_recheck': {'log_files_sha256_verified': len(logs), 'success_cases_verified': totals['overall']['status_counts']['success'],
                             'public_source_cases_verified': len(ids), 'new_model_calls': 0, 'new_builds': 0},
        'cost_note': 'Recorded CNY estimates and unmetered reservations, not provider invoice; failed requests may omit usage.',
        'elapsed_note': 'Sum of model-stage attempts; excludes offline builds; not batch wall-clock time.',
        'limitations': ['Historical controller, protocol and budgets changed between attempts.',
                        'Two final successes followed explicit retries; first-attempt view is exported separately.',
                        'Model/HTTP errors remain failures in the denominator; API errors do not isolate model capability.'],
    }
    output.mkdir(parents=True, exist_ok=True)
    (output / 'suite.json').write_bytes(suite_bytes)
    (output / 'full_file_prompt.txt').write_bytes(prompt)
    (output / 'case-ids.txt').write_text('\n'.join(ids) + '\n', encoding='utf-8')
    save_json(output / 'case-list.json', selection)
    save_json(output / 'cases.json', rows)
    save_json(output / 'attempts.json', attempts)
    save_json(output / 'summary.json', summary)
    save_json(output / 'source-audit.json', {r['case_id']: r['source_audit'] for r in rows})
    save_json(output / 'log-index.json', logs)
    save_json(output / 'model-errors.json', {'final_cases': errors, 'intermediate_attempts': intermediate})
    fields = ['ordinal', 'case_id', 'package', 'direction', 'status', 'error_class', 'attempts',
              'selected_final_attempt', 'first_attempt_model_status', 'first_attempt_local_status',
              'model_calls', 'input_tokens', 'output_tokens', 'total_tokens', 'estimated_cost_cny',
              'unmetered_reserved_cost_cny', 'elapsed_seconds', 'changed_paths', 'validation_evidence', 'failure_diagnostics']
    with (output / 'cases.csv').open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, fields, lineterminator='\n')
        writer.writeheader()
        for row in rows:
            flat = {k: row.get(k) for k in fields}
            flat['estimated_cost_cny'] = row['costs_by_currency']['CNY']['cost']
            flat['unmetered_reserved_cost_cny'] = row['costs_by_currency']['CNY']['unmetered_reserved_cost']
            for key in ('changed_paths', 'failure_diagnostics'):
                flat[key] = json.dumps(flat[key], ensure_ascii=False)
            writer.writerow(flat)
    compare_fields = ['ordinal', 'case_id', 'direction', 'luna_local_status', 'candidate_model',
                      'candidate_final_status', 'candidate_input_tokens', 'candidate_output_tokens',
                      'candidate_cost_cny', 'candidate_attempts', 'candidate_validation_evidence']
    with (output / 'comparison-template.csv').open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, compare_fields, lineterminator='\n')
        writer.writeheader()
        for row in rows:
            writer.writerow({'ordinal': row['ordinal'], 'case_id': row['case_id'], 'direction': row['direction'],
                             'luna_local_status': row['status'], 'candidate_final_status': 'not_run'})
    # Confirm the original evidence was not changed during this read-only analysis.
    for row in logs:
        if digest(bounded(runs, row['path'], row['case_id'])) != row['sha256']:
            raise ValueError('original_evidence_changed_during_export:' + row['path'])
    print(json.dumps({'output': str(output), 'case_count': len(rows),
                      'summary': totals, 'evidence_recheck': summary['evidence_recheck']}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
