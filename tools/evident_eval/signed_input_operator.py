"""Use a reviewed input preparation change on explicitly scoped, frozen R1 cases."""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re

from . import case_batch as b, case_catalog as c, signed_dsc_attachments, signed_input_recovery
from . import validation_rounds as rounds
from .hosted_tariff_renewal import TariffRenewal
from .vm_authority import host_lock


SCHEMA = 'buildbench-signed-input-deployment-v1'


def _checked_deployment(batch, deployment_ref):
    config = batch.config
    roots = config['allowed_roots']
    deployment = c.read(c.check_ref(deployment_ref, roots))
    c.need(not batch.freeze['simulation'] and deployment.get('schema') == SCHEMA
           and deployment.get('scope') == 'same_frozen_r1_signed_input_preparation'
           and deployment.get('explicit_human_approval') is True, 'signed_input_deployment_scope')
    identity = dict(experiment_id=config['experiment_id'], freeze_sha256=batch.sha, config_sha256=c.digest(config),
        agent_zip_sha256=config['agent']['zip']['sha256'], model_sha256=c.digest(config['model']),
        budget_sha256=c.digest(config['budget']), original_native_module=config['hosted_rounds']['native_module'],
        original_runtime_factory=config['runtime_factory'])
    c.need(all(deployment.get(k) == v for k, v in identity.items()), 'signed_input_deployment_identity')
    for name, module_path in (('operator', __file__), ('overlay', signed_dsc_attachments.__file__),
                              ('recovery', signed_input_recovery.__file__)):
        actual = b.ref(Path(module_path).resolve())
        c.need(deployment['modules'][name] == actual, 'signed_input_deployment_code_changed:' + name)
        c.check_ref(actual, roots)
    for name in ('launch_authorization', 'operator_authorization_evidence', 'offline_acceptance'):
        c.check_ref(deployment[name], roots)
    approval = c.read(deployment['operator_authorization_evidence']['path'])
    c.need(approval.get('schema') == 'buildbench-signed-input-maintenance-authorization-evidence-v2'
           and approval.get('freeze_sha256') == batch.sha and approval.get('case_ids') == deployment['case_ids']
           and approval.get('operations') == ['prepare','dispatch','observe']
           and approval.get('deployment_scope') == deployment['scope']
           and approval.get('overlay') == deployment['modules']['overlay']
           and approval.get('offline_acceptance') == deployment['offline_acceptance'],
           'signed_input_operator_approval_scope_changed')
    c.check_ref(approval['original_launch_operator_authorization_evidence'], roots)
    launch = c.read(deployment['launch_authorization']['path'])
    rounds.authorize(config, launch, stage='observe')
    offline = c.read(deployment['offline_acceptance']['path'])
    c.need(offline.get('schema') == 'buildbench-signed-input-offline-acceptance-v1'
           and offline['freeze_sha256'] == batch.sha and offline['overlay'] == deployment['modules']['overlay']
           and offline['Agent_runs'] == offline['model_requests'] == offline['complete_builds'] == 0,
           'signed_input_offline_acceptance_required')
    entries = {item['case_id']: item for item in offline['cases']}
    c.need(entries and len(entries) == len(offline['cases']) and list(entries) == deployment['case_ids'],
           'signed_input_offline_case_scope_changed')
    for cid, item in entries.items():
        c.need(cid in batch.specs and item['input_materials'] == batch.specs[cid]['input_materials']
               and all(re.fullmatch('[0-9a-f]{64}', item[field])
                       for field in ('source_tree_sha256','dsc_sha256','stage_request_sha256'))
               and re.fullmatch('[0-9a-f]{32}', item['task_id']),
               'signed_input_offline_case_binding_changed')
    return deployment, entries, launch


def _bind_reviewed_preparation(driver, entries):
    native = signed_dsc_attachments.install_signed_dsc_reader(driver.native_module)
    original = native.prepare_input

    def checked_prepare(record, workspace, **kwargs):
        case = entries.get(record['case_id'])
        c.need(case is not None, 'signed_input_recovery_case_not_in_scope')
        prepared = original(record, workspace, **kwargs)
        dscs = list((workspace/'input/source').glob('*.dsc'))
        c.need(len(dscs) == 1 and c.sha(dscs[0]) == case['dsc_sha256']
               and prepared['source_tree_sha256'] == case['source_tree_sha256']
               and prepared['source_archive_sha256'] == case['input_materials']['source_archive']['sha256']
               and prepared['source_parts'] == case['source_parts'], 'signed_input_live_preparation_identity_changed')
        return prepared

    native.prepare_input = checked_prepare


def _proof(batch, request, deployment, deployment_ref, entry, proof_root):
    c.need(request['task_id'] == entry['task_id'] and c.digest(request) == entry['stage_request_sha256'],
           'signed_input_offline_R1_request_changed')
    directory = batch.task_directory(request)
    record = dict(schema='buildbench-signed-input-recovery-authorization-v1', explicit_human_approval=True,
        experiment_id=batch.config['experiment_id'], freeze_sha256=batch.sha, config_sha256=c.digest(batch.config),
        case_id=request['case_id'], round=1, task_id=request['task_id'], request_sha256=c.digest(request),
        input_materials=entry['input_materials'], agent_zip_sha256=deployment['agent_zip_sha256'],
        budget_sha256=deployment['budget_sha256'], original_native_module=deployment['original_native_module'],
        replacement_native_module=deployment['modules']['overlay'], expected_source_tree_sha256=entry['source_tree_sha256'],
        deployment=deployment_ref, stage_intent=b.ref(directory/'intent.json'), hosted_intent=b.ref(directory/'hosted-intent.json'))
    path = proof_root/(request['task_id']+'.json')
    b.once(path, record)
    return b.ref(path)


def _start_ready(batch, runtime, cid, entry, deployment_ref, proof_root):
    row = batch.case(cid)
    c.need(row['state'] in ('ready','waiting') and not row['rounds']
           and not any((batch.folder(cid)/'tasks').glob('*/intent.json')), 'signed_input_new_first_attempt_required')
    request = batch.request({**row, 'rounds':[{'round':1}]}, 'agent')
    c.need(request['task_id'] == entry['task_id'] and c.digest(request) == entry['stage_request_sha256'],
           'signed_input_offline_R1_request_changed')
    gate = runtime.admit_agent(batch.config, cid)
    if not gate['allowed']:
        return dict(state='waiting', reason=gate['reason'])
    marker = proof_root/(c.digest(cid)+'.first-preparation.json')
    record = dict(schema='buildbench-signed-input-first-preparation-v1', case_id=cid, round=1,
        freeze_sha256=batch.sha, deployment=deployment_ref, source_tree_sha256=entry['source_tree_sha256'],
        task_id=request['task_id'], request_sha256=c.digest(request))
    recorded_at = c.read(marker)['requested_at'] if marker.exists() else datetime.now(timezone.utc).isoformat()
    b.once(marker, {**record, 'requested_at':recorded_at})
    batch._step(row, runtime)
    batch.persist(row)
    return dict(state=row['state'], reason=row.get('reason'), first_preparation_intent=b.ref(marker))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('plan','prepare','dispatch','observe'))
    parser.add_argument('--batch', type=Path, required=True)
    parser.add_argument('--deployment', type=Path, required=True)
    parser.add_argument('--deployment-sha256', required=True)
    parser.add_argument('--tariff-authorization', type=Path)
    parser.add_argument('--case-id', action='append')
    args = parser.parse_args()
    batch = rounds.RoundBatch(args.batch)
    deployment_ref = b.ref(args.deployment.absolute())
    c.need(deployment_ref['sha256'] == args.deployment_sha256, 'signed_input_deployment_sha256_changed')
    deployment, entries, launch = _checked_deployment(batch, deployment_ref)
    selected = args.case_id if args.case_id is not None else list(entries)
    c.need(selected and len(selected) == len(set(selected)) and all(cid in entries for cid in selected),
           'signed_input_operation_case_scope')
    if args.action == 'plan':
        print(json.dumps([dict(case_id=cid, state=batch.case(cid)['state'],
            expected_tree=entries[cid]['source_tree_sha256']) for cid in selected], ensure_ascii=False))
        return
    c.need(args.tariff_authorization is not None, 'signed_input_operation_requires_tariff_authorization')
    roots = batch.config['allowed_roots']
    auth = c.read(c.check_ref(b.ref(args.tariff_authorization.absolute()), roots))
    c.need({key:value for key,value in auth.items() if key != 'tariff_renewal'} == launch,
           'signed_input_launch_authorization_changed')
    period = c.read(c.check_ref(batch.config['budget']['period_authorization'], roots))
    tariff = TariffRenewal(batch.config, auth, period)
    runtime = rounds.load_runtime(batch.config, auth)
    driver = runtime.backend.backend.validate_binding('observe_agent')
    _bind_reviewed_preparation(driver, entries)
    proof_root = c.plain(args.deployment.absolute().parent/'stage-proofs')
    with host_lock(batch.root/'writer.lock'):
        c.need(not (batch.root/'STOP').exists(), 'signed_input_operation_STOP')
        if args.action == 'dispatch':
            tariff.valid_until()
            rounds.authorize(batch.config, auth, stage='agent')
        for cid in selected:
            row = batch.case(cid)
            first = row['rounds'][0] if row['rounds'] else None
            if first is None:
                if args.action == 'dispatch':
                    result = _start_ready(batch, runtime, cid, entries[cid], deployment_ref, proof_root)
                else:
                    result = dict(state=row['state'], reason='no_previous_preparation_attempt')
            else:
                c.need(first.get('agent_request'), 'signed_input_R1_only')
                request = first['agent_request']
                proof = proof_root/(request['task_id']+'.json')
                task = batch.task_directory(request)
                if not (task/'hosted-intent.json').is_file() and not proof.exists():
                    result = dict(state=row['state'], reason='signed_input_original_hosted_intent_missing_preserved')
                elif not proof.exists() and (args.action == 'observe' or len(row['rounds']) != 1 or row['state'] != 'waiting'
                                           or row.get('reason') != 'Agent_running_or_unknown'):
                    result = dict(state=row['state'], reason='no_authorized_recovery_attempt')
                else:
                    proof_ref = _proof(batch, request, deployment, deployment_ref, entries[cid], proof_root)
                    result = signed_input_recovery.recover_prelaunch(batch, runtime, driver, request, proof_ref, action=args.action)
            print(json.dumps(dict(case_id=cid, result=result), ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
