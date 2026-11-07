"""Explicit production wiring for the already frozen fixed200 R1 collection.

The caller supplies a hash-sealed source loader. Importing this module performs
no I/O, credential lookup, native registration, model call or dispatch.
"""
from contextlib import contextmanager, ExitStack
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import time
from types import SimpleNamespace

from . import case_catalog as c, case_batch as b, validation_rounds as rounds
from .central_coordinator import CentralCoordinator, ParallelAdmission, process_identity
from .hosted_budget_amendment import BudgetAmendment
from .hosted_cohort_successor import CohortTariff
from .production_parallel_worker import run_worker, cleanup_case
from .shared_admission import SharedAdmission, SharedAdmissionPause
from .source import save
from .vm_authority import host_lock


def _read(reference, roots):
    path=c.check_ref(reference, roots);value=c.read(path)
    c.need(b.ref(path)==reference,'production_reference_changed_while_reading')
    return value


def _execution_limit(run,proof=None):
    serial=run.get('execution_mode')=='serial' and type(run.get('max_parallel_cases')) is int and run['max_parallel_cases']==1
    legacy=run.get('execution_mode') is None and type(run.get('max_parallel_cases')) is int and run['max_parallel_cases']==2
    c.need(serial or legacy,'production_execution_limit_invalid')
    if proof is not None:
        c.need((serial and proof.get('execution_mode')=='serial' and proof.get('max_active_cases')==1)
               or (legacy and proof.get('execution_mode') is None and proof.get('max_active_cases') is None),
               'production_execution_limit_authorization_mismatch')
    return 1 if serial else 2


def _fixed(run):
    roots=run['control_roots'];collection=_read(run['collection'],roots)
    _execution_limit(run,_read(run['parallel_authorization'],roots))
    c.need(run.get('schema')=='buildbench-fixed200-central-run-v1'
           and run.get('agent_total_seconds')==1200
           and run.get('only_first_round') is True,
           'production_run_contract_changed')
    predecessor=rounds.RoundBatch(c.plain(run['predecessor_batch']))
    c.need(b.ref(predecessor.root/'freeze.json')==run['predecessor_freeze']
           and b.ref(predecessor.root/'STOP')==run['predecessor_STOP']
           and collection.get('fixed_denominator')==200
           and collection.get('fixed_case_ids')==list(predecessor.specs),
           'production_predecessor_or_roster_changed')
    parts={};combined=[]
    for part in collection['partitions']:
        batch=rounds.RoundBatch(c.plain(part['root']))
        c.need(b.ref(batch.root/'freeze.json')==part['freeze']
               and batch.config['experiment_id']==part['experiment_id']
               and list(batch.specs)==part['case_ids'] and not batch.freeze['simulation'],
               'production_partition_changed')
        c.need(batch.config['agent']==collection['common_agent']
               and batch.config['model']==collection['common_model']
               and batch.config['hosted_rounds']['agent_env']==collection['common_agent_environment']
               and batch.config['agent_total_seconds']==1200 and 1<=batch.config['max_rounds']<=3,
               'production_frozen_Agent_or_model_changed')
        auth_ref=run['authorizations'][part['partition_id']]
        auth=_read(auth_ref,batch.config['allowed_roots'])
        c.need(auth.get('parallel_admission')==run['parallel_authorization']
               and not any(k in auth for k in ('parallel_claim','parallel_scheduler','parallel_probe_only')),
               'production_base_authorization_has_execution_binding')
        rounds.authorize(batch.config,auth,stage='observe')
        period=_read(batch.config['budget']['period_authorization'],batch.config['allowed_roots'])
        amendment=BudgetAmendment(batch.config,auth,period)
        ParallelAdmission(batch.config,auth,period)
        tariff=CohortTariff(batch.config,auth,period)
        parts[part['partition_id']]=dict(batch=batch,auth=auth,auth_ref=auth_ref,
            period=period,amendment=amendment,tariff=tariff)
        combined.extend(part['case_ids'])
    c.need(set(parts)=={'adopted81','extension119'} and len(combined)==len(set(combined))==200
           and set(combined)==set(collection['fixed_case_ids']),'production_partitions_overlap_or_missing')
    return collection,predecessor,parts


def _native(parts):
    # Exactly the same pinned proxy and original authority used by each worker.
    item=parts['adopted81'];cfg=item['batch'].config;roots=cfg['allowed_roots']
    from .hosted_round_driver import _load
    gateway=_load(item['amendment'].effective_gateway,roots,'_central_native_bootstrap_')
    section=cfg['hosted_rounds']['incremental_gateway']
    path,raw=gateway._checked_ref(section['trial_proxy'],roots)
    gateway._load_code('tools.evidence_trial_proxy',path,raw)
    path,raw=gateway._checked_ref(item['amendment'].native_writer,roots)
    writer=gateway._load_code('tools.evidence_release_budget',path,raw)
    path,raw=gateway._checked_ref(section['authority_authorization'],roots)
    policy=json.loads(raw)
    budget=writer.ReleaseBudget(Path(item['period']['authority_lock']).parent,policy['release_runtime'],path)
    grant=item['period']['successor_grant_sha256']

    @contextmanager
    def transaction(*,reconcile=False):
        # Only a known short file-lock conflict is retried. No network or Case
        # waits are inside this authority lease.
        context=None
        deadline=time.monotonic()+30
        for attempt in range(3001):
            draining=not reconcile and (budget.root/'STOP').exists()
            candidate=budget.lease('runner200',successor_authorization_sha256=grant,
                reconcile_only=reconcile,drain_only=draining)
            try:
                candidate.__enter__();context=candidate;break
            except writer.ReleaseBudgetBlocked as error:
                if str(error) not in ('budget lease held by another writer','budget owner already holds a lease'):
                    raise
                remaining=deadline-time.monotonic()
                if remaining<=0:raise
                time.sleep(min(.01,remaining))
                if time.monotonic()>=deadline:raise
        try:yield budget
        except BaseException as error:
            if not context.__exit__(type(error),error,error.__traceback__):raise
        else:context.__exit__(None,None,None)
    return budget,transaction


def _isolate(run,predecessor,parts,budget,transaction,proof):
    requested=run.get('unknown_isolation')
    if requested is None:return None
    target=c.plain(requested['authorization_path']);result_path=c.plain(requested['result_path'])
    roots=run['control_roots'];evidence=_read(requested['audit'],roots)
    c.need(evidence.get('assessment',{}).get('stage_process_terminal') is True
           and evidence['assessment'].get('stage_closed') is True
           and evidence['assessment'].get('recoverable_settlement') is False,
           'production_isolation_requires_terminal_unsettled_evidence')
    identity={k:evidence[k] for k in ('case_id','task_id','intent_id','request_sha256')}
    batch=parts['adopted81']['batch'];task=batch.root/'cases'/c.digest(identity['case_id'])[:16]/'tasks'/identity['task_id']
    stage=budget.root/'runner-stages'/identity['task_id']
    with ExitStack() as locks:
        locks.enter_context(host_lock(Path(_read(run['collection'],roots)['single_dispatcher_lock'])))
        for existing in (predecessor,parts['adopted81']['batch'],parts['extension119']['batch']):
            locks.enter_context(host_lock(existing.root/'writer.lock'))
        with transaction(reconcile=True) as native:
            # The API validates exact targets, all process exits, all closed
            # gateway stages, old/new source lineage and before-state CAS.
            if not target.exists():
                authorization=dict(schema='buildbench-runner-unknown-isolation-authorization-v1',
                    scope='isolate_unknown_case_preserve_reservation',explicit_human_authorization=True,
                    **identity,freeze_sha256=batch.sha,reservation_cny='2.225152',
                    authority_id=proof['authority_id'],period_id=proof['period_id'],
                    authority_lock=proof['authority_lock'],successor_grant_sha256=proof['successor_grant_sha256'],
                    native_writer=proof['native_writer'],effective_gateway=proof['gateway'],
                    runner_review=run['runtime_review'],authorization_evidence=proof['authorization_evidence'],
                    prior_state_sha256=b.ref(native.state_path)['sha256'],
                    issued_at=datetime.now(timezone.utc).isoformat(),
                    stage_request=b.ref(task/'intent.json'),process_intent=b.ref(task/'workspace/output/process-intent.json'),
                    process_exit=b.ref(task/'workspace/output/process-exit.json'),
                    stage=b.ref(stage/'stage.json'),closed_stage=b.ref(stage/'closed.json'))
                b.once(target,authorization)
            authorization=_read(b.ref(target),roots)
            result=native.isolate_runner_unknown(target,expected_authorization_sha256=b.ref(target)['sha256'],
                expected_state_sha256=authorization['prior_state_sha256'],parallel_authorization=run['parallel_authorization'])
            # Immutable result remains the first receipt; idempotent re-entry
            # may naturally observe a later authority SHA.
            if not result_path.exists():b.once(result_path,result)
    return b.ref(result_path)


def _recover_sources(run,old,parts,budget,transaction,policy):
    requested=run.get('source_recovery')
    if requested is None:return None
    roots=run['control_roots'];target=c.plain(requested['authorization_path'])
    result_path=c.plain(requested['result_path'])
    saved=_read(b.ref(result_path),roots) if result_path.exists() else None
    if saved is not None:
        c.need(saved.get('schema')=='buildbench-source-recovery-result-v1'
               and saved.get('new_authorization')==run['parallel_authorization'],
               'source_recovery_existing_receipt_changed')
    audit=_read(requested['audit'],roots)
    c.need(audit.get('assessment',{}).get('zero_Agent_model_dispatch') is True
           and audit['assessment'].get('workers_and_registered_parent_finished') is True,
           'source_recovery_requires_zero_dispatch_audit')
    collection=_read(run['collection'],roots)
    with ExitStack() as locks:
        locks.enter_context(host_lock(Path(collection['single_dispatcher_lock'])))
        ordered=(old,parts['adopted81']['batch'],parts['extension119']['batch'])
        for batch in ordered:locks.enter_context(host_lock(batch.root/'writer.lock'))
        with transaction(reconcile=True) as native:
            raw=c.read(c.plain(native.state_path));registration=raw['parallel_admission']
            pointer_path=target.with_suffix('.pointer.json')
            if saved is not None:
                approval_ref=saved['recovery_authorization']
            elif registration['authorization']==run['parallel_authorization']:
                # The native commit survived but the local mirror did not.
                # The original approval is retrieved, never rebound to a PID.
                pointer=c.read(c.plain(pointer_path))
                c.need(pointer.get('schema')=='buildbench-source-recovery-approval-pointer-v1',
                       'source_recovery_approval_pointer_missing')
                approval_ref=pointer['approval']
            else:
                c.need(registration['authorization']==requested['old_authorization'],
                       'source_recovery_prior_registration_changed')
                retired={}
                all_cases={cid:item['batch'] for item in parts.values() for cid in item['batch'].specs}
                for item in audit['cases']:
                    claim=registration['claims'][item['claim_id']]
                    batch=all_cases[item['case_id']];task=batch.task_directory(claim['stage_request'])
                    c.need(claim['stage_request']['task_id']==item['task_id']
                           and item['matching_model_intents']==0 and item['task_files']==['intent.json'],
                           'source_recovery_observed_task_changed')
                    retired[item['claim_id']]=dict(claim_ref=claim['claim_ref'],stage_intent=b.ref(task/'intent.json'),
                        case_state=b.ref(batch.folder(item['case_id'])/'state.json'),
                        worker_errors=[value['reference'] for value in item['worker_errors']])
                identity=process_identity()
                scheduler=dict(scheduler_id=c.digest(dict(authorization_sha256=run['parallel_authorization']['sha256'],
                                                          **identity)),**identity)
                approval=dict(schema='buildbench-parallel-source-recovery-v1',
                    scope='retire_unstarted_claims_replace_reviewed_sources',explicit_human_authorization=True,
                    old_authorization=requested['old_authorization'],new_authorization=run['parallel_authorization'],
                    prior_state_sha256=b.ref(native.state_path)['sha256'],old_scheduler=registration['scheduler'],
                    new_scheduler=scheduler,global_lock=collection['single_dispatcher_lock'],
                    writer_locks=[str(item.root/'writer.lock') for item in ordered],retired_claims=retired,
                    issued_at=datetime.now(timezone.utc).isoformat(),
                    **{key:policy[key] for key in ('native_writer','scheduler_module','gateway','code_review','authorization_evidence')})
                approval_path=target.parent/'source-recovery-approvals'/(c.digest(approval)+'.json')
                b.once(approval_path,approval);approval_ref=b.ref(approval_path)
                # Preserve the first named approval and every later version.
                if not target.exists():b.once(target,approval)
                save(pointer_path,dict(schema='buildbench-source-recovery-approval-pointer-v1',approval=approval_ref))
            approved=_read(approval_ref,roots)
            c.need(approved.get('old_authorization')==requested['old_authorization']
                   and approved.get('new_authorization')==run['parallel_authorization'],
                   'source_recovery_saved_approval_binding_changed')
            if saved is not None:
                mirrored=saved.get('native_result')
                c.need(isinstance(mirrored,dict) and mirrored.get('state') in ('recovered','already_recovered')
                       and mirrored.get('recovery_authorization')==approval_ref
                       and mirrored.get('new_authorization')==run['parallel_authorization']
                       and isinstance(mirrored.get('receipt'),dict)
                       and mirrored['receipt'] in mirrored.get('snapshot',{}).get('parallel_source_history',[]),
                       'source_recovery_mirror_native_contract_changed')
                mirrored_receipt=_read(mirrored['receipt'],roots)
                c.need(mirrored_receipt.get('schema')=='buildbench-parallel-source-recovery-receipt-v1'
                       and mirrored_receipt.get('recovery')==approval_ref
                       and mirrored_receipt.get('old_authorization')==requested['old_authorization']
                       and mirrored_receipt.get('new_authorization')==run['parallel_authorization'],
                       'source_recovery_mirror_formal_receipt_changed')
            result=native.recover_parallel_sources(approval_ref)
            receipt=_read(result['receipt'],roots)
            c.need(result.get('state') in ('recovered','already_recovered')
                   and result.get('recovery_authorization')==approval_ref
                   and result.get('new_authorization')==run['parallel_authorization']
                   and receipt.get('schema')=='buildbench-parallel-source-recovery-receipt-v1'
                   and receipt.get('recovery')==approval_ref
                   and receipt.get('old_authorization')==requested['old_authorization']
                   and receipt.get('new_authorization')==run['parallel_authorization']
                   and result['receipt'] in result['snapshot'].get('parallel_source_history',[]),
                   'source_recovery_native_receipt_unverified')
            if saved is None:
                b.once(result_path,dict(schema='buildbench-source-recovery-result-v1',
                    new_authorization=run['parallel_authorization'],recovery_authorization=approval_ref,native_result=result))
            else:
                c.need(saved['native_result'].get('receipt')==result['receipt'],
                       'source_recovery_mirror_receipt_changed')
    return b.ref(result_path)


def _pending(collection,parts,quarantined):
    owners={cid:item for item in parts.values() for cid in item['batch'].specs}
    for cid in collection['fixed_case_ids']:
        item=owners[cid];batch=item['batch'];row=batch.case(cid)
        if cid in quarantined or row['rounds'] or row['state'] not in ('ready','waiting'):continue
        if any((batch.folder(cid)/'tasks').glob('*/intent.json')):continue
        yield cid,item


def _quarantine_unknown(run,old,parts,budget,transaction,policy):
    """Finalize one explicitly approved finished unknown; never create Agent output."""
    requested=run.get('quarantine_recovery')
    if requested is None:return None
    roots=run['control_roots'];result_path=c.plain(requested['result_path'])
    pointer_path=c.plain(requested['approval_pointer'])
    saved=_read(b.ref(result_path),roots) if result_path.exists() else None
    if saved is not None:
        c.need(saved.get('schema')=='buildbench-unknown-case-recovery-result-v1'
               and saved.get('new_authorization')==run['parallel_authorization'],
               'unknown_recovery_existing_mirror_changed')
    audit=_read(requested['audit'],roots)
    c.need(audit.get('assessment',{}).get('Agent_executed') is True
           and audit['assessment'].get('trusted_settlement_recoverable') is False
           and audit.get('case_id')==requested['target']['case_id']
           and audit.get('task_id')==requested['target']['task_id']
           and audit.get('intent_id')==requested['target']['intent_id'],
           'unknown_recovery_requires_exact_terminal_unknown_audit')
    collection=_read(run['collection'],roots)
    with ExitStack() as locks:
        locks.enter_context(host_lock(Path(collection['single_dispatcher_lock'])))
        ordered=(old,parts['adopted81']['batch'],parts['extension119']['batch'])
        for batch in ordered:locks.enter_context(host_lock(batch.root/'writer.lock'))
        with transaction(reconcile=True) as native:
            raw=c.read(c.plain(native.state_path));registration=raw['parallel_admission']
            if saved is not None:approval_ref=saved['recovery_authorization']
            elif registration['authorization']==run['parallel_authorization']:
                pointer=c.read(c.plain(pointer_path))
                c.need(pointer.get('schema')=='buildbench-unknown-case-approval-pointer-v1',
                       'unknown_recovery_approval_pointer_changed')
                approval_ref=pointer['approval']
            else:
                c.need(registration['authorization']==requested['old_authorization'],
                       'unknown_recovery_previous_source_changed')
                target=deepcopy(requested['target'])
                entry=registration['claims'][target['claim_id']]
                c.need(entry['claim']['case_id']==target['case_id'] and entry['claim']['task_id']==target['task_id']
                       and entry['claim']['request_sha256']==target['request_sha256'],
                       'unknown_recovery_original_claim_changed')
                batch=next(item['batch'] for item in parts.values() if target['case_id'] in item['batch'].specs)
                task=batch.task_directory(entry['stage_request']);output=task/'workspace/output'
                stage=native.root/'runner-stages'/target['task_id'];request_dir=stage/target['intent_id']
                common=dict(authority_id=policy['authority_id'],period_id=policy['period_id'],
                    authority_lock=policy['authority_lock'],successor_grant_sha256=policy['successor_grant_sha256'],
                    native_writer=policy['native_writer'],effective_gateway=policy['gateway'],
                    runner_review=policy['code_review'],authorization_evidence=policy['authorization_evidence'],
                    prior_state_sha256=b.ref(native.state_path)['sha256'],issued_at=datetime.now(timezone.utc).isoformat(),
                    explicit_human_authorization=True)
                evidence=dict(stage_request=b.ref(task/'intent.json'),process_intent=b.ref(output/'process-intent.json'),
                    process_start=b.ref(output/'process-start-v2.json'),process_exit=b.ref(output/'process-exit.json'),
                    process_cleanup=b.ref(output/'process-cleanup-v1.json'),agent_result=b.ref(output/'agent-result.json'),
                    stage=b.ref(stage/'stage.json'),closed_stage=b.ref(stage/'closed.json'))
                isolation=dict(common,schema='buildbench-runner-unknown-isolation-authorization-v1',
                    scope='isolate_unknown_case_preserve_reservation',
                    **{k:target[k] for k in ('case_id','task_id','intent_id','request_sha256','freeze_sha256','reservation_cny')},
                    **{k:evidence[k] for k in ('stage_request','process_intent','process_exit','stage','closed_stage')})
                folder=c.plain(requested['approval_directory'])
                iso_path=folder/('isolation-'+c.digest(isolation)+'.json');b.once(iso_path,isolation)
                identity=process_identity();scheduler=dict(scheduler_id=c.digest(dict(
                    authorization_sha256=run['parallel_authorization']['sha256'],**identity)),**identity)
                job=c.read(c.check_ref(requested['original_job'],roots))
                approval=dict(schema='buildbench-parallel-unknown-case-recovery-v1',
                    scope='quarantine_finished_unknown_case_preserve_full_reservation',
                    explicit_human_authorization=True,old_authorization=requested['old_authorization'],
                    new_authorization=run['parallel_authorization'],prior_state_sha256=common['prior_state_sha256'],
                    issued_at=common['issued_at'],old_scheduler=registration['scheduler'],new_scheduler=scheduler,
                    global_lock=collection['single_dispatcher_lock'],writer_locks=[str(x.root/'writer.lock') for x in ordered],
                    target=target,claim_ref=entry['claim_ref'],isolation_authorization=b.ref(iso_path),
                    central_job=requested['original_job'],
                    model_intent_ids=sorted(key for key,value in raw['runner_intents'].items()
                        if value.get('intent',{}).get('stage_sha256')==target['request_sha256']),
                    upstream_request=b.ref(request_dir/'upstream-request.json'),
                    expected_absent_paths=[str(task/'hosted-result.json'),str(task/'receipt.json'),job['terminal_result_path']],
                    **evidence,**{k:policy[k] for k in
                        ('native_writer','scheduler_module','gateway','code_review','authorization_evidence')})
                approval_path=folder/('recovery-'+c.digest(approval)+'.json');b.once(approval_path,approval)
                approval_ref=b.ref(approval_path)
                save(pointer_path,dict(schema='buildbench-unknown-case-approval-pointer-v1',approval=approval_ref))
            approved=_read(approval_ref,roots)
            c.need(approved.get('old_authorization')==requested['old_authorization']
                   and approved.get('new_authorization')==run['parallel_authorization']
                   and approved.get('target')==requested['target'], 'unknown_recovery_saved_approval_changed')
            if saved is not None:
                mirrored=saved.get('native_result',{})
                c.need(mirrored.get('state') in ('recovered','already_recovered')
                       and mirrored.get('recovery_authorization')==approval_ref
                       and mirrored.get('new_authorization')==run['parallel_authorization']
                       and mirrored.get('receipt') in mirrored.get('snapshot',{}).get('parallel_source_history',[]),
                       'unknown_recovery_mirror_binding_changed')
            result=native.quarantine_parallel_unknown_case(approval_ref)
            receipt=_read(result['receipt'],roots)
            c.need(result.get('state') in ('recovered','already_recovered')
                   and result.get('recovery_authorization')==approval_ref
                   and result.get('new_authorization')==run['parallel_authorization']
                   and result['receipt'] in result['snapshot'].get('parallel_source_history',[])
                   and receipt.get('schema')=='buildbench-parallel-source-recovery-receipt-v2'
                   and receipt.get('disposition')=='quarantined_unknown'
                   and receipt.get('target')==requested['target']
                   and receipt.get('recovery')==approval_ref
                   and receipt.get('old_authorization')==requested['old_authorization']
                   and receipt.get('new_authorization')==run['parallel_authorization'],
                   'unknown_recovery_formal_native_receipt_changed')
            standard=_read(receipt['standard_isolation_receipt'],roots)
            quarantined=receipt.get('quarantined_unknown',{}).get(requested['target']['claim_id'],{})
            c.need(standard.get('schema')=='buildbench-runner-unknown-isolation-receipt-v1'
                   and standard.get('authorization')==approved['isolation_authorization']
                   and all(standard.get(key)==value for key,value in requested['target'].items() if key!='claim_id')
                   and quarantined.get('status')=='quarantined_unknown'
                   and quarantined.get('original',{}).get('claim_ref')==approved['claim_ref']
                   and quarantined.get('original',{}).get('status')=='active'
                   and quarantined.get('recovery_authorization')==approval_ref
                   and quarantined.get('standard_isolation_receipt')==receipt['standard_isolation_receipt'],
                   'unknown_recovery_standard_isolation_binding_changed')
            if saved is not None:c.need(saved['native_result']['receipt']==result['receipt'],'unknown_recovery_receipt_changed')
            else:b.once(result_path,dict(schema='buildbench-unknown-case-recovery-result-v1',
                recovery_authorization=approval_ref,new_authorization=run['parallel_authorization'],native_result=result))
    return b.ref(result_path)


def _Agent_overlap(coordinator):
    """Actual simultaneously live Agent process groups, not preparatory workers."""
    from .central_coordinator import process_identity
    facts=[]
    for task_id,item in coordinator.children.items():
        output=Path(item['job']['task_directory'])/'workspace/output'
        path=output/'process-start-v2.json'
        if not path.is_file() or (output/'process-exit.json').exists():continue
        value=c.read(c.plain(path))
        expected={k:value[k] for k in ('pid','proc_start_ticks','boot_id')}
        try:
            live=process_identity(value['pid'])
            state=(Path('/proc')/str(value['pid'])/'stat').read_text().rsplit(')',1)[1].split()[0]
        except (OSError,ValueError,ProcessLookupError):continue
        if state not in ('Z','X') and live==expected and value.get('task_id')==task_id and value.get('request_sha256')==c.digest(item['record']['request']):
            facts.append(dict(task_id=task_id,case_id=item['record']['case_id'],slot=item['record']['slot'],
                process=live,process_start=b.ref(path)))
    return facts


def _probe_account(gateway,coordinator):
    """A durable retryable GET failure keeps the sole scheduler alive."""
    from .shared_admission import admission_failure
    try:return gateway.probe_account_ready(),None
    except (ValueError,OSError,RuntimeError) as error:
        diagnosis=admission_failure(error)
        coordinator.refresh_account_projection()
        if diagnosis is not None and diagnosis.get('retryable') is True:
            return dict(state='waiting',diagnosis=diagnosis),None
        return dict(state='blocked',diagnosis=diagnosis),dict(
            reason='central_account_probe_refused',detail=str(error),diagnosis=diagnosis)


def operate(run,*,action):
    c.need(os.name=='posix' and os.uname().sysname=='Linux' and os.geteuid()==1000,
           'production_canonical_han_Linux_required')
    collection,old,parts=_fixed(run)
    proof=_read(run['parallel_authorization'],run['control_roots'])
    limit=_execution_limit(run,proof)
    c.need(proof.get('worker_module')==b.ref(Path(run_worker.__code__.co_filename))
           and proof.get('cleanup_callable')=='cleanup_case','production_worker_source_changed')
    if action=='preflight':
        return dict(schema='buildbench-central-preflight-v1',fixed=200,partitions={k:len(v['batch'].specs) for k,v in parts.items()},
            frozen_configs_unchanged=True,actual_Agent_executed=False,model_requests=0,
            native_authority_writes=0,status='prepared_not_started')
    c.need(action=='run','production_explicit_run_action_required')
    budget,transaction=_native(parts)
    quarantine_recovery=_quarantine_unknown(run,old,parts,budget,transaction,proof)
    source_recovery=_recover_sources(run,old,parts,budget,transaction,proof)
    isolation=_isolate(run,old,parts,budget,transaction,proof)
    output=c.plain(run['output_directory']);journal=SharedAdmission(output/'shared-admission')
    coordinator=CentralCoordinator(output/'coordinator',run['collection'],run['parallel_authorization'],
        run['control_roots'],transaction,run_worker,journal=journal,cleanup=cleanup_case)
    batches={str(v['batch'].root):v['batch'] for v in parts.values()}
    runtimes={root:SimpleNamespace(config=batch.config,simulation=False) for root,batch in batches.items()}
    completed=[];started=[];pause=None;account_probe=None;overlap_saved=False

    def record(native):
        value=dict(schema='buildbench-central-live-v1',observed_at=datetime.now(timezone.utc).isoformat(),
            scheduler=coordinator.scheduler,parallel_authorization=run['parallel_authorization'],
            runtime_review=run['runtime_review'],collection=run['collection'],max_parallel_cases=limit,
            execution_mode=run.get('execution_mode','parallel'),
            active_jobs=[dict(case_id=x['record']['case_id'],task_id=key,slot=x['record']['slot'],
                worker=x['record']['worker']) for key,x in coordinator.children.items()],
            started=started,completed=completed,pause=pause,unknown_isolation=isolation,source_recovery=source_recovery,
            quarantine_recovery=quarantine_recovery,
            account_admission=account_probe,native_snapshot=native)
        save(output/'live.json',value)
        return value

    with coordinator.owner():
        if coordinator.mode!='dispatch':
            recovery=coordinator.recover_owner(batches,runtimes=runtimes)
            if coordinator.mode!='dispatch':return dict(status='owner_recovery_blocked',result=recovery)
        # Source activation and tariff renewal are separate from the frozen
        # experiment. Use the existing tariff API at an idle writer boundary.
        probe_gateways={}
        with ExitStack() as locks:
            for batch in (old,parts['adopted81']['batch'],parts['extension119']['batch']):
                locks.enter_context(host_lock(batch.root/'writer.lock'))
            for key,item in parts.items():
                probe_auth={**deepcopy(item['auth']),'parallel_scheduler':deepcopy(coordinator.scheduler),'parallel_probe_only':True}
                runtime=rounds.load_runtime(item['batch'].config,probe_auth)
                gateway=runtime.backend.backend.validate_binding('observe_agent').executor.authority
                item['tariff'].activate_tariff(gateway.tariff_activation_guard())
                probe_gateways[key]=gateway
        probe_gateway=probe_gateways['adopted81']
        account_probe,pause=_probe_account(probe_gateway,coordinator)
        activation_path=output/'activation.json'
        if not activation_path.exists():
            b.once(activation_path,dict(schema='buildbench-central-activation-v1',
                activated_at=datetime.now(timezone.utc).isoformat(),scheduler=coordinator.scheduler,
                runtime_review=run['runtime_review'],parallel_authorization=run['parallel_authorization'],
                collection=run['collection'],unknown_isolation=isolation,source_recovery=source_recovery,
                quarantine_recovery=quarantine_recovery,
                Agent_code_prompt_ZIP_unchanged=True,shared_combined_cap_cny='200',max_parallel_cases=limit,
                execution_mode=run.get('execution_mode','parallel')))
        while True:
            completed.extend(coordinator.collect(batches,runtimes=runtimes))
            with transaction() as native:snapshot=native.snapshot()
            if (budget.root/'STOP').exists() or any((item['batch'].root/'STOP').exists() for item in parts.values()):
                pause=dict(reason='STOP_preserved_drain_existing_only')
            if any(x.get('state') not in ('completed',) for x in completed):
                pause=dict(reason='terminal_or_claim_close_requires_reconciliation')
            if snapshot.get('blocking_unknown_intent_ids') or snapshot.get('unowned_open_intent_ids'):
                pause=dict(reason='unresolved_native_intent_preserved',
                    unknown=snapshot.get('blocking_unknown_intent_ids'),unowned=snapshot.get('unowned_open_intent_ids'))
            if not pause:
                wait=snapshot.get('parallel_account_wait',{})
                if wait.get('status')!='ready':
                    due=wait.get('next_probe_after')
                    if wait.get('status')=='blocked':pause=dict(reason='shared_account_nonretryable',diagnosis=wait)
                    elif not due or datetime.now(timezone.utc)>=datetime.fromisoformat(due):
                        account_probe,pause=_probe_account(probe_gateway,coordinator)
                        coordinator.refresh_account_projection()
                else:
                    coordinator.refresh_account_projection()
                    for cid,item in _pending(collection,parts,set(snapshot.get('quarantined_case_ids',[]))):
                        if len(coordinator.children)>=limit:break
                        try:
                            rounds.authorize(item['batch'].config,item['auth'],stage='agent')
                            item['tariff'].valid_until()
                            from .model_time_gate import require_case_start
                            require_case_start({'model_time_gate':{k:v for k,v in
                                item['batch'].config['model_time_gate'].items() if k!='peak_authorization'}})
                            c.need(datetime.now(timezone.utc)+timedelta(seconds=1320)<item['tariff'].expires,
                                   'production_tariff_new_Case_cutoff_reached')
                            result=coordinator.start(item['batch'],cid,options=dict(
                                runtime_review=run['runtime_review'],authorization=item['auth_ref']))
                        except SharedAdmissionPause as wait_error:
                            pause=None;break
                        except (ValueError,OSError,RuntimeError) as error:
                            pause=dict(reason='new_dispatch_gate_refused',detail=str(error),case_id=cid);break
                        if result['state']=='started':started.append(result)
                        elif result['state'] in ('results_pending','slots_full'):break
            # A normal pause stops new claims but drains already funded workers.
            value=record(snapshot)
            if len(coordinator.children)==2 and not overlap_saved:
                overlap=_Agent_overlap(coordinator)
                if len(overlap)==2:
                    b.once(output/'Agent-overlap-observed-v1.json',dict(
                        schema='buildbench-actual-Agent-overlap-v1',observed_at=value['observed_at'],
                        scheduler=coordinator.scheduler,Agents=overlap,activation=b.ref(activation_path),
                        parallel_authorization=run['parallel_authorization']))
                    overlap_saved=True
            if not coordinator.children:
                if pause or not list(_pending(collection,parts,set(snapshot.get('quarantined_case_ids',[])))):
                    return dict(status='paused' if pause else 'dispatch_roster_exhausted',live=b.ref(output/'live.json'))
                if snapshot.get('parallel_account_wait',{}).get('status')=='blocked':
                    return dict(status='shared_account_blocked',live=b.ref(output/'live.json'))
            time.sleep(2)
