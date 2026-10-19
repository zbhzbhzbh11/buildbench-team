"""Process supervisor for the local013 timed experiment, not competition policy."""
import json
import os
import pathlib
import signal
import subprocess
import sys
import threading
import time
from .source import save
from .timed_budget import cancel_descendants


def clean_containers(workspace):
    """Only containers with an observed bind mount under this exact workspace."""
    workspace=pathlib.Path(workspace).resolve();removed=[]
    ids=subprocess.check_output(['docker','ps','-aq'],text=True,timeout=5).split()
    if not ids:return removed
    inspected=subprocess.run(['docker','inspect',*ids],capture_output=True,text=True,timeout=5)
    for row in json.loads(inspected.stdout or '[]'):
        mounts=[m.get('Source','') for m in row.get('Mounts',[]) if m.get('Type')=='bind']
        if not any(pathlib.Path(p).is_relative_to(workspace) for p in mounts):continue
        result=subprocess.run(['docker','rm','-f',row['Id']],capture_output=True,text=True,timeout=10)
        removed.append({'id':row['Id'],'name':row['Name'],'matching_mounts':mounts,'exit_code':result.returncode})
        if result.returncode:raise RuntimeError('owned_container_cleanup_failed')
    return removed


def supervise(command,workspace,*,total=1200,reserve=120,cleanup=None,input_data=None,env=None):
    workspace=pathlib.Path(workspace);workspace.mkdir(parents=True,exist_ok=True)
    cleanup=cleanup or (lambda:clean_containers(workspace))
    started=time.monotonic();command=[str(a).replace('{started}',str(started)) for a in command]
    record={'started_monotonic':started,'total_seconds':total,'reserve_seconds':reserve,'work_seconds':total-reserve,
            'scope':'independent Agent process launch through process exit; parent preparation and final acceptance separate'}
    save(workspace/'agent-process-start.json',record)
    cleanup_log=[];cancelled=[];watchdog=False;work_stopped=False;work_signal=False
    cleanup_error=None;primary_error=None;ended=None
    with (workspace/'agent-process.log').open('wb') as log:
        proc=subprocess.Popen(command,stdin=subprocess.PIPE if input_data is not None else subprocess.DEVNULL,
                              stdout=log,stderr=subprocess.STDOUT,start_new_session=True,env=env)
        watchdog_event=threading.Event()
        def kill_agent():
            cancelled.extend(cancel_descendants(proc.pid))
            if proc.poll() is None:
                try:os.killpg(proc.pid,signal.SIGKILL)
                except ProcessLookupError:pass
        def enforce_total():
            if proc.poll() is None:watchdog_event.set();kill_agent()
        watchdog_timer=threading.Timer(max(0,started+total-time.monotonic()),enforce_total)
        watchdog_timer.daemon=True;watchdog_timer.start()
        try:
            if input_data is not None:proc.stdin.write(input_data);proc.stdin.close()
            while proc.poll() is None:
                now=time.monotonic()
                if now>=started+total:watchdog=True;kill_agent();break
                marker=workspace/'agent-work-stopped.json'
                if not work_stopped and (now>=started+total-reserve or marker.exists()):
                    work_stopped=True;cancelled.extend(cancel_descendants(proc.pid))
                    if not marker.exists():
                        work_signal=True
                        try:os.kill(proc.pid,signal.SIGUSR1)
                        except ProcessLookupError:pass
                    cleanup_log+=cleanup()
                    save(workspace/'agent-work-cleaned.json',{'at_monotonic':time.monotonic(),'owned_containers':cleanup_log})
                time.sleep(min(.02,max(0,started+total-time.monotonic())))
        except BaseException as exc:
            primary_error=exc;kill_agent()
        finally:
            ended=time.monotonic()
            if proc.poll() is None:kill_agent()
            proc.wait(timeout=10);watchdog_timer.cancel();watchdog_timer.join()
            cancelled.extend(cancel_descendants(proc.pid))
    cleanup_started=time.monotonic()
    try:cleanup_log+=cleanup()
    except Exception as exc:cleanup_error=exc
    record.update(pid=proc.pid,exit_code=proc.returncode,agent_wall_seconds=ended-started,
                  watchdog_timeout=watchdog or watchdog_event.is_set() or ended>started+total,
                  work_stop_triggered=work_stopped,work_signal_sent=work_signal,
                  cancelled_processes=sorted(set(cancelled)),owned_container_cleanup=cleanup_log,
                  post_exit_cleanup_seconds=time.monotonic()-cleanup_started,exited_monotonic=ended,
                  cleanup_error=type(cleanup_error).__name__ if cleanup_error else None)
    save(workspace/'agent-process-receipt.json',record)
    if primary_error is not None:raise primary_error
    if cleanup_error is not None:raise cleanup_error
    return record



def run_cases(run,native,ids):
    from . import runner
    from .source import prepare_case,clean_replay
    from .validator import candidate_digest
    config=json.loads((run/'run-config.json').read_text());agent=runner.snapshot(run,native)
    entries=runner.run_inputs(config);cases={e['case']['case_id']:e for e in entries}
    runner.require_freeze(config,runner.package_path(run),list(cases),runner.git('rev-parse','HEAD'),json.loads((run/'freeze.json').read_text()))
    if config['agent_timing']!={'total_seconds':1200,'reserve_seconds':120,'adapter':'historical013-timed-v1'}:raise ValueError('timed_freeze_changed')
    if config['mode']!='development' or config['validation_mode']!='practical-v29':raise ValueError('timed_mode_invalid')
    sys.path.insert(0,str(agent));from src.budget import Ledger
    ledger=Ledger(runner.budget_ledger_path(run,config),100)
    path=run/'fixed24-results.json';rows=json.loads(path.read_text()) if path.exists() else []
    for cid in ids:
        if any(r['case_id']==cid for r in rows):continue
        if cid not in cases:raise ValueError('case_not_in_selection')
        ws=native/'fixed24'/cid
        if ws.exists():raise ValueError('partial_timed_episode_requires_audit:'+cid)
        prep=time.monotonic();prepare_case(cases[cid]['archive'],cases[cid]['case'],ws)
        builder=runner.validation_builder(ws,cases[cid]['case'],run,config,'development')
        before=ledger.summary();old_ids=[r['id'] for r in ledger.load()['records']]
        save(ws/'output/host-start.json',{'budget_before':before,'ledger_record_ids_before':old_ids,'code_commit':config['code_commit'],
            'host_preparation_seconds':time.monotonic()-prep,'original_failure_reproduction':'reused frozen evidence; no duplicate original build'})
        job={'workspace':str(ws),'agent_root':str(agent),'config':config,'case':cases[cid]['case'],'run':str(run),'total':1200,'reserve':120}
        save(ws/'timed-job.json',job)
        env={k:v for k,v in os.environ.items() if not k.startswith(('BB_MODEL_','BB_DEV_MODEL_','BB_FULLFILE_','DEEPSEEK_','LONGCAT_','EVIDENT_'))}
        env['PYTHONPATH']=str(runner.REPO)
        process=supervise([sys.executable,'-m','tools.evident_eval.timed_agent',str(ws/'timed-job.json'),'{started}'],ws,
                          input_data=runner.credentials(config).encode(),env=env)
        result_path=ws/'output/case-result.json'
        expired=process['watchdog_timeout'] or process['work_signal_sent']
        result=json.loads(result_path.read_text()) if result_path.exists() else {'case_id':cid,'model_status':'timed_out' if expired else 'environment_error','stop_reason':'watchdog' if process['watchdog_timeout'] else 'work_deadline' if expired else 'child_result_missing'}
        if process['watchdog_timeout']:result.update(model_status='timed_out',stop_reason='total_watchdog')
        result['agent_process']=process;result['agent_wall_seconds']=process['agent_wall_seconds']
        result['agent_result_before_final_acceptance']=dict(result)
        save(ws/'output/agent-terminal-result.json',result)
        # The Agent has exited, its descendants and owned containers are gone.
        # No model/key is passed to this independent final-source build.
        candidate=candidate_digest(ws/'work/repo');started=time.monotonic()
        builder.attempt=max([int(p.name.split('-')[1]) for p in (ws/'output').glob('delivery-*')]+[0])
        delivery=result.get('agent_delivery',{});exported=delivery if delivery.get('status')=='verified' else None
        save(ws/'output/independent-acceptance-start.json',{'started_monotonic':started,'agent_exited_monotonic':process['exited_monotonic'],'candidate_hash':candidate,'uses_agent_delivered_package':exported is not None})
        feedback=builder(candidate,exported_source=exported)
        if candidate_digest(ws/'work/repo')!=candidate:raise ValueError('candidate_changed_after_agent_exit')
        result.update(final_acceptance=feedback,episode_build_status=result.get('build_status'),build_status=feedback['status'],
            independent_final_acceptance_seconds=time.monotonic()-started,independent_acceptance_after_agent_exit=started>=process['exited_monotonic'])
        for field in ('source_export','build_receipt','quality','valid_repair','package_build_status','verified_evidence_files'):result[field]=feedback.get(field)
        result.update(candidate_hash=candidate,candidate_status='modified' if candidate!=candidate_digest(ws/'original-source') else 'unchanged',workspace=str(ws),
                      code_commit=config['code_commit'],direction=cases[cid]['case']['platform']['direction'],official_status='not_submitted',
                      clean_replay=clean_replay(ws,ws/'output/clean-replay'))
        if 'changed_paths' not in result:
            from .source import inventory
            before_tree=inventory(ws/'original-source');after_tree=inventory(ws/'work/repo')
            result['changed_paths']=sorted(p for p in before_tree.keys()|after_tree.keys() if before_tree.get(p)!=after_tree.get(p))
        result.setdefault('first_edit_seconds',None)
        result.setdefault('initial_hash',candidate_digest(ws/'original-source'))
        observations=ws/'output/transport-observations.jsonl'
        observed=[json.loads(line) for line in observations.read_text().splitlines()] if observations.exists() else []
        result['actual_transport_attempts']=len(observed)
        result['transport_error_count']=sum(r['outcome']!='response_received' for r in observed)
        result['transport_http_statuses']=[r.get('http_status') for r in observed if r.get('http_status') is not None]
        runner.record_source_export(result,ws,native,'fixed24',cid,allow_original_fallback=False)
        result['episode_model_completed']=result['model_status'] in ('completed','build_verified','build_failed')
        result['timed_repair_success']=bool(result['model_status']!='timed_out' and not process['watchdog_timeout'] and process['agent_wall_seconds']<=1200 and exported and result['candidate_status']=='modified' and result.get('package_build_status')=='succeeded' and result.get('quality',{}).get('status')!='rejected')
        result.update(runner.episode_usage(ledger.load()['records'],old_ids,cid))
        result['ledger_request_reservations']=result['http_calls']
        save(result_path,result);rows.append(result);save(path,rows);save(run/'ledger-summary.json',ledger.summary())
        pending=json.loads((run/'pending.json').read_text());pending[cid]={'status':'terminal','model_status':result['model_status']};save(run/'pending.json',pending)
        print('timed24',cid,result['model_status'],result.get('package_build_status'),result['timed_repair_success'],flush=True)
    return rows
