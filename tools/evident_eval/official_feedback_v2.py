"""Paired feedback-v2 host. The Agent owns the only repair-round loop."""
import hashlib,json,math,os,re,shutil,subprocess,sys,time
from pathlib import Path
from . import official,acceptance,evidence_tools
from .source import inventory,save
from .official_feedback import candidate_hash

PROTOCOL='agent-feedback-v2'
LIMITS={'preflight':120.,'query':5.,'review':15.,'cleanup':2.}

def environment_identity(profile):
    return hashlib.sha256(json.dumps({k:profile.get(k) for k in ('image','architecture','cpu_quota','cpuset_cpus')},sort_keys=True).encode()).hexdigest()


class Backend:
    def __init__(self,run,row,config,workspace,baseline,env,mark,phase_runner):
        self.run=Path(run);self.row=row;self.config=config;self.workspace=Path(workspace)
        self.baseline=baseline;self.env=env;self.mark=mark;self.phase_runner=phase_runner
        self.records=[];self.results={};self.requests={};self.build_rounds=set();self.builds=0;self.excluded=0.
        profile=row['profile']
        materials=profile.get('material_sha256',{})
        self.identity={'case_id':row['case_id'],'target_arch':row.get('target_architecture','unknown'),
            'series':row.get('target_release','unknown'),'dependency_lock_hash':materials.get('config/dependency-lock.json','unknown'),
            'validator_hash':profile.get('script_sha256','unknown'),
            'buildconfig_hash':hashlib.sha256(json.dumps(materials,sort_keys=True).encode()).hexdigest(),
            'environment_id':environment_identity(profile),
            'review_version':acceptance.POLICY_VERSION}
        self.cache={candidate_hash(self.workspace/'work/repo'):{**baseline,'candidate_hash':candidate_hash(self.workspace/'work/repo'),
                    'target_build_started':False,'reused':True,'reason':'original_failed_baseline'}}

    def finish_record(self,root,request,feedback):
        record={'round':request['round'],'validation_id':request['validation_id'],
                'candidate_hash':request['candidate_hash'],'workspace':str(root/'workspace'),
                'validation_root':str(root),'candidate':feedback}
        self.records.append(record);save(root/'validation-result.json',record)
        save(root.parents[1]/'round-result.json',record)
        self.results[request['validation_id']]=feedback
        return feedback

    def phase_environment(self):
        from .child_environment import child_environment
        env=child_environment(self.env)
        for key in ('EVIDENT_OFFICIAL_CPUS','EVIDENT_OFFICIAL_CPUSET_CPUS'):
            if key in self.env:env[key]=self.env[key]
        official.resource_arguments(env)
        return env

    def diagnostic_service(self):
        from .layered_diagnostics import LayeredDiagnostics
        capture=self.row['profile'].get('failure_capture')
        if not capture:return None
        if not hasattr(self,'_diagnostics'):
            from .trace_strategy import capture_policy,DEFAULT_MODE
            self._diagnostics=LayeredDiagnostics(self.workspace.parent/'diagnostics',capture['tools_root'],self.identity['environment_id'],
                diagnostic_image=capture.get('diagnostic_image'),docker_host=self.row['profile'].get('docker_host'),
                capture_policy=capture_policy(capture.get('trace_mode',DEFAULT_MODE)))
        for feedback in (self.baseline,*self.cache.values()):
            scene=feedback.get('failure_scene')
            if scene and Path(scene).is_file():self._diagnostics.register(scene)
        return self._diagnostics

    def inactive(self,request,deadline):
        channel=self.workspace/'output/feedback'
        if (channel/'abandoned'/(request['validation_id']+'.json')).exists():return 'request_abandoned'
        if getattr(self,'agent_process',None) is not None and self.agent_process.poll() is not None:return 'agent_exited'
        if (self.run/'STOP').exists():return 'user_stop'
        runtime=channel/'runtime.json'
        if runtime.is_file() and json.loads(runtime.read_text()).get('round')!=request['round']:return 'superseded_round'
        if candidate_hash(self.workspace/'work/repo')!=request['candidate_hash']:return 'superseded_candidate'
        if time.monotonic()>=deadline:return 'activity_budget_exhausted'
        return None

    def cancelled(self,request,reason):
        log=self.workspace/'output/feedback/cancelled'/(request['validation_id']+'.log')
        log.parent.mkdir(parents=True,exist_ok=True);log.write_text(reason+'\n')
        return {'status':'unverified','case_id':self.row['case_id'],'candidate_hash':request['candidate_hash'],
                'validation_id':request['validation_id'],'target_build_started':False,'reason':reason,
                'artifacts':[],'log_path':str(log),'patch_review':{'status':'not_run'},'effective_repair':'pending'}

    def handle(self,request):
        identifier=request.get('validation_id','')
        if not re.fullmatch('[a-f0-9]{32}',identifier):raise ValueError('invalid_validation_id')
        if request.get('protocol')!=PROTOCOL or request.get('case_id')!=self.row['case_id']:raise ValueError('invalid_request_identity')
        number=request.get('round')
        if type(number) is not int or not 1<=number<=self.config['repair_rounds']:raise ValueError('invalid_repair_round')
        candidate=request['candidate_hash']
        if candidate!=candidate_hash(self.workspace/'work/repo'):raise ValueError('stale_candidate')
        identity={k:request.get(k) for k in ('case_id','round','candidate_hash','operation','arguments')}
        if identifier in self.requests and self.requests[identifier]!=identity:raise ValueError('reused_request_identity')
        self.requests[identifier]=identity
        if identifier in self.results:return self.results[identifier]
        remaining=float(request.get('remaining_seconds',0))
        if not math.isfinite(remaining) or not 0<remaining<=self.config['agent_seconds']:raise ValueError('invalid_remaining_budget')
        absolute=request.get('activity_deadline',time.monotonic()+remaining)
        if not isinstance(absolute,(int,float)) or not math.isfinite(absolute):raise ValueError('invalid_activity_deadline')
        deadline=min(time.monotonic()+remaining,absolute)
        inactive=self.inactive(request,deadline)
        if inactive:return self.cancelled(request,inactive)
        operation=request.get('operation')
        if operation in ('diagnostic_capabilities','request_diagnostic'):
            service=self.diagnostic_service()
            if service is None:result={'status':'unavailable','reason':'host_diagnostics_not_configured','kinds':[],'steps':[],'real_diagnostic_runs':0}
            elif operation=='diagnostic_capabilities':result=service.capabilities()
            else:result=service.request({**request.get('arguments',{}),'diagnostic_request_id':identifier},max(0,deadline-time.monotonic()),cancel=lambda:bool(self.inactive(request,deadline)))
            self.results[identifier]=result
            return result
        if operation=='dependencies':
            return evidence_tools.query_packages(self.row['profile'].get('case_dir','/unavailable'),request['arguments'].get('query',''),
                    self.identity,candidate,min(LIMITS['query'],remaining),self.workspace.parent/'package-index.json')
        if operation=='diagnostics':
            previous=self.cache.get(candidate)
            if not previous or previous.get('candidate_hash')!=candidate:
                return {'status':'unknown','reason':'candidate_material_unavailable',
                        'requested_candidate_hash':candidate,'evidence_candidate_hash':None,'candidate_hash':candidate}
            path=previous.get('agent_log_path')
            if not path:return {'status':'unknown','reason':'bounded_log_view_unavailable','candidate_hash':candidate}
            return evidence_tools.existing_diagnostics(path,candidate,previous['candidate_hash'])
        if operation not in ('validate','review'):raise ValueError('invalid_feedback_operation')
        if candidate in self.cache and operation=='validate':
            previous=self.cache[candidate]
            identity={**self.identity,'candidate_hash':candidate}
            if previous.get('reason')=='original_failed_baseline' or acceptance.reusable(previous,identity):
                return {**previous,'target_build_started':False,'reused':True,'reused_validation_id':previous.get('validation_id')}
        root=self.workspace.parent/'rounds'/f'{number:03d}'/'requests'/identifier
        if root.exists():raise ValueError('preserve_existing_validation')
        root.mkdir(parents=True);snapshot=root/'workspace'
        for name in ('input','work','original-source'):shutil.copytree(self.workspace/name,snapshot/name,symlinks=True)
        if candidate_hash(snapshot/'work/repo')!=candidate:raise ValueError('snapshot_candidate_mismatch')
        if operation=='review':
            previous=self.cache.get(candidate)
            if not previous or previous['status']!='success':raise ValueError('review_requires_existing_success')
            feedback={**previous,'target_build_started':False,'validation_id':identifier,
                      'reused_validation_id':previous.get('validation_id')}
            feedback=self.post_review(feedback,previous.get('preflight_review',{'status':'pending'}),deadline)
            self.assess(feedback,root);self.cache[candidate]=feedback
            return self.finish_record(root,request,feedback)
        preflight=root/'preflight';base=[sys.executable,'-B','-m','tools.evident_eval.preflight_v2',
            '--workspace',str(snapshot),'--output',str(preflight),'--case-dir',self.row['profile'].get('case_dir','/unavailable')]
        if self.row.get('acceptance_manifest'):
            save(root/'acceptance-manifest.json',self.row['acceptance_manifest'])
            base+=['--acceptance-manifest',str(root/'acceptance-manifest.json')]
        self.mark({'phase':'candidate_preflight','repair_round':number})
        try:
            self.phase_runner(self.run,base,self.run/'implementation',self.phase_environment(),root/'preflight-console.log',preflight,
                              min(LIMITS['preflight'],max(.01,deadline-time.monotonic())))
            checked=json.loads((preflight/'preflight.json').read_text())
        except InterruptedError:raise
        except (OSError,ValueError,TimeoutError,subprocess.SubprocessError) as error:
            log=root/'preflight-error.log';log.write_text('Preflight infrastructure: '+type(error).__name__)
            checked={'status':'environment_error','log_path':str(log),'reason':type(error).__name__}
        feedback={**self.identity,'candidate_hash':candidate,'case_id':self.row['case_id'],
                  'validation_id':identifier,'status':checked['status'],'log_path':checked['log_path'],
                  'artifacts':[],'target_build_started':False,'patch_review':checked.get('patch_review',{'status':'not_run'}),
                  'effective_repair':'pending','evidence_complete':True}
        if checked['status']!='pass':
            feedback['status']='candidate_rejected' if checked['status']=='candidate_rejected' else 'environment_error'
            self.cache[candidate]=feedback
            return self.finish_record(root,request,feedback)
        inactive=self.inactive(request,deadline)
        if inactive:
            feedback.update(status='unverified',reason=inactive)
            return self.finish_record(root,request,feedback)
        if number in self.build_rounds or self.builds>=self.config['repair_rounds']:
            feedback.update(status='unverified',reason='build_attempt_limit')
            return self.finish_record(root,request,feedback)
        self.build_rounds.add(number)
        inactive=self.inactive(request,deadline)
        if inactive:return self.finish_record(root,request,{**feedback,'status':'unverified','reason':inactive})
        self.mark({'phase':'candidate_running','repair_round':number})
        output=root/'candidate'
        command=[sys.executable,'-B','-m','tools.evident_eval.official','--case-id',self.row['case_id'],
                 '--bundle',self.row['profile']['bundle_root'],'--validate','--workspace',str(snapshot),
                 '--prepared-export',checked['source_audit'],'--output',str(output)]
        if self.row['profile'].get('failure_capture'):
            capture={**self.row['profile']['failure_capture'],'environment':self.identity['environment_id']}
            save(root/'capture-config.json',capture);command+=['--capture-config',str(root/'capture-config.json')]
        build_limit=official.verify_profile(self.row['profile'])['build']['timeout_seconds']+240
        started=time.monotonic();event={k:request[k] for k in ('validation_id','case_id','round','candidate_hash')}
        event.update(clock='target-wait-v1',target_wait_seconds=0.)
        phase=self.workspace/'output/feedback/events'/(identifier+'.json');save(phase,event)
        command+=['--phase-file',str(phase),'--phase-identity',json.dumps({k:request[k] for k in ('validation_id','case_id','round','candidate_hash')}),
            '--activity-deadline',str(deadline),'--cancel-file',str(self.workspace/'output/feedback/abandoned'/(identifier+'.json'))]
        receiver=None;child=None;phase_environment=self.phase_environment()
        if self.row['profile'].get('failure_capture'):
            from .outcome_bridge import Receiver
            binding=official.capture_identity(capture,self.row['profile'],output,candidate,True);binding['round']=number
            receiver,child=Receiver.inherited(binding,phase,event,activity_deadline=deadline)
            phase_environment=receiver.environment(child,base=phase_environment)
        try:
            self.phase_runner(self.run,command,self.run/'implementation',phase_environment,root/'candidate-console.log',output,build_limit)
            from .bounded_persistence import read_json
            built=read_json(output/'feedback.json')
        except InterruptedError:raise
        except (OSError,ValueError,TimeoutError,subprocess.SubprocessError) as error:
            log=root/'build-error.log';log.write_text('Official build infrastructure: '+type(error).__name__)
            built={'status':'environment_error','log_path':str(log),'artifacts':[],'reason':type(error).__name__,'target_build_started':False,
                   'candidate_hash':candidate,'case_id':self.row['case_id']}
        finally:
            if child:child.close()
            if receiver:receiver.close()
            try:elapsed=float(json.loads(phase.read_text()).get('target_wait_seconds',0.))
            except (OSError,ValueError,TypeError):elapsed=0.
            if not math.isfinite(elapsed) or not 0<=elapsed<=build_limit:elapsed=0.
            self.excluded+=elapsed
            save(phase,{**event,'target_wait_seconds':elapsed,'ended':time.monotonic()})
        if receiver:
            # The file cannot manufacture a fact absent from the independently bound channel.
            built.update(target_outcome=receiver.fact,suite_outcome_received=receiver.fact is not None,
                suite_outcome_gaps=receiver.errors,target_wait_seconds=receiver.wait_seconds)
            if receiver.fact:built['target_build_started']=receiver.fact['launch_state']=='started'
            if built.get('official_classification_conflict') is True or built.get('official_receipt_gap')=='official_result_conflict':
                receiver.reject_official()
            trusted=receiver.official_result
            built['suite_official_result_received']=trusted is not None and not receiver.classification_conflict
            if built['suite_official_result_received']:
                status=official.result_status(trusted['result'],trusted['diagnostics'],self.row['profile'])
                built['official_classification']=trusted['result']['status']
                if status!='success':
                    built['status']=status
                    built['log_path']=str(output/'official-output/build.log')
                elif built.get('status')!='success':built['official_receipt_gap']='success_artifacts_unverified'
            else:
                built.update(status='environment_error',official_classification='unknown')
            if receiver.classification_conflict:
                built.update(official_classification_conflict=True,official_receipt_gap='official_result_conflict')
        target_started=built.get('target_build_started',True);self.builds+=int(target_started)
        feedback.update(built,target_build_started=target_started)
        if feedback.get('candidate_hash')!=candidate or candidate_hash(self.workspace/'work/repo')!=candidate:
            raise ValueError('official_feedback_identity_mismatch')
        from .log_view import sample
        view=feedback.get('agent_log_path')
        if not view:
            observation=sample(feedback['log_path'],root/'execution-view.log',seconds=min(5.,max(0.,deadline+elapsed-time.monotonic())))
            view=observation.get('view_path');feedback['log_observation']=observation
        if view:feedback['agent_log_path']=view
        build_log=Path(view).read_text(errors='replace') if view else ''
        feedback['execution_evidence']=acceptance.execution_evidence(build_log,checked.get('patch_review',{}).get('changes',{}),candidate,feedback['log_path'])
        feedback['preflight_review']=checked.get('patch_review',{'status':'pending'})
        # Preserve completed target facts before the bounded review/cleanup.
        save(root/'build-fact.json',{**feedback,'review_pending_action':True})
        feedback=self.post_review(feedback,feedback['preflight_review'],deadline+elapsed)
        self.assess(feedback,root)
        feedback['stable_source_failure']=False
        self.cache[candidate]=feedback
        return self.finish_record(root,request,feedback)

    def post_review(self,feedback,preflight,deadline):
        feedback={**feedback,'review_pending_action':False};candidate=feedback['candidate_hash']
        review={**preflight};findings=list(review.get('findings',[]));pending=list(review.get('pending',[]))
        end=min(deadline,time.monotonic()+LIMITS['review'])
        metadata=[]
        if feedback['status']=='success':
            expected={'aarch64':'arm64','x86_64':'amd64'}.get(self.identity['target_arch'],self.identity['target_arch'])
            for artifact in feedback.get('artifacts',[]):
                if time.monotonic()>=end:
                    feedback.update(review_pending_action=True);pending.append({'reason':'review_budget_exhausted'});break
                path=Path(artifact.get('path',''))
                if not path.is_file():pending.append({'reason':'artifact_metadata_unavailable'});continue
                try:
                    actual=hashlib.sha256(path.read_bytes()).hexdigest()
                    p=subprocess.run(['dpkg-deb','-f',str(path),'Architecture'],capture_output=True,text=True,
                                     check=True,timeout=max(.01,end-time.monotonic()))
                    arch=p.stdout.strip();metadata.append({'path':str(path),'architecture':arch,'sha256':actual})
                    if actual!=artifact['sha256'] or arch not in (expected,'all'):
                        findings.append({'reason':'artifact_identity_mismatch','path':str(path),'architecture':arch})
                except subprocess.TimeoutExpired:
                    pending.append({'reason':'review_budget_exhausted'});feedback['review_pending_action']=True;break
                except (OSError,ValueError,subprocess.SubprocessError):pending.append({'reason':'artifact_metadata_unavailable'})
        review.update(status='rejected' if findings else 'pending' if pending else 'pass',findings=findings,pending=pending)
        feedback.update(patch_review=review,artifact_metadata=metadata)
        return feedback

    def assess(self,feedback,root):
        candidate=feedback['candidate_hash'];output=root/'candidate'
        checks={'build':{'status':'pass' if feedback['status']=='success' else 'fail','candidate_hash':candidate,'evidence':feedback['log_path']},
                'artifacts':{'status':'pass' if feedback['status']=='success' and feedback.get('artifacts') else 'not_run','candidate_hash':candidate,'evidence':str(output/'feedback.json')},
                'patch_review':{'status':'pass' if feedback['patch_review']['status']=='pass' else 'rejected' if feedback['patch_review']['status']=='rejected' else 'not_run',
                                'candidate_hash':candidate,'evidence':str(root/'validation-result.json')}}
        if feedback['status'] in ('environment_error','timeout'):checks['build']['status']='unknown'
        acceptance_result=acceptance.evaluate(self.row.get('acceptance_manifest'),self.row['case_id'],candidate,
                    candidate_hash(self.workspace/'original-source'),self.baseline['status'],None,checks)
        feedback['acceptance']=acceptance_result;feedback['effective_repair']=acceptance_result['assessment']


def run_episode(run,row,config,baseline,env,mark,phase_runner):
    from .official_suite import cancel_process_tree
    run=Path(run);episode=Path(row['workspace']).parent/'native-agent'
    if episode.exists():raise ValueError('preserve_existing_agent_episode')
    workspace=episode/'workspace'
    for name in ('input','work','original-source'):shutil.copytree(Path(row['workspace'])/name,workspace/name,symlinks=True)
    channel=workspace/'output/feedback';channel.mkdir(parents=True)
    build_timeout=official.verify_profile(row['profile'])['build']['timeout_seconds']+240
    save(channel/'config.json',{'protocol':PROTOCOL,'case_id':row['case_id'],'repair_rounds':config['repair_rounds'],
                              'agent_seconds':config['agent_seconds'],'build_timeout':build_timeout,'limits':LIMITS})
    from .log_view import sample
    initial_log=channel/'initial-build.log'
    initial_observation=sample(baseline['log_path'],initial_log,seconds=5.)
    if initial_observation.get('status')!='complete':initial_log.write_text('Derived log view unavailable; original official log preserved.\n')
    save(channel/'initial.json',{**baseline,'case_id':row['case_id'],'candidate_hash':candidate_hash(workspace/'work/repo'),'log_path':str(initial_log)})
    backend=Backend(run,row,config,workspace,baseline,env,mark,phase_runner)
    worker_env={**env,'BB_WORKSPACE':str(workspace)}
    for name in ('DOCKER_HOST','DOCKER_CONTEXT','EVIDENT_LOCAL_REPAIR_CONTEXT'):worker_env.pop(name,None)
    command=[sys.executable,'-B','-m','src.local_eval']
    if config.get('cpuset_cpus'):command=['taskset','--cpu-list',config['cpuset_cpus'],*command]
    observed=0;seen=set();started=time.monotonic();deadline=started+config['agent_seconds']*(1190/1200);hard=False
    with (episode/'agent-console.log').open('wb') as log:
        process=subprocess.Popen(command,cwd=run/'agent',env=worker_env,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
        backend.agent_process=process
        save(episode/'started.json',{'pid':process.pid,'command':command,'repair_protocol':PROTOCOL})
        try:
            while process.poll() is None:
                if (run/'STOP').exists():raise InterruptedError('user_stop')
                path=channel/'runtime.json'
                if path.is_file():
                    state=json.loads(path.read_text());n=state['round']
                    if n!=observed:
                        if n<=observed or n>config['repair_rounds']:raise ValueError('invalid_agent_round_transition')
                        last_started=started
                        for transition in range(1,n+1):
                            marker=json.loads((channel/'runtime-rounds'/f'{transition:03d}.json').read_text())
                            if marker['round']!=transition or not last_started<=marker['started']<=time.monotonic():
                                raise ValueError('invalid_agent_round_clock')
                            last_started=marker['started']
                            if transition>observed:mark({'phase':'agent_running','repair_round':transition})
                        observed=n
                    deadline=state['started']+config['agent_seconds']*(1190/1200)+state['paused']
                closing=bool(backend.records and backend.records[-1]['candidate'].get('review_pending_action'))
                if time.monotonic()>deadline+(LIMITS['cleanup'] if closing else 0):
                    hard=True;cancel_process_tree(process)
                    save(workspace/'output/runtime-error.json',{'reason':'round_hard_time_limit','round':observed or 1,'exit_code':124});break
                for request in sorted((channel/'requests').glob('*.json')):
                    if request.name in seen:continue
                    if request.is_symlink():raise ValueError('request_symlink')
                    data=json.loads(request.read_text());seen.add(request.name)
                    if data['round']!=observed:raise ValueError('invalid_request_round')
                    before=backend.excluded;result=backend.handle(data);deadline+=backend.excluded-before
                    if data['operation'] in ('validate','review','request_diagnostic') and result.get('log_path'):
                        from .log_view import sample
                        dest=channel/'responses'/(data['validation_id']+'-build.log')
                        log_path=Path(result.get('agent_log_path') or result['log_path'])
                        dest.parent.mkdir(parents=True,exist_ok=True)
                        observation=sample(log_path,dest,seconds=min(5.,max(0.,deadline-time.monotonic())))
                        if observation.get('status')!='complete':dest.write_text('Derived log view unavailable; original official log preserved.\n')
                        result={**result,'log_path':str(dest)}
                    save(channel/'responses'/request.name,{**data,'result':result})
                    mark({'phase':'agent_running','repair_round':observed})
                time.sleep(.025)
        finally:
            if process.poll() is None:cancel_process_tree(process)
    result={'workspace':str(workspace),'rounds':backend.records,'actual_build_attempts':backend.builds,
            'agent_processes_started':1,'status':'agent_failed','stop_reason':'round_hard_time_limit' if hard else 'agent_result_missing'}
    path=workspace/'output/case-result.json'
    if path.is_file() and not hard:
        agent=json.loads(path.read_text());result['agent']=agent;result['stop_reason']=agent['stop_reason']
        if agent['candidate_hash']!=candidate_hash(workspace/'work/repo'):raise ValueError('final_candidate_mismatch')
        bound=next((r['candidate'] for r in reversed(backend.records) if r['candidate_hash']==agent['candidate_hash']),None)
        if bound:result['candidate']=bound
        if process.returncode==0:
            if agent['build_status']=='success':result['status']='target_build_review_rejected' if agent['patch_review']['status']=='rejected' else 'target_build_verified_pending_review'
            elif agent['model_status']=='environment_error':result['status']='environment_blocked'
            elif agent['stop_reason']=='no_new_candidate':result['status']='no_candidate_change'
            else:result['status']='candidate_not_verified'
    if hard:(workspace/'output/agent-result.json').unlink(missing_ok=True)
    save(episode/'result.json',result);return result
