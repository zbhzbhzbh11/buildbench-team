"""Paired feedback-v2 host. The Agent owns the only repair-round loop."""
import hashlib,json,math,os,re,shutil,subprocess,sys,time
from pathlib import Path
from . import official,acceptance,evidence_tools
from .source import inventory,save
from .official_feedback import candidate_hash

PROTOCOL='agent-feedback-v2'


def host_capabilities(workspace,case_id,initial_tree):
    """Declare this backend's export path only for a pinned, prepared quilt tree."""
    from .source import inventory
    workspace=Path(workspace);repo=workspace/'work/repo'
    result={'schema_version':1,'provider':'official-feedback-v2','case_id':case_id,'source_root':'.',
            'source_format':'unknown','source_difference_export':{'status':'unknown'},
            'old_quilt_patch_body_edit':'protected','patch_metadata_edit':'allowed_with_body_unchanged',
            'manual_quilt_refresh':'unavailable','reason':'preparation_evidence_incomplete'}
    try:
        fmt=repo/'debian/source/format'
        if fmt.is_symlink():return result
        result['source_format']=fmt.read_text().strip()
        if result['source_format']!='3.0 (quilt)':return result
        if not initial_tree or inventory(repo)!=initial_tree or inventory(workspace/'original-source')!=initial_tree:return result
        materials=list((workspace/'input/source').glob('*orig*.tar.*'))
        if not materials or any(p.is_symlink() or not p.is_file() or p.stat().st_size==0 for p in materials):return result
        series=repo/'debian/patches/series'
        wanted=[line.split('#',1)[0].split()[0] for line in series.read_text().splitlines() if line.split('#',1)[0].strip()] if series.exists() else []
        if series.is_symlink():return result
        for name in wanted:
            rel=Path(name);patch=series.parent/rel
            if rel.is_absolute() or '..' in rel.parts or '\\' in name or patch.is_symlink() or not patch.is_file():return result
        if wanted:
            applied=repo/'.pc/applied-patches'
            if applied.is_symlink() or applied.read_text().splitlines()!=wanted:return result
        result['source_difference_export']={'status':'available','method':'dpkg-source --auto-commit',
                                            'scope':'export_copy','old_patch_repair':False}
        result['initial_tree_hash']=hashlib.sha256(json.dumps(initial_tree,sort_keys=True).encode()).hexdigest()
        result['reason']='pinned_prepared_quilt_with_original_materials'
    except (OSError,UnicodeError,ValueError):pass
    return result
LIMITS={'preflight':120.,'query':5.,'review':15.,'cleanup':2.}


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
            'environment_id':hashlib.sha256(json.dumps({k:profile.get(k) for k in ('image','architecture','cpu_quota','cpuset_cpus')},sort_keys=True).encode()).hexdigest(),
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
        if operation=='dependencies':
            return evidence_tools.query_packages(self.row['profile'].get('case_dir','/unavailable'),request['arguments'].get('query',''),
                    self.identity,candidate,min(LIMITS['query'],remaining),self.workspace.parent/'package-index.json')
        if operation=='diagnostics':
            previous=self.cache.get(candidate)
            if not previous or previous.get('candidate_hash')!=candidate:
                return {'status':'unknown','reason':'candidate_material_unavailable',
                        'requested_candidate_hash':candidate,'evidence_candidate_hash':None,'candidate_hash':candidate}
            return evidence_tools.existing_diagnostics(previous['log_path'],candidate,previous['candidate_hash'])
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
            self.phase_runner(self.run,base,self.run/'implementation',self.env,root/'preflight-console.log',preflight,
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
        build_limit=official.verify_profile(self.row['profile'])['build']['timeout_seconds']+240
        started=time.monotonic();event={k:request[k] for k in ('validation_id','case_id','round','candidate_hash')}
        event.update(started=started)
        phase=self.workspace/'output/feedback/events'/(identifier+'.json');save(phase,event)
        try:
            self.phase_runner(self.run,command,self.run/'implementation',self.env,root/'candidate-console.log',output,build_limit)
            built=json.loads((output/'feedback.json').read_text())
        except InterruptedError:raise
        except (OSError,ValueError,TimeoutError,subprocess.SubprocessError) as error:
            log=root/'build-error.log';log.write_text('Official build infrastructure: '+type(error).__name__)
            built={'status':'environment_error','log_path':str(log),'artifacts':[],'reason':type(error).__name__,'target_build_started':False,
                   'candidate_hash':candidate,'case_id':self.row['case_id']}
        finally:
            elapsed=time.monotonic()-started;self.excluded+=elapsed
            save(phase,{**event,'ended':time.monotonic()})
        target_started=built.get('target_build_started',True);self.builds+=int(target_started)
        feedback.update(built,target_build_started=target_started)
        if feedback.get('candidate_hash')!=candidate or candidate_hash(self.workspace/'work/repo')!=candidate:
            raise ValueError('official_feedback_identity_mismatch')
        build_log=Path(feedback['log_path']).read_text(errors='replace') if Path(feedback['log_path']).is_file() else ''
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


def episode_result(workspace,backend,exit_code,hard=False,interruption=None):
    """After process exit, preserve source facts independently of an Agent receipt."""
    workspace=Path(workspace)
    result={'workspace':str(workspace),'rounds':backend.records,'actual_build_attempts':backend.builds,
            'agent_processes_started':1,'status':'agent_failed','exit_code':exit_code,
            'stop_reason':(str(interruption) or type(interruption).__name__) if interruption is not None else 'round_hard_time_limit' if hard else 'agent_result_missing'}
    try:
        final=inventory(workspace/'work/repo');initial=inventory(workspace/'original-source')
        if not (workspace/'work/repo').is_dir() or not (workspace/'original-source').is_dir():raise ValueError('source_snapshot_missing')
        h=hashlib.sha256(json.dumps(final,sort_keys=True).encode()).hexdigest()
        ih=hashlib.sha256(json.dumps(initial,sort_keys=True).encode()).hexdigest()
        changed=sorted(name for name in set(final)|set(initial) if final.get(name)!=initial.get(name))
        result.update(candidate_hash=h,initial_hash=ih,candidate_status='modified' if changed else 'unchanged',changed_paths=changed)
        entries=[(r.get('round',0),i,r['candidate']) for i,r in enumerate(backend.records)]
        # A target build can complete before bounded post-review writes its
        # final record. Keep that fact, still explicitly pending review.
        known={r.get('validation_id') for r in backend.records if r.get('validation_id')};identity=getattr(backend,'identity',{})
        for fact in sorted((workspace.parent/'rounds').glob('*/requests/*/build-fact.json')):
            if fact.is_symlink():continue
            try:
                data=json.loads(fact.read_text());checksum=data.get('candidate_hash');identifier=data.get('validation_id') or fact.parent.name
                if (identity and all(data.get(k)==v for k,v in identity.items()) and
                    isinstance(checksum,str) and re.fullmatch('[a-f0-9]{64}',checksum) and identifier not in known):
                    entries.append((int(fact.parents[2].name),len(entries),data));known.add(identifier)
            except (OSError,ValueError,AttributeError):pass
        candidates=[data for _,_,data in sorted(entries,key=lambda entry:entry[:2])]
        bound=next((r for r in reversed(candidates) if r.get('candidate_hash')==h),None)
        result['last_validation']=candidates[-1] if candidates else None
        result['final_candidate']=bound or {'candidate_hash':h,'status':'unverified','target_build_started':False}
        if bound:result['candidate']=bound
        path=workspace/'output/case-result.json';agent=None
        if path.is_file() and not hard and interruption is None:
            try:
                agent=json.loads(path.read_text())
                if not isinstance(agent,dict) or agent.get('candidate_hash')!=h:
                    raise ValueError('final_candidate_mismatch')
                result['agent']=agent;result['stop_reason']=agent['stop_reason']
            except (OSError,ValueError,KeyError) as error:
                result['snapshot_error']='final_candidate_mismatch' if str(error)=='final_candidate_mismatch' else 'agent_result_invalid'
                result['stop_reason']=result['snapshot_error'];agent=None
        if agent is not None and exit_code==0 and not hard and interruption is None:
            if bound and bound.get('status')=='success':
                result['status']='target_build_review_rejected' if bound.get('patch_review',{}).get('status')=='rejected' else 'target_build_verified_pending_review'
            elif agent.get('model_status')=='environment_error':result['status']='environment_blocked'
            elif not changed and agent['stop_reason']=='no_new_candidate':result['status']='no_candidate_change'
            else:result['status']='candidate_not_verified'
        inflight=[]
        for request in (workspace/'output/feedback/requests').glob('*.json'):
            if request.is_symlink() or (workspace/'output/feedback/responses'/request.name).is_file():continue
            try:
                data=json.loads(request.read_text())
                if data.get('operation') in ('validate','review'):
                    inflight.append({k:data.get(k) for k in ('validation_id','candidate_hash','operation','round')})
            except (OSError,ValueError):pass
        result['validation_without_receipt']=inflight
    except (OSError,ValueError) as error:
        result.update(candidate_status='unknown',snapshot_error=str(error)[:160])
    return result


def run_episode(run,row,config,baseline,env,mark,phase_runner):
    from .official_suite import cancel_process_tree
    run=Path(run);episode=Path(row['workspace']).parent/'native-agent'
    if episode.exists():raise ValueError('preserve_existing_agent_episode')
    workspace=episode/'workspace'
    for name in ('input','work','original-source'):shutil.copytree(Path(row['workspace'])/name,workspace/name,symlinks=True)
    channel=workspace/'output/feedback';channel.mkdir(parents=True)
    build_timeout=official.verify_profile(row['profile'])['build']['timeout_seconds']+240
    save(channel/'config.json',{'protocol':PROTOCOL,'case_id':row['case_id'],'repair_rounds':config['repair_rounds'],
                              'agent_seconds':config['agent_seconds'],'build_timeout':build_timeout,'limits':LIMITS,
                              'host_capabilities':host_capabilities(workspace,row['case_id'],row.get('initial_tree'))})
    initial_log=channel/'initial-build.log';shutil.copyfile(baseline['log_path'],initial_log)
    save(channel/'initial.json',{**baseline,'case_id':row['case_id'],'candidate_hash':candidate_hash(workspace/'work/repo'),'log_path':str(initial_log)})
    backend=Backend(run,row,config,workspace,baseline,env,mark,phase_runner)
    worker_env={**env,'BB_WORKSPACE':str(workspace)}
    for name in ('DOCKER_HOST','DOCKER_CONTEXT','EVIDENT_LOCAL_REPAIR_CONTEXT'):worker_env.pop(name,None)
    command=[sys.executable,'-B','-m','src.local_eval']
    if config.get('cpuset_cpus'):command=['taskset','--cpu-list',config['cpuset_cpus'],*command]
    observed=0;seen=set();started=time.monotonic();deadline=started+config['agent_seconds']*(1190/1200);hard=False;interruption=None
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
                    if data['operation'] in ('validate','review'):
                        log_path=Path(result['log_path']);dest=channel/'responses'/(data['validation_id']+'-build.log')
                        dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(log_path,dest)
                        result={**result,'log_path':str(dest)}
                    save(channel/'responses'/request.name,{**data,'result':result})
                    mark({'phase':'agent_running','repair_round':observed})
                time.sleep(.025)
        except BaseException as error:
            interruption=error
        finally:
            if process.poll() is None:cancel_process_tree(process)
    result=episode_result(workspace,backend,process.returncode,hard,interruption)
    if hard:(workspace/'output/agent-result.json').unlink(missing_ok=True)
    save(episode/'result.json',result)
    if interruption is not None:raise interruption
    if result.get('snapshot_error'):raise ValueError(result['snapshot_error'])
    return result
