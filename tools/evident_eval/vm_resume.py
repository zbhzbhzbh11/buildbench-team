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

CORE_ORIGINAL_TREE = 'b86c57fb22b3ec7dc77b94311db979e1dcad42a13c334b2dca57d1051a9541dd'
CORE_ORIGINAL_DSC = 'da821a02d131172c57a9831333a07bcffa1ad3636b4cf8ed65857d22dc979926'
ARCHIVE_VALIDATOR = 'archived-native-original-negative-v1'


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


def _archive_validate_binding(value, source_row, config):
    from .vm_archive import validate_binding
    return validate_binding(value, source_row=source_row, config=config)


def _archive_validate_feedback(row, value, config):
    from .vm_archive import validate_feedback
    return validate_feedback(row, value, config)


def _archive_binding(value, row, config):
    need(isinstance(value, dict) and value.get('schema') == 'evident-archived-core-negative-binding-v1'
         and value.get('validator') == ARCHIVE_VALIDATOR and value.get('case_id') == bridge.CORE
         and value.get('round') == 1 and value.get('historical_reuse') is True
         and value.get('source_tree_sha256') == row['delivery']['roundtrip_inventory_sha256'] == CORE_ORIGINAL_TREE
         and value.get('delivered_dsc_sha256') == row['delivery']['dsc_sha256']
         and value.get('original_dsc_sha256') == CORE_ORIGINAL_DSC,
         'VM_resume_archive_original_tree_or_delivered_DSC_binding_changed')
    pinned({'path': value.get('manifest_path'), 'sha256': value.get('manifest_sha256')}, 'archive_manifest')
    _archive_validate_binding(value, source_row=row, config=config)


def _verified_completed_workspace(row, config):
    """Verify bytes and POSIX inventories, without running source tools."""
    from .controlled_runtime import verified_delivery
    from .local_rounds import _agent_exit_evidence, validate_feedback
    from .quality import review_candidate
    from .source import inventory
    delivery = verified_delivery(row['workspace'], row['delivery'])
    ws = normal(row['workspace'])
    need(platform.digest(inventory(ws/'original-source')) == row['original_hash']
         and row['quality'] == review_candidate(ws/'original-source', ws/'work/repo'),
         'VM_resume_completed_original_or_quality_changed')
    quality = pinned(row.get('quality_evidence'), 'completed_quality')
    need(quality.get('schema') == 'evident-local-quality-v1'
         and quality.get('case_id') == row['case_id'] and quality.get('round') == row['round']
         and quality.get('candidate_hash') == delivery['roundtrip_inventory_sha256']
         and quality.get('dsc_sha256') == delivery['dsc_sha256']
         and quality.get('original_hash') == row['original_hash'] and quality.get('review') == row['quality'],
         'VM_resume_completed_quality_evidence_changed')
    refs = [row['quality_evidence'], _agent_exit_evidence(ws),
            {'path': delivery['dsc'], 'sha256': delivery['dsc_sha256']}]
    refs.extend({'path': str(pathlib.Path(delivery['dsc']).parent/item['name']), 'sha256': item['sha256']}
                for item in delivery['source_files'])
    if row['case_id'] == bridge.DIGEST:
        validate_feedback(row, row['validation'], config)
        def collect(value):
            if isinstance(value, list):
                for item in value: collect(item)
            elif isinstance(value, dict):
                if isinstance(value.get('path'), str) and 'sha256' in value:
                    refs.append({'path': value['path'], 'sha256': value['sha256']})
                for key, path in value.items():
                    if key.endswith('_path') and isinstance(path, str) and key[:-5]+'_sha256' in value:
                        refs.append({'path': path, 'sha256': value[key[:-5]+'_sha256']})
                    collect(path)
        collect(row['validation'])
        refs.extend({'path': str(pathlib.Path(row['validation']['artifact_dir'])/item['name']),
                     'sha256': item['sha256']} for item in row['validation']['artifacts'])
    unique = {item['path']: item for item in refs}
    for item in unique.values():
        need(sha(normal(item['path'])) == item['sha256'], 'VM_resume_completed_evidence_changed')
    return [unique[name] for name in sorted(unique)]


def _completed_identity(config, config_ref, row):
    """Resolve a native row or a verified transitive v1 row to its actual job."""
    request = pinned(row.get('vm_request'), 'completed_agent_request')
    intent = pinned(row.get('vm_intent'), 'completed_agent_intent')
    receipt = pinned(row.get('vm_agent_evidence'), 'completed_agent_receipt')
    verify_agent_receipt(request, receipt)
    result = row.get('result', {})
    need(request.get('case_id') == row['case_id'] and request.get('round') == row['round'] == 1
         and request.get('previous', {}).get('rows') == []
         and request.get('agent_package', {}).get('sha256') == config['package_sha256']
         and row.get('vm_job') == intent.get('job')
         and row.get('vm_guest_workspace') == receipt.get('workspace') == row['vm_job']+'/workspace'
         and intent.get('request') == row['vm_request']
         and intent.get('identity') == {'attempt_id': request['attempt_id'], 'case_id': row['case_id'],
             'round': 1, 'candidate_hash': digest(request)}
         and receipt['agent_process']['exit_code'] == 0 and not receipt['agent_process'].get('watchdog_timeout')
         and result.get('model_status') == 'completed' and result.get('stop_reason') == 'model_finish'
         and result.get('agent_delivery', {}).get('status') == 'verified',
         'VM_resume_completed_Agent_identity_changed')
    if row.get('imported_agent_from') is not None:
        source_root = authorized_source(config, row)
    else:
        source_root = config['vm_session_root']
        need(request.get('config_sha256') == config_ref['sha256']
             and request.get('config_binding_sha256') == authority.bound_config_sha256(config),
             'VM_resume_completed_source_config_changed')
    need(row['vm_job'] == remote_child(source_root, 'jobs/'+request['attempt_id']),
         'VM_resume_completed_source_job_changed')
    return {'case_id': row['case_id'], 'round': row['round'], 'source_session_root': source_root,
        'source_row': copy.deepcopy(row), 'agent_request': copy.deepcopy(row['vm_request']),
        'agent_intent': copy.deepcopy(row['vm_intent']), 'agent_receipt': copy.deepcopy(row['vm_agent_evidence']),
        'proofs': _verified_completed_workspace(row, config)}


def build_completed_manifest(source_run, archive_binding):
    """Freeze Digest success and one unchanged Core episode; consume both R1s."""
    root = normal(source_run); config_ref = ref(root/'run-config.json'); config = pinned(config_ref, 'config')
    freeze_ref = ref(root/'freeze.json'); freeze = pinned(freeze_ref, 'freeze')
    need(config == freeze and config_ref['sha256'] == freeze_ref['sha256'], 'VM_resume_old_freeze_changed')
    _contract(config)
    book_ref = ref(root/'local-rounds.json'); book = pinned(book_ref, 'book'); cases = book.get('cases', {})
    need(book.get('schema') == 'evident-local-rounds-v1'
         and book.get('feedback_source') == 'local_development' and book.get('package_sha256') == bridge.PACKAGE_SHA
         and set(cases) == {bridge.DIGEST, bridge.CORE} and all(len(cases[cid]) == 1 for cid in cases),
         'VM_resume_completed_exact_consumed_rounds_required')
    digest_row, core = cases[bridge.DIGEST][0], cases[bridge.CORE][0]
    need(digest_row.get('case_id') == bridge.DIGEST and core.get('case_id') == bridge.CORE
         and digest_row.get('round') == core.get('round') == 1
         and digest_row.get('status') == 'succeeded' and digest_row.get('validation', {}).get('status') == 'success'
         and digest_row.get('quality', {}).get('status') == 'clean'
         and core.get('status') == 'unchanged' and not core.get('validation')
         and core.get('quality', {}).get('status') == 'clean' and core['quality'].get('net_modified') is False
         and core.get('original_hash') == core.get('round_start_hash') == CORE_ORIGINAL_TREE
         and core['delivery'].get('roundtrip_inventory_sha256') == CORE_ORIGINAL_TREE,
         'VM_resume_completed_Digest_stop_or_Core_unchanged_required')
    _archive_binding(archive_binding, core, config)
    entries = [_completed_identity(config, config_ref, row) for row in (digest_row, core)]
    return {'schema': 'evident-vm-resume-manifest-v2', 'source_run': str(root),
        'source_session_root': config['vm_session_root'], 'source_config': config_ref,
        'source_freeze': freeze_ref, 'source_book': book_ref, 'inherited_rows': entries,
        'archive_binding': copy.deepcopy(archive_binding),
        'rounds_consumed': {bridge.DIGEST: 1, bridge.CORE: 1}, 'max_total_rounds_per_case': 3,
        'completed_cases': [bridge.DIGEST], 'Agent_restarted': False,
        'historical_source_tree_reuse': True, 'historical_DSC_equals_delivered_DSC':
            archive_binding['original_dsc_sha256'] == archive_binding['delivered_dsc_sha256']}


def validate_manifest(path, expected_sha256=None, new_config=None):
    reference = ref(path)
    if expected_sha256 is not None:
        need(reference['sha256'] == expected_sha256, 'VM_resume_manifest_changed')
    value = pinned(reference, 'manifest')
    if value.get('schema') == 'buildbench-catalog-resume-manifest-v1':
        from .vm_catalog_resume import validate_manifest as validate_catalog
        return validate_catalog(path, expected_sha256, new_config)
    if value.get('schema') == 'evident-vm-resume-manifest-v2':
        for field in ('source_config', 'source_freeze', 'source_book'):
            pinned(value.get(field), field)
        rebuilt = build_completed_manifest(value.get('source_run', ''), value.get('archive_binding'))
        need(value == rebuilt, 'VM_resume_completed_manifest_lineage_changed')
        _contract(pinned(value['source_config'], 'config'), new_config)
        if new_config is not None:
            need(new_config.get('archived_core_negative') == value['archive_binding'],
                 'VM_resume_archive_new_config_binding_changed')
        return value
    for field in ('source_config', 'source_freeze', 'source_book', 'agent_request', 'agent_intent',
                  'agent_receipt', 'precheck_recovery', 'precheck_request', 'precheck_receipt'):
        pinned(value.get(field), field)
    rebuilt = build_manifest(value.get('source_run', ''), value['precheck_recovery']['path'])
    need(value == rebuilt, 'VM_resume_manifest_lineage_changed')
    _contract(pinned(value['source_config'], 'config'), new_config)
    return value


def binding(path, new_config=None):
    if pinned(ref(path), 'manifest').get('schema') == 'buildbench-catalog-resume-manifest-v1':
        from .vm_catalog_resume import binding as catalog_binding
        return catalog_binding(path, new_config)
    value = validate_manifest(path, new_config=new_config)
    result = {'schema': 'evident-vm-resume-binding-v1', **ref(path),
            'source_session_root': value['source_session_root'],
            'rounds_consumed': copy.deepcopy(value['rounds_consumed'])}
    if value['schema'] == 'evident-vm-resume-manifest-v2':
        result.update(manifest_schema=value['schema'], completed_cases=value['completed_cases'],
            source_session_roots={row['case_id']: row['source_session_root'] for row in value['inherited_rows']})
    return result


def _authorized_completed_source(config, row, value):
    entries = [entry for entry in value['inherited_rows'] if entry['case_id'] == row.get('case_id')
               and entry['round'] == row.get('round')]
    need(len(entries) == 1, 'VM_resume_completed_lineage_row_missing')
    entry = entries[0]; old = entry['source_row']
    need(all(row.get(key) == old.get(key) for key in ('case_id', 'round', 'vm_job', 'vm_guest_workspace',
             'vm_request', 'original_hash', 'round_start_hash', 'quality'))
         and row.get('vm_agent_evidence', {}).get('sha256') == entry['agent_receipt']['sha256']
         and {k:v for k,v in row.get('delivery', {}).items() if k != 'dsc'} ==
             {k:v for k,v in old['delivery'].items() if k != 'dsc'},
         'VM_resume_completed_imported_lineage_identity_changed')
    receipt = pinned(row['vm_agent_evidence'], 'completed_imported_receipt')
    verify_agent_receipt(pinned(entry['agent_request'], 'completed_request'), receipt)
    need(receipt.get('workspace') == row['vm_guest_workspace'], 'VM_resume_completed_receipt_workspace_changed')
    if row['case_id'] == bridge.DIGEST:
        need(row.get('status') == 'succeeded' and row.get('validation', {}).get('status') == 'success'
             and row.get('validation') == old.get('validation'), 'VM_resume_completed_Digest_stop_changed')
    else:
        need(row.get('status') in ('unchanged', 'delivered'), 'VM_resume_archive_Core_source_state_changed')
        if row['status'] == 'unchanged':
            need(not row.get('validation'), 'VM_resume_archive_feedback_requires_derived_delivery_state')
        else:
            feedback = row.get('validation', {})
            need(feedback.get('validator') == ARCHIVE_VALIDATOR and feedback.get('status') == 'build_failed'
                 and feedback.get('phase') == 'build' and feedback.get('actionable') is True
                 and feedback.get('historical_reuse') is True
                 and feedback.get('performed_after_current_Agent_exit') is False
                 and feedback.get('independent_acceptance_after_agent_exit') is False,
                 'VM_resume_archive_feedback_required_for_Core_continuation')
            _archive_validate_feedback(row, feedback, config)
    return entry['source_session_root']


def authorized_source(config, row):
    """Authorize one exact old guest workspace; never broaden VMLink scope."""
    claimed = row.get('imported_agent_from')
    workspace = row.get('vm_guest_workspace', '')
    if claimed is None:
        need(not workspace or workspace.startswith(config['vm_session_root']+'/jobs/'),
             'VM_resume_unclaimed_foreign_lineage')
        return None
    expected = config.get('vm_resume', {})
    if expected.get('manifest_schema') == 'buildbench-catalog-resume-manifest-v1':
        from .vm_catalog_resume import authorized_source as catalog_source
        return catalog_source(config, row)
    need(claimed == expected and expected.get('schema') == 'evident-vm-resume-binding-v1',
         'VM_resume_imported_lineage_binding_changed')
    value = validate_manifest(expected['path'], expected['sha256'], new_config=config)
    if value['schema'] == 'evident-vm-resume-manifest-v2':
        return _authorized_completed_source(config, row, value)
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
