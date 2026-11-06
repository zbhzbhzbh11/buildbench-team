"""Explicit, single-attempt recovery for a frozen R1 that never launched."""

import os
from pathlib import Path
import re
from tarfile import TarError

from . import case_batch as b, case_catalog as c
from .hosted_round_native import prepare_workspace, verify_workspace
from .validation_rounds import TERMINAL, choose_route
from .validation_rounds_vm import checked_agent_result, validate_agent_request
from .vm_authority import host_lock


PROOF_SCHEMA = 'buildbench-signed-input-recovery-authorization-v1'
DEPLOYMENT_SCHEMA = 'buildbench-signed-input-deployment-v1'
ATTEMPT_SCHEMA = 'buildbench-signed-input-recovery-attempt-v1'
ATTEMPT = 2
LAUNCH_EVIDENCE = ('process-intent.json', 'process-exit.json', 'console.log', 'agent-result.json')


def _read_ref(ref, roots):
    path = c.check_ref(ref, roots)
    value = c.read(path)
    c.need(b.ref(path) == ref, 'signed_recovery_proof_changed_while_reading')
    return value


def _verify_proof(batch, driver, request, task, proof_ref):
    cfg = batch.config
    roots = cfg['allowed_roots']
    proof = _read_ref(proof_ref, roots)
    materials = batch.specs[request['case_id']]['input_materials']
    original_native = cfg['hosted_rounds']['native_module']
    loaded_native = b.ref(Path(driver.native_module.__file__))
    overlay = b.ref(Path(driver.native_module._signed_dsc_overlay_path))
    c.need(loaded_native == original_native, 'signed_recovery_original_native_changed')
    c.check_ref(loaded_native, roots)
    c.check_ref(overlay, roots)
    for ref in materials.values():
        c.check_ref(ref, roots)
    expected = dict(schema=PROOF_SCHEMA, explicit_human_approval=True, experiment_id=cfg['experiment_id'],
        freeze_sha256=batch.sha, config_sha256=c.digest(cfg), case_id=request['case_id'], round=1,
        task_id=request['task_id'], request_sha256=c.digest(request), input_materials=materials,
        agent_zip_sha256=cfg['agent']['zip']['sha256'], budget_sha256=c.digest(cfg['budget']),
        original_native_module=original_native, replacement_native_module=overlay,
        stage_intent=b.ref(task/'intent.json'), hosted_intent=b.ref(task/'hosted-intent.json'))
    c.need(proof.get('explicit_human_approval') is True and all(proof.get(key)==value for key,value in expected.items()),
           'signed_recovery_authorization_identity_changed')
    deployment = _read_ref(proof.get('deployment'), roots)
    identity = ('experiment_id','freeze_sha256','config_sha256','agent_zip_sha256',
                'budget_sha256','original_native_module')
    c.need(isinstance(deployment,dict) and deployment.get('schema')==DEPLOYMENT_SCHEMA
           and deployment.get('scope')=='same_frozen_r1_signed_input_preparation'
           and deployment.get('explicit_human_approval') is True
           and all(deployment.get(key)==expected[key] for key in identity)
           and isinstance(deployment.get('modules'),dict) and deployment['modules'].get('overlay')==overlay
           and isinstance(deployment.get('case_ids'),list) and request['case_id'] in deployment['case_ids'],
           'signed_recovery_deployment_scope_or_identity_changed')
    c.need(_read_ref(proof['stage_intent'], roots)==_read_ref(proof['hosted_intent'], roots)==request,
           'signed_recovery_original_intent_changed')
    expected_tree = proof.get('expected_source_tree_sha256')
    c.need(isinstance(expected_tree,str) and re.fullmatch('[a-f0-9]{64}',expected_tree),
           'signed_recovery_approved_source_tree_required')
    return expected_tree


def _has_launch_evidence(directory):
    output = directory/'workspace/output'
    return any(os.path.lexists(output/name) for name in LAUNCH_EVIDENCE)


def _verify_original_prelaunch(task, request):
    c.need(not _has_launch_evidence(task) and not os.path.lexists(task/'hosted-preparation.json')
           and not os.path.lexists(task/'workspace/output/hosted-round-preparation.json'),
           'signed_recovery_original_stage_not_prelaunch')
    for name in ('hosted-result.json','receipt.json'):
        path = task/name
        if not os.path.lexists(path):
            continue
        saved = c.read(c.plain(path))
        result = saved['result'] if name=='receipt.json' else saved
        c.need(saved.get('binding')==c.digest(request) and result.get('binding')==c.digest(request)
               and result.get('task_id')==request['task_id'] and result.get('state')=='completed'
               and result.get('actual_Agent_executed') is False and result.get('delivery_status')=='input_blocked'
               and result.get('model_request_states')==[] and result.get('candidate') is None,
               'signed_recovery_original_result_not_prelaunch')


def _verify_no_native_launch(authority, request):
    with authority.tariff_activation_guard():
        identity = authority._identity(request)
        stage = c.plain(authority._stages)/request['task_id']
        c.need(identity['request_sha256']==c.digest(request) and not os.path.lexists(stage)
               and not any(row.get('intent',{}).get('stage_sha256')==identity['request_sha256']
                           for row in authority._budget.runner_records().values()),
               'signed_recovery_prior_gateway_or_model_intent')


def _select_result(batch, row, request, attempt, receipt, result):
    current = row['rounds'][0]
    if current.get('agent_receipt') == receipt:
        return
    c.need(len(row['rounds'])==1 and current['candidate'] is None and not current['validations'],
           'signed_recovery_case_advanced_before_receipt_selection')
    original = c.read(attempt/'original-state.json')['rounds'][0]
    c.need(current.get('agent_receipt')==original.get('agent_receipt'),
           'signed_recovery_original_selected_receipt_changed')
    current.update(agent_receipt=receipt, actual_Agent_executed=True, preparation_recovery={
        'attempt':ATTEMPT, 'intent':b.ref(attempt/'attempt.json'), 'original_state':b.ref(attempt/'original-state.json')})
    delivery = result['delivery_status']
    if delivery=='candidate_saved':
        current['candidate'] = batch.archive_candidate(row, result['candidate'])
        choice = choose_route(batch.config,batch.specs[request['case_id']])
        c.need(choice['route']=='official','signed_recovery_official_route_required')
        row['route_history'].append(dict(round=1,**choice))
        row.update(state='validation',next_route=choice['route'],reason='signed_recovery_first_Agent_candidate_saved')
    else:
        c.need(delivery in TERMINAL, 'signed_recovery_unknown_delivery_status')
        row.update(state=delivery,reason='Agent_delivery_terminal_no_substitute_candidate')
    batch.persist(row)


def _observe(batch, runtime, row, request, attempt):
    receipt_path = attempt/'receipt.json'
    if receipt_path.is_file():
        saved = c.read(c.plain(receipt_path))
        c.need(saved.get('binding')==c.digest(request),'signed_recovery_receipt_identity_changed')
        result = saved['result']
    else:
        observed = runtime.observe_agent(request, attempt)
        if observed['state']!='completed':
            reason = observed.get('reason') or 'signed_recovery_first_dispatch_has_no_terminal_receipt'
            return {'state':'unknown', 'reason':reason, 'attempt':ATTEMPT}
        result = observed['result']
    checked_agent_result(request,result,simulation=False)
    c.need(result.get('state')=='completed' and result.get('actual_Agent_executed') is True
           and all((item.get('status') if isinstance(item,dict) else item)=='settled'
                   for item in result['model_request_states']), 'signed_recovery_first_execution_unconfirmed')
    b.once(receipt_path,{'binding':c.digest(request),'result':result})
    receipt = b.ref(receipt_path)
    _select_result(batch,row,request,attempt,receipt,result)
    return {'state':'completed', 'attempt':ATTEMPT, 'receipt':receipt, 'delivery_status':result['delivery_status']}


def recover_prelaunch(batch, runtime, driver, request, proof_ref, *, action='prepare'):
    """Prepare, explicitly dispatch once, or observe an authorized original R1."""
    validate_agent_request(request)
    c.need(action in ('prepare','dispatch','observe') and request['round']==1 and request['freeze_sha256']==batch.sha
           and request['experiment_id']==batch.config['experiment_id'], 'signed_recovery_original_R1_required')
    c.need(batch.freeze['simulation'] is False and runtime.simulation is False
           and runtime.config==driver.config==batch.config and batch.config['mode']=='official'
           and runtime.backend.backend.validate_binding('observe_agent' if action=='observe' else 'agent') is driver,
           'signed_recovery_original_runtime_not_bound')
    task = c.plain(batch.task_directory(request))
    c.need((task/'intent.json').is_file() and (task/'hosted-intent.json').is_file(),
           'signed_recovery_original_stage_intents_required')
    attempt = c.plain(task/'preparation-attempts'/f'{ATTEMPT:04d}')
    marker = attempt/'attempt.json'
    marker_value = dict(schema=ATTEMPT_SCHEMA, attempt=ATTEMPT, task_id=request['task_id'],
                        request_sha256=c.digest(request), approval=proof_ref)
    with host_lock(batch.root/'writer.lock'), host_lock(task/'hosted-driver.lock'):
        c.need(c.sha(batch.root/'freeze.json')==batch.sha and not os.path.lexists(batch.root/'STOP'),
               'signed_recovery_freeze_or_STOP_changed')
        expected_tree = _verify_proof(batch,driver,request,task,proof_ref)
        _verify_original_prelaunch(task,request)
        row = batch.case(request['case_id'])
        c.need(row['rounds'] and row['rounds'][0].get('agent_request')==request,
               'signed_recovery_original_round_request_changed')
        if attempt.parent.is_dir():
            c.need(all(path==attempt for path in attempt.parent.iterdir()),'signed_recovery_unknown_preparation_attempt')
        if marker.is_file():
            c.need(c.read(marker)==marker_value,'signed_recovery_attempt_approval_changed')
        dispatch = attempt/'dispatch-intent.json'
        if dispatch.is_file():
            c.need(marker.is_file() and c.read(dispatch)==marker_value,'signed_recovery_dispatch_identity_changed')
            if (attempt/'receipt.json').is_file() or _has_launch_evidence(attempt):
                return _observe(batch,runtime,row,request,attempt)
            try:
                _verify_no_native_launch(driver.executor.authority,request)
            except (ValueError, OSError):
                return _observe(batch,runtime,row,request,attempt)
            if action!='dispatch':
                return {'state':'dispatch_intent_unlaunched','attempt':ATTEMPT,'intent':b.ref(dispatch)}
        c.need(len(row['rounds'])==1 and row['state'] in ('waiting','input_blocked','agent')
               and row['rounds'][0].get('actual_Agent_executed') is not True
               and row['rounds'][0]['candidate'] is None and not row['rounds'][0]['validations'],
               'signed_recovery_original_case_not_prelaunch')
        failure = attempt/'preparation-failure.json'
        if failure.is_file():
            c.need(marker.is_file() and c.read(failure).get('binding')==c.digest(request),
                   'signed_recovery_preparation_failure_identity_changed')
            return {'state':'preparation_failed','attempt':ATTEMPT,'failure':b.ref(failure)}
        seal = attempt/'workspace/output/hosted-round-preparation.json'
        prepared_path = attempt/'hosted-preparation.json'
        if action=='observe' and not seal.is_file():
            return {'state':'preparation_unknown' if marker.exists() else 'not_started','attempt':ATTEMPT}
        c.need(not _has_launch_evidence(attempt),'signed_recovery_attempt_has_launch_evidence')
        _verify_no_native_launch(driver.executor.authority,request)
        if not seal.is_file():
            c.need(action=='prepare','signed_recovery_prepare_before_dispatch')
            b.once(marker,marker_value)
            b.once(attempt/'original-state.json',row)
            b.once(attempt/'hosted-intent.json',request)
            if os.path.lexists(attempt/'workspace'):
                return {'state':'preparation_unknown','reason':'partial_workspace_preserved','attempt':ATTEMPT}
            try:
                prepare_workspace(batch.config,request,attempt,driver.native_module)
            except (OSError, ValueError, TarError) as error:
                b.once(failure,dict(binding=c.digest(request),reason=str(error)))
                return {'state':'preparation_failed','attempt':ATTEMPT,'failure':b.ref(failure)}
        c.need(marker.is_file() and c.read(attempt/'hosted-intent.json')==request,
               'signed_recovery_preparation_attempt_intent_changed')
        prepared, _ = verify_workspace(batch.config,request,attempt/'workspace',native_module=driver.native_module)
        c.need(prepared.get('source_tree_sha256')==expected_tree,'signed_recovery_prepared_source_tree_changed')
        b.once(prepared_path,prepared)
        preparation = {'state':'prepared','attempt':ATTEMPT,'seal':b.ref(seal),'preparation':b.ref(prepared_path)}
        if action!='dispatch':
            return preparation
        gate = runtime.admit_agent(batch.config,request['case_id'])
        if gate.get('allowed') is not True:
            return {**preparation,'state':'waiting','reason':gate.get('reason','signed_recovery_Agent_admission_refused')}
        runtime.backend._start_gate('agent',request)
        b.once(dispatch,marker_value)
        driver.executor.execute(request,attempt/'workspace')
        return _observe(batch,runtime,row,request,attempt)
