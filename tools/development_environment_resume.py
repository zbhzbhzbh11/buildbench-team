"""Read-only proof for a new round after a dependency-only external stop.

This exception never reopens an old Case or changes an Agent identity. Budget
registration independently checks the live nonce and preserved record prefix.
"""
from __future__ import annotations

import math
from pathlib import Path

from tools import development_round_contract as c
from tools import formal_case_validation as v
from tools import threecase_evaluation_validation as val

REQUIRED = {'prior_contract', 'prior_result', 'prior_registry', 'prior_dependency',
            'recovery_binding', 'recovery_result', 'recovery_windows',
            'recovery_helper', 'recovery_wrapper', 'recovery_launcher', 'recovery_complete_clock'}


def _require(condition, reason):
    if not condition:
        raise ValueError('environment_resume_' + reason)


def _zero(receipt):
    return all(type(receipt.get(k)) is int and receipt[k] == 0 for k in ('HTTP','target_full_builds'))


def _clock(path, *, resources=False):
    """Recompute all adjacent and first-to-last intervals from raw pairs."""
    data = c.read(path)
    samples = data.get('clock_samples' if resources else 'samples')
    _require(type(samples) is list and len(samples) >= 2, 'clock_samples_missing')
    pairs = []
    for sample in samples:
        wall, mono = (sample.get('wall_clock'),sample.get('monotonic')) if resources else (
            sample.get('wall'),sample.get('mono'))
        _require(all(type(x) in (int,float) and math.isfinite(x) for x in (wall,mono)), 'clock_nonfinite')
        pairs.append((wall,mono))
    drift = []
    for (w0,m0),(w1,m1) in [*zip(pairs,pairs[1:]), (pairs[0],pairs[-1])]:
        _require(m1 > m0, 'clock_monotonic_not_progressing')
        drift.append(abs((w1-w0)-(m1-m0)))
    _require(max(drift) <= .1, 'complete_100ms_clock_failed')
    # Receipt flags do not decide timing. The failed operation may have passed
    # false with a sound clock, and a false numeric summary cannot hide a jump.
    _require('threshold_seconds' not in data or data['threshold_seconds'] == .1, 'clock_threshold_changed')
    return max(drift)


def _validate(contract):
    manifest = {}

    def bind(path, digest):
        path = c.absolute(path)
        c.reference(path,digest)
        name = str(path)
        _require(name not in manifest or manifest[name] == digest, 'conflicting_reference')
        manifest[name] = digest
        return path

    def obj(ref):
        _require(type(ref) is dict and set(ref) == {'path','sha256'}, 'reference_invalid')
        return c.read(bind(ref['path'],ref['sha256']))

    def sha_map(mapping):
        _require(type(mapping) is dict and bool(mapping), 'evidence_manifest_missing')
        for path, digest in mapping.items(): bind(path,digest)

    proof_ref = contract.get('environment_resume')
    proof = obj(proof_ref)
    _require(set(proof) == {'schema_version','round_id','prior_round_id','budget_nonce','authorization_quote','references'}
        and proof['schema_version'] == 'agent-development-environment-resume.1', 'proof_invalid')
    prior_id, ident = contract['prior_round_id'], contract['round_id']
    _require(proof['round_id'] == ident and proof['prior_round_id'] == prior_id and prior_id < ident,
             'round_rebound')
    _require(Path(proof_ref['path']) == c.absolute(contract['root'])/'environment-resume.json', 'proof_path_rebound')
    _require(type(proof['authorization_quote']) is str and proof['authorization_quote'].strip()
             and c.hexadecimal(proof['budget_nonce'],32), 'authorization_or_nonce_invalid')
    refs = proof['references']
    _require(type(refs) is dict and REQUIRED <= set(refs), 'required_references_missing')
    for ref in refs.values():
        _require(type(ref) is dict and set(ref) == {'path','sha256'}, 'reference_invalid')
        bind(ref['path'],ref['sha256'])
    prior = c.load_contract(refs['prior_contract']['path'])
    _require(Path(refs['prior_contract']['path']) == c.absolute(contract['root']).parent/prior_id/'contract.json'
             and prior['round_id'] == prior_id, 'prior_contract_rebound')
    for key in ('agent','loop_authority_path','loop_authority_sha256','http_amendment',
                'history_source','case_ids','round_limits','input_from_original'):
        _require(c.identical(contract.get(key),prior.get(key)), 'identity_changed:' + key)
    result = obj(refs['prior_result'])
    _require(Path(refs['prior_result']['path']) == c.absolute(prior['result_path'])
        and result['schema_version'] == 'agent-development-round-result.1'
        and result['round_id'] == prior_id and result['status'] == 'blocked'
        and type(result['completed_cases']) is int and result['completed_cases'] == 0
        and type(result['verified_fixes']) is int and result['verified_fixes'] == 0
        and result['decision_provisional'] is False
        and result['agent_commit'] == prior['agent']['commit']
        and result['agent_version'] == prior['agent']['version'], 'prior_result_not_unstarted_blocked')
    failure_path = c.absolute(prior['root'])/'evidence/deps-case1.failure.json'
    _require(result['failures'] == [str(failure_path)], 'prior_stop_failures_rebound')
    bind(failure_path,c.sha(failure_path))
    _require(c.read(failure_path) == dict(phase='deps',case_index=1,stage='operation',
        type='ValidationHardStop',reason='dependency_probe_environment_failure'), 'prior_stop_failure_rebound')
    _require(obj({k:result['round_contract'][k] for k in ('path','sha256')}) == prior, 'prior_result_contract_rebound')
    rows = result['cases']
    _require(type(rows) is list and len(rows) == 3, 'prior_cases_missing')
    for i, row in enumerate(rows,1):
        _require(row['case_id'] == prior['case_ids'][i-1] and type(row['case_index']) is int
            and row['case_index'] == i and row['status'] == 'not_run_due_to_stop'
            and row['closed'] is False and row['verified_fix'] is False, 'prior_case_already_run')
    registry = obj(refs['prior_registry'])
    _require(Path(refs['prior_registry']['path']) == c.absolute(prior['root'])/'evidence/model-registry.json'
        and registry['development']['round_id'] == prior_id
        and registry['development']['contract_path'] == refs['prior_contract']['path']
        and registry['development']['contract_sha256'] == refs['prior_contract']['sha256']
        and len(registry['cases']) == 3, 'prior_registry_rebound')
    for i, row in enumerate(registry['cases'],1):
        workspace = c.absolute(prior['native_root'])/f'cases/{i}/workspace'
        ledger = workspace/'output/runtime-state/budget-ledger.json'
        _require(row['index'] == i and row['case_id'] == prior['case_ids'][i-1]
            and row['status'] == 'not_started' and row['attempt'] is None
            and c.absolute(row['workspace']) == workspace and c.absolute(row['ledger_path']) == ledger
            and c.absolute(row['case_budget_path']) == ledger.with_name('case-budget.json')
            and row['checkpoint_case_budget_sha256'] is None, 'prior_case_attempt_exists')
        bind(ledger,row['checkpoint_ledger_sha256'])
        bind(row['source_ledger_path'],row['source_ledger_sha256'])
        _require(c.read(ledger).get('records') == [] and c.read(row['source_ledger_path']).get('records') == [],
                 'prior_case_ledger_used')
        _require(not ledger.with_name('case-budget.json').exists()
            and not ledger.with_name('production-attempt.json').exists(), 'prior_case_marker_exists')
    failed = obj(refs['prior_dependency'])
    failed_root = c.absolute(prior['native_root'])/'dependencies/1'
    _require(Path(refs['prior_dependency']['path']) == failed_root/'result.json'
        and failed['passed'] is False and failed['cleanup_confirmed'] is True
        and failed['failure'] == {'type':'ValidationHardStop','reason':'dependency_probe_environment_failure'},
        'prior_stop_not_dependency_environment')
    sha_map(failed['evidence_sha256'])
    for name in ('host-clock.json','docker-clock.json','resources.json'):
        _require(str(failed_root/name) in manifest,'prior_clock_not_bound')
        _clock(failed_root/name,resources=name=='resources.json')
    _require(str(failed_root/'dependencies.log') in manifest and
        any(word in (failed_root/'dependencies.log').read_text(errors='replace').lower()
            for word in ('tls','handshake')), 'prior_transport_failure_missing')
    binding = obj(refs['recovery_binding'])
    expected_identity = dict(agent_commit=prior['agent']['commit'],agent_version=prior['agent']['version'],
        files=prior['agent']['files'],package=prior['agent']['package_path'],package_sha256=prior['agent']['package_sha256'])
    _require(_zero(binding) and binding['prior_round'] == prior_id
        and binding['authorization_quote'] == proof['authorization_quote']
        and c.identical(binding['identity'],expected_identity)
        and binding['budget_before']['identity']['nonce'] == proof['budget_nonce'], 'recovery_binding_rebound')
    for key in ('prior_contract','prior_result'):
        _require(binding['prior_hashes'].get(refs[key]['path']) == refs[key]['sha256'], 'old_evidence_rebound')
    prepared_path = c.absolute(prior['root'])/'evidence/prepared.json'
    _require(str(prepared_path) in binding['prior_hashes'], 'prior_prepared_not_bound')
    # The live total ledger legitimately changes on registration/settlement.
    # Its immutable snapshot is the already-bound binding.json, never a frozen
    # reference to a mutable file. The budget module validates its live prefix.
    for path,digest in binding['prior_hashes'].items():
        if Path(path).name not in ('total-budget.json','total-budget.intent.json'): bind(path,digest)
    prepared = c.read(prepared_path)
    _require(len(prepared['cases']) == 3 and len(prepared['controls']) == 3
        and c.identical(prepared['fixed'],expected_identity)
        and [row['case_id'] for row in prepared['cases']] == prior['case_ids'], 'original_inputs_rebound')
    for path,digest in prepared['references'].items():
        if Path(path).name not in ('total-budget.json','total-budget.intent.json'): bind(path,digest)
    for row,control in zip(prepared['cases'],prepared['controls']):
        val.check_original_material(control,row,prepared['build_configuration'])
    first_row, config = prepared['cases'][0], prepared['build_configuration']
    old_launch_path = failed_root/'launch.json'
    _require(str(old_launch_path) in manifest, 'prior_launch_not_bound')
    old_launch = c.read(old_launch_path)
    expected_old = v.docker_command(Path(first_row['prepared']['repo'])/'input',failed_root/'artifacts',
        first_row['metadata'],old_launch['container'],1800,configuration=config)
    expected_old[-1] = val.dependencies_script()
    _require(_zero(old_launch) and old_launch['command'] == expected_old
        and old_launch['case_id'] == first_row['case_id']
        and old_launch['candidate_sha256'] == first_row['candidate_sha256']
        and old_launch['profile'] == first_row['build_profile']
        and old_launch['build_configuration_sha256'] == v.tree_digest(config)
        and old_launch['script_sha256'] == v.digest(expected_old[-1].encode()), 'prior_launch_rebound')
    launcher = obj(refs['recovery_launcher'])
    _require(_zero(launcher) and launcher['helper_sha256'] == refs['recovery_helper']['sha256']
        and launcher['wrapper_sha256'] == refs['recovery_wrapper']['sha256']
        and binding['helper_sha256'] == refs['recovery_helper']['sha256'], 'recovery_code_rebound')
    recovered = obj(refs['recovery_result'])
    native = c.absolute(binding['native_root'])
    _require(native != c.absolute(prior['native_root']) and recovered['native_root'] == str(native)
        and recovered['passed'] is True and recovered['failure'] is None and _zero(recovered)
        and recovered['budget_unchanged'] is True and recovered['closed_evidence_unchanged'] is True,
        'recovery_not_successful')
    dep_path = bind(recovered['dependency_receipt'],recovered['dependency_receipt_sha256'])
    _require(dep_path == native/'dependencies/1/result.json', 'recovery_receipt_rebound')
    dep = c.read(dep_path)
    _require(dep['passed'] is True and dep.get('failure') is None and _zero(dep)
        and dep['cleanup_confirmed'] is True, 'dependency_recovery_failed')
    sha_map(dep['evidence_sha256'])
    dep_root = dep_path.parent
    row, control, config = prepared['cases'][0],prepared['controls'][0],prepared['build_configuration']
    launch_path = dep_root/'launch.json'
    _require(str(launch_path) in manifest, 'launch_not_bound')
    launch = c.read(launch_path)
    expected_command = v.docker_command(Path(row['prepared']['repo'])/'input',dep_root/'artifacts',
        row['metadata'],launch['container'],1800,configuration=config)
    expected_command[-1] = val.dependencies_script()
    _require(dep['command'] == expected_command and launch['command'] == expected_command
        and launch['candidate_sha256'] == row['candidate_sha256'] and launch['profile'] == row['build_profile']
        and launch['build_configuration_sha256'] == v.tree_digest(config) and _zero(launch)
        and launch['script_sha256'] == v.digest(expected_command[-1].encode())
        and dep['original_script_sha256'] == v.digest(v.BUILD_SCRIPT.encode())
        and dep['probe_script_sha256'] == launch['script_sha256']
        and dep['case_id'] == row['case_id'] and dep['original_candidate_sha256'] == row['candidate_sha256']
        and dep['image']['image'] == control['result']['image']
        and dep['validation_environment_sha256'] == control['result']['validation_environment_sha256'],
        'dependency_identity_changed')
    val.bind_resources(dep['actual_resources'],config)
    actual_toolchain = val.bind_toolchain(dep_root/'artifacts',control['result']['toolchain'],row['arch'])
    _require(dep['toolchain'] == actual_toolchain, 'toolchain_changed')
    for name in (*val.TOOLCHAIN,'target-architecture.txt'):
        _require(str(dep_root/'artifacts'/name) in manifest, 'toolchain_not_bound')
    for name in ('host-clock.json','docker-clock.json','resources.json'):
        _require(str(dep_root/name) in manifest, 'recovery_clock_not_bound')
        _clock(dep_root/name,resources=name=='resources.json')
    complete = native/'complete-host-clock.json'
    _require(str(complete) in recovered['clocks'], 'complete_clock_missing')
    _require(Path(refs['recovery_complete_clock']['path']) == complete, 'complete_clock_rebound')
    _clock(complete)
    windows = obj(refs['recovery_windows'])
    _require(windows['passed'] is True and windows['started'] is True
        and type(windows['exit_code']) is int and windows['exit_code'] == 0 and _zero(windows)
        and windows['timed_out'] is False and windows['errors'] == [] and windows['invalid_values'] is False
        and windows['cleanup']['windows_proxy_exit_confirmed'] is True
        and windows['cleanup']['parent_serial_lock_closed'] is True, 'windows_recovery_failed')
    _clock(refs['recovery_windows']['path'])
    _require(windows['command'] == ['wsl.exe','-d','Ubuntu-24.04','-u','han','--exec','python3','-B',
        refs['recovery_helper']['path'],native.name], 'windows_command_rebound')
    outer = c.read(complete)['samples']
    windows_samples = windows['samples']
    _require(windows_samples[0]['wall'] <= outer[0]['wall']
        and windows_samples[-1]['wall'] >= outer[-1]['wall'], 'parent_clock_coverage_missing')
    for name in ('host-clock.json','docker-clock.json','resources.json'):
        raw = c.read(dep_root/name)
        samples = raw['clock_samples' if name == 'resources.json' else 'samples']
        key = 'wall_clock' if name == 'resources.json' else 'wall'
        _require(outer[0]['wall'] <= samples[0][key] and outer[-1]['wall'] >= samples[-1][key],
                 'native_clock_coverage_missing')
    return proof,manifest


def validate_environment_resume(contract):
    """Validate one immutable environment-resume exception, without mutation."""
    try:
        return _validate(contract)[0]
    except (KeyError,TypeError,OSError,IndexError) as exc:
        raise ValueError('environment_resume_incomplete_evidence') from exc


def environment_resume_references(contract):
    """Return all evidence bindings for the new host's freeze manifest."""
    try:
        return _validate(contract)[1]
    except (KeyError,TypeError,OSError,IndexError) as exc:
        raise ValueError('environment_resume_incomplete_evidence') from exc
