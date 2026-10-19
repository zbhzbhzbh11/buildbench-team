"""Operational adapter around the byte-identical historical013 repair controller.

Only local execution timing/cancellation/receipts change. No new repair policy.
"""
import time
import json
import os
import pathlib
import signal
import sys
import types
import hashlib
import urllib.error
from .source import save, export_worktree
from .timed_budget import Budget, WorkExpired, cancel_descendants


def execute(job,key,*,provider_factory=None,builder_factory=None,exporter=export_worktree,await_cleanup=True):
    workspace=pathlib.Path(job['workspace']);output=workspace/'output';cfg=job['config']
    budget=Budget(job['started_monotonic'],job['total'],job['reserve'],cancel=lambda:cancel_descendants(os.getpid()))
    signal.signal(signal.SIGUSR1,lambda signum,frame:(_ for _ in ()).throw(WorkExpired('work_deadline')))
    client=None;result=None;first_edit=None;tools=[];build_seconds=0;requests=0
    previous_provider_time=None;forced_finishes=[]
    try:
        with budget.guard():
            sys.path.insert(0,job['agent_root'])
            from src.case_adapter import CaseContext
            from src.controller import AutoRepairClient
            from src.file_tools import inventory,tree_hash
            from src.budget import Ledger
            from src.provider import Provider
            from src import provider as provider_module
            from .runner import provider_parameters,validation_builder
            from .delivery import BuildFeedback
            context=CaseContext.load(workspace,'development')
            ledger=Ledger(cfg['ledger_path'],100)
            builder=(builder_factory() if builder_factory else validation_builder(workspace,job['case'],pathlib.Path(job['run']),cfg,'development'))
            provider=(provider_factory(ledger) if provider_factory else Provider(key,ledger,output/'wire',
                retries=cfg['transport_retries'],max_output=cfg['max_output_tokens'],timeout=180,**provider_parameters(cfg)))
            key=''
            original_transport=provider.transport
            def transport(raw):
                provider.timeout=budget.remaining(180)
                row={'started_monotonic':time.monotonic(),'request_sha256':hashlib.sha256(raw).hexdigest(),
                     'request_bytes':len(raw),'endpoint':provider.endpoint,'model':provider.model,'timeout_seconds':provider.timeout}
                try:
                    with budget.guard(180):response=original_transport(raw)
                    row.update(outcome='response_received',response_model=response.get('model'),usage_present=isinstance(response.get('usage'),dict))
                    budget.remaining();return response
                except BaseException as exc:
                    row.update(outcome='interrupted' if isinstance(exc,WorkExpired) else 'error',error_type=type(exc).__name__,
                               http_status=exc.code if isinstance(exc,urllib.error.HTTPError) else None)
                    if isinstance(exc,urllib.error.HTTPError):row['retry_after']=str(exc.headers.get('Retry-After','') if exc.headers is not None else '')[:80]
                    raise
                finally:
                    row['ended_monotonic']=time.monotonic()
                    with (output/'transport-observations.jsonl').open('a') as stream:stream.write(json.dumps(row)+'\n')
            provider.transport=transport
            original_reserve=ledger.reserve
            def reserve(*args,**kwargs):budget.remaining();return original_reserve(*args,**kwargs)
            ledger.reserve=reserve
            original_request=provider.request
            def request(*args,**kwargs):
                nonlocal requests
                budget.remaining();requests+=1
                if kwargs.get('force')=='finish':
                    turns=[e for e in client.events if 'output' in e]
                    forced_finishes.append({'at_seconds':time.monotonic()-job['started_monotonic'],
                        'reason':'round_limit' if turns and turns[-1].get('turn')==29 else 'stagnation'})
                return budget.call(original_request,*args,**kwargs)
            provider.request=request
            # Isolate only this module's retry waits; do not patch global time.
            previous_provider_time=provider_module.time
            provider_module.time=types.SimpleNamespace(sleep=budget.sleep)
            client=AutoRepairClient(context,provider,max_rounds=30,max_builds=3,stagnation=7,feedback_backend=BuildFeedback(builder))
            if hasattr(builder,'initial_feedback'):client.state.update_feedback(builder.initial_feedback(client.initial_hash),client.initial_hash)
            original_verify=client.verify
            def verify():
                nonlocal build_seconds
                budget.remaining();started=time.monotonic()
                try:return budget.call(original_verify)
                finally:build_seconds+=time.monotonic()-started
            client.verify=verify
            original_dispatch=client.dispatch
            def dispatch(name,raw):
                nonlocal first_edit
                budget.remaining();started=time.monotonic();event={'tool':name,'started_seconds':started-job['started_monotonic']}
                try:
                    value=budget.call(original_dispatch,name,raw)
                    if name=='modify_file_tool' and isinstance(value,dict) and value.get('changed') and first_edit is None:first_edit=time.monotonic()-job['started_monotonic']
                    event['status']='returned';return value
                finally:
                    event['ended_seconds']=time.monotonic()-job['started_monotonic'];tools.append(event)
            client.dispatch=dispatch
            result=client.run()
    except WorkExpired as exc:
        result={'model_status':'timed_out','stop_reason':str(exc),'build_status':'unverified'}
    except Exception as exc:
        result={'model_status':'environment_error','stop_reason':type(exc).__name__,'build_status':'unverified'}
    finally:
        if previous_provider_time is not None:provider_module.time=previous_provider_time
        signal.signal(signal.SIGUSR1,signal.SIG_IGN)
    save(workspace/'agent-work-stopped.json',{'at_monotonic':time.monotonic(),'status':result['model_status']})
    try:
        with budget.guard(closing=True):
            if await_cleanup:
                while not (workspace/'agent-work-cleaned.json').exists():time.sleep(.01)
            from src.file_tools import inventory,tree_hash
            initial=client.initial if client is not None else inventory(workspace/'original-source')
            final=inventory(workspace/'work/repo');changed=sorted(n for n in set(initial)|set(final) if initial.get(n)!=final.get(n))
            result.update(case_id=job['case']['case_id'],mode='development',changed_paths=changed,
                initial_hash=client.initial_hash if client else tree_hash(workspace/'original-source'),
                candidate_hash=tree_hash(workspace/'work/repo'),candidate_status='modified' if changed else 'unchanged',
                build_attempts=client.builds if client else 0,first_edit_seconds=first_edit,model_rounds=requests,
                forced_finish_requests=forced_finishes,successful_response_rounds=sum('output' in e for e in client.events) if client else 0,
                synchronous_build_feedback_seconds=build_seconds,work_stopped_seconds=time.monotonic()-job['started_monotonic'])
            save(output/'trajectory.json',client.events if client else [])
            save(output/'evidence-state.json',client.state.current(result['candidate_hash']) if client else {})
            save(output/'agent-tools-timing.json',tools)
            save(output/'case-result.json',result)
            try:delivery=exporter(workspace,output/'agent-delivery')
            except Exception as exc:delivery={'status':'failed','reason':type(exc).__name__}
            result.update(agent_delivery=delivery,delivery_completed_seconds=time.monotonic()-job['started_monotonic'])
            save(output/'case-result.json',result)
    except WorkExpired:
        result.update(model_status='timed_out',stop_reason='total_deadline',agent_delivery={'status':'not_completed_by_deadline'})
        save(output/'case-result.json',result)
    return result


def main():
    job=json.loads(pathlib.Path(sys.argv[1]).read_text());job['started_monotonic']=float(sys.argv[2])
    for name in list(os.environ):
        if name.startswith(('BB_MODEL_','BB_DEV_MODEL_','BB_FULLFILE_','DEEPSEEK_','LONGCAT_','EVIDENT_')):os.environ.pop(name,None)
    key=sys.stdin.read().strip()
    execute(job,key)


if __name__=='__main__':main()
