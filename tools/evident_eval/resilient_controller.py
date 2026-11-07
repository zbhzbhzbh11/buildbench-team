"""Independent outer controller; execute against the unchanged sealed a12 runtime.

Load this reviewed file explicitly as an outer module, not by replacing any
module in the running/frozen package. Agent, native authority, gateway, worker,
central claim protocol and original parallel authorization stay unchanged.
"""
from contextlib import contextmanager, ExitStack
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import sys
import time
from types import SimpleNamespace

from tools.evident_eval import central_production as core
from tools.evident_eval import case_catalog as c, case_batch as b, validation_rounds as rounds
from tools.evident_eval.central_coordinator import CentralCoordinator
from tools.evident_eval.production_parallel_worker import run_worker,cleanup_case
from tools.evident_eval.shared_admission import SharedAdmission,SharedAdmissionPause
from tools.evident_eval.source import save
from tools.evident_eval.vm_authority import host_lock

_read=core._read
_fixed=core._fixed
_native=core._native
_recover_sources=core._recover_sources
_isolate=core._isolate
_pending=core._pending
_Agent_overlap=core._Agent_overlap
_probe_account=core._probe_account
_quarantine_unknown=core._quarantine_unknown


def keep_controller_alive(transaction,directory,blocked_type,*,binding=None,sleep=time.sleep,monotonic=time.monotonic):
    """Retry only a failed lease entrance, never a yielded operation or POST.

    The underlying lease still has its normal 30-second bound. If that known
    contention bound is reached, the same live controller keeps its owner lock
    and children, saves a wait event and waits for the next metadata entrance.
    """
    directory=Path(directory)

    @contextmanager
    def enter(**kwargs):
        started=monotonic();attempt=0
        while True:
            candidate=transaction(**kwargs)
            try:acquired=candidate.__enter__()
            except blocked_type as error:
                if type(error) is not blocked_type or str(error) not in ('budget lease held by another writer','budget owner already holds a lease'):raise
                attempt+=1
                event=dict(schema='buildbench-controller-metadata-wait-v1',
                    observed_at=datetime.now(timezone.utc).isoformat(),binding=deepcopy(binding),
                    code=str(error),consecutive_lease_windows=attempt,
                    elapsed_seconds=max(0,monotonic()-started),backoff_seconds=.5,
                    retry_scope='native_lease_entrance_only',snapshot_status='stale',
                    model_retry=False,new_Case_dispatched=False,lease_arguments=kwargs)
                path=directory/'events'/(c.digest(event)+'.json');b.once(path,event)
                save(directory/'active.json',dict(schema='buildbench-controller-metadata-wait-pointer-v1',
                    state='waiting',event=b.ref(path)))
                sleep(.5)
            else:
                break
        # This boundary is deliberately outside the retry block. A body error,
        # including the same text/type, propagates once without running it again.
        try:
            try:yield acquired
            except BaseException:
                if not candidate.__exit__(*sys.exc_info()):raise
            else:candidate.__exit__(None,None,None)
        finally:
            if attempt:
                try:
                    save(directory/'active.json',dict(schema='buildbench-controller-metadata-wait-pointer-v1',
                        state='metadata_window_finished',consecutive_lease_windows=attempt,
                        observed_at=datetime.now(timezone.utc).isoformat(),binding=deepcopy(binding)))
                except (OSError,ValueError):pass  # Do not mask an original body error.
    return enter


def healthy_serial_case(coordinator):
    """Local supervision only; terminal collection retains every native check."""
    if not coordinator.children:return False
    c.need(len(coordinator.children)==1,'serial_multiple_active_cases')
    item=next(iter(coordinator.children.values()))
    c.need(item['record']['slot']==0,'serial_slot_zero_required')
    return (item.get('message') is None and not item['connection'].poll()
            and item['process'].is_alive()
            and coordinator.monotonic()-item['started']<coordinator.worker_timeout_seconds)


def require_serial_idle(coordinator,snapshot):
    """Never borrow slot one from an uncollected or unobserved original claim."""
    c.need(not coordinator.children,'serial_active_case_exists')
    c.need(not any(row.get('status')!='completed' for row in coordinator._records()),
           'serial_uncollected_case_exists')
    c.need(not any(row.get('status')=='active' for row in snapshot.get('parallel_claims',{}).values()),
           'serial_native_active_case_exists')


def operate(run,*,action):
    c.need(os.name=='posix' and os.uname().sysname=='Linux' and os.geteuid()==1000,
           'production_canonical_han_Linux_required')
    collection,old,parts=_fixed(run)
    proof=_read(run['parallel_authorization'],run['control_roots'])
    limit=core._execution_limit(run,proof)
    mode='serial' if limit==1 else 'parallel'
    c.need(proof.get('worker_module')==b.ref(Path(run_worker.__code__.co_filename))
           and proof.get('cleanup_callable')=='cleanup_case','production_worker_source_changed')
    if action=='preflight':
        return dict(schema='buildbench-central-preflight-v1',fixed=200,partitions={k:len(v['batch'].specs) for k,v in parts.items()},
            frozen_configs_unchanged=True,actual_Agent_executed=False,model_requests=0,
            native_authority_writes=0,status='prepared_not_started',execution_mode=mode,max_parallel_cases=limit)
    c.need(action=='run','production_explicit_run_action_required')
    budget,transaction=_native(parts)
    transaction=keep_controller_alive(transaction,Path(run['output_directory'])/'controller-wait',
        sys.modules[budget.__class__.__module__].ReleaseBudgetBlocked,
        binding=dict(parallel_authorization=run['parallel_authorization'],runtime_review=run['runtime_review'],
                     controller_source=run.get('controller_source')))
    quarantine_recovery=_quarantine_unknown(run,old,parts,budget,transaction,proof)
    source_recovery=_recover_sources(run,old,parts,budget,transaction,proof)
    isolation=_isolate(run,old,parts,budget,transaction,proof)
    output=c.plain(run['output_directory']);journal=SharedAdmission(output/'shared-admission')
    coordinator=CentralCoordinator(Path(run.get('coordinator_directory',str(output/'coordinator'))),run['collection'],run['parallel_authorization'],
        run['control_roots'],transaction,run_worker,journal=journal,cleanup=cleanup_case)
    batches={str(v['batch'].root):v['batch'] for v in parts.values()}
    runtimes={root:SimpleNamespace(config=batch.config,simulation=False) for root,batch in batches.items()}
    completed=[];started=[];pause=None;account_probe=None;overlap_saved=False

    def record(native,*,snapshot_status='fresh'):
        value=dict(schema='buildbench-central-live-v1',observed_at=datetime.now(timezone.utc).isoformat(),
            scheduler=coordinator.scheduler,parallel_authorization=run['parallel_authorization'],
            runtime_review=run['runtime_review'],collection=run['collection'],max_parallel_cases=limit,execution_mode=mode,
            active_jobs=[dict(case_id=x['record']['case_id'],task_id=key,slot=x['record']['slot'],
                worker=x['record']['worker']) for key,x in coordinator.children.items()],
            started=started,completed=completed,pause=pause,unknown_isolation=isolation,source_recovery=source_recovery,
            quarantine_recovery=quarantine_recovery,
            account_admission=account_probe,native_snapshot=native,native_snapshot_status=snapshot_status)
        save(output/'live.json',value)
        return value

    with coordinator.owner():
        if coordinator.mode!='dispatch':
            recovery=coordinator.recover_owner(batches,runtimes=runtimes)
            if coordinator.mode!='dispatch':return dict(status='owner_recovery_blocked',result=recovery)
            completed.extend(recovery.get('collected',[]))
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
                Agent_code_prompt_ZIP_unchanged=True,shared_combined_cap_cny='200',
                max_parallel_cases=limit,execution_mode=mode))
        snapshot=None
        while True:
            if limit==1 and healthy_serial_case(coordinator):
                # Requests retain their original Gate/STOP/1200 checks in the
                # worker. Do not contend with its native lease merely to poll.
                if (budget.root/'STOP').exists() or any((item['batch'].root/'STOP').exists() for item in parts.values()):
                    pause=dict(reason='STOP_preserved_drain_existing_only')
                record(snapshot,snapshot_status='stale_local_supervision_only')
                time.sleep(2)
                continue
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
                            if limit==1:require_serial_idle(coordinator,snapshot)
                            rounds.authorize(item['batch'].config,item['auth'],stage='agent')
                            item['tariff'].valid_until()
                            from tools.evident_eval.model_time_gate import require_case_start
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
