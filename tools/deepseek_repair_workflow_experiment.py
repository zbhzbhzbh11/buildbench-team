"""Single fixed A/B experiment; formal agents never import this host module."""
import argparse,datetime,hashlib,json,pathlib,re,shutil,subprocess,sys,zipfile
from . import deepseek_context_experiment as helpers

ROOT=pathlib.Path('/mnt/d/竞赛/build-bench')
REPO=ROOT/'buildbench-team'
BASELINE='bc0d9a326ef73df7581ff671f811becded196d73'
CASE_ID=helpers.CASE_ID
HISTORY_RUN_ID='20261009T221525'
HISTORY_FILES=('model-ledger.json','build-meter.json','freeze.json','smoke.json',
    'compatibility-followup/freeze.json','compatibility-followup/smoke.json','compatibility-followup/A.json','compatibility-followup/B.json')
MODEL={'provider':'deepseek','model':'deepseek-flash','base_url':'https://api.deepseek.com',
       'protocol':'responses','mode':'native','parameters':{'reasoning':{'effort':'none'}},'stream':False}
BUDGET={'max_cny':3,'total_http':30,'smoke':6,'A':12,'B':12,'case_tokens':80000,'case_seconds':600,
        'max_output':4096,'max_builds':4,'build_seconds':1800,'build_concurrency':1}


def experiment_paths(root,home,run_id):
    if not re.fullmatch(r'\d{8}T\d{6}',run_id):
        raise ValueError('invalid_run_id')
    raw=root/'测试结果'/('deepseek-repair-workflow-'+run_id)
    return {'raw':raw,'native':home/('deepseek-repair-workflow-'+run_id),
            'ledger':raw/'model-ledger.json','meter':raw/'build-meter.json'}


def save_new(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('x',encoding='utf-8') as stream:
        json.dump(value,stream,ensure_ascii=False,indent=2,allow_nan=False)
        stream.write('\n')


def sha_file(path):
    if not path.is_file() or path.is_symlink():
        raise ValueError('evidence_not_regular_file')
    return hashlib.sha256(path.read_bytes()).hexdigest()


def history_association(root):
    return {'run_id':HISTORY_RUN_ID,'root':str(root),'scope':'New explicitly authorized 3CNY/30HTTP experiment; historical ledgers remain separate and immutable.',
            'files':{name:sha_file(root/name) for name in HISTORY_FILES}}


def check_history(association):
    if association['run_id']!=HISTORY_RUN_ID or any(sha_file(pathlib.Path(association['root'])/name)!=value
                                                  for name,value in association['files'].items()):
        raise ValueError('historical_evidence_changed')


def require_accounting(paths):
    for key,array in (('ledger','records'),('meter','attempts')):
        path=paths[key]
        if not path.is_file() or path.is_symlink() or not isinstance(json.loads(path.read_text()).get(array),list):
            raise ValueError('experiment_accounting_missing_or_invalid')


def assert_stage_order(dest,phase):
    if phase in ('A','B','validate'):
        smoke=dest/'smoke.json'
        if not smoke.is_file() or not json.loads(smoke.read_text()).get('interface_passed'):
            raise ValueError('typed_synthetic_smoke_did_not_pass')
    if phase in ('B','validate') and not (dest/'A.json').is_file():
        raise ValueError('A_must_complete_before_B')
    if phase=='validate' and not (dest/'B.json').is_file():
        raise ValueError('B_must_complete_before_validation')


def assert_conditions(freeze,current):
    keys=('baseline_commit','case_id','model','budget','rag','input_sha256','candidate_sha256',
          'environment_sha256','knowledge_sha256','agent_hashes')
    if freeze['baseline_commit']!=BASELINE or freeze['model']!=MODEL or freeze['budget']!=BUDGET or freeze['case_id']!=CASE_ID or any(freeze[k]!=current[k] for k in keys):
        raise ValueError('frozen_conditions_changed')


def workflow_metrics(report):
    workflow=report.get('workflow',{})
    rounds=[]
    by_attempt={row['attempt']:row for row in report.get('progress',[])}
    unsent=None
    for request in report.get('requests',[]):
        if not request.get('sent'):
            unsent=request
            continue
        row={'attempt':request['attempt'],'request':request,'progress':by_attempt.get(request['attempt'],{}),
             'workflow_phase':request.get('workflow_phase',request.get('phase'))}
        rounds.append(row)
    return {**{k:workflow.get(k) for k in ('first_effective_diagnosis','first_candidate_plan','first_apply_attempt','first_applied',
             'read_only_rounds','duplicate_reads','rehydration_reads','gaps','gap_observations','transitions','edit_failures')},
            'sent_rounds':rounds,'unsent_preflight':unsent,'legacy_A_workflow_metrics_available':bool(workflow)}


def repair_verified(replay,source,target,baseline):
    return bool(replay.get('modified_paths')) and source.get('status')=='repacked' and target.get('status')=='success' and bool(
        target.get('validation_environment_sha256')) and target['validation_environment_sha256']==baseline.get('validation_environment_sha256')


def validate_candidates(native,dest,freeze,meter,metadata):
    from .formal_case_validation import clean_replay,source_roundtrip,validate_target
    baseline=freeze['original_control']['result']
    for label in ('A','B'):
        work=native/'runs'/label
        record=json.loads((dest/(label+'.json')).read_text())
        output=native/'validation'/label
        replay={'modified_paths':[],'status':'not_run'}
        source={'status':'not_run_no_candidate'}
        target={'status':'no_candidate','verification_status':'unverified',
                'original_result_sha256':freeze['original_control']['result_sha256']}
        failure=None
        stage='replay'
        try:
            replay=clean_replay(native/'original/work/repo',work/'work/repo',output/'replay-audit')
            if replay['modified_paths']:
                stage='source_roundtrip'
                source=source_roundtrip(work,output/'source-audit',replay['modified_paths'])
                stage='target_build'
                target=validate_target(pathlib.Path(replay['replay'])/'input',metadata,output/'target',meter,
                    record['candidate']['candidate_sha256'],record['environment_sha256'],kind='candidate',environment=record['environment'])
        except (ValueError,OSError,subprocess.SubprocessError) as exc:
            # Expected negative validation is a result for this candidate. Retain
            # partial evidence and move on without rerunning any paid/build action.
            failure={'stage':stage,'type':type(exc).__name__,'reason':str(exc)}
            if stage=='source_roundtrip':source={'status':'failed','failure':failure}
            target={'status':'validation_failed','verification_status':'unverified','failure':failure}
        same_environment=bool(target.get('validation_environment_sha256')) and target.get('validation_environment_sha256')==baseline.get('validation_environment_sha256')
        verified=repair_verified(replay,source,target,baseline)
        save_new(output/'combined.json',{'label':label,'audit':replay,'source_roundtrip':source,'build':target,
            'failure':failure,'same_validation_environment':same_environment,'repair_verified':verified})
        print(label+' repair_verified='+str(verified)+' build='+target['status'],flush=True)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('phase',choices=('prepare','baseline','freeze','smoke','A','B','validate'))
    parser.add_argument('--run-id',required=True)
    args=parser.parse_args()
    paths=experiment_paths(ROOT,pathlib.Path.home(),args.run_id)
    dest,native=paths['raw'],paths['native']
    from .formal_case_validation import (prepare_case,tree_state,tree_digest,clean_replay,source_roundtrip,
        validate_target,BuildMeter)
    if args.phase=='prepare':
        if dest.exists() or native.exists():
            raise ValueError('new_run_directory_already_exists')
        association=history_association(ROOT/'测试结果'/('deepseek-context-budget-'+HISTORY_RUN_ID))
        dest.mkdir(parents=True)
        native.mkdir(mode=0o700)
        helpers.snapshot(BASELINE,native/'agents/A')
        sys.path.insert(0,str(native/'agents/A'))
        from src.budget import Ledger
        Ledger(paths['ledger'],max_cny=3,max_attempts=30,provider_limits={'deepseek':30})
        BuildMeter(paths['meter'],max_build_calls=4)
        trusted=json.loads((REPO/'regression/full_cases.json').read_text())
        archive=ROOT/'数据集/buildbench-development-cases-v0.1.zip'
        with zipfile.ZipFile(archive) as zipped:
            name=next(n for n in zipped.namelist() if n.endswith('/'+CASE_ID+'/case.json'))
            case=json.loads(zipped.read(name))
        fixed=next(c for c in trusted['cases'] if c['case_id']==CASE_ID)
        if case['integrity']['source_input_aggregate_sha256']!=fixed['source_input_aggregate_sha256']:
            raise ValueError('trusted_case_changed')
        prepared=prepare_case(archive,case,native/'original',archive_sha256=trusted['archive_sha256'])
        save_new(dest/'preparation.json',{'run_id':args.run_id,'history':association,'case':case,'preparation':prepared,
              'budget':BUDGET,'baseline_commit':BASELINE,'dependency_resolution':'Unpinned apt resolution requires one measured fresh original control.'})
        print('new_fixed_run_prepared; paid_http=0; target_builds=0',flush=True)
        return
    preparation=json.loads((dest/'preparation.json').read_text())
    check_history(preparation['history'])
    require_accounting(paths)
    meter=BuildMeter(paths['meter'],max_build_calls=4)
    sys.path.insert(0,str(native/'agents/A'))
    if args.phase=='baseline':
        from src.case_loader import Workspace
        from src.environment_profile import profile
        from src.common import json_bytes
        workspace=Workspace.load(native/'original',development=False)
        env=profile(workspace.metadata,workspace.repo/'input')
        candidate=tree_digest({'input/'+p:v for p,v in tree_state(workspace.repo/'input').items()})
        save_new(dest/'baseline.attempted',{'single_attempt':True})
        result=validate_target(workspace.repo/'input',workspace.metadata,native/'validation/original',meter,
             candidate,helpers.sha(json_bytes(env)),kind='baseline',environment=env)
        signatures=helpers.failure_signatures(workspace.log)&helpers.failure_signatures(native/'validation/original/target-build.log')
        reproduced=result['status']=='build_failed' and result.get('phase')=='build' and bool(signatures)
        save_new(dest/'original-control.json',{'result':result,'result_sha256':sha_file(native/'validation/original/validation.json'),
            'build_log_sha256':sha_file(native/'validation/original/target-build.log'),'shared_error_signatures':sorted(signatures),
            'failure_reproduced':reproduced})
        print('original_control '+result['status']+' same_fault='+str(reproduced),flush=True)
        return
    if args.phase=='freeze':
        if (dest/'freeze.json').exists():
            raise ValueError('freeze_already_exists')
        commit=subprocess.check_output(['git','rev-parse','HEAD'],cwd=REPO,text=True).strip()
        helpers.snapshot(commit,native/'agents/B')
        # A and B use identical immutable input. No historical model judgments,
        # candidates, reference answers or host target feedback enter either run.
        for label in ('A','B'):
            shutil.copytree(native/'original',native/'runs'/label,symlinks=True)
        from src.case_loader import Workspace
        from src.environment_profile import profile
        from src.common import json_bytes
        from src.controller import input_identity
        original=Workspace.load(native/'original',development=False)
        env=profile(original.metadata,original.repo/'input')
        control=json.loads((dest/'original-control.json').read_text())
        candidate=tree_digest({'input/'+p:v for p,v in tree_state(original.repo/'input').items()})
        if not control['failure_reproduced'] or control['result']['candidate_sha256']!=candidate or control['result']['environment_sha256']!=helpers.sha(json_bytes(env)):
            raise ValueError('control_does_not_bind_frozen_failure')
        if sha_file(native/'agents/A/src/knowledge/entries.json')!=sha_file(native/'agents/B/src/knowledge/entries.json'):
            raise ValueError('knowledge_changed')
        save_new(dest/'freeze.json',{'schema_version':'deepseek-repair-workflow-freeze.1','run_id':args.run_id,
            'created_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'history':preparation['history'],
            'baseline_commit':BASELINE,'code_commit':commit,'agent_snapshots':{label:str(native/'agents'/label) for label in ('A','B')},
            'agent_hashes':{label:helpers.fingerprint(native/'agents'/label) for label in ('A','B')},
            'case_id':CASE_ID,'input_sha256':input_identity(original),'candidate_sha256':candidate,'environment':env,
            'environment_sha256':helpers.sha(json_bytes(env)),'knowledge_sha256':sha_file(native/'agents/B/src/knowledge/entries.json'),
            'model':MODEL,'budget':BUDGET,'rag':True,'original_control':control,
            'prices':{'input_cny_per_m':2,'output_cny_per_m':8,'basis':'https://api-docs.deepseek.com/zh-cn/quick_start/pricing/ peak non-cache checked 2026-10-10; conservative estimate, not invoice'},
            'validation_mode':'initial_failure_log_only; host validation after exit','run_order':['smoke','A','B'],
            'shared_model_ledger':str(paths['ledger']),'shared_build_meter':str(paths['meter'])})
        print('frozen_B '+commit,flush=True)
        return
    freeze=json.loads((dest/'freeze.json').read_text())
    check_history(freeze['history'])
    from src.case_loader import Workspace
    from src.environment_profile import profile
    from src.controller import input_identity
    from src.common import json_bytes
    original=Workspace.load(native/'original',development=False)
    current={**freeze,'agent_hashes':{label:helpers.fingerprint(pathlib.Path(path)) for label,path in freeze['agent_snapshots'].items()},
        'input_sha256':input_identity(original),'candidate_sha256':tree_digest({'input/'+p:v for p,v in tree_state(original.repo/'input').items()}),
        'environment_sha256':helpers.sha(json_bytes(profile(original.metadata,original.repo/'input'))),
        'knowledge_sha256':sha_file(native/'agents/B/src/knowledge/entries.json')}
    assert_conditions(freeze,current)
    if sha_file(native/'validation/original/validation.json')!=freeze['original_control']['result_sha256'] or sha_file(native/'validation/original/target-build.log')!=freeze['original_control']['build_log_sha256']:
        raise ValueError('original_control_changed')
    assert_stage_order(dest,args.phase)
    if args.phase=='validate':
        save_new(dest/'validate.attempted',{'single_attempt':True})
        validate_candidates(native,dest,freeze,meter,original.metadata)
        shutil.copytree(native/'validation',dest/'validation',symlinks=True)
        return
    label='A' if args.phase=='A' else 'B'
    # Imports are deliberately switched before any formal run. Each phase is a
    # new OS process, so A cannot leave loaded module state in B.
    for name in list(sys.modules):
        if name=='src' or name.startswith('src.'):
            del sys.modules[name]
    sys.path.insert(0,freeze['agent_snapshots'][label])
    from src.case_loader import Workspace
    from src.controller import run,SYSTEM
    from src.budget import Ledger,CaseBudget
    from src.providers import Provider
    from src.tool_registry import specs
    from src.runtime_config import PROFILES
    if PROFILES['deepseek']!=('https://api.deepseek.com','deepseek-flash','responses','native','DEEPSEEK_API_KEY',{'reasoning':{'effort':'none'}}):
        raise ValueError('provider_profile_changed')
    work=native/'runs'/args.phase
    instruction=None
    if args.phase=='smoke':
        (work/'input').mkdir(parents=True)
        (work/'work/repo/input').mkdir(parents=True)
        (work/'output').mkdir()
        save_new(work/'input/task.json',{'schema_version':'0.1','case_id':'synthetic-interface',
            'platform':{'source_arch':'x86_64','target_arch':'aarch64'}})
        (work/'input/initial-build.log').write_text('probe.txt:1: error: migration label before is obsolete; use after. Synthetic communication only, no build.\n')
        (work/'work/repo/input/probe.txt').write_bytes(b'before\n')
        instruction=SYSTEM+'\nSynthetic communication test: read input/probe.txt; record a typed candidate diagnosis (standalone record_diagnosis or inline apply_edits.diagnosis) citing log line 1 and observed source/hash, with hypothesis_status, next_action=candidate and candidate_plan; apply the unique before-to-after edit, then finish alone. No target build is performed.'
    else:
        current_work=Workspace.load(work,development=False)
        if input_identity(current_work)!=freeze['input_sha256'] or tree_digest({'input/'+p:v for p,v in tree_state(current_work.repo/'input').items()})!=freeze['candidate_sha256']:
            raise ValueError('model_run_not_clean_frozen_input')
    save_new(dest/(args.phase+'.attempted'),{'single_attempt':True})
    key=helpers.credentials()
    provider=Provider(MODEL['base_url'],key,MODEL['model'],provider_id='deepseek',protocol='responses',mode='native',
        parameters=MODEL['parameters'],timeout=60,tool_specs=specs())
    output=work/'output/runtime-state'
    output.mkdir(parents=True,exist_ok=True)
    wire=[]
    actual=provider.opener
    class Recorder:
        def open(self,request,timeout):
            body=request.data
            if key.encode() in body:
                raise ValueError('credential_reflected_in_body')
            wire.append({'attempt':len(wire)+1,'actual_body_bytes':len(body),'actual_body_sha256':helpers.sha(body),
                'max_output':json.loads(body)['max_output_tokens'],'timeout':timeout})
            helpers.save(output/'wire.json',wire)
            (output/('request-'+str(len(wire))+'.json')).write_bytes(body)
            return actual.open(request,timeout=timeout)
    provider.opener=Recorder()
    ledger=Ledger(paths['ledger'],max_cny=3,max_attempts=30,provider_limits={'deepseek':30})
    before=ledger.summary()['attempts']
    print('starting '+args.phase+' frozen_snapshot='+label,flush=True)
    report=run(Workspace.load(work,development=False),provider,ledger,
        CaseBudget(seconds=600,token_limit=80000,max_calls=6 if args.phase=='smoke' else 12,state_path=output/'case-budget.json'),
        output,stage={'smoke':'smoke','A':'case1','B':'case2'}[args.phase],max_attempts=6 if args.phase=='smoke' else 12,
        input_price=2,output_price=8,pricing_basis=freeze['prices']['basis'],max_output=4096,instruction=instruction,
        code_commit=BASELINE if label=='A' else freeze['code_commit'],rag_enabled=True)
    record={k:report[k] for k in ('code_commit','termination','candidate','environment','elapsed_seconds','http_attempts','case_budget','requests','progress')}
    record.update(phase=args.phase,environment_sha256=report['candidate']['environment_sha256'],wire=wire,
        workflow=report.get('workflow'),workflow_metrics=workflow_metrics(report),global_budget=ledger.summary(),
        ledger_delta=ledger.summary()['attempts']-before,target_validation='not_run')
    if args.phase=='smoke':
        record['disk_check']=(work/'work/repo/input/probe.txt').read_bytes()==b'after\n'
        typed=any(d.get('next_action')=='candidate' and d.get('candidate_plan') for d in report['diagnosis'])
        record['typed_diagnosis_observed']=typed
        record['interface_passed']=record['disk_check'] and typed and report['termination']['kind']=='model_finished'
    save_new(dest/(args.phase+'.json'),record)
    shutil.copytree(output,dest/'runtime'/args.phase)
    print(args.phase+' '+report['termination']['kind']+' http='+str(report['http_attempts'])+' modified='+str(report['candidate']['modified_paths']),flush=True)


if __name__=='__main__':
    try:
        main()
    except Exception as exc:
        print('host_harness_failure '+type(exc).__name__,flush=True)
        raise SystemExit(1)
