"""Public-case preparation, bounded runs, status accounting, and validation bundle."""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import importlib
import json
import math
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile
from collections import Counter
from pathlib import Path, PurePosixPath

from tools.fixed_regression import load

REPO = Path(__file__).resolve().parents[1]
SUITE = REPO / 'regression/suite.json'
CASE_LIST = REPO / 'regression/full_cases.json'
BASELINE = REPO / 'baselines/paper-fullfile'
DIRECTIONS = ('x86_64-to-aarch64', 'aarch64-to-x86_64')


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_json(path: Path, value: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + '\n', encoding='utf-8')


def prepare_case(archive_path: Path, case: dict, root: Path) -> None:
    if os.name != 'posix' or str(root.resolve()).startswith('/mnt/'):
        raise ValueError('prepare_requires_native_linux_filesystem')
    if root.exists():
        raise ValueError('workspace_already_exists')
    case_id = case['case_id']
    direction = case['platform']['direction']
    dataset = case['release']['dataset']
    base = f'{dataset}/cases/{direction}/{case_id}/'
    paths = case['paths']
    root.mkdir(parents=True)
    source = root / 'input/source'
    source.mkdir(parents=True)
    (root / 'output').mkdir()
    (root / 'work').mkdir()
    with zipfile.ZipFile(archive_path) as z:
        checksums = json.loads(z.read(base + paths['source_input_checksums']))
        if checksums['aggregate_sha256'] != case['integrity']['source_input_aggregate_sha256']:
            raise ValueError('source_aggregate_mismatch')
        for entry in checksums['files']:
            name = entry['path']
            if not name or '/' in name or '\\' in name or name in ('.', '..'):
                raise ValueError('unsafe_source_name')
            data = z.read(base + paths['source_input'] + '/' + name)
            if len(data) != entry['bytes'] or digest(data) != entry['sha256']:
                raise ValueError('source_checksum_mismatch')
            (source / name).write_bytes(data)
        log = z.read(base + paths['target_failure_log'])
    write_json(root / 'input/case.json', case)
    (root / 'input/initial-build.log').write_bytes(log)
    dscs = list(source.glob('*.dsc'))
    if len(dscs) != 1:
        raise ValueError('expected_one_dsc')
    proc = subprocess.run(['dpkg-source', '-x', '--', str(dscs[0]), str(root / 'work/repo')],
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=180)
    (root / 'output/extraction.log').write_bytes(proc.stdout)
    if proc.returncode or not (root / 'work/repo/debian').is_dir():
        raise RuntimeError('dpkg_source_extract_failed')
    for file in (root / 'input').rglob('*'):
        if file.is_file():
            file.chmod(stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)


def wilson(success: int, total: int) -> list[float]:
    if total == 0:
        return [0.0, 0.0]
    z = 1.959963984540054
    p = success / total
    den = 1 + z * z / total
    center = (p + z * z / (2 * total)) / den
    half = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / den
    return [round(max(0, center - half), 6), round(min(1, center + half), 6)]


def summarize(cases: list[dict], runs: Path) -> dict:
    result = {}
    for direction in DIRECTIONS:
        subset = [case for case in cases if case['platform']['direction'] == direction]
        counts = Counter()
        tokens = elapsed = model_calls = attempt_count = 0
        costs: dict[str, dict[str, float]] = {}
        for case in subset:
            report = runs / case['case_id'] / 'result.json'
            if not report.is_file():
                counts['not_run'] += 1
                continue
            item = json.loads(report.read_text(encoding='utf-8'))
            status = item.get('final_status') or item.get('baseline_status', 'environment_error')
            counts[status] += 1
            attempts = sorted((runs / case['case_id']).glob('attempt-*.json'))
            records = [json.loads(path.read_text(encoding='utf-8')) for path in attempts] if attempts else [item]
            attempt_count += len(records)
            for record in records:
                meter = record.get('usage', {})
                tokens += meter.get('total_tokens', 0)
                model_calls += meter.get('model_calls', 0)
                unit = meter.get('currency', 'USD')
                totals = costs.setdefault(unit, {'cost': 0.0, 'unmetered_reserved_cost': 0.0})
                totals['cost'] += meter.get('cost', meter.get('cost_usd', 0))
                totals['unmetered_reserved_cost'] += meter.get('unmetered_reserved_cost', meter.get('unmetered_reserved_usd', 0))
                elapsed += record.get('elapsed_seconds', 0)
        result[direction] = {**counts, 'denominator': len(subset), 'success': counts['success'],
                             'run_count': len(subset) - counts['not_run'], 'attempt_count': attempt_count,
                             'model_calls': model_calls, 'total_tokens': tokens,
                             'costs_by_currency': {unit: {name: round(value, 6) for name, value in totals.items()}
                                                   for unit, totals in costs.items()},
                             'total_seconds': round(elapsed, 3),
                             'success_wilson_95': wilson(counts['success'], len(subset))
                             if counts['not_run'] == 0 and counts['unverified_patch'] == 0 else None}
    return result


def case_rows(cases: list[dict], runs: Path, missing_reason: str = 'not_started') -> list[dict]:
    rows = []
    for case in cases:
        case_id = case['case_id']
        record = runs / case_id / 'result.json'
        row = {'case_id': case_id, 'direction': case['platform']['direction'],
               'source_input_sha256': case['integrity']['source_input_aggregate_sha256']}
        if not record.is_file():
            rows.append({**row, 'status': 'not_run', 'reason': missing_reason, 'attempts': 0,
                         'model_calls': 0, 'total_tokens': 0, 'costs_by_currency': {}})
            continue
        result = json.loads(record.read_text(encoding='utf-8'))
        attempts = [json.loads(path.read_text(encoding='utf-8'))
                    for path in sorted((runs / case_id).glob('attempt-*.json'))]
        costs: dict[str, float] = {}
        for attempt in attempts:
            usage = attempt.get('usage', {})
            currency = usage.get('currency', 'USD')
            costs[currency] = costs.get(currency, 0) + usage.get('cost', 0) + usage.get('unmetered_reserved_cost', 0)
        rows.append({**row, 'status': result.get('final_status') or result.get('baseline_status', 'environment_error'),
                     'baseline_status': result.get('baseline_status'), 'error': result.get('error'),
                     'method_id': result.get('method_id'), 'model_completed': result.get('model_completed'),
                     'net_tree_change': result.get('net_tree_change'), 'termination_kind': result.get('termination_kind'),
                     'semantic_review': result.get('semantic_review', []), 'tool_errors': result.get('tool_errors', []),
                     'build_result': result.get('build_result', 'unknown'),
                     'changed_paths': result.get('changed_paths', []),
                     'validation': result.get('validation'), 'attempts': len(attempts),
                     'model_calls': sum(item.get('usage', {}).get('model_calls', 0) for item in attempts),
                     'total_tokens': sum(item.get('usage', {}).get('total_tokens', 0) for item in attempts),
                     'costs_by_currency': {name: round(value, 6) for name, value in costs.items()}})
    return rows


def _write_bundle_file(archive: zipfile.ZipFile, source: Path, arcname: str) -> None:
    info = zipfile.ZipInfo.from_file(source, arcname, strict_timestamps=False)
    info.compress_type = zipfile.ZIP_DEFLATED
    with source.open('rb') as stream, archive.open(info, 'w', force_zip64=True) as target:
        shutil.copyfileobj(stream, target)


def make_bundle(cases: list[dict], runs: Path, target: Path, suite_id: str) -> None:
    if not cases or not suite_id or target.exists():
        raise ValueError('invalid_bundle_request_or_target_exists')
    manifest = {'schema_version': '0.1', 'suite_id': suite_id, 'cases': []}
    prepared = []
    seen = set()
    for case in cases:
        case_id = case['case_id']
        if case_id in seen or not re.fullmatch(r'[a-z0-9][a-z0-9-]*', case_id):
            raise ValueError('invalid_bundle_case_id')
        seen.add(case_id)
        item = json.loads((runs / case_id / 'result.json').read_text(encoding='utf-8'))
        if item.get('baseline_status') != 'unverified_patch':
            raise ValueError('case_has_no_patch:' + case_id)
        workspace = Path(item['workspace']).resolve()
        if not workspace.is_relative_to((runs / case_id).resolve()):
            raise ValueError('workspace_outside_run_root')
        repo = workspace / 'work/repo'
        if not all((repo / 'debian' / name).is_file() for name in ('control', 'changelog', 'rules')):
            raise ValueError('incomplete_debian_tree:' + case_id)
        prepared.append((case_id, workspace, repo))
        manifest['cases'].append({'case_id': case_id, 'worktree': f'cases/{case_id}/worktree'})
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix='.fullfile-bundle-', suffix='.zip', dir=target.parent)
    os.close(fd)
    try:
        with zipfile.ZipFile(temp_name, 'w', compression=zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
            manifest_info = zipfile.ZipInfo('manifest.json', date_time=(1980, 1, 1, 0, 0, 0))
            manifest_info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(manifest_info, json.dumps(manifest, ensure_ascii=False, indent=2) + '\n')
            for case_id, workspace, repo in prepared:
                prefix = f'cases/{case_id}/worktree/input/'
                paths = sorted(repo.rglob('*'))
                if any(path.is_symlink() for path in paths):
                    if os.name != 'posix':
                        raise ValueError('source_package_requires_linux')
                    with tempfile.TemporaryDirectory() as temp:
                        temp_dir = Path(temp)
                        shutil.copytree(repo, temp_dir / 'repo', symlinks=True)
                        for orig in (workspace / 'input/source').glob('*orig*.tar.*'):
                            shutil.copy2(orig, temp_dir / orig.name)
                        source_format = (temp_dir / 'repo/debian/source/format').read_text(encoding='utf-8').strip()
                        build_command = ['dpkg-source']
                        if source_format == '3.0 (quilt)':
                            build_command.append('--auto-commit')
                        proc = subprocess.run([*build_command, '-b', 'repo'], cwd=temp_dir,
                                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=180)
                        (workspace / 'output/repackage.log').write_bytes(proc.stdout)
                        if proc.returncode:
                            raise ValueError('source_package_rebuild_failed:' + case_id)
                        dscs = list(temp_dir.glob('*.dsc'))
                        if len(dscs) != 1:
                            raise ValueError('rebuild_missing_dsc')
                        text = dscs[0].read_text(encoding='utf-8')
                        referenced = [line.strip().split()[-1] for line in text.splitlines()
                                      if line.startswith(' ') and len(line.strip().split()) in (3, 4)]
                        for name in sorted(set([dscs[0].name, *referenced])):
                            file = temp_dir / name
                            if not file.is_file() or file.is_symlink():
                                raise ValueError('missing_rebuilt_source_part:' + name)
                            _write_bundle_file(archive, file, prefix + name)
                else:
                    for path in paths:
                        if path.is_file():
                            rel = path.relative_to(repo).as_posix()
                            # The repaired repo is the source tree. Names such as
                            # config/ and dependencies/ are common source paths;
                            # platform metadata lives beside input/, not inside it.
                            if '.git' in PurePosixPath(rel).parts:
                                continue
                            _write_bundle_file(archive, path, prefix + rel)
        os.replace(temp_name, target)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def check_bundle(target: Path) -> dict:
    with zipfile.ZipFile(target) as archive:
        names = archive.namelist()
        if (len(names) != len(set(names)) or 'manifest.json' not in names or
            any(name.startswith('/') or '\\' in name or any(part in ('', '.', '..') for part in name.split('/'))
                for name in names)):
            raise ValueError('invalid_bundle_inventory')
        if any((entry.external_attr >> 16) & 0o170000 == 0o120000 for entry in archive.infolist()):
            raise ValueError('bundle_symlinks_unsupported')
        manifest = json.loads(archive.read('manifest.json'))
        required = {'schema_version', 'suite_id', 'cases'}
        if (not isinstance(manifest, dict) or not required.issubset(manifest) or
            set(manifest) - (required | {'client'}) or manifest['schema_version'] != '0.1'
            or not isinstance(manifest['cases'], list) or not manifest['cases']):
            raise ValueError('invalid_bundle_manifest')
        seen = set()
        for case in manifest['cases']:
            prefix = case['worktree'] + '/input/'
            if (set(case) != {'case_id', 'worktree'} or case['case_id'] in seen or
                not re.fullmatch(r'[a-z0-9][a-z0-9-]*', case['case_id']) or
                case['worktree'] != f"cases/{case['case_id']}/worktree" or not any(name.startswith(prefix) for name in names)):
                raise ValueError('missing_case_input')
            seen.add(case['case_id'])
            own = [name[len(prefix):] for name in names if name.startswith(prefix)]
            unpacked = all('debian/' + file in own for file in ('control', 'changelog', 'rules'))
            source_package = len([name for name in own if name.endswith('.dsc')]) == 1 and any('.tar.' in name for name in own)
            if unpacked == source_package or any('.git' in PurePosixPath(name).parts for name in own):
                raise ValueError('invalid_case_worktree_format')
        with target.open('rb') as stream:
            bundle_hash = hashlib.file_digest(stream, 'sha256').hexdigest()
        return {'cases': len(manifest['cases']), 'sha256': bundle_hash, 'suite_id': manifest['suite_id']}


def record_build(runs: Path, case: dict, container: str, changes: Path, build_log: Path) -> dict:
    case_dir = runs / case['case_id']
    result_path = case_dir / 'result.json'
    result = json.loads(result_path.read_text(encoding='utf-8'))
    if result.get('baseline_status') != 'unverified_patch':
        raise ValueError('case_has_no_patch')
    workspace = Path(result['workspace']).resolve(strict=True)
    output = workspace / 'output'
    if not workspace.is_relative_to(case_dir.resolve()) or not all(
            path.resolve(strict=True).is_relative_to(output.resolve(strict=True))
            for path in (changes, build_log)):
        raise ValueError('build_evidence_outside_case')
    state = subprocess.check_output(['docker', 'inspect', '--format',
        '{{.State.Status}} {{.State.ExitCode}} {{.Image}} {{.Config.Image}}', container],
        text=True).strip().split()
    if len(state) != 4 or state[0] != 'exited' or state[1] != '0':
        raise ValueError('build_container_not_successful')
    target = {'x86_64': 'amd64', 'aarch64': 'arm64'}[case['platform']['target_arch']]
    text = changes.read_text(encoding='utf-8')
    fields = dict(line.split(': ', 1) for line in text.splitlines()
                  if ': ' in line and not line.startswith(' '))
    if (fields.get('Source', '').split(' ', 1)[0] != case['package']['name'] or
            fields.get('Version') != case['package']['version']):
        raise ValueError('build_source_identity_mismatch')
    architecture = next((line.split(':', 1)[1].strip().split() for line in text.splitlines()
                         if line.startswith('Architecture:')), [])
    if target not in architecture or not set(architecture).issubset({target, 'all'}) or \
            'Checksums-Sha256:\n' not in text or '\nFiles:' not in text:
        raise ValueError('invalid_build_changes')
    checksums = text.split('Checksums-Sha256:\n', 1)[1].split('\nFiles:', 1)[0]
    artifacts = []
    target_packages = 0
    for line in checksums.splitlines():
        parts = line.strip().split()
        if len(parts) != 3 or not re.fullmatch(r'[a-f0-9]{64}', parts[0]) or not parts[1].isdigit():
            raise ValueError('invalid_build_changes')
        expected_hash, size, name = parts
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.+_~-]*', name):
            raise ValueError('invalid_artifact_name')
        path = changes.parent / name
        if not path.is_file() or path.stat().st_size != int(size) or digest(path.read_bytes()) != expected_hash:
            raise ValueError('artifact_digest_mismatch:' + name)
        if name.endswith(('.deb', '.ddeb')):
            arch = subprocess.run(['dpkg-deb', '-f', str(path), 'Architecture'],
                                  check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  text=True).stdout.strip()
            if arch not in {target, 'all'}:
                raise ValueError('artifact_architecture_mismatch:' + name)
            if name.endswith('.deb') and arch == target:
                target_packages += 1
        artifacts.append({'name': name, 'bytes': int(size), 'sha256': expected_hash})
    if target_packages == 0:
        raise ValueError('missing_target_binary_package')
    evidence = {'status': 'success', 'scope': 'local_target_build', 'target_arch': target,
                'container': container, 'container_image_sha256': state[2], 'container_image': state[3],
                'exit_code': 0, 'build_log_sha256': digest(build_log.read_bytes()),
                'changes_sha256': digest(changes.read_bytes()), 'artifacts': artifacts}
    evidence_path = changes.parent / 'local-build-validation.json'
    write_json(evidence_path, evidence)
    result['final_status'] = 'success'
    result['validation'] = {'scope': evidence['scope'], 'evidence': str(evidence_path)}
    write_json(result_path, result)
    return evidence


def check_source_package(runs: Path, case: dict) -> dict:
    result = json.loads((runs / case['case_id'] / 'result.json').read_text(encoding='utf-8'))
    if result.get('baseline_status') != 'unverified_patch':
        return {'status': 'skipped', 'reason': 'case_has_no_patch'}
    workspace = Path(result['workspace']).resolve(strict=True)
    if not workspace.is_relative_to((runs / case['case_id']).resolve()):
        raise ValueError('workspace_outside_run_root')
    repo, output = workspace / 'work/repo', workspace / 'output'
    changed = result.get('changed_paths', [])
    evidence = {'status': 'failed', 'case_id': case['case_id'], 'changed_paths': changed}
    try:
        with tempfile.TemporaryDirectory(prefix='fullfile-source-check-') as temporary:
            root = Path(temporary)
            shutil.copytree(repo, root / 'repo', symlinks=True)
            for orig in (workspace / 'input/source').glob('*orig*.tar.*'):
                shutil.copy2(orig, root / orig.name)
            format_path = root / 'repo/debian/source/format'
            if format_path.is_file():
                source_format = format_path.read_text(encoding='utf-8').strip()
            else:
                original_dscs = list((workspace / 'input/source').glob('*.dsc'))
                if len(original_dscs) != 1:
                    raise ValueError('source_format_and_original_dsc_missing')
                original_dsc = original_dscs[0].read_text(encoding='utf-8')
                match = re.search(r'^Format:\s*(.+)$', original_dsc, re.MULTILINE)
                if not match:
                    raise ValueError('original_dsc_format_missing')
                source_format = match.group(1).strip()
            command = ['dpkg-source']
            if source_format == '3.0 (quilt)':
                command.append('--auto-commit')
            built = subprocess.run([*command, '-b', 'repo'], cwd=root, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, timeout=180)
            (output / 'repackage-check.log').write_bytes(built.stdout)
            if built.returncode:
                raise ValueError('dpkg_source_build_failed')
            dscs = list(root.glob('*.dsc'))
            if len(dscs) != 1:
                raise ValueError('repackaged_dsc_missing')
            extracted = subprocess.run(['dpkg-source', '-x', dscs[0].name, 'roundtrip'], cwd=root,
                                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=180)
            (output / 'source-roundtrip.log').write_bytes(extracted.stdout)
            if extracted.returncode:
                raise ValueError('repackaged_dsc_extract_failed')
            for name in changed:
                original, roundtrip = repo / name, root / 'roundtrip' / name
                if not original.is_file() or original.is_symlink() or not roundtrip.is_file() or \
                        roundtrip.is_symlink() or digest(original.read_bytes()) != digest(roundtrip.read_bytes()):
                    raise ValueError('roundtrip_patch_mismatch:' + name)
            evidence.update({'status': 'repacked', 'dsc': dscs[0].name,
                             'dsc_sha256': digest(dscs[0].read_bytes()), 'source_format': source_format})
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        evidence['error'] = str(exc)[:200]
    write_json(output / 'source-package-check.json', evidence)
    return evidence


def _selected(suite, by_id, scope: str, ids: list[str]):
    names = ids or (suite['daily_case_ids'] if scope == 'daily' else list(by_id))
    if len(names) != len(set(names)) or any(name not in by_id for name in names):
        raise ValueError('invalid_case_selection')
    return [by_id[name] for name in names]


def interleave_by_direction(cases: list[dict]) -> list[dict]:
    directions = list(dict.fromkeys(case['platform']['direction'] for case in cases))
    if set(directions) != set(DIRECTIONS):
        raise ValueError('interleaving_requires_both_directions')
    groups = {direction: [case for case in cases if case['platform']['direction'] == direction]
              for direction in directions}
    return [case for index in range(max(map(len, groups.values())))
            for direction in directions for case in groups[direction][index:index + 1]]


def _preflight():
    package_name = '_paper_fullfile_tools'
    if package_name not in sys.modules:
        spec = importlib.util.spec_from_file_location(package_name, BASELINE / 'src/__init__.py',
                                                     submodule_search_locations=[str(BASELINE / 'src')])
        package = importlib.util.module_from_spec(spec)
        sys.modules[package_name] = package
        spec.loader.exec_module(package)
    entry = importlib.import_module(package_name + '.main')
    base, model, key = entry.model_settings(os.environ)
    entry.Provider(base, key, model, provider_id=entry.provider_name(os.environ),
                   mode=entry.action_mode(os.environ), protocol=os.environ.get('BB_FULLFILE_PROTOCOL'),
                   parameters=entry.strict_json(os.environ.get('BB_FULLFILE_PARAMETERS_JSON', '{}')))
    currency = _currency(os.environ)
    required = (f'BB_FULLFILE_MAX_{currency}', f'BB_FULLFILE_INPUT_{currency}_PER_M',
                f'BB_FULLFILE_OUTPUT_{currency}_PER_M', f'BB_FULLFILE_BATCH_MAX_{currency}',
                'BB_FULLFILE_BATCH_MAX_CALLS')
    missing = [name for name in required if not os.environ.get(name)]
    if missing:
        raise ValueError('missing_run_configuration:' + ','.join(missing))
    prices = [float(os.environ[name]) for name in required[:-1]]
    if (not all(math.isfinite(price) and price > 0 for price in prices) or
        int(os.environ['BB_FULLFILE_BATCH_MAX_CALLS']) <= 0):
        raise ValueError('invalid_batch_cap')


def _currency(env):
    groups = {unit: (f'BB_FULLFILE_MAX_{unit}', f'BB_FULLFILE_INPUT_{unit}_PER_M',
                     f'BB_FULLFILE_OUTPUT_{unit}_PER_M', f'BB_FULLFILE_BATCH_MAX_{unit}')
              for unit in ('USD', 'CNY')}
    present = [unit for unit, names in groups.items() if any(env.get(name) for name in names)]
    if len(present) != 1:
        raise ValueError('choose_one_batch_cost_currency')
    return present[0]


def run_cases(archive: Path, cases: list[dict], runs: Path, retry: bool) -> None:
    _preflight()
    currency = _currency(os.environ)
    commit = subprocess.check_output(['git', '-C', str(REPO), 'rev-parse', 'HEAD'], text=True).strip()
    suite = json.loads(SUITE.read_text(encoding='utf-8'))
    total_cap = float(os.environ[f'BB_FULLFILE_BATCH_MAX_{currency}'])
    call_cap = int(os.environ['BB_FULLFILE_BATCH_MAX_CALLS'])
    spent = 0.0
    calls = 0
    for report in runs.glob('*/attempt-*.json'):
        prior_result = json.loads(report.read_text(encoding='utf-8'))
        if prior_result.get('method_id') != 'paper-fullfile-reliability.2':
            raise ValueError('new_method_requires_separate_run_root')
        meter = prior_result.get('usage', {})
        if meter.get('currency', currency) != currency:
            raise ValueError('mixed_currency_run_root')
        spent += meter.get('cost', meter.get('cost_usd', 0))
        spent += meter.get('unmetered_reserved_cost', meter.get('unmetered_reserved_usd', 0))
        calls += meter.get('model_calls', 0)
    for case in cases:
        case_dir = runs / case['case_id']
        result_path = case_dir / 'result.json'
        if result_path.exists() and not retry:
            print('resume_skip', case['case_id'])
            continue
        remaining = total_cap - spent
        if remaining <= 0 or calls >= call_cap:
            print('batch_cost_or_call_cap_reached')
            break
        prior = sorted(path for path in case_dir.glob('attempt-*') if path.is_dir())
        attempt = len(prior) + 1
        workspace = case_dir / f'attempt-{attempt:03}'
        assigned_cost = min(float(os.environ[f'BB_FULLFILE_MAX_{currency}']), remaining)
        assigned_calls = min(int(os.environ.get('BB_FULLFILE_MAX_ROUNDS', '12')), call_cap - calls)
        child_attempted, uncertain = False, False
        try:
            prepare_case(archive, case, workspace)
            env = os.environ.copy()
            env['BB_WORKSPACE'] = str(workspace)
            env['BB_FULLFILE_CODE_COMMIT'] = commit
            env['BB_FULLFILE_DATASET_SHA256'] = suite['archive_sha256']
            cap_name = f'BB_FULLFILE_MAX_{currency}'
            env[cap_name] = str(assigned_cost)
            env['BB_FULLFILE_MAX_ROUNDS'] = str(assigned_calls)
            child_attempted = True
            proc = subprocess.run([sys.executable, '-m', 'src.main'], cwd=BASELINE, env=env,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=900, text=True)
            (workspace / 'output/entrypoint.log').write_text(proc.stdout, encoding='utf-8')
            item = json.loads((workspace / 'output/agent-result.json').read_text(encoding='utf-8'))
            if not isinstance(item.get('usage'), dict) or type(item['usage'].get('model_calls')) is not int:
                raise ValueError('child_usage_unknown')
            item['entrypoint_exit_code'] = proc.returncode
            item['attempt'] = attempt
            item['workspace'] = str(workspace)
            if proc.returncode and item.get('baseline_status') not in ('model_error', 'environment_error'):
                item['baseline_status'] = 'environment_error'
        except Exception as exc:
            uncertain = child_attempted
            item = {'case_id': case['case_id'], 'method_id': 'paper-fullfile-reliability.2',
                    'baseline_status': 'environment_error', 'error': type(exc).__name__, 'attempt': attempt,
                    'error_details': {'stage': 'batch_child_usage_unknown' if uncertain else 'case_preparation',
                                      'code': type(exc).__name__, 'recoverable': False},
                    'workspace': str(workspace), 'usage': {'total_tokens': 0, 'cost': 0,
                    'model_calls': assigned_calls if uncertain else 0,
                    'unmetered_reserved_cost': assigned_cost if uncertain else 0,
                    'unmetered_reserved_tokens': int(os.environ.get('BB_FULLFILE_MAX_TOKENS', '80000')) if uncertain else 0,
                    'unmetered_calls': assigned_calls if uncertain else 0,
                    'currency': currency}, 'elapsed_seconds': 0}
        write_json(case_dir / f'attempt-{attempt:03}.json', item)
        write_json(result_path, item)
        spent += item.get('usage', {}).get('cost', item.get('usage', {}).get('cost_usd', 0))
        spent += item.get('usage', {}).get('unmetered_reserved_cost',
                                         item.get('usage', {}).get('unmetered_reserved_usd', 0))
        calls += item.get('usage', {}).get('model_calls', 0)
        print(case['case_id'], item['baseline_status'], 'attempt', attempt)
        if uncertain:
            print('batch_stopped_unknown_child_usage')
            break


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('audit', 'prepare', 'run', 'report', 'case-report', 'bundle', 'bundle-check', 'record-build', 'source-check'))
    parser.add_argument('--archive', type=Path, required=True)
    parser.add_argument('--runs', type=Path, required=True)
    parser.add_argument('--scope', choices=('daily', 'full'), default='daily')
    parser.add_argument('--order', choices=('manifest', 'interleaved'), default='manifest')
    parser.add_argument('--ids', nargs='*', default=[])
    parser.add_argument('--retry', action='store_true')
    parser.add_argument('--bundle', type=Path)
    parser.add_argument('--suite-id', default='development-recommended-v1')
    parser.add_argument('--container')
    parser.add_argument('--changes', type=Path)
    parser.add_argument('--build-log', type=Path)
    parser.add_argument('--missing-reason', choices=('not_started', 'batch_cap_reached', 'run_in_progress'),
                        default='not_started')
    args = parser.parse_args(argv)
    suite, cases, by_id = load(args.archive, SUITE, args.command == 'audit')
    frozen = json.loads(CASE_LIST.read_text(encoding='utf-8'))
    if (frozen.get('archive_sha256') != suite['archive_sha256'] or
        frozen.get('manifest_sha256') != suite['manifest_sha256'] or
        [(row['case_id'], row['direction'], row['source_input_aggregate_sha256']) for row in frozen.get('cases', [])] !=
        [(case['case_id'], case['platform']['direction'], case['integrity']['source_input_aggregate_sha256']) for case in cases]):
        raise ValueError('frozen_full_case_list_mismatch')
    selected = _selected(suite, by_id, args.scope, args.ids)
    if args.order == 'interleaved':
        if args.scope != 'full' or args.ids:
            raise ValueError('interleaving_requires_full_scope_without_ids')
        selected = interleave_by_direction(selected)
    if args.command == 'audit':
        print(json.dumps({'archive_sha256': suite['archive_sha256'], 'manifest_sha256': suite['manifest_sha256'],
                          'full_case_count': len(cases), 'direction_counts': suite['direction_counts'],
                          'fixed_daily_ids': suite['daily_case_ids']}, ensure_ascii=False, indent=2))
    elif args.command == 'prepare':
        for case in selected:
            root = args.runs / case['case_id'] / 'prepared'
            prepare_case(args.archive, case, root)
            print('prepared', case['case_id'], root)
    elif args.command == 'run':
        if args.order == 'interleaved':
            order = {'dataset_sha256': suite['archive_sha256'], 'order': 'interleaved',
                     'case_ids': [case['case_id'] for case in selected]}
            order['case_ids_sha256'] = digest(('\n'.join(order['case_ids']) + '\n').encode())
            path = args.runs / 'full-case-order.json'
            if path.exists() and json.loads(path.read_text(encoding='utf-8')) != order:
                raise ValueError('frozen_full_order_mismatch')
            write_json(path, order)
        run_cases(args.archive, selected, args.runs, args.retry)
    elif args.command == 'bundle':
        if not args.bundle:
            raise ValueError('bundle_output_required')
        make_bundle(selected, args.runs, args.bundle, args.suite_id)
        print(json.dumps(check_bundle(args.bundle), indent=2))
    elif args.command == 'bundle-check':
        if not args.bundle:
            raise ValueError('bundle_path_required')
        print(json.dumps(check_bundle(args.bundle), indent=2))
    elif args.command == 'record-build':
        if len(args.ids) != 1 or not args.container or not args.changes or not args.build_log:
            raise ValueError('record_build_requires_one_case_and_build_evidence')
        print(json.dumps(record_build(args.runs, selected[0], args.container, args.changes,
                                      args.build_log), indent=2))
    elif args.command == 'source-check':
        print(json.dumps({case['case_id']: check_source_package(args.runs, case)
                          for case in selected if (args.runs / case['case_id'] / 'result.json').is_file()},
                         ensure_ascii=False, indent=2))
    elif args.command == 'case-report':
        print(json.dumps(case_rows(selected, args.runs, args.missing_reason), ensure_ascii=False, indent=2))
    else:
        print(json.dumps(summarize(cases, args.runs), ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
