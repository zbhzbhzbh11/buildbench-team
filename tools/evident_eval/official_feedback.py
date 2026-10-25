"""官方验证适配器及Agent进程监督；修复轮次由原AutoRepairClient控制。"""
import hashlib,json,os
from pathlib import Path
import shutil,subprocess,sys,time
from . import official
from .source import inventory,save


def candidate_hash(repo):return hashlib.sha256(json.dumps(inventory(repo),sort_keys=True).encode()).hexdigest()


class OfficialFeedbackBackend:
    def __init__(self,run,row,config,workspace,env,mark,phase_runner):
        self.run=Path(run);self.row=row;self.config=config;self.workspace=Path(workspace)
        self.env=env;self.mark=mark;self.phase_runner=phase_runner;self.records=[]
        self.seen={candidate_hash(self.workspace/'work/repo')}

    def __call__(self,candidate):
        number=len(self.records)+1
        if number>self.config['repair_rounds']:raise ValueError('official_feedback_limit')
        if candidate!=candidate_hash(self.workspace/'work/repo') or candidate in self.seen:raise ValueError('stale_or_repeated_candidate')
        self.seen.add(candidate)
        root=self.workspace.parent/'rounds'/f'{number:03d}'
        if root.exists():raise ValueError('preserve_existing_validation')
        root.mkdir(parents=True)
        snapshot=root/'workspace'
        for name in ('input','work','original-source'):shutil.copytree(self.workspace/name,snapshot/name,symlinks=True)
        if candidate_hash(snapshot/'work/repo')!=candidate:raise ValueError('snapshot_candidate_mismatch')
        self.mark({'phase':'candidate_running','repair_round':number})
        output=root/'candidate';log=root/'candidate-console.log'
        limit=official.verify_profile(self.row['profile'])['build']['timeout_seconds']+240
        command=[sys.executable,'-B','-m','tools.evident_eval.official','--case-id',self.row['case_id'],
                 '--bundle',self.row['profile']['bundle_root'],'--validate','--workspace',str(snapshot),'--output',str(output)]
        try:
            self.phase_runner(self.run,command,self.run/'implementation',self.env,log,output,limit)
            feedback=json.loads((output/'feedback.json').read_text())
        except InterruptedError:raise
        except (OSError,ValueError,TimeoutError,subprocess.SubprocessError) as error:
            failure=root/'validation-error.log';failure.write_text('Official validation infrastructure error: '+type(error).__name__+'\n')
            feedback={'case_id':self.row['case_id'],'candidate_hash':candidate,'status':'environment_error',
                      'artifacts':[],'log_path':str(failure),'reason':type(error).__name__}
        if feedback.get('case_id')!=self.row['case_id'] or feedback.get('candidate_hash')!=candidate:raise ValueError('official_feedback_identity_mismatch')
        if candidate_hash(self.workspace/'work/repo')!=candidate:raise ValueError('candidate_changed_during_verification')
        if feedback.get('status') not in ('success','build_failed','candidate_rejected','timeout','environment_error'):raise ValueError('invalid_official_feedback')
        if feedback['status']=='success' and not feedback.get('artifacts'):raise ValueError('success_requires_artifacts')
        record={'round':number,'candidate_hash':candidate,'workspace':str(snapshot),'candidate':feedback}
        self.records.append(record);save(root/'round-result.json',record)
        return feedback


def run_feedback_episode(run,row,config,baseline,env,mark,phase_runner):
    """Start ONE Agent; serve its verification requests without a repair loop."""
    from .official_suite import cancel_process_tree
    run=Path(run);original=Path(row['workspace']);episode=original.parent/'native-agent'
    if episode.exists():raise ValueError('preserve_existing_agent_episode')
    maximum=config['repair_rounds'];seconds=config['agent_seconds']
    if type(maximum) is not int or not 1<=maximum<=3:raise ValueError('invalid_repair_rounds')
    if not 0<float(seconds)<=1200:raise ValueError('invalid_agent_seconds')
    if (run/'STOP').exists():raise InterruptedError('user_stop')
    workspace=episode/'workspace'
    for name in ('input','work','original-source'):shutil.copytree(original/name,workspace/name,symlinks=True)
    channel=workspace/'output/feedback';channel.mkdir(parents=True)
    save(channel/'config.json',{'case_id':row['case_id'],'repair_rounds':maximum,'agent_seconds':seconds})
    initial_log=channel/'initial-build.log';shutil.copyfile(baseline['log_path'],initial_log)
    digest=candidate_hash(workspace/'work/repo')
    if baseline.get('candidate_hash') not in (None,digest) or baseline.get('status')!='build_failed':raise ValueError('invalid_initial_feedback')
    save(channel/'initial.json',{**baseline,'case_id':row['case_id'],'candidate_hash':digest,'log_path':str(initial_log)})
    backend=OfficialFeedbackBackend(run,row,config,workspace,env,mark,phase_runner)
    worker_env={**env,'BB_WORKSPACE':str(workspace)}
    for name in ('DOCKER_HOST','DOCKER_CONTEXT','EVIDENT_LOCAL_REPAIR_CONTEXT'):worker_env.pop(name,None)
    command=[sys.executable,'-B','-m','src.local_eval']
    if config.get('cpuset_cpus'):command=['taskset','--cpu-list',config['cpuset_cpus'],*command]
    mark({'phase':'agent_running','repair_round':1})
    started=time.monotonic();deadline=started+seconds*(1190/1200);observed_round=0;hard_stopped=False
    with (episode/'agent-console.log').open('wb') as log:
        process=subprocess.Popen(command,cwd=run/'agent',env=worker_env,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
        save(episode/'started.json',{'pid':process.pid,'command':command,'repair_protocol':'agent-feedback-v1'})
        try:
            while process.poll() is None:
                if (run/'STOP').exists():raise InterruptedError('user_stop')
                state_file=channel/'runtime.json'
                if state_file.is_file():
                    state=json.loads(state_file.read_text());number=state['round']
                    if number!=observed_round:
                        if number!=observed_round+1 or number>maximum or number>len(backend.records)+1:raise ValueError('invalid_agent_round_transition')
                        if not started<=state['started']<=time.monotonic():raise ValueError('invalid_agent_round_clock')
                        deadline=state['started']+seconds*(1190/1200) if number>1 else min(deadline,state['started']+seconds*(1190/1200))
                        observed_round=number;mark({'phase':'agent_running','repair_round':number})
                if time.monotonic()>deadline:
                    hard_stopped=True;cancel_process_tree(process)
                    save(workspace/'output/runtime-error.json',{'reason':'round_hard_time_limit','round':observed_round or 1,'exit_code':124})
                    (workspace/'output/agent-result.json').unlink(missing_ok=True);break
                request=channel/'requests'/f'{len(backend.records)+1:03d}.json'
                if request.is_file():
                    data=json.loads(request.read_text())
                    if data.get('case_id')!=row['case_id'] or data.get('round')!=observed_round:raise ValueError('invalid_validation_request')
                    wait_started=time.monotonic();feedback=backend(data['candidate_hash'])
                    deadline+=time.monotonic()-wait_started
                    response_log=channel/'responses'/f'{observed_round:03d}-build.log';response_log.parent.mkdir(exist_ok=True)
                    shutil.copyfile(feedback['log_path'],response_log)
                    save(channel/'responses'/f'{observed_round:03d}.json',{**feedback,'log_path':str(response_log)})
                    mark({'phase':'agent_running','repair_round':observed_round})
                time.sleep(.025)
        finally:
            if process.poll() is None:cancel_process_tree(process)
    result={'workspace':str(workspace),'rounds':backend.records,'agent_processes_started':1,
            'status':'agent_failed','stop_reason':'round_hard_time_limit' if hard_stopped else 'agent_result_missing'}
    path=workspace/'output/case-result.json'
    if path.is_file() and not hard_stopped:
        agent=json.loads(path.read_text());result['agent']=agent;result['stop_reason']=agent['stop_reason']
        current=candidate_hash(workspace/'work/repo')
        if agent['candidate_hash']!=current:raise ValueError('final_agent_candidate_mismatch')
        if backend.records:result['candidate']=backend.records[-1]['candidate']
        if process.returncode==0 and agent['build_status']=='success':
            if not backend.records or result['candidate']['status']!='success' or result['candidate']['candidate_hash']!=current:raise ValueError('missing_final_success_evidence')
            result.update(status='target_build_verified_pending_review',pending_checks=['functional','abi','source_regression','patch_review'])
        elif agent['model_status']=='environment_error':result['status']='environment_blocked'
        elif agent['stop_reason'] in ('no_new_candidate','repeated_candidate') or agent['stop_reason'].endswith('_no_candidate'):result['status']='no_candidate_change'
        elif process.returncode==0 and agent['model_status']=='round_limit':result['status']='candidate_not_verified'
    save(episode/'result.json',result);return result
