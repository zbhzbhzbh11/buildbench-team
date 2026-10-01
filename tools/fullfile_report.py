"""Export a fixed-case Full-File evaluation with verifiable local build evidence."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import subprocess
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from tools.fixed_regression import load
from tools.fullfile_eval import CASE_LIST, DIRECTIONS, SUITE, wilson

LOG_SUFFIXES = {'.diff', '.json', '.jsonl', '.log', '.txt'}
TARGET_PACKAGE_ARCH = {'x86_64': 'amd64', 'aarch64': 'arm64'}
TERMINAL_STATUSES = {
    'success', 'no_repair', 'invalid_patch', 'model_error',
    'environment_error', 'build_failed',
}
CSV_FIELDS = [
    'case_id', 'direction', 'status', 'reason', 'error_class', 'baseline_status',
    'attempts', 'model_calls', 'total_tokens', 'costs_by_currency', 'elapsed_seconds',
    'source_input_sha256', 'source_audit_status', 'source_audit_reason',
    'changed_paths', 'validation_scope', 'validation_evidence',
    'success_evidence_valid', 'success_evidence_reason', 'failure_diagnostics',
    'attempt_log_refs', 'attempt_profiles',
]


def sha256_file(path: Path) -> str:
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def sanitize_provider_url(value: object) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parts = urlsplit(value)
        if not parts.scheme or not parts.hostname:
            return '[configured-provider-url]'
        host = parts.hostname
        if ':' in host and not host.startswith('['):
            host = '[' + host + ']'
        if parts.port is not None:
            host += ':' + str(parts.port)
        return urlunsplit((parts.scheme, host, parts.path, '', ''))
    except ValueError:
        return '[configured-provider-url]'


def _read_json(path: Path) -> dict:
    value = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(value, dict):
        raise ValueError('expected_json_object:' + path.name)
    return value


def verify_fixed_case_snapshot(suite: dict, cases: list[dict], frozen: dict) -> None:
    expected = [(row.get('case_id'), row.get('direction'), row.get('source_input_aggregate_sha256'))
                for row in frozen.get('cases', [])]
    actual = [(case.get('case_id'), case.get('platform', {}).get('direction'),
               case.get('integrity', {}).get('source_input_aggregate_sha256')) for case in cases]
    if (frozen.get('archive_sha256') != suite.get('archive_sha256') or
            frozen.get('manifest_sha256') != suite.get('manifest_sha256') or expected != actual):
        raise ValueError('frozen_full_case_list_mismatch')


def _safe_path(value: str | Path, root: Path, reason: str) -> Path:
    path = Path(value)
    if not path.is_absolute():
        path = root / path
    resolved = path.resolve(strict=True)
    if not resolved.is_relative_to(root.resolve()):
        raise ValueError(reason)
    return resolved


def _parse_changes(path: Path, case: dict, build: dict, artifact_dir: Path) -> dict:
    content = path.read_text(encoding='utf-8')
    fields = {}
    for line in content.splitlines():
        if ': ' in line and not line.startswith(' '):
            key, value = line.split(': ', 1)
            fields[key] = value
    if (fields.get('Source', '').split(' ', 1)[0] != case.get('package', {}).get('name') or
            fields.get('Version') != case.get('package', {}).get('version')):
        raise ValueError('changes_source_identity_mismatch')

    target = TARGET_PACKAGE_ARCH.get(case.get('platform', {}).get('target_arch'))
    architectures = fields.get('Architecture', '').split()
    if not target or target not in architectures or not set(architectures).issubset({target, 'all'}):
        raise ValueError('changes_target_arch_mismatch')

    marker = 'Checksums-Sha256:\n'
    if marker not in content or '\nFiles:' not in content:
        raise ValueError('changes_checksum_section_missing')
    checksums_text = content.split(marker, 1)[1].split('\nFiles:', 1)[0]
    checksums = {}
    for line in checksums_text.splitlines():
        parts = line.strip().split()
        if len(parts) != 3 or not re.fullmatch(r'[a-f0-9]{64}', parts[0]) or not parts[1].isdigit():
            raise ValueError('changes_checksum_entry_invalid')
        if parts[2] in checksums:
            raise ValueError('changes_duplicate_artifact')
        checksums[parts[2]] = {'sha256': parts[0], 'bytes': int(parts[1])}

    artifacts = build.get('artifacts')
    if not isinstance(artifacts, list) or not artifacts:
        raise ValueError('build_artifact_evidence_missing')
    evidence = {}
    for entry in artifacts:
        if not isinstance(entry, dict):
            raise ValueError('build_artifact_evidence_invalid')
        name = entry.get('name')
        if not isinstance(name, str) or name in evidence:
            raise ValueError('build_artifact_name_invalid')
        expected_hash = entry.get('sha256')
        expected_bytes = entry.get('bytes')
        if not isinstance(expected_hash, str) or not isinstance(expected_bytes, int):
            raise ValueError('build_artifact_digest_invalid')
        evidence[name] = {'sha256': expected_hash, 'bytes': expected_bytes}
    if checksums != evidence:
        raise ValueError('changes_artifact_inventory_mismatch')

    target_debs = 0
    for name, expected in evidence.items():
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.+_~-]*', name):
            raise ValueError('artifact_name_invalid')
        path_to_artifact = artifact_dir / name
        if (not path_to_artifact.is_file() or path_to_artifact.is_symlink() or
                path_to_artifact.stat().st_size != expected['bytes'] or
                sha256_file(path_to_artifact) != expected['sha256']):
            raise ValueError('artifact_digest_mismatch:' + name)
        if name.endswith(('.deb', '.ddeb')):
            result = subprocess.run(['dpkg-deb', '-f', str(path_to_artifact), 'Architecture'],
                                    check=False, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    text=True)
            if result.returncode:
                raise ValueError('artifact_architecture_unreadable:' + name)
            architecture = result.stdout.strip()
            if architecture not in {target, 'all'}:
                raise ValueError('artifact_architecture_mismatch:' + name)
            if name.endswith('.deb') and architecture == target:
                target_debs += 1
    if target_debs == 0:
        raise ValueError('target_binary_package_missing')

    expected_changes = build.get('changes_sha256')
    if not isinstance(expected_changes, str) or sha256_file(path) != expected_changes:
        raise ValueError('changes_sha256_mismatch')
    return {'changes': path.name, 'changes_sha256': expected_changes,
            'target_arch': target, 'artifact_count': len(evidence)}


def verify_success_evidence(result: dict, case: dict, case_dir: Path) -> dict:
    validation = result.get('validation') or {}
    evidence_ref = validation.get('evidence')
    if not evidence_ref:
        return {'valid': False, 'reason': 'validation_evidence_missing'}
    try:
        evidence_path = _safe_path(evidence_ref, case_dir, 'validation_evidence_outside_case')
        document = _read_json(evidence_path)
        is_queue_record = document.get('schema_version') == 'fullfile.local-validation.1'
        validation_metadata = {}
        if is_queue_record:
            if document.get('case_id') != case.get('case_id'):
                raise ValueError('validation_case_id_mismatch')
            if document.get('status') != 'success' or document.get('exit_code') != 0:
                raise ValueError('validation_record_not_successful')
            if (document.get('replay', {}).get('status') != 'passed' or
                    document.get('source_package', {}).get('status') != 'repacked'):
                raise ValueError('replay_or_source_rebuild_not_verified')
            expected_paths = sorted(result.get('changed_paths', []))
            if (sorted(document['replay'].get('changed_paths', [])) != expected_paths or
                    sorted(document['source_package'].get('changed_paths', [])) != expected_paths):
                raise ValueError('replay_changed_paths_mismatch')
            build = document.get('build')
            artifact_dir = evidence_path.parent / 'artifacts'
            validation_metadata = {
                'validation_code_commit': document.get('validation_code_commit'),
                'validation_attempt': document.get('validation_attempt'),
                'validation_elapsed_seconds': document.get('elapsed_seconds'),
                'container_image': document.get('profile', {}).get('image'),
                'container_image_sha256': document.get('image_sha256'),
            }
        else:
            build = document
            artifact_dir = evidence_path.parent
            replay_path = evidence_path.parent / 'replay-check.json'
            replay = _read_json(replay_path) if replay_path.is_file() else {}
            if replay.get('status') != 'passed':
                raise ValueError('clean_replay_not_verified')
            source_path = evidence_path.parent / 'source-package-check.json'
            source = _read_json(source_path) if source_path.is_file() else {}
            if source.get('status') != 'repacked':
                raise ValueError('source_rebuild_not_verified')
            expected_paths = sorted(result.get('changed_paths', []))
            if (sorted(replay.get('changed_paths', [])) != expected_paths or
                    sorted(source.get('changed_paths', [])) != expected_paths):
                raise ValueError('replay_changed_paths_mismatch')

        target = TARGET_PACKAGE_ARCH.get(case.get('platform', {}).get('target_arch'))
        if (not isinstance(build, dict) or build.get('status') != 'success' or
                build.get('exit_code') != 0 or build.get('target_arch') != target):
            raise ValueError('target_build_evidence_invalid')
        if not artifact_dir.is_dir() or artifact_dir.is_symlink():
            raise ValueError('artifact_directory_missing')
        changes = sorted(artifact_dir.glob('*.changes'))
        if len(changes) != 1:
            raise ValueError('expected_one_changes_file')
        summary = _parse_changes(changes[0], case, build, artifact_dir)

        build_log = evidence_path.parent / 'target-build.log'
        expected_log_hash = build.get('build_log_sha256')
        if not build_log.is_file() or not expected_log_hash or sha256_file(build_log) != expected_log_hash:
            raise ValueError('target_build_log_digest_mismatch')
        summary.update({'valid': True, 'evidence': evidence_path.relative_to(case_dir.resolve()).as_posix(),
                        'build_log': build_log.relative_to(case_dir.resolve()).as_posix(),
                        'replay_verified': True, 'source_rebuild_verified': True,
                        **validation_metadata})
        return summary
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        return {'valid': False, 'reason': str(exc)[:240]}


def _source_audit(result: dict, case_id: str, case_dir: Path, source_audit: dict) -> dict:
    if result.get('baseline_status') != 'unverified_patch':
        return {'status': 'not_applicable', 'reason': 'no_patch_generated'}
    workspace = result.get('workspace')
    if workspace:
        try:
            work = _safe_path(workspace, case_dir, 'workspace_outside_case')
            output = work / 'output'
            validation = result.get('validation') or {}
            evidence_ref = validation.get('evidence')
            if evidence_ref:
                evidence_path = _safe_path(evidence_ref, case_dir, 'validation_evidence_outside_case')
                if evidence_path.name == 'validation.json':
                    document = _read_json(evidence_path)
                    package = document.get('source_package')
                    if package:
                        return package
            direct = output / 'source-package-check.json'
            if direct.is_file():
                return _read_json(direct)
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            pass
    return source_audit.get(case_id, {'status': 'missing', 'reason': 'source_package_audit_missing'})


def _log_index(case_id: str, case_dir: Path, runs: Path) -> list[dict]:
    records = []
    if not case_dir.is_dir():
        return records
    for path in sorted(case_dir.rglob('*')):
        if path.is_symlink() or not path.is_file() or path.suffix.lower() not in LOG_SUFFIXES:
            continue
        records.append({'case_id': case_id, 'path': path.relative_to(runs).as_posix(),
                        'bytes': path.stat().st_size, 'sha256': sha256_file(path)})
    return records


def _error_class(error: object) -> str | None:
    if not isinstance(error, str):
        return None
    match = re.match(r'^([A-Za-z_][A-Za-z0-9_.]+)(?::|$)', error)
    return match.group(1) if match else None


def _failure_diagnostics(result: dict, case_dir: Path) -> list[str]:
    validation = result.get('validation') or {}
    evidence_ref = validation.get('evidence')
    if not evidence_ref:
        return []
    try:
        evidence = _safe_path(evidence_ref, case_dir, 'validation_evidence_outside_case')
    except (OSError, ValueError):
        return []
    log = evidence.parent / 'target-build.log'
    if not log.is_file():
        return []
    primary = re.compile(r'(?:error:|fatal error|undefined reference|no rule to make target|'
                         r'could not resolve|dpkg-buildpackage:.*error|make\[[0-9]+\].*error|'
                         r'(?:ImportError|AttributeError|KeyError|Traceback):)', re.IGNORECASE)
    fallback = re.compile(r'(?:failed to|not found)', re.IGNORECASE)
    errors, fallbacks = [], []
    matches = []
    try:
        with log.open('r', encoding='utf-8', errors='replace') as stream:
            for line in stream:
                if primary.search(line) or fallback.search(line):
                    clean = re.sub(r'\s+', ' ', line).strip()
                    clean = re.sub(r'(?i)(api[_-]?key|access[_-]?token|secret)\s*[:=]\s*\S+', r'\1=[REDACTED]', clean)
                    if clean:
                        target = errors if primary.search(line) else fallbacks
                        if clean not in target:
                            target.append(clean[:320])
    except OSError:
        return []
    matches = errors or fallbacks
    return matches[:3]


def _attempts(case_dir: Path) -> tuple[list[dict], dict]:
    records = []
    costs: dict[str, dict[str, float]] = {}
    for path in sorted(case_dir.glob('attempt-*.json')):
        item = _read_json(path)
        usage = item.get('usage') or {}
        currency = usage.get('currency', 'unknown')
        total = costs.setdefault(currency, {'cost': 0.0, 'unmetered_reserved_cost': 0.0})
        total['cost'] += float(usage.get('cost', usage.get('cost_usd', 0)) or 0)
        total['unmetered_reserved_cost'] += float(usage.get(
            'unmetered_reserved_cost', usage.get('unmetered_reserved_usd', 0)) or 0)
        records.append({'attempt': path.stem.removeprefix('attempt-'),
                        'baseline_status': item.get('baseline_status'),
                        'code_commit': item.get('code_commit'),
                        'dataset_sha256': item.get('dataset_sha256'),
                        'dataset_version': item.get('dataset_version'),
                        'model': item.get('model'),
                        'provider_base_url': sanitize_provider_url(item.get('provider_base_url')),
                        'prompt_version': item.get('prompt_version'),
                        'prompt_sha256': item.get('prompt_sha256'),
                        'pricing_basis': item.get('pricing_basis'),
                        'entrypoint_exit_code': item.get('entrypoint_exit_code'),
                        'error_class': _error_class(item.get('error')),
                        'changed_paths': item.get('changed_paths', []),
                        'model_calls': int(usage.get('model_calls', 0) or 0),
                        'total_tokens': int(usage.get('total_tokens', 0) or 0),
                        'currency': currency,
                        'cost': float(usage.get('cost', usage.get('cost_usd', 0)) or 0),
                        'unmetered_reserved_cost': float(usage.get(
                            'unmetered_reserved_cost', usage.get('unmetered_reserved_usd', 0)) or 0),
                        'elapsed_seconds': float(item.get('elapsed_seconds', 0) or 0),
                        'record': path.relative_to(case_dir.parent).as_posix()})
    for values in costs.values():
        for key in values:
            values[key] = round(values[key], 6)
    return records, costs


def _summary(rows: list[dict]) -> dict:
    result = {}
    for direction in (*DIRECTIONS, 'overall'):
        subset = rows if direction == 'overall' else [row for row in rows if row['direction'] == direction]
        counts = Counter(row['status'] for row in subset)
        cost_totals: dict[str, dict[str, float]] = {}
        attempts = calls = tokens = 0
        elapsed = 0.0
        for row in subset:
            attempts += len(row['attempt_records'])
            calls += row['model_calls']
            tokens += row['total_tokens']
            elapsed += row['elapsed_seconds']
            for currency, values in row['costs_by_currency'].items():
                total = cost_totals.setdefault(currency, {'cost': 0.0, 'unmetered_reserved_cost': 0.0})
                for name in total:
                    total[name] += values.get(name, 0.0)
        complete = bool(subset) and all(row['status'] in TERMINAL_STATUSES for row in subset)
        result[direction] = {
            **dict(counts), 'denominator': len(subset), 'success': counts.get('success', 0),
            'run_count': len(subset) - counts.get('not_run', 0), 'attempt_count': attempts,
            'model_calls': calls, 'total_tokens': tokens,
            'costs_by_currency': {currency: {name: round(value, 6) for name, value in values.items()}
                                  for currency, values in cost_totals.items()},
            'total_seconds': round(elapsed, 3),
            'all_cases_terminal': complete,
            'success_wilson_95': wilson(counts.get('success', 0), len(subset)) if complete else None,
        }
    return result


def _run_profiles(rows: list[dict]) -> list[dict]:
    profiles = {}
    fields = ('code_commit', 'dataset_sha256', 'dataset_version', 'model', 'provider_base_url',
              'prompt_version', 'prompt_sha256', 'pricing_basis')
    for row in rows:
        for attempt in row['attempt_records']:
            key = tuple(attempt.get(field) for field in fields)
            profile = profiles.setdefault(key, {field: value for field, value in zip(fields, key)})
            profile['attempt_count'] = profile.get('attempt_count', 0) + 1
            profile['model_calls'] = profile.get('model_calls', 0) + attempt.get('model_calls', 0)
            profile['total_tokens'] = profile.get('total_tokens', 0) + attempt.get('total_tokens', 0)
    return sorted(profiles.values(), key=lambda item: (str(item.get('code_commit')), str(item.get('model')),
                                                        str(item.get('prompt_sha256'))))


def build_report(cases: list[dict], runs: Path, source_audit: dict | None = None) -> dict:
    source_audit = source_audit or {}
    rows = []
    logs = []
    for case in cases:
        case_id = case['case_id']
        case_dir = runs / case_id
        result_path = case_dir / 'result.json'
        base = {'case_id': case_id, 'direction': case['platform']['direction'],
                'source_input_sha256': case['integrity']['source_input_aggregate_sha256']}
        if not result_path.is_file():
            attempts, costs = _attempts(case_dir)
            case_logs = _log_index(case_id, case_dir, runs)
            logs.extend(case_logs)
            rows.append({**base, 'status': 'not_run',
                         'reason': 'attempt_records_without_result' if attempts else 'not_started',
                         'baseline_status': None, 'changed_paths': [], 'validation_scope': None,
                         'validation_evidence': None, 'success_evidence': {'valid': False,
                         'reason': 'no_result_record'}, 'source_audit': {'status': 'missing'},
                         'error_class': None, 'failure_diagnostics': [], 'attempt_records': attempts,
                         'attempts': len(attempts),
                         'model_calls': sum(record['model_calls'] for record in attempts),
                         'total_tokens': sum(record['total_tokens'] for record in attempts),
                         'costs_by_currency': costs,
                         'elapsed_seconds': round(sum(record['elapsed_seconds'] for record in attempts), 3),
                         'log_refs': [entry['path'] for entry in case_logs]})
            continue
        result = _read_json(result_path)
        attempts, costs = _attempts(case_dir)
        validation = result.get('validation') or {}
        raw_status = result.get('final_status') or result.get('baseline_status') or 'environment_error'
        success_evidence = verify_success_evidence(result, case, case_dir) if raw_status == 'success' else {
            'valid': False, 'reason': 'case_not_reported_successful'}
        status = raw_status
        reason = validation.get('reason')
        error_class = _error_class(result.get('error'))
        if raw_status == 'success' and not success_evidence.get('valid'):
            status = 'unverified_patch'
            reason = success_evidence.get('reason', 'success_evidence_invalid')
        elif status == 'unverified_patch':
            reason = reason or 'validation_pending'
        elif status == 'model_error':
            reason = reason or ('model_error:' + (error_class or 'see_attempt_logs'))
        elif status == 'environment_error':
            reason = reason or ('environment_error:' + (error_class or 'see_validation_log'))
        audit = _source_audit(result, case_id, case_dir, source_audit)
        diagnostics = _failure_diagnostics(result, case_dir) if status == 'build_failed' else []
        logs.extend(_log_index(case_id, case_dir, runs))
        rows.append({**base, 'status': status, 'reason': reason,
                     'baseline_status': result.get('baseline_status'),
                     'changed_paths': result.get('changed_paths', []),
                     'validation_scope': validation.get('scope'),
                     'validation_evidence': validation.get('evidence'),
                     'success_evidence': success_evidence, 'source_audit': audit,
                     'error_class': error_class, 'failure_diagnostics': diagnostics,
                     'attempt_records': attempts, 'attempts': len(attempts),
                     'model_calls': sum(record['model_calls'] for record in attempts),
                     'total_tokens': sum(record['total_tokens'] for record in attempts),
                     'costs_by_currency': costs,
                     'elapsed_seconds': round(sum(record['elapsed_seconds'] for record in attempts), 3),
                     'log_refs': [entry['path'] for entry in logs if entry['case_id'] == case_id]})

    summaries = _summary(rows)
    return {'schema_version': 'buildbench.fullfile.final-report.1',
            'runs_root': str(runs.resolve()), 'case_count': len(rows),
            'source_audit_counts': dict(Counter(row['source_audit'].get('status', 'missing') for row in rows)),
            'summary': summaries, 'run_profiles': _run_profiles(rows), 'cases': rows,
            'log_index': sorted(logs, key=lambda entry: entry['path'])}


def export_report(report: dict, output: Path) -> None:
    output.mkdir(parents=True, exist_ok=True)
    (output / 'cases.json').write_text(json.dumps(report['cases'], ensure_ascii=False,
                                                   indent=2, sort_keys=True) + '\n', encoding='utf-8')
    (output / 'summary.json').write_text(json.dumps({key: value for key, value in report.items()
                                                     if key not in {'cases', 'log_index'}},
                                                    ensure_ascii=False, indent=2, sort_keys=True) + '\n',
                                         encoding='utf-8')
    (output / 'log-index.json').write_text(json.dumps(report['log_index'], ensure_ascii=False,
                                                       indent=2, sort_keys=True) + '\n', encoding='utf-8')
    audit = {row['case_id']: row['source_audit'] for row in report['cases']}
    (output / 'source-audit.json').write_text(json.dumps(audit, ensure_ascii=False,
                                                          indent=2, sort_keys=True) + '\n', encoding='utf-8')
    with (output / 'cases.csv').open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=CSV_FIELDS, extrasaction='ignore', lineterminator='\n')
        writer.writeheader()
        for row in report['cases']:
            flat = dict(row)
            flat['source_audit_status'] = row['source_audit'].get('status')
            flat['source_audit_reason'] = row['source_audit'].get('error') or row['source_audit'].get('reason')
            flat['success_evidence_valid'] = row['success_evidence'].get('valid', False)
            flat['success_evidence_reason'] = row['success_evidence'].get('reason')
            flat['failure_diagnostics'] = row.get('failure_diagnostics', [])
            flat['attempt_log_refs'] = row.get('log_refs', [])
            flat['attempt_profiles'] = row.get('attempt_records', [])
            for key in ('changed_paths', 'costs_by_currency', 'failure_diagnostics', 'attempt_log_refs',
                        'attempt_profiles'):
                flat[key] = json.dumps(flat[key], ensure_ascii=False, sort_keys=True)
            writer.writerow(flat)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archive', required=True, type=Path)
    parser.add_argument('--runs', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--source-audit', type=Path)
    args = parser.parse_args(argv)
    suite, cases, _ = load(args.archive, SUITE, True)
    frozen = json.loads(CASE_LIST.read_text(encoding='utf-8'))
    verify_fixed_case_snapshot(suite, cases, frozen)
    if len(cases) != 200:
        raise ValueError('full_case_list_or_dataset_version_mismatch')
    audit = _read_json(args.source_audit) if args.source_audit else {}
    report = build_report(cases, args.runs, audit)
    report['dataset'] = {'archive_sha256': suite['archive_sha256'],
                         'manifest_sha256': suite['manifest_sha256'],
                         'fixed_case_count': len(cases),
                         'direction_counts': suite['direction_counts']}
    try:
        report['code_commit'] = subprocess.check_output(
            ['git', '-C', str(Path(__file__).resolve().parents[1]), 'rev-parse', 'HEAD'],
            text=True, stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.SubprocessError):
        report['code_commit'] = 'unknown'
    export_report(report, args.output)
    print(json.dumps({'output': str(args.output.resolve()), 'case_count': report['case_count'],
                      'summary': report['summary'], 'source_audit_counts': report['source_audit_counts']},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
