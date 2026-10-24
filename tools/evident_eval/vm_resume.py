"""Pinned continuation after one completed Agent and a proved unstarted build.

This module only reads local evidence. It never launches/replays the old Agent,
edits its run, imports a workspace or treats an environment refusal as feedback.
"""
import copy
import pathlib

from . import platform_rounds as platform, vm_authority as authority, vm_bridge as bridge
from .source import sha
from .vm_link import digest, remote_child, verify_agent_receipt
from .vm_mirror import normal


def need(condition, reason):
    if not condition:
        raise ValueError(reason)


def ref(path):
    path = normal(path)
    need(path.is_file(), 'VM_resume_evidence_missing')
    return {'path': str(path), 'sha256': sha(path)}


def pinned(value, label):
    need(isinstance(value, dict), 'VM_resume_'+label+'_reference_required')
    return authority._pinned(value.get('path', ''), value.get('sha256'), 'VM_resume_'+label)


def _precheck(recovery_ref, row):
    recovery = pinned(recovery_ref, 'precheck_recovery')
    completed = recovery.get('completed', {}); identity = completed.get('identity', {})
    terminal = completed.get('terminal_evidence', {}); probe = completed.get('probe', {})
    need(recovery.get('schema') == 'evident-vm-precheck-recovery-v1'
         and all(completed.get(key) is False for key in
                 ('Agent_restarted', 'Case_check_started', 'Case_build_started'))
         and identity.get('case_id') == bridge.DIGEST and identity.get('round') == 1
         and identity.get('candidate_hash') == row['delivery']['roundtrip_inventory_sha256']
         and terminal.get('status') == 'precheck_refused_no_execution'
         and terminal.get('returncode') is None,
         'VM_resume_precheck_recovery_not_proven')
    receipt = pinned(terminal, 'precheck_receipt'); parent = normal(terminal['path']).parent
    request_ref = ref(parent/'request.json'); request = pinned(request_ref, 'precheck_request')
    need(receipt.get('schema') == 'evident-vm-receipt-v1'
         and request.get('schema') == 'evident-vm-request-v1'
         and all(receipt.get(k) == identity[k] == request.get(k) for k in authority.IDENTITY_FIELDS)
         and request.get('expected_vm_uuid') == bridge.VM_UUID
         and request.get('expected_engine_id') == bridge.ENGINE
         and receipt.get('request_sha256') == request_ref['sha256'] == terminal.get('request_sha256')
         and receipt.get('status') == 'environment_failure' and receipt.get('phase') == 'unknown'
         and all(receipt.get(k) is False for k in ('actionable', 'input_verified', 'immutable_case_verified'))
         and receipt.get('artifacts') == []
         and all(receipt.get(k) is None for k in ('returncode', 'check_returncode', 'check_exit_code', 'build_exit_code'))
         and not any(k in receipt for k in ('check_argv', 'build_argv', 'log', 'check_log')),
         'VM_resume_precheck_raw_started_or_changed')
    expected = {'request.json', 'request-frozen.json', 'worker.py'}
    files = receipt.get('files', [])
    need(len(files) == 3 and {r.get('path') for r in files} == expected,
         'VM_resume_precheck_file_inventory_changed')
    for item in files:
        path = normal(parent/item['path'])
        need(path.is_file() and path.stat().st_size == item.get('bytes') and sha(path) == item.get('sha256'),
             'VM_resume_precheck_raw_file_changed')
    need(probe.get('identity') == identity and probe.get('source') == 'host_transport'
         and probe.get('complete') is True and probe.get('processes') == [] and probe.get('containers') == []
         and probe.get('vm_uuid') == bridge.VM_UUID and probe.get('engine_id') == bridge.ENGINE
         and probe.get('request_sha256') == request_ref['sha256']
         and probe.get('receipt_sha256') == terminal['sha256']
         and probe.get('case_exists') is False and probe.get('output_exists') is False
         and isinstance(probe.get('job_files'), list)
         and expected.union({'receipt.json'}).issubset(probe['job_files']),
         'VM_resume_precheck_idle_or_not_started_probe_required')
    for name in probe['job_files']:
        bridge.safe_relative(name)
        need(name in expected.union({'receipt.json', 'transport.log'})
             or (name.startswith('input/') and len(name.split('/')) == 2),
             'VM_resume_precheck_execution_file_present')
    return request_ref, {'path': terminal['path'], 'sha256': terminal['sha256']}


def _contract(old, new=None):
    need(old.get('frozen') is True and old.get('mode') == 'development'
         and old.get('case_ids') == [bridge.DIGEST, bridge.CORE]
         and old.get('external_max_rounds') == 3 and old.get('max_build_attempts') == 0
         and old.get('budget_cap_cny') == 200 and old.get('agent_version') == '0.1.12'
         and old.get('package_sha256') == bridge.PACKAGE_SHA
         and authority._same_path(old.get('ledger_path'), authority.CANONICAL_LEDGER),
         'VM_resume_original_contract_changed')
    remote_child(old.get('vm_session_root', ''), 'scope-check')
    if new is None:
        return
    fields = ('mode', 'agent_version', 'agent_source_commit', 'package_sha256', 'case_ids',
              'case_manifest_sha256', 'source_archive_sha256', 'vm_original_trees',
              'external_max_rounds', 'max_build_attempts', 'budget_cap_cny', 'provider', 'vm_runner')
    need(all(key in old and old[key] == new.get(key) for key in fields)
         and authority._same_path(new.get('ledger_path'), old['ledger_path'])
         and new.get('vm_session_root') != old['vm_session_root']
         and all(new.get('vm_authority', {}).get(key) == old.get('vm_authority', {}).get(key) for key in
                 ('account_identity_sha256', 'credential_identity_sha256'))
         and all(new.get('controlled_runtime', {}).get(key) == old.get('controlled_runtime', {}).get(key)
                 for key in ('delivery_policy', 'agent_total_seconds', 'feedback_factory')),
         'VM_resume_continuation_contract_changed')


def build_manifest(source_run, recovery_evidence):
    """Return an evidence-pinned manifest; caller saves it outside the old run."""
    root = normal(source_run); config_ref = ref(root/'run-config.json'); config = pinned(config_ref, 'config')
    freeze_ref = ref(root/'freeze.json'); freeze = pinned(freeze_ref, 'freeze')
    need(config == freeze and config_ref['sha256'] == freeze_ref['sha256'], 'VM_resume_old_freeze_changed')
    _contract(config)
    book_ref = ref(root/'local-rounds.json'); book = pinned(book_ref, 'book')
    cases = book.get('cases', {})
    need(book.get('schema') == 'evident-local-rounds-v1'
         and book.get('package_sha256') == config['package_sha256']
         and book.get('feedback_source') == 'local_development'
         and set(cases) == {bridge.DIGEST, bridge.CORE}
         and len(cases[bridge.DIGEST]) == 1 and cases[bridge.CORE] == [],
         'VM_resume_exact_consumed_rounds_required')
    row = copy.deepcopy(cases[bridge.DIGEST][0]); result = row.get('result', {})
    need(row.get('case_id') == bridge.DIGEST and row.get('round') == 1
         and row.get('status') == 'delivered'
         and result.get('model_status') == 'completed' and result.get('stop_reason') == 'model_finish'
         and result.get('agent_delivery', {}).get('status') == 'verified'
         and row.get('validation', {}).get('status') in (None, 'environment_error'),
         'VM_resume_completed_Agent_round_required')
    request = pinned(row.get('vm_request'), 'agent_request')
    intent = pinned(row.get('vm_intent'), 'agent_intent')
    receipt = pinned(row.get('vm_agent_evidence'), 'agent_receipt')
    verify_agent_receipt(request, receipt)
    job = remote_child(config['vm_session_root'], 'jobs/'+request['attempt_id'])
    need(request.get('case_id') == bridge.DIGEST and request.get('round') == 1
         and request.get('previous', {}).get('rows') == []
         and request.get('config_sha256') == config_ref['sha256']
         and request.get('config_binding_sha256') == authority.bound_config_sha256(config)
         and request.get('agent_package', {}).get('sha256') == config['package_sha256']
         and row.get('vm_job') == intent.get('job') == job
         and row.get('vm_guest_workspace') == receipt.get('workspace') == job+'/workspace'
         and intent.get('request') == row['vm_request']
         and intent.get('identity') == {'attempt_id': request['attempt_id'], 'case_id': bridge.DIGEST,
             'round': 1, 'candidate_hash': digest(request)}
         and receipt['agent_process']['exit_code'] == 0
         and not receipt['agent_process'].get('watchdog_timeout'),
         'VM_resume_original_Agent_binding_changed')
    recovery_ref = ref(recovery_evidence)
    pre_request, pre_receipt = _precheck(recovery_ref, row)
    return {'schema': 'evident-vm-resume-manifest-v1', 'source_run': str(root),
        'source_session_root': config['vm_session_root'], 'source_config': config_ref,
        'source_freeze': freeze_ref, 'source_book': book_ref, 'source_row': row,
        'agent_request': row['vm_request'], 'agent_intent': row['vm_intent'],
        'agent_receipt': row['vm_agent_evidence'], 'precheck_recovery': recovery_ref,
        'precheck_request': pre_request, 'precheck_receipt': pre_receipt,
        'rounds_consumed': {bridge.DIGEST: 1, bridge.CORE: 0}, 'max_total_rounds_per_case': 3,
        'Agent_restarted': False, 'environment_refusal_is_source_feedback': False}


def validate_manifest(path, expected_sha256=None, new_config=None):
    reference = ref(path)
    if expected_sha256 is not None:
        need(reference['sha256'] == expected_sha256, 'VM_resume_manifest_changed')
    value = pinned(reference, 'manifest')
    for field in ('source_config', 'source_freeze', 'source_book', 'agent_request', 'agent_intent',
                  'agent_receipt', 'precheck_recovery', 'precheck_request', 'precheck_receipt'):
        pinned(value.get(field), field)
    rebuilt = build_manifest(value.get('source_run', ''), value['precheck_recovery']['path'])
    need(value == rebuilt, 'VM_resume_manifest_lineage_changed')
    _contract(pinned(value['source_config'], 'config'), new_config)
    return value


def binding(path, new_config=None):
    value = validate_manifest(path, new_config=new_config)
    return {'schema': 'evident-vm-resume-binding-v1', **ref(path),
            'source_session_root': value['source_session_root'],
            'rounds_consumed': copy.deepcopy(value['rounds_consumed'])}


def authorized_source(config, row):
    """Authorize one exact old guest workspace; never broaden VMLink scope."""
    claimed = row.get('imported_agent_from')
    workspace = row.get('vm_guest_workspace', '')
    if claimed is None:
        need(not workspace or workspace.startswith(config['vm_session_root']+'/jobs/'),
             'VM_resume_unclaimed_foreign_lineage')
        return None
    expected = config.get('vm_resume', {})
    need(claimed == expected and expected.get('schema') == 'evident-vm-resume-binding-v1',
         'VM_resume_imported_lineage_binding_changed')
    value = validate_manifest(expected['path'], expected['sha256'], new_config=config)
    old = value['source_row']
    need(all(row.get(key) == old.get(key) for key in
             ('case_id', 'round', 'vm_job', 'vm_guest_workspace', 'vm_request'))
         and row.get('vm_agent_evidence', {}).get('sha256') == value['agent_receipt']['sha256']
         and all(row.get('delivery', {}).get(key) == old['delivery'].get(key) for key in
                 ('roundtrip_inventory_sha256', 'dsc_sha256')),
         'VM_resume_imported_lineage_identity_changed')
    imported_receipt = pinned(row['vm_agent_evidence'], 'imported_agent_receipt')
    verify_agent_receipt(pinned(value['agent_request'], 'agent_request'), imported_receipt)
    need(imported_receipt.get('workspace') == row['vm_guest_workspace'],
         'VM_resume_imported_lineage_receipt_workspace_changed')
    return value['source_session_root']
