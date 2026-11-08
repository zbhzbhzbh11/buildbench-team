"""One fresh old-route Case. Importing starts no process or provider request.

The parent supplies the original shared authority and the loopback implementation.
This module never schedules another Case, retries a model request, or adopts an
older result. The single 1200 second deadline starts after source preparation;
claim and gateway setup consume that same deadline.
"""
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
import fcntl
import os
from pathlib import Path
import re
import signal
import subprocess
import time
import traceback

TOTAL_SECONDS=1200
BJT=timezone(timedelta(hours=8))


def _need(value,code):
    if not value:raise ValueError(code)


def _now():return datetime.now(timezone.utc).isoformat()


def _identity(pid):
    """Read our UID's process fingerprint, including an unreaped zombie leader."""
    try:
        root=Path('/proc')/str(pid)
        uids=next(s.split()[1:] for s in (root/'status').read_text().splitlines() if s.startswith('Uid:'))
        if len(uids)!=4 or any(int(v)!=os.getuid() for v in uids):return None
        fields=(root/'stat').read_text().rsplit(')',1)[1].split()
        return dict(pid=int(pid),proc_start_ticks=int(fields[19]),pgid=int(fields[2]),sid=int(fields[3]),
            state=fields[0],boot_id=Path('/proc/sys/kernel/random/boot_id').read_text().strip())
    except (OSError,ValueError,IndexError,StopIteration):return None


def _members(record):
    result=[]
    for path in Path('/proc').iterdir():
        if path.name.isdecimal():
            item=_identity(int(path.name))
            if item and item['pgid']==record['pid'] and item['sid']==record['pid']:result.append(item)
    return result


def _anchor(record):
    item=_identity(record['pid'])
    return item is not None and all(item[k]==record.get(k) for k in ('pid','pgid','sid','proc_start_ticks','boot_id'))


def _cleanup(record):
    """Only this verified independent Agent session may receive a signal."""
    signals=[]
    if not (record.get('pid')==record.get('pgid')==record.get('sid') and _anchor(record)):
        return dict(state='identity_unverified',signals=signals)
    for sig,grace in ((signal.SIGTERM,.5),(signal.SIGKILL,1)):
        members=_members(record)
        if any(v['boot_id']!=record['boot_id'] or v['proc_start_ticks']<record['proc_start_ticks'] for v in members):
            return dict(state='identity_mismatch',signals=signals)
        if not any(v['state']!='Z' for v in members):return dict(state='closed',signals=signals)
        if not _anchor(record):return dict(state='identity_unverified',signals=signals)
        try:os.killpg(record['pid'],sig);signals.append(signal.Signals(sig).name)
        except ProcessLookupError:return dict(state='closed',signals=signals)
        end=time.monotonic()+grace
        while time.monotonic()<end:
            if not any(v['state']!='Z' for v in _members(record)):return dict(state='closed',signals=signals)
            time.sleep(.02)
    return dict(state='unknown',signals=signals)


def _wait(process,remaining,on_tick):
    # WNOWAIT preserves the original leader as a PID/PGID reuse anchor.
    while True:
        on_tick()
        if os.waitid(os.P_PID,process.pid,os.WEXITED|os.WNOHANG|os.WNOWAIT) is not None:return
        seconds=remaining()
        if seconds<=0:raise subprocess.TimeoutExpired('formal-Agent',TOTAL_SECONDS)
        time.sleep(min(.02,seconds))


@contextmanager
def _lease(factory,*,drain=False):
    authority=factory()
    with authority.lease(drain=drain) as value:yield authority if value is None else value


def _error(q,directory,exc,identity,phase):
    """Keep the execution chain without arbitrary exception text, locals or env."""
    chain=[];seen=set();item=exc
    while item is not None and id(item) not in seen:
        seen.add(id(item))
        chain.append(dict(type=type(item).__name__,frames=[dict(file=f.filename,line=f.lineno,function=f.name)
            for f in traceback.extract_tb(item.__traceback__)]))
        item=item.__cause__ or (None if item.__suppress_context__ else item.__context__)
    value=dict(schema='buildbench-old-route-worker-error-v1',**identity,phase=phase,recorded_at=_now(),
        error_type=type(exc).__name__,message='exception text omitted; see safe execution frames',
        frames=chain[0]['frames'] if chain else [],chain=chain)
    code=getattr(exc,'code',None)
    if isinstance(code,str) and re.fullmatch('[a-zA-Z0-9_]{1,160}',code):
        value['code']=code
        if callable(getattr(exc,'as_dict',None)):
            metadata=exc.as_dict()
            value['metadata']={k:v for k,v in metadata.items() if k in ('code','retryable','wait_scope')
                and (v is None or type(v) in (str,bool,int,float))}
    path=directory/('worker-error-'+q.digest(value)+'.json')
    q.once(path,value);return q.ref(path)


def _project_failure(context,failure,identity):
    """Only explicit structured shared failures can stop future Case claims."""
    if not failure:return None
    error=failure.get('exception') or {};metadata=error.get('metadata') or {}
    code=metadata.get('code') or error.get('code')
    retryable=metadata.get('retryable') is True
    account_phase=failure.get('phase')=='account_GET'
    status=failure.get('response_http_status')
    account_status=metadata.get('http_status') if account_phase else None
    waiting=account_phase and (account_status in (429,503) or
        (retryable and metadata.get('wait_scope')=='shared_account'))
    if not (code in getattr(context,'shared_stop_codes',set()) or status in (401,403)
            or account_status in (401,403) or waiting):return None
    q=context.queue;path=Path(getattr(context,'control_root',context.group_root))/'STOP_NEW_CLAIMS'
    saved=dict(schema='buildbench-old-route-stop-new-claims-v1',**identity,code=code,
        reason='shared_account_wait' if waiting else 'shared_gate_blocked',retryable=retryable,
        failure=failure,created_at=_now())
    if not path.exists():
        # Publish complete durable JSON in one operation; never replace another
        # worker's earlier stop reason or expose a partially written marker.
        staged=path.parent/('.stop-new-claims-'+q.digest(saved)+'.json')
        q.once(staged,saved)
        try:
            try:os.link(staged,path)
            except FileExistsError:pass
            parent_fd=os.open(path.parent,os.O_DIRECTORY)
            try:os.fsync(parent_fd)
            finally:os.close(parent_fd)
        finally:staged.unlink()
    _need(q.read(path).get('group_ref')==context.group_ref,'old_route_stop_marker_group_changed')
    return q.ref(path)


def _run(context,preparation,session,remaining,identity,result,on_tick):
    q=context.queue;request=preparation['request'];output=Path(preparation['workspace'])/'output'
    command=context.worker_module.agent_command(context.config,preparation,
        base_url=session['base_url'],token_file=session['token_file'])
    _need(command['timeout_seconds']==1200,'old_route_Agent_timeout_changed')
    _need(session['task_id']==request['task_id'] and session['request_sha256']==q.digest(request),
        'old_route_gateway_session_identity_changed')
    _need(remaining()>0,'old_route_setup_consumed_total_deadline')
    q.once(output/'process-intent.json',dict(task_id=request['task_id'],request_sha256=q.digest(request)))
    process=None;record=None;cleanup=None;timed_out=False
    with (output/'console.log').open('xb') as console:
        try:
            _need(remaining()>0,'old_route_setup_consumed_total_deadline')
            # The Agent's frozen environment/argv are used verbatim.
            process=subprocess.Popen(command['argv'],cwd=command['cwd'],env=command['env'],
                stdin=subprocess.DEVNULL,stdout=console,stderr=subprocess.STDOUT,start_new_session=True)
            result['actual_Agent_executed']=True
            fingerprint=_identity(process.pid)
            _need(fingerprint is not None and fingerprint['pgid']==fingerprint['sid']==process.pid,
                'old_route_Agent_process_group_not_verified')
            record=dict(schema='buildbench-hosted-process-start-v2',**identity,**fingerprint,
                started_at=_now(),started_at_bjt=datetime.now(BJT).isoformat(),agent_total_seconds=1200,
                agent_zip_sha256=context.config['agent']['zip']['sha256'])
            q.once(output/'process-start-v2.json',record)
            try:_wait(process,remaining,on_tick)
            except subprocess.TimeoutExpired:timed_out=True
            cleanup=_cleanup(record)
            cleanup_finished_at=_now()
            q.once(output/'process-cleanup-v1.json',dict(**identity,**cleanup,finished_at=cleanup_finished_at))
            _need(cleanup['state']=='closed','old_route_Agent_cleanup_unconfirmed')
            raw_code=process.wait(timeout=3)
            # Recovery reserves two seconds to close its own process group.
            # Evidence/archive fsync latency is not Agent active execution.
            finished_at=cleanup_finished_at if 'recovery_proof' in identity else _now()
            exited=dict(task_id=request['task_id'],request_sha256=q.digest(request),
                exit_code=124 if timed_out else raw_code,timed_out=timed_out,
                raw_exit_code=raw_code,finished_at=finished_at,finished_at_bjt=datetime.fromisoformat(finished_at).astimezone(BJT).isoformat(),
                process_start=q.ref(output/'process-start-v2.json'),cleanup=q.ref(output/'process-cleanup-v1.json'))
            q.once(output/'process-exit.json',exited)
            return exited
        except BaseException:
            # Do not reap an unverified session leader and then guess its PGID.
            if process is not None:
                if record is None:
                    fingerprint=_identity(process.pid)
                    if fingerprint and fingerprint['pgid']==fingerprint['sid']==process.pid:record=fingerprint
                if record is not None:
                    try:
                        recovered=_cleanup(record)
                        path=output/'process-cleanup-v1.json'
                        if not path.exists():q.once(path,dict(**identity,**recovered,finished_at=_now()))
                        result['cleanup']=q.ref(path)
                        if recovered['state']=='closed':
                            raw_code=process.wait(timeout=3)
                            path=output/'process-command-exit-v2.json'
                            q.once(path,dict(**identity,exit_code=raw_code,timed_out=timed_out,
                                normal_exit_receipt=False,finished_at=_now()))
                            result['command_exit']=q.ref(path)
                    except BaseException:result['cleanup_evidence_incomplete']=True
            raise


def _finish(context,directory,identity,execution_state,process_exit,stage,closed_stage):
    q=context.queue
    terminal=dict(schema='buildbench-old-route-case-terminal-v1',**identity,
        execution_state=execution_state,process_exit=process_exit,stage=stage,closed_stage=closed_stage)
    path=directory/'old-route-terminal.json';q.once(path,terminal);reference=q.ref(path)
    with _lease(context.authority_factory,drain=True) as authority:receipt=authority.finish_claim(identity['claim_ref'],reference)
    return dict(native_terminal=receipt,terminal=reference)


def execute(context,case_id):
    """Run exactly one new R1 and return facts with hash-bound local evidence.

    ``case_root`` and ``storage_root`` are group parent directories. A repeated
    invocation returns its already sealed result; an incomplete Agent intent is
    unknown and is never replayed. There is no model/Agent retry path here.
    """
    _need(isinstance(case_id,str) and case_id and Path(case_id).name==case_id and case_id not in ('.','..'),
        'old_route_case_id_unsafe')
    q=context.queue;directory=Path(getattr(context,'recovery_directories',{}).get(case_id,Path(context.case_root)/case_id))
    recovery_identity={}
    if case_id in getattr(context,'recovery_directories',{}):
        reference=context.recovery_proofs[case_id]
        _need(q.ref(Path(reference['path']))==reference,'old_route_recovery_proof_changed')
        proof=q.read(Path(reference['path']));available=context.recovery_remaining_seconds[case_id]
        _need(proof['case_id']==case_id and directory==Path(context.case_root)/case_id/'zero-dispatch-recovery'/proof['recovery_id']
            and Path(proof['recovery_directory'])==directory and abs(proof['remaining_seconds']-available)<.000001
            and 2<available<=1200 and abs(available+proof['agent_seconds_used']-1200)<.000001,
            'old_route_recovery_directory_or_remaining_time_changed')
        recovery_identity=dict(recovery_proof=reference,agent_seconds_available=available,
            prior_agent_seconds_used=proof['agent_seconds_used'],authorized_remaining_seconds=available,
            effective_deadline_seconds=available-2)
        if proof.get('schema')=='buildbench-old-route-prepared-input-case-recovery-v1':
            helper=getattr(context,'input_recovery_module',None)
            _need(helper is not None,'old_route_input_recovery_helper_required')
            helper.destination_state(directory,dict(proof,_reference=reference),context.group_ref,for_execute=True)
    directory.mkdir(parents=True,exist_ok=True)
    _need(directory.resolve()==directory.absolute() and not directory.is_symlink(),'old_route_case_path_unsafe')
    identity=dict(case_id=case_id,group_ref=context.group_ref,freeze_sha256=context.freeze_sha256,
        config_sha256=q.digest(context.config),executor_source=q.ref(Path(__file__).resolve()),**recovery_identity)
    result_path=directory/'old-route-execution.json'
    with (directory/'worker.lock').open('a+b') as lock:
        fcntl.flock(lock.fileno(),fcntl.LOCK_EX)
        if result_path.exists():
            saved=q.read(result_path)
            _need(all(saved.get(k)==v for k,v in identity.items()),'old_route_existing_execution_changed')
            return saved
        result=dict(schema='buildbench-old-route-execution-v1',**identity,kind='unknown',actual_Agent_executed=False)
        phase='prepare';preparation=None;claim_ref=None;gateway=None;exited=None
        try:
            if (directory/'workspace/output/process-intent.json').exists():
                result['actual_Agent_executed']=True if (directory/'workspace/output/process-start-v2.json').exists() else None
                raise ValueError('old_route_incomplete_Agent_intent_no_replay')
            preparation=context.worker_module.prepare(context.config,case_id,directory,freeze_sha256=context.freeze_sha256)
            request=preparation['request'];identity.update(task_id=request['task_id'],request_sha256=q.digest(request))
            result.update(task_id=request['task_id'],request_sha256=q.digest(request),preparation=preparation['record'])
            start_wall=time.time();start_mono=time.monotonic();total_seconds=recovery_identity.get('effective_deadline_seconds',TOTAL_SECONDS)
            def remaining():return total_seconds-max(time.time()-start_wall,time.monotonic()-start_mono)
            phase='claim'
            with _lease(context.authority_factory) as authority:
                claim_ref=authority.claim(request,q.process_identity(),context.scheduler_identity)
            identity['claim_ref']=claim_ref
            result['claim_ref']=claim_ref
            phase='gateway'
            gateway=context.gateway_module.OldRouteGateway(group_ref=context.group_ref,claim_ref=claim_ref,
                stage_request=request,authority_factory=context.authority_factory,legacy_proxy=context.legacy_proxy,
                credential_provider=context.credential_provider,account_getter=context.account_getter,tariff=context.tariff,
                remaining_seconds=remaining,storage_root=Path(context.storage_root)/case_id,
                period_id=context.period_id,model=context.model,account_identity_sha256=context.account_identity_sha256,
                loopback=context.trial.TrialProxy._loopback,max_requests=2**63-1,max_tokens=2**63-1)
            projected=[None]
            def on_tick():
                failure=gateway.last_failure
                if failure and projected[0]!=q.digest(failure):
                    marker=_project_failure(context,failure,identity)
                    if marker is not None:result['stop_new_claims']=marker
                    projected[0]=q.digest(failure)
            phase='Agent'
            with gateway.session() as session:exited=_run(context,preparation,session,remaining,identity,result,on_tick)
            on_tick()
            result.update(process_exit=q.ref(Path(preparation['workspace'])/'output/process-exit.json'),
                stage=gateway.stage_reference,closed_stage=gateway.closed_reference,gateway_failure=gateway.last_failure)
            _need(gateway.closed_reference is not None,'old_route_gateway_close_not_proved')
            phase='archive'
            archived=context.worker_module.archive(context.config,preparation,process_exit=exited)
            result['source']=archived
            status=archived['delivery_status']
            result['kind']=('timeout' if exited['timed_out'] else 'agenterror' if exited['exit_code']!=0 else
                {'candidate_saved':'modified','unchanged':'nochange','agent_error':'agenterror','timeout':'timeout'}[status])
            if gateway.last_failure and gateway.last_failure.get('billing')=='undetermined':result['kind']='unknown'
            phase='finish'
            result.update(_finish(context,directory,identity,'exited',result['process_exit'],result['stage'],result['closed_stage']))
        except BaseException as exc:
            # A process-intent or a terminal/settlement ambiguity must retain the
            # claim and all holds; there is no guessed financial completion.
            intent=(directory/'workspace/output/process-intent.json').exists()
            result['kind']='unknown' if intent else 'inputblocked'
            result['failed_phase']=phase
            code=getattr(exc,'code',None)
            if code in getattr(context,'shared_stop_codes',set()):
                try:
                    failure=dict(phase=phase,exception=dict(type=type(exc).__name__,code=code))
                    marker=_project_failure(context,failure,identity)
                    if marker is not None:result['stop_new_claims']=marker
                except BaseException:result.update(kind='unknown',stop_projection_failed=True)
            if gateway is not None:
                result.update(stage=gateway.stage_reference,closed_stage=gateway.closed_reference,
                    gateway_failure=gateway.last_failure)
                try:
                    marker=_project_failure(context,gateway.last_failure,identity)
                    if marker is not None:result['stop_new_claims']=marker
                except BaseException:result.update(kind='unknown',stop_projection_failed=True)
            try:result['error']=_error(q,directory,exc,identity,phase)
            except BaseException:result.update(kind='unknown',error_record_failed=True)
            if claim_ref is not None and (not intent or (phase=='archive' and exited is not None
                    and gateway is not None and gateway.closed_reference is not None)):
                try:
                    state='exited' if exited is not None else 'not_started'
                    exit_ref=q.ref(Path(preparation['workspace'])/'output/process-exit.json') if exited is not None else None
                    result.update(_finish(context,directory,identity,state,exit_ref,
                        None if gateway is None else gateway.stage_reference,
                        None if gateway is None else gateway.closed_reference))
                    if exited is not None:
                        result['process_exit']=exit_ref
                        if exited['timed_out']:result['kind']='timeout'
                        elif exited['exit_code']!=0:result['kind']='agenterror'
                except BaseException as finish_error:
                    result['kind']='unknown'
                    try:result['terminal_error']=_error(q,directory,finish_error,identity,'finish_not_started')
                    except BaseException:result['error_record_failed']=True
        failure=result.get('gateway_failure') or {};error=failure.get('exception') or {}
        code=(error.get('metadata') or {}).get('code') or error.get('code')
        evidence=failure.get('diagnostic_ref')
        if code is None and result.get('error'):
            saved=q.read(result['error']['path']);code=saved.get('code');evidence=result['error']
        reasons=dict(old_route_native_lease_wait_exhausted='original Native lease entry exceeded its existing bounded wait',
            old_route_cash_wait_exhausted='unfunded callback exhausted its bounded cash-reservation wait',
            old_route_insufficient_cash='original conservative cash admission gate refused this request')
        if code in reasons:
            result['runner_diagnostic']=dict(schema='buildbench-runner-diagnostic-v1',category='runner_blocked',
                failed_phase=result.get('failed_phase',failure.get('phase')),evidence=evidence,
                reason=reasons[code],
                trustworthy_source_feedback=False,action='preserve_and_reconcile_before_any_resume',
                uncertainties=['lock wait alone does not establish deadlock, source failure or cash shortage'])
        result['status']=result['kind'];result['finished_at']=_now()
        q.once(result_path,result)
        return result
