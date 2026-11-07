"""Hash-sealed bootstrap and cleanup for one existing fixed200 R1 task.

Importing this module loads no model, credentials, native authority or Runner.
"""
import copy
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
from types import ModuleType


def _need(value,code):
    if not value:raise ValueError(code)


def _plain(path):
    path=Path(path)
    _need(path.is_absolute() and '..' not in path.parts,'worker_absolute_plain_path_required')
    for parent in (path,*path.parents):
        if parent.exists() or parent.is_symlink():
            info=parent.lstat()
            _need(not stat.S_ISLNK(info.st_mode) and not getattr(info,'st_file_attributes',0)&0x400,
                  'worker_link_or_reparse_refused')
    return path


def _checked(reference,roots=None):
    path=_plain(reference['path'])
    if roots is not None:
        _need(any(path.is_relative_to(_plain(root)) for root in roots),'worker_reference_outside_control_roots')
    _need(type(reference['bytes']) is int and 0<reference['bytes']<=8*1024*1024
          and stat.S_ISREG(path.stat().st_mode),'worker_bounded_regular_metadata_required')
    raw=path.read_bytes()
    _need(len(raw)==reference['bytes'] and hashlib.sha256(raw).hexdigest()==reference['sha256'],
          'worker_reference_hash_changed')
    return raw


def _bootstrap(job):
    reference=job['options']['runtime_review']
    review=json.loads(_checked(reference,job['allowed_roots']))
    _need(review.get('schema')=='buildbench-runner200-isolation-runtime-source-v2','worker_sealed_review_required')
    source=review['operator'];raw=_checked(source,job['allowed_roots'])
    module=ModuleType('_verified_parallel_worker_operator_'+source['sha256']);module.__file__=source['path']
    exec(compile(raw,source['path'],'exec',dont_inherit=True),module.__dict__)
    _,c,b,rounds,_,_=module.load_bound_runner(Path(reference['path']),reference['sha256'])
    return c,b,rounds


def _execution_diagnosis(request,task,result,authority,c,b):
    """Independent facts and diagnosis; leave the producer's raw result intact."""
    account=copy.deepcopy(getattr(authority,'last_account_admission',None))
    send=copy.deepcopy(getattr(authority,'last_send_failure',None))
    if not (isinstance(send,dict) and send.get('schema')=='buildbench-runner-send-failure-v1'
            and send.get('status')=='failed'):send=None
    actual=False if result.get('actual_Agent_executed') is False else None
    evidence=[];uncertainties=[];identity_error=False
    folder=Path(task)/'workspace/output'
    intent=folder/'process-intent.json';start=folder/'process-start-v2.json';exited=folder/'process-exit.json'
    identity=dict(task_id=request['task_id'],request_sha256=c.digest(request))
    try:
        if intent.exists():
            entered=c.read(c.plain(intent));evidence.append(b.ref(intent))
            if entered!=identity:
                identity_error=True;uncertainties.append('process_evidence_identity_mismatch');actual=None
            elif start.is_file() and exited.is_file():
                started=c.read(c.plain(start));ended=c.read(c.plain(exited))
                evidence.extend((b.ref(start),b.ref(exited)))
                valid=(started.get('schema')=='buildbench-hosted-process-start-v2'
                    and all(started.get(key)==value and ended.get(key)==value for key,value in identity.items())
                    and type(started.get('pid')) is int and started['pid']>0
                    and type(started.get('proc_start_ticks')) is int and started['proc_start_ticks']>0
                    and bool(started.get('boot_id')) and type(ended.get('exit_code')) is int
                    and type(ended.get('timed_out')) is bool)
                if not valid:
                    identity_error=True;uncertainties.append('process_evidence_identity_mismatch');actual=None
                elif result.get('actual_Agent_executed') is False:
                    identity_error=True;uncertainties.append('raw_execution_flag_conflicts_with_process_evidence');actual=None
                else:actual=True
        if actual is None:uncertainties.append('Agent_execution_not_independently_verified')
    except (OSError,ValueError,KeyError,TypeError):
        actual=None;uncertainties.append('process_evidence_unreadable')
    category=('runner_blocked' if identity_error or account is not None or send is not None else
              'undetermined' if result.get('state')=='unknown' else 'execution_recorded')
    return dict(actual_Agent_executed=actual,category=category,process_evidence=evidence,
        uncertainties=uncertainties,gateway_account_admission=account,gateway_send_failure=send,
        trusted_source_feedback=False,repair_success=None,build_result='not_run',
        suggested_action='preserve_pending_request_and_reconcile_no_replay' if category in ('runner_blocked','undetermined')
            else 'preserve_original_execution_result')


def run_worker(job):
    _need(os.name=='posix' and os.uname().sysname=='Linux' and job.get('simulation') is False,
          'production_worker_requires_explicit_Linux_production_job')
    c,b,rounds=_bootstrap(job)
    batch=rounds.RoundBatch(c.plain(Path(job['batch_root'])))
    request=copy.deepcopy(job['request']);row=batch.case(request['case_id'])
    _need(not batch.freeze['simulation'] and len(row['rounds'])==1
          and row['rounds'][0]['agent_request']==request and request['round']==1,
          'worker_original_R1_binding_changed')
    task=c.plain(Path(job['task_directory']))
    _need(task==batch.task_directory(request),'worker_task_directory_changed')
    c.check_ref(job['options']['authorization'],batch.config['allowed_roots'])
    authorization=json.loads(_checked(job['options']['authorization'],batch.config['allowed_roots']))
    _need('parallel_admission' in authorization and 'parallel_claim' not in authorization
          and 'parallel_scheduler' not in authorization and 'parallel_probe_only' not in authorization,
          'worker_base_authorization_must_not_contain_other_execution_binding')
    authorization={**authorization,'parallel_claim':copy.deepcopy(job['claim_ref']),
                   'parallel_scheduler':copy.deepcopy(job['scheduler'])}
    runtime=rounds.load_runtime(batch.config,authorization)
    driver=runtime.backend.backend.validate_binding('agent')
    from tools.evident_eval.parallel_hosted_executor import ParallelHostedExecutor
    driver.executor=ParallelHostedExecutor(batch.config,driver.executor.authority,simulation=False)
    result=runtime.perform_agent(request,task)
    facts=_execution_diagnosis(request,task,result,driver.executor.authority,c,b)
    diagnosis=dict(schema='buildbench-runner-execution-diagnosis-v1',case_id=request['case_id'],
        task_id=request['task_id'],request_sha256=c.digest(request),freeze_sha256=batch.sha,
        runtime_review=job['options']['runtime_review'],claim=job['claim_ref'],
        raw_delivery_status=result.get('delivery_status'),raw_execution_state=result.get('state'),
        **facts,
        semantics='execution_and_diagnosis_only_no_score_or_automatic_Agent_replay')
    b.once(task/'runner-execution-diagnosis-v1.json',diagnosis)
    return result


def cleanup_case(job,worker_identity):
    """Only this request's recorded Agent group; unverified identities stay unknown."""
    from tools.evident_eval import case_catalog as c
    from tools.evident_eval.parallel_hosted_executor import cleanup_group
    request=job['request'];task=c.plain(Path(job['task_directory']))
    root=c.plain(Path(job['batch_root']))
    expected=root/'cases'/c.digest(request['case_id'])[:16]/'tasks'/request['task_id']
    _need(task==expected,'cleanup_task_directory_changed')
    claim=c.read(c.check_ref(job['claim_ref'],job['allowed_roots']))
    _need(claim.get('worker')==worker_identity and claim.get('task_id')==request['task_id']
          and claim.get('request_sha256')==c.digest(request),'cleanup_worker_claim_changed')
    source=task/'workspace/output/process-start-v2.json'
    if not source.is_file():return dict(state='unknown',reason='no_verified_Agent_process_group')
    record=c.read(c.plain(source))
    _need(record.get('schema')=='buildbench-hosted-process-start-v2'
          and record.get('task_id')==request['task_id'] and record.get('request_sha256')==c.digest(request)
          and record.get('agent_total_seconds')==1200,'cleanup_Agent_process_binding_changed')
    saved=task/'workspace/output/process-cleanup-v1.json'
    if saved.is_file():
        previous=c.read(c.plain(saved))
        if previous.get('state')=='closed' and previous.get('task_id')==request['task_id'] and previous.get('request_sha256')==c.digest(request):
            return dict(state='closed',reason='existing_verified_cleanup_receipt',signals=[])
    return cleanup_group(record)
