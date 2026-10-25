"""Read-only reuse of the exact original Core negative calibration.

The old check/build times remain historical. This evidence is new diagnostic
input for an unchanged source tree, never a new build of its re-exported DSC.
"""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import shutil

from . import platform_rounds as platform
from .source import sha, save, inventory
from .vm_bridge import CORE, VM_UUID, ENGINE, CORE_IMAGE, CORE_SCRIPT_SHA
from .vm_link import digest, verify_agent_receipt

VALIDATOR = 'archived-native-original-negative-v1'
SCHEMA = 'evident-archived-original-negative-evidence-v1'
ROOT = Path('D:/竞赛/build-bench/environment/official-validator-vm-20261023/source-build-validation-20261023T153915Z/exports/core-orig-native')
EXPECTED = {
    'source_tree_sha256': 'b86c57fb22b3ec7dc77b94311db979e1dcad42a13c334b2dca57d1051a9541dd',
    'delivered_dsc_sha256': '24180f9a5249c41b4bfef9ea801bc2eccfd6eb282c4d8cff46b6c97f4c08401a',
    'original_dsc_sha256': 'da821a02d131172c57a9831333a07bcffa1ad3636b4cf8ed65857d22dc979926',
    'boot_id': 'ca0070bd-c712-4156-834a-86d2b14201bf',
    'manifest_sha256': 'a235609a3c7b1a1e271a1fdc6db34123354d6c4e9d13be5be74eae8707478a15',
    'lock_sha256': 'ea68dcfb0304c614b64774c0c8544518edf5600655bc470a9cf3beb4846fbcaa',
    'native_proof_sha256': '07236a355f8f66d9ff461eddae55612db3fa19c4f5c1e66508c9c4c96d101263',
    'original_inputs': [
        {'name': 'libbpp-core_2.4.1-6.debian.tar.xz', 'bytes': 32856, 'sha256': 'dd38be550f3949bd338d1857bf48531faac6d43b520a7db1c3c6241bc938398d'},
        {'name': 'libbpp-core_2.4.1-6.dsc', 'bytes': 2119, 'sha256': 'da821a02d131172c57a9831333a07bcffa1ad3636b4cf8ed65857d22dc979926'},
        {'name': 'libbpp-core_2.4.1.orig.tar.gz', 'bytes': 361311, 'sha256': '1150b8ced22cff23dd4770d7c23fad11239070b44007740e77407f0d746c0af6'}],
    'raw_sha256': {
        'calibration-receipt.json': '7b9aabeaaaef27653e392a0484f79a303c8a00d355a4d036dbe0a92a94983aae',
        'check-receipt.json': '75fc0416098ae9afdd31039417b0414ee741da78103a8d3f0298dccc3ce3ecbc',
        'build-receipt.json': '7c284e2b78e3072028e972cdf7ee66af6b4afe5ef82314ac4dc1908d7493a712',
        'build-result.json': 'd73d70f94d521fce14e3060f765553c74de7c2eaa9fd068522ae60531c6fb9ec',
        'build-diagnostics.json': '96d75351096af21493192439f8ecacb44a97ccd65d4f7c51b528836616188e60',
        'build.log': '684720fbca53db4f2e7eaac5d3f018235eb9f78132b3504fa09641769339b2cd'},
    'log_lines': 2347, 'symbol_lines': 139, 'symbol_hunks': 12,
}


def need(ok, reason):
    if not ok:
        raise ValueError('archived_core_'+reason)


def read(path):
    return platform.read(path)


def regular(path):
    path = Path(path)
    need(path.is_file() and not path.is_symlink(), 'regular_file_required')
    return path


def reference(path, name):
    path = regular(path)
    return {'path': name, 'bytes': path.stat().st_size, 'sha256': sha(path)}


def relative(name):
    need(isinstance(name, str) and name and '\\' not in name and ':' not in name
         and not PurePosixPath(name).is_absolute()
         and all(part not in ('', '.', '..') for part in name.split('/')), 'relative_reference_required')
    return name


def _files(manifest, root):
    rows = manifest.get('files'); need(isinstance(rows, list) and rows, 'raw_inventory_required')
    result = {}
    for item in rows:
        name = relative(item['path']); path = Path(root)/name
        need(name not in result and path.resolve().is_relative_to(Path(root).resolve()), 'raw_scope_changed')
        for parent in path.parents:
            if parent == Path(root).parent:
                break
            need(not parent.is_symlink(), 'raw_symlink_parent')
        regular(path)
        need(type(item.get('bytes')) is int and path.stat().st_size == item['bytes']
             and sha(path) == item.get('sha256'), 'raw_bytes_changed')
        result[name] = path
    return result


def symbols(log):
    lines = regular(log).read_text(encoding='utf-8').splitlines()
    need(len(lines) == EXPECTED['log_lines'] and lines[-1] ==
         '[build-case] [event] {"event":"stage","stage":"package_build","state":"failed"}',
         'complete_terminal_log_required')
    clean = [re.sub(r'^\[\s*\d+s\] ?', '', line) for line in lines]
    starts = [i for i, line in enumerate(clean) if line.startswith('--- debian/libbpp-core4.symbols.amd64 ')]
    need(len(starts) == 1, 'symbols_block_required')
    start = starts[0]
    need(clean[start+1].startswith('+++ dpkg-gensymbols'), 'symbols_header_changed')
    end = next((i for i in range(start+2, len(clean)) if clean[i].startswith('dh_makeshlibs: error:')), None)
    need(end is not None, 'symbols_block_truncated')
    body = clean[start:end]; hunks = []
    for index, line in enumerate(body):
        match = re.match(r'^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@', line)
        if match:
            stop = next((j for j in range(index+1, len(body)) if body[j].startswith('@@ ')), len(body))
            chunk = body[index+1:stop]
            need(sum(s.startswith((' ', '-')) for s in chunk) == int(match[2] or 1)
                 and sum(s.startswith((' ', '+')) for s in chunk) == int(match[4] or 1),
                 'symbols_hunk_truncated')
            hunks.append(line)
    need(len(body) == EXPECTED['symbol_lines'] and len(hunks) == EXPECTED['symbol_hunks']
         and any('some symbols or patterns disappeared' in s for s in clean)
         and any('100% tests passed, 0 tests failed out of 19' in s for s in clean),
         'source_failure_log_required')
    return {'start_line': start+1, 'end_line': end, 'lines': len(body), 'hunks': len(hunks),
            'body_sha256': hashlib.sha256(('\n'.join(body)+'\n').encode()).hexdigest()}


def _times(calibration, check, build):
    keys = ('started_at', 'ended_at', 'duration_seconds', 'exit_code')
    return {'calibration_started_at': calibration.get('started_at'),
            'calibration_ended_at': calibration.get('ended_at'),
            'check': {key:check.get(key) for key in keys},
            'build': {key:build.get(key) for key in keys}}


def _row(row, raw, request, inputs=None):
    need(row.get('case_id') == CORE and type(row.get('round')) is int and row['round'] == 1,
         'only_Core_R1_permitted')
    tree = EXPECTED['source_tree_sha256']; dsc = EXPECTED['delivered_dsc_sha256']
    delivery = row.get('delivery', {})
    need(row.get('original_hash') == row.get('round_start_hash') == tree
         and delivery.get('roundtrip_inventory_sha256') == tree and delivery.get('dsc_sha256') == dsc
         and row.get('quality', {}).get('net_modified') is False
         and row.get('quality', {}).get('status') == 'clean', 'unchanged_original_tree_required')
    verify_agent_receipt(request, raw)
    need(raw.get('case_id') == CORE and raw.get('round') == 1 and raw['agent_process']['exit_code'] == 0
         and not raw['agent_process'].get('watchdog_timeout')
         and raw.get('result', {}).get('model_status') == 'completed'
         and raw.get('result', {}).get('stop_reason') == 'model_finish'
         and raw.get('delivery', {}).get('dsc_sha256') == dsc,
         'completed_Agent_proof_required')
    need(all(platform.digest(raw.get(key)) == tree for key in
             ('original_inventory', 'candidate_inventory', 'roundtrip_inventory')), 'Agent_source_tree_changed')
    if row.get('workspace'):
        ws = Path(row['workspace'])
        need(all((ws/name).is_dir() and platform.digest(inventory(ws/name)) == tree for name in
                 ('original-source', 'work/repo', 'output/agent-delivery/roundtrip')),
             'current_workspace_tree_changed')
    if inputs is not None:
        table = {item['path']: item for item in raw.get('files', [])}
        for item in inputs:
            proof = table.get('workspace/input/source/'+item['name'], {})
            need(all(proof.get(k) == item[k] for k in ('bytes', 'sha256')), 'Agent_original_input_changed')


def _verify(path, *, expected_binding=None, source_row=None, config=None):
    path = regular(path); manifest = read(path); root = path.parent
    need(manifest.get('schema') == SCHEMA and manifest.get('validator') == VALIDATOR
         and manifest.get('case_id') == CORE and manifest.get('round') == 1
         and manifest.get('historical_reuse') is True
         and manifest.get('performed_after_current_Agent_exit') is False, 'manifest_scope_changed')
    files = _files(manifest, root)
    def raw(name):
        need('raw/'+name in files, 'required_raw_file_missing')
        return read(files['raw/'+name])
    need(manifest.get('source_tree_sha256') == EXPECTED['source_tree_sha256']
         and manifest.get('delivered_dsc_sha256') == EXPECTED['delivered_dsc_sha256']
         and manifest.get('original_dsc_sha256') == EXPECTED['original_dsc_sha256']
         and manifest.get('original_inputs') == EXPECTED['original_inputs'], 'frozen_source_identity_changed')
    for name, expected in EXPECTED['raw_sha256'].items():
        need('raw/'+name in files and sha(files['raw/'+name]) == expected, 'original_calibration_changed')
    calibration = raw('calibration-receipt.json'); check = raw('check-receipt.json')
    build = raw('build-receipt.json'); result = raw('build-result.json'); diagnostic = raw('build-diagnostics.json')
    need(calibration.get('case_id') == CORE and calibration.get('input_kind') == 'original_public_source'
         and calibration.get('path_kind') == 'independent_proven_native_x86_adapter'
         and calibration.get('source_modified') is False and calibration.get('official_files_modified') is False
         and calibration.get('check_exit_code') == calibration.get('adapter_check_exit') == 0
         and calibration.get('build_exit_code') == calibration.get('fullbuild_exit') == 1,
         'original_negative_receipt_required')
    input_rows = sorted([{'name': PurePosixPath(i['path']).name, 'bytes': i['bytes'], 'sha256': i['sha256']}
                         for i in calibration.get('input_files', [])], key=lambda r:r['name'])
    need(input_rows == EXPECTED['original_inputs'], 'calibration_original_inputs_changed')
    for item in input_rows:
        need('raw/original-input/'+item['name'] in files
             and sha(files['raw/original-input/'+item['name']]) == item['sha256'], 'original_input_bytes_changed')
    need(check.get('exit_code') == 0 and build.get('exit_code') == 1
         and all(value.get('interrupted') is False and value.get('error') is None
                 and value.get('own_session_cleanup') is None for value in (check, build))
         and all(value.get('started_at') and value.get('ended_at') for value in (check, build)),
         'real_old_process_receipts_required')
    need(result.get('case_id') == CORE and result.get('status') == 'failed'
         and result.get('build_exit_code') == 1 and result.get('timed_out') is False
         and diagnostic.get('case_id') == CORE and diagnostic.get('status') == 'failed'
         and diagnostic.get('environment') is None and diagnostic.get('dependency_preflight', {}).get('passed') is True
         and diagnostic.get('execution', {}).get('launched') is True
         and diagnostic.get('execution', {}).get('reached_real_build') is True
         and diagnostic.get('execution', {}).get('stage') == 'package_build'
         and diagnostic.get('execution', {}).get('resolver_unresolved_count') == 0,
         'actionable_package_failure_required')
    native = raw('native-proof.json'); route = manifest.get('route', {})
    need(route == {'vm_uuid': VM_UUID, 'engine_id': ENGINE, 'boot_id': EXPECTED['boot_id'],
        'image_id': CORE_IMAGE, 'script_sha256': CORE_SCRIPT_SHA,
        'manifest_sha256': EXPECTED['manifest_sha256'], 'lock_sha256': EXPECTED['lock_sha256'],
        'native_proof_sha256': EXPECTED['native_proof_sha256']}, 'route_identity_changed')
    need(all(calibration.get(k) == route[v] for k,v in
             (('vm_uuid','vm_uuid'),('engine_id','engine_id'),('boot_id','boot_id'),('runtime_id','image_id'),
              ('adapter_sha256','script_sha256'),('manifest_sha256','manifest_sha256'),('lock_sha256','lock_sha256')))
         and sha(files['raw/native-proof.json']) == route['native_proof_sha256']
         and native.get('status') == 'local_native_x86_probe_qualification_accepted'
         and native.get('verified_file_count') == 304 and native.get('official_gate') == 'unmet'
         and all(native.get(k) == route[v] for k,v in
                 (('vm_uuid','vm_uuid'),('engine_id','engine_id'),('boot_id','boot_id'),('runtime_id','image_id'))),
         'native_route_proof_changed')
    need(manifest.get('symbols_diff') == symbols(files['raw/build.log']), 'symbols_summary_changed')
    need(manifest.get('old_times') == _times(calibration, check, build), 'old_times_changed')
    agent = raw('agent-receipt.json'); request = raw('agent-request.json')
    temporary_row = {'case_id': CORE, 'round': 1, 'original_hash': EXPECTED['source_tree_sha256'],
        'round_start_hash': EXPECTED['source_tree_sha256'], 'delivery': {
            'roundtrip_inventory_sha256': EXPECTED['source_tree_sha256'],
            'dsc_sha256': EXPECTED['delivered_dsc_sha256']}, 'quality': {'net_modified': False, 'status': 'clean'}}
    _row(temporary_row, agent, request, input_rows)
    need(manifest.get('agent_receipt_sha256') == sha(files['raw/agent-receipt.json'])
         and manifest.get('agent_request_sha256') == digest(request), 'Agent_receipt_binding_changed')
    if source_row is not None:
        _row(source_row, agent, request, input_rows)
        need(source_row.get('vm_agent_evidence', {}).get('sha256') == manifest['agent_receipt_sha256'],
             'current_Agent_receipt_changed')
    if config is not None:
        actual = config.get('vm_runner', {}).get('routes', {}).get(CORE, {})
        proof = actual.get('native_proof', {})
        case_files = {item.get('path'):item for item in actual.get('case_inventory', [])}
        need(actual.get('image_id') == route['image_id'] and actual.get('script_sha256') == route['script_sha256']
             and proof.get('sha256') == route['native_proof_sha256'] and proof.get('boot_id') == route['boot_id']
             and proof.get('vm_uuid') == route['vm_uuid'] and proof.get('engine_id') == route['engine_id']
             and proof.get('runtime_id') == route['image_id']
             and case_files.get('manifest.json', {}).get('sha256') == route['manifest_sha256']
             and case_files.get('config/dependency-lock.json', {}).get('sha256') == route['lock_sha256'],
             'frozen_route_changed')
    observed = _binding(path, manifest)
    if expected_binding is not None:
        # manifest_path is a Host-only locator. Guest paths come from feedback.
        need({k:v for k,v in observed.items() if k!='manifest_path'} ==
             {k:v for k,v in expected_binding.items() if k!='manifest_path'}, 'frozen_binding_changed')
    return manifest


def _binding(path, value):
    return {'schema': 'evident-archived-core-negative-binding-v1', 'validator': VALIDATOR,
        'manifest_path': str(Path(path).resolve()), 'manifest_sha256': sha(path),
        **{k:value[k] for k in ('case_id','round','source_tree_sha256','delivered_dsc_sha256','original_dsc_sha256')},
        'historical_reuse': True}


def binding(manifest_path):
    value = _verify(manifest_path)
    return _binding(manifest_path, value)


def validate_binding(value, source_row=None, config=None):
    return _verify(value['manifest_path'], expected_binding=value, source_row=source_row, config=config)


def build_evidence(source_run, destination, *, archive_root=None):
    source_run = Path(source_run); destination = Path(destination)
    need(not destination.exists(), 'destination_must_be_new')
    config = read(source_run/'run-config.json')
    need(config == read(source_run/'freeze.json'), 'source_freeze_changed')
    rows = read(source_run/'local-rounds.json')['cases'][CORE]
    need(len(rows) == 1, 'exact_consumed_Core_R1_required')
    row = rows[0]; ws = Path(row['workspace']); archive = ROOT if archive_root is None else Path(archive_root)
    agent_ref = row['vm_agent_evidence']; request_ref = row['vm_request']
    need(sha(regular(agent_ref['path'])) == agent_ref['sha256']
         and sha(regular(request_ref['path'])) == request_ref['sha256'], 'source_Agent_reference_changed')
    agent = read(agent_ref['path']); request = read(request_ref['path'])
    _row(row, agent, request, EXPECTED['original_inputs'])
    paths = {'agent-receipt.json': Path(agent_ref['path']), 'agent-request.json': Path(request_ref['path']),
        'calibration-receipt.json': archive/'receipt.json',
        'check-receipt.json': archive/'proven-native-x86-adapter-check-receipt.json',
        'build-receipt.json': archive/'proven-native-x86-adapter-build-receipt.json',
        'build-result.json': archive/'validator-output/build-result.json',
        'build-diagnostics.json': archive/'validator-output/build-diagnostics.json',
        'build.log': archive/'validator-output/build.log',
        'native-proof.json': Path(config['vm_runner']['routes'][CORE]['native_proof']['local_evidence']['path'])}
    for item in EXPECTED['original_inputs']:
        path = regular(ws/'input/source'/item['name'])
        need(path.stat().st_size == item['bytes'] and sha(path) == item['sha256'], 'current_original_input_changed')
        paths['original-input/'+item['name']] = path
    destination.mkdir(parents=True)
    files = []
    for name, path in paths.items():
        regular(path); target = destination/'raw'/name; target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target); files.append(reference(target, 'raw/'+name))
    calibration = read(paths['calibration-receipt.json'])
    manifest = {'schema': SCHEMA, 'validator': VALIDATOR, 'case_id': CORE, 'round': 1,
        **{k:EXPECTED[k] for k in ('source_tree_sha256','delivered_dsc_sha256','original_dsc_sha256','original_inputs')},
        'agent_receipt_sha256': agent_ref['sha256'], 'agent_request_sha256': digest(request),
        'historical_reuse': True, 'performed_after_current_Agent_exit': False,
        'scope': 'same_original_source_tree_historical_negative_diagnostic_not_current_DSC_build',
        'route': {'vm_uuid': VM_UUID, 'engine_id': ENGINE, 'boot_id': EXPECTED['boot_id'],
            'image_id': CORE_IMAGE, 'script_sha256': CORE_SCRIPT_SHA,
            'manifest_sha256': EXPECTED['manifest_sha256'], 'lock_sha256': EXPECTED['lock_sha256'],
            'native_proof_sha256': EXPECTED['native_proof_sha256']},
        'old_times': _times(calibration, read(paths['check-receipt.json']), read(paths['build-receipt.json'])),
        'symbols_diff': symbols(paths['build.log']), 'files': sorted(files, key=lambda r:r['path'])}
    save(destination/'evidence.json', manifest)
    _verify(destination/'evidence.json', source_row=row, config=config)
    return binding(destination/'evidence.json')


def make_feedback(row, evidence_dir, config):
    manifest_path = Path(evidence_dir)/'evidence.json'
    frozen = config['archived_core_negative']
    manifest = _verify(manifest_path, expected_binding=frozen, source_row=row, config=config)
    target = Path(row['workspace'])/'independent-final-workspace/output/archived-core-original'
    if target.exists():
        _verify(target/'evidence.json', expected_binding=frozen, source_row=row, config=config)
    else:
        target.mkdir(parents=True)
        # Copy only explicitly enumerated original evidence. Unlisted nearby
        # files are never imported into an Agent's feedback workspace.
        for item in manifest['files']:
            output = target/item['path']; output.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(manifest_path.parent/item['path'], output)
        shutil.copyfile(manifest_path, target/'evidence.json')
    archive_ref = {'path': str(target/'evidence.json'), 'sha256': sha(target/'evidence.json')}
    log = target/'raw/build.log'
    value = {'schema': 'evident-local-feedback-v1', 'feedback_source': 'local_development',
        'validator': VALIDATOR, 'case_id': CORE, 'round': 1, 'status': 'build_failed', 'phase': 'build',
        'actionable': True, 'official_environment': False, 'validation_scope': 'controlled_local',
        'candidate_hash': manifest['source_tree_sha256'], 'dsc_sha256': manifest['delivered_dsc_sha256'],
        'log_path': str(log), 'log_sha256': sha(log), 'log_complete': True,
        'archive_evidence': archive_ref, 'historical_reuse': True,
        'performed_after_current_Agent_exit': False, 'independent_acceptance_after_agent_exit': False,
        'original_calibration_times': copy.deepcopy(manifest['old_times']), 'scope': manifest['scope'],
        'artifacts': [], 'quality': row['quality'], 'quality_evidence': row['quality_evidence']}
    proof = target/'feedback.json'
    if proof.exists():
        need(read(proof) == value, 'derived_feedback_is_immutable')
    else:
        save(proof, value)
    result = {**value, 'build_evidence': {'path': str(proof), 'sha256': sha(proof)}}
    validate_feedback(row, result, config)
    return result


def validate_feedback(row, value, config):
    """Guest-safe: never dereference the Host-only frozen manifest_path."""
    expected = config['archived_core_negative']; ws = Path(row['workspace'])
    target = ws/'independent-final-workspace/output/archived-core-original'
    ref = value.get('archive_evidence', {})
    need(Path(ref.get('path', '')).resolve() == (target/'evidence.json').resolve()
         and ref.get('sha256') == expected.get('manifest_sha256'), 'feedback_manifest_binding_changed')
    manifest = _verify(ref['path'], expected_binding=expected, source_row=row, config=config)
    log = target/'raw/build.log'; proof = target/'feedback.json'
    need(value.get('validator') == VALIDATOR and value.get('schema') == 'evident-local-feedback-v1'
         and value.get('feedback_source') == 'local_development' and value.get('case_id') == CORE
         and value.get('round') == 1 and value.get('status') == 'build_failed' and value.get('phase') == 'build'
         and value.get('actionable') is True and value.get('official_environment') is False
         and value.get('validation_scope') == 'controlled_local'
         and value.get('candidate_hash') == manifest['source_tree_sha256']
         and value.get('dsc_sha256') == manifest['delivered_dsc_sha256']
         and value.get('historical_reuse') is True and value.get('performed_after_current_Agent_exit') is False
         and value.get('independent_acceptance_after_agent_exit') is False
         and value.get('original_calibration_times') == manifest['old_times']
         and value.get('scope') == manifest['scope'] and value.get('artifacts') == []
         and value.get('log_complete') is True and Path(value.get('log_path', '')).resolve() == log.resolve()
         and value.get('log_sha256') == sha(log) and value.get('quality') == row['quality']
         and value.get('quality_evidence') == row['quality_evidence'], 'feedback_scope_or_identity_changed')
    need(value.get('build_evidence') == {'path': str(proof), 'sha256': sha(regular(proof))}
         and read(proof) == {k:v for k,v in value.items() if k!='build_evidence'}, 'feedback_proof_changed')
    return manifest
