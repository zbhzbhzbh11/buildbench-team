"""Explicit bounded host harness. Never shipped with the formal Agent."""
from __future__ import annotations
import argparse
import datetime
import hashlib
import io
import json
import pathlib
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import zipfile

ROOT = pathlib.Path('/mnt/d/竞赛/build-bench')
REPO = ROOT/'buildbench-team'
CASE_ID = 'launchpad-focal-arm64-amd64-cysignals-efa90da21cf9'
BASELINE = 'c9f38acb07f74cd74495b3d0a1d8c64dc037ac04'

def experiment_paths(root, home, run_id, revision):
    if type(revision) is not int or revision not in (1,2):
        raise ValueError('unsupported_experiment_revision')
    raw=root/'测试结果'/('deepseek-context-budget-'+run_id)
    native=home/('deepseek-context-budget-'+run_id)
    return {'raw':raw,'native':native,'dest':raw if revision==1 else raw/'compatibility-followup',
        'ledger':raw/'model-ledger.json','meter':raw/'build-meter.json',
        'b_snapshot':native/'agents'/('B' if revision==1 else 'B-compatibility'),
        'run_prefix':'' if revision==1 else 'compatibility-'}

def require_retained_accounting(paths):
    """A followup must never recreate a missing cumulative paid/build ledger."""
    retained=paths['raw']/'first-attempt-preserved'
    for key,name,records in (('ledger','model-ledger.json','records'),('meter','build-meter.json','attempts')):
        current,previous=paths[key],retained/name
        if any(not path.is_file() or path.is_symlink() for path in (current,previous)):
            raise ValueError('retained_accounting_missing')
        before=json.loads(previous.read_text()).get(records)
        after=json.loads(current.read_text()).get(records)
        if not isinstance(before,list) or not before or not isinstance(after,list) or after[:len(before)]!=before:
            raise ValueError('retained_accounting_changed')

def assert_followup_freeze(prior, current):
    keys=('baseline_commit','case_id','input_sha256','candidate_sha256','environment_sha256',
          'model','budget','rag','knowledge_sha256')
    if any(prior.get(key)!=current.get(key) for key in keys) or prior['agent_hashes']['A']!=current['agent_hashes']['A']:
        raise ValueError('followup_frozen_conditions_changed')

def sha(data):
    return hashlib.sha256(data).hexdigest()

def file_bytes_hash(path):
    return sha(path.read_bytes())

def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)+'\n')

def fingerprint(path):
    values={p.relative_to(path).as_posix():sha(p.read_bytes()) for p in sorted(path.rglob('*'))
            if p.is_file() and '__pycache__' not in p.parts and not p.is_symlink()}
    return sha((json.dumps(values,ensure_ascii=False,indent=2)+'\n').encode())

def snapshot(commit, path):
    if path.exists():
        raise ValueError('snapshot_already_exists')
    raw=subprocess.check_output(['git','archive',commit,'agent'],cwd=REPO)
    path.mkdir(parents=True)
    with tarfile.open(fileobj=io.BytesIO(raw)) as archive:
        for member in archive.getmembers():
            if member.isfile():
                relative=pathlib.PurePosixPath(member.name).relative_to('agent')
                if '..' in relative.parts or relative.is_absolute():
                    raise ValueError('unsafe_git_archive')
                target=path/str(relative)
                target.parent.mkdir(parents=True,exist_ok=True)
                target.write_bytes(archive.extractfile(member).read())
                target.chmod(member.mode)

def credentials():
    directory=pathlib.Path.home()/'.config/buildbench'
    text=(directory/'deepseek-env.sh').read_text()
    for name,value in [('BB_DEV_MODEL_NAME','deepseek-flash'),('BB_DEV_MODEL_BASE_URL','https://api.deepseek.com')]:
        found=re.search(r'^\s*(?:export\s+)?'+name+r'=(.*)$',text,re.M)
        if not found or shlex.split(found.group(1),comments=True)!=[value]:
            raise ValueError('controlled_profile_mismatch')
    key=(directory/'deepseek.key').read_text().strip()
    if not key or any(c.isspace() for c in key):
        raise ValueError('controlled_credential_unavailable')
    return key

def failure_signatures(path):
    """Bind complete causal errors while normalizing only source-root paths."""
    result=set()
    rows=path.read_text(errors='replace').splitlines()
    stops=[i for i,line in enumerate(rows) if re.search(r'\*\*\*.*Error [1-9]|dpkg-buildpackage: error:',line)]
    end=stops[-1] if stops else len(rows)-1
    # An unrelated earlier diagnostic which was followed by successful work is
    # not evidence for the final stopping error. Keep its final causal window.
    for line in rows[max(0,end-40):end+1]:
        match=re.match(r"\s*([\w.+-]+):\s*(can't get|cannot\b|fatal error\b|assertion.*failed)",line,re.I)
        if match:
            def normalized_path(found):
                value=found.group()
                parts=value.split('/')
                for marker in ('debian','src','tests','docs'):
                    if marker in parts:
                        return '<SOURCE>/'+ '/'.join(parts[parts.index(marker):])
                return value
            normalized=re.sub(r'/[^\s\x27\x22`]+',normalized_path,line.strip())
            result.add(' '.join(normalized.split()))
    return result

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('phase',choices=['prepare','audit','baseline','freeze','smoke','A','B','validate'])
    parser.add_argument('--run-id',required=True)
    parser.add_argument('--revision',type=int,choices=(1,2),default=1)
    args=parser.parse_args()
    if not re.fullmatch(r'[0-9T]+',args.run_id):
        raise ValueError('invalid_run_id')
    if args.revision==2 and args.phase in ('prepare','audit','baseline'):
        raise ValueError('followup_reuses_original_control')
    paths=experiment_paths(ROOT,pathlib.Path.home(),args.run_id,args.revision)
    if args.revision==2:
        require_retained_accounting(paths)
        for name in ('freeze.json','smoke.json'):
            retained=paths['raw']/'first-attempt-preserved'/name
            current=paths['raw']/name
            if (not retained.is_file() or not current.is_file() or retained.is_symlink() or current.is_symlink()
                    or file_bytes_hash(retained)!=file_bytes_hash(current)):
                raise ValueError('prior_failure_evidence_changed')
    native,dest=paths['native'],paths['dest']
    dest.mkdir(parents=True,exist_ok=True)
    native.mkdir(mode=0o700,exist_ok=True)
    sys.path.insert(0,str(REPO))
    from tools.formal_case_validation import (prepare_case, tree_state, tree_digest, clean_replay,
        source_roundtrip, validate_target, BuildMeter, build_profile, docker_command, file_digest)
    meter=BuildMeter(paths['meter'],max_build_calls=4)
    if args.phase=='prepare':
        snapshot(BASELINE,native/'agents/A')
        trusted=json.loads((REPO/'regression/full_cases.json').read_text())
        archive=ROOT/'数据集/buildbench-development-cases-v0.1.zip'
        with zipfile.ZipFile(archive) as zipped:
            name=next(n for n in zipped.namelist() if n.endswith('/'+CASE_ID+'/case.json'))
            case=json.loads(zipped.read(name))
        fixed=next(c for c in trusted['cases'] if c['case_id']==CASE_ID)
        if case['integrity']['source_input_aggregate_sha256']!=fixed['source_input_aggregate_sha256']:
            raise ValueError('fixed_case_changed')
        preparation=prepare_case(archive,case,native/'original',archive_sha256=trusted['archive_sha256'])
        save(dest/'preparation.json',{'case':case,'preparation':preparation,'baseline_commit':BASELINE,
                                    'baseline_agent_sha256':fingerprint(native/'agents/A')})
        print('fixed_case_prepared; no_model_or_build_calls')
        return
    sys.path.insert(0,str(native/'agents/A' if args.phase in ('audit','baseline','A') else paths['b_snapshot']))
    if args.phase=='baseline':
        from src.case_loader import Workspace
        from src.environment_profile import profile
        from src.common import json_bytes
        workspace=Workspace.load(native/'original',development=False)
        env=profile(workspace.metadata,workspace.repo/'input')
        candidate=tree_digest({'input/'+name:value for name,value in tree_state(workspace.repo/'input').items()})
        result=validate_target(workspace.repo/'input',workspace.metadata,native/'validation/original',meter,
            candidate,sha(json_bytes(env)),kind='baseline',environment=env)
        save(dest/'original-control.json',result)
        print('original '+result['status'],flush=True)
        return
    if args.phase=='audit':
        from src.controller import SYSTEM
        from src.providers import Provider
        from src.tool_registry import specs
        provider=Provider('https://api.deepseek.com','offline-synthetic-key','deepseek-flash',provider_id='deepseek',
                          protocol='responses',mode='native',parameters={'reasoning':{'effort':'none'}},tool_specs=specs())
        old=ROOT/'测试结果/fullfile-evident-success-first-20261009T190000'
        records=json.loads((old/'model-ledger.json').read_text())['records']
        results=[]
        for stage in ('case1','case2'):
            history=json.loads((old/'runtime/deepseek'/stage/'history.json').read_text())
            summary=json.loads((old/'runtime/deepseek'/stage/'run-report.json').read_text())
            rows=[]
            used=0
            for record in records:
                if record['provider']!='deepseek' or record['stage']!=stage:
                    continue
                usage=record['usage']
                used+=usage['prompt_tokens']+usage['completion_tokens']
                rows.append({'attempt':len(rows)+1,'reservation_payload_bytes':record['input_bytes'],
                    'reserved_input_tokens':record['reserved_input_tokens'],'output_limit':record['max_output'],
                    'known_input_tokens':usage['prompt_tokens'],'known_output_tokens':usage['completion_tokens'],
                    'remaining_tokens_after':80000-used})
            full=provider.payload(SYSTEM,history,16000)
            pretty=(json.dumps(full,ensure_ascii=False,indent=2)+'\n').encode()
            initial=provider.payload(SYSTEM,history[:1],16000)
            without_tools={k:v for k,v in initial.items() if k!='tools'}
            results.append({'stage':stage,'requests':rows,'known_tokens':used,'remaining_tokens':80000-used,
                'termination':summary['termination'],'saved_history_bytes':len(json.dumps(history,ensure_ascii=False).encode()),
                'initial_message_bytes':len(json.dumps(history[0],ensure_ascii=False).encode()),
                'system_bytes':len(SYSTEM.encode()),
                'schema_increment_bytes':len(json.dumps(initial).encode())-len(json.dumps(without_tools).encode()),
                'saved_final_request_pretty_bytes':len(pretty),'next_reserved_tokens':len(pretty)+512+16000,
                'reconstruction_limit':'Saved history was compacted by0.4.1. Final retained request is reproducible; exact intermediate content cannot be fully reconstructed. Ledger records bind all sent reservations and usage.'})
        save(dest/'historical-diagnosis.json',{'source_run':str(old),'results':results,'new_http_calls':0,'new_build_calls':0})
        print(json.dumps([{'stage':r['stage'],'remaining':r['remaining_tokens'],'next_required':r['next_reserved_tokens']} for r in results]))
        return
    if args.phase=='freeze':
        commit=subprocess.check_output(['git','rev-parse','HEAD'],cwd=REPO,text=True).strip()
        snapshot(commit,paths['b_snapshot'])
        sys.path.insert(0,str(paths['b_snapshot']))
        from src.environment_profile import profile
        from src.common import json_bytes
        from src.controller import input_identity
        from src.case_loader import Workspace
        workspace=Workspace.load(native/'original',development=False)
        case=workspace.metadata
        env=profile(case,workspace.repo/'input')
        candidate=tree_digest({'input/'+name:value for name,value in tree_state(workspace.repo/'input').items()})
        old=native.parent/'fullfile-evident-success-first-20261009T190000'
        old_result=json.loads((old/'validation/baseline'/CASE_ID/'target/validation.json').read_text())
        current_profile=build_profile(case)
        expected=docker_command(workspace.repo/'input',native/'original-artifacts',case,'comparison',1800)
        checks={'candidate':candidate==old_result['candidate_sha256'],
                'environment':sha(json_bytes(env))==old_result['environment_sha256'],
                'profile':current_profile==old_result['profile'],
                'build_script':expected[-1]==old_result['command'][-1],
                'input_tree':tree_state(workspace.repo/'input')==tree_state(old/'baselines'/CASE_ID/'workspace/work/repo/input'),
                'input_files':input_identity(workspace)==input_identity(Workspace.load(old/'baselines'/CASE_ID/'workspace',development=False)),
                'log_hash':file_digest(old/'validation/baseline'/CASE_ID/'target/target-build.log')==old_result['build_log_sha256']}
        inspected=subprocess.check_output(['docker','image','inspect','--platform','linux/amd64','ubuntu:20.04'],text=True)
        current_image=json.loads(inspected)[0]
        checks['image']=all(current_image.get(k)==old_result['image'].get(k) for k in ('Id','Os','Architecture','RepoDigests'))
        checks['toolchain_records']=all(file_digest(old/'validation/baseline'/CASE_ID/'target/artifacts'/name)==value
                                      for name,value in old_result['toolchain'].items())
        # Apt dependencies are not version-pinned, so identical script/image alone
        # cannot prove a new target run obtains the same repository resolution.
        checks['new_dependency_resolution_proven']=False
        save(dest/'baseline-binding.json',{'checks':checks,'historical_result':old_result,
             'reuse':'historical_input_evidence_only','reason':'Unpinned apt repositories require one new original control build; candidate environment compared afterward.'})
        original_result=json.loads((native/'validation/original/validation.json').read_text())
        if original_result['candidate_sha256']!=candidate or original_result['environment_sha256']!=sha(json_bytes(env)):
            raise ValueError('original_control_does_not_bind_frozen_input')
        same_failure=failure_signatures(native/'original/input/initial-build.log') & failure_signatures(native/'validation/original/target-build.log')
        reproduced=original_result['status']=='build_failed' and original_result.get('phase')=='build' and bool(same_failure)
        for label in ('A','B'):
            shutil.copytree(native/'original',native/'runs'/(paths['run_prefix']+label),symlinks=True)
        freeze={'schema_version':'deepseek-context-freeze.1','created_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),
            'baseline_commit':BASELINE,'code_commit':commit,'agent_snapshots':{'A':str(native/'agents/A'),'B':str(paths['b_snapshot'])},
            'agent_hashes':{'A':fingerprint(native/'agents/A'),'B':fingerprint(paths['b_snapshot'])},'case_id':CASE_ID,
            'input_sha256':input_identity(workspace),'candidate_sha256':candidate,'environment':env,
            'environment_sha256':sha(json_bytes(env)),'knowledge_sha256':file_digest(paths['b_snapshot']/'src/knowledge/entries.json'),
            'model':{'provider':'deepseek','model':'deepseek-flash','base_url':'https://api.deepseek.com','protocol':'responses','mode':'native',
                     'parameters':{'reasoning':{'effort':'none'}},'stream':False,'key_environment':'DEEPSEEK_API_KEY'},
            'budget':{'max_cny':3,'total_http':30,'smoke':6,'A':12,'B':12,'case_tokens':80000,'case_seconds':600,'max_output':4096,
                      'max_builds':4,'build_seconds':1800,'build_concurrency':1},'run_order':['smoke','A','B'],
            'rag':True,'runtime':'WSL Python3.12.3 for both model runs; formal Python3.11 separately tested',
            'prices':{'input_cny_per_m':2,'output_cny_per_m':8,'basis':'https://api-docs.deepseek.com/zh-cn/quick_start/pricing/ peak_no_cache_checked_2026-10-09; conservative estimate, not invoice'},
            'validation_mode':'formal_initial_log_only_then_exit_host_validation'}
        freeze['original_control']={'result_sha256':file_digest(native/'validation/original/validation.json'),
            'build_log_sha256':original_result['build_log_sha256'],'failure_reproduced':reproduced,
            'shared_error_signatures':sorted(same_failure),'candidate_sha256':original_result['candidate_sha256'],
            'environment_sha256':original_result['environment_sha256']}
        freeze['revision']=args.revision
        freeze['shared_model_ledger']=str(paths['ledger'])
        freeze['shared_build_meter']=str(paths['meter'])
        if args.revision==2:
            prior=json.loads((paths['raw']/'freeze.json').read_text())
            smoke=json.loads((paths['raw']/'smoke.json').read_text())
            if smoke['interface_passed'] or not paths['ledger'].exists():
                raise ValueError('followup_requires_preserved_failed_smoke_and_ledger')
            freeze['prior_failed_freeze_sha256']=file_digest(paths['raw']/'freeze.json')
            freeze['prior_failed_smoke_sha256']=file_digest(paths['raw']/'smoke.json')
            freeze['prior_code_commit']=prior['code_commit']
            freeze['followup_authorization']='User explicitly requested mixed native output fix, new freeze and smoke with cumulative ledger.'
            assert_followup_freeze(prior,freeze)
        save(dest/'freeze.json',freeze)
        print('A/B_frozen '+commit)
        return
    freeze=json.loads((dest/'freeze.json').read_text())
    if args.revision==2:
        prior=json.loads((paths['raw']/'freeze.json').read_text())
        if (file_digest(paths['raw']/'freeze.json')!=freeze['prior_failed_freeze_sha256']
                or file_digest(paths['raw']/'smoke.json')!=freeze['prior_failed_smoke_sha256']
                or fingerprint(pathlib.Path(prior['agent_snapshots']['B']))!=prior['agent_hashes']['B']):
            raise ValueError('prior_failure_evidence_changed')
        assert_followup_freeze(prior,freeze)
    if any(fingerprint(pathlib.Path(path))!=freeze['agent_hashes'][label] for label,path in freeze['agent_snapshots'].items()):
        raise ValueError('frozen_agent_changed')
    if args.phase in ('smoke','A','B','validate'):
        if not freeze['original_control']['failure_reproduced']:
            raise ValueError('original_failure_not_reproduced')
        if file_digest(native/'validation/original/validation.json')!=freeze['original_control']['result_sha256']:
            raise ValueError('original_control_changed')
        if file_digest(native/'validation/original/target-build.log')!=freeze['original_control']['build_log_sha256']:
            raise ValueError('original_control_log_changed')
        from src.case_loader import Workspace
        from src.controller import input_identity
        from src.environment_profile import profile
        from src.common import json_bytes
        original=Workspace.load(native/'original',development=False)
        current_candidate=tree_digest({'input/'+name:value for name,value in tree_state(original.repo/'input').items()})
        current_env=profile(original.metadata,original.repo/'input')
        if (input_identity(original)!=freeze['input_sha256'] or current_candidate!=freeze['candidate_sha256']
                or sha(json_bytes(current_env))!=freeze['environment_sha256']):
            raise ValueError('frozen_original_input_changed')
        if args.phase in ('A','B'):
            current=Workspace.load(native/'runs'/(paths['run_prefix']+args.phase),development=False)
            current_candidate=tree_digest({'input/'+name:value for name,value in tree_state(current.repo/'input').items()})
            current_env=profile(current.metadata,current.repo/'input')
            if (input_identity(current)!=freeze['input_sha256'] or current_candidate!=freeze['candidate_sha256']
                    or sha(json_bytes(current_env))!=freeze['environment_sha256'] or current.metadata.get('case_id')!=CASE_ID):
                raise ValueError('frozen_case_run_input_changed')
        if args.phase in ('A','B'):
            smoke=json.loads((dest/'smoke.json').read_text())
            if not smoke.get('interface_passed'):
                raise ValueError('synthetic_interface_did_not_pass')
        if args.phase=='B' and not (dest/'A.json').exists():
            raise ValueError('fixed_run_order_requires_A_before_B')
    if args.phase=='validate':
        from src.policy_guard import inventory
        original=native/'original'
        baseline_output=native/'validation/original'
        if not baseline_output.exists():
            result=validate_target(original/'work/repo/input',json.loads((original/'input/case.json').read_text()),baseline_output,
                meter,freeze['candidate_sha256'],freeze['environment_sha256'],kind='baseline',environment=freeze['environment'])
            print('original '+result['status'],flush=True)
        baseline_result=json.loads((baseline_output/'validation.json').read_text())
        for label in ('A','B'):
            workspace=native/'runs'/(paths['run_prefix']+label)
            record=json.loads((dest/(label+'.json')).read_text())
            out=native/'validation'/(paths['run_prefix']+label)
            replay=clean_replay(original/'work/repo',workspace/'work/repo',out/'replay-audit')
            if not replay['modified_paths']:
                source={'status':'not_run_no_candidate'}
                result={'status':'no_candidate','verification_status':'unverified','reused_original_result':str(baseline_output/'validation.json'),
                        'original_build_status':baseline_result['status'],'original_candidate_sha256':freeze['candidate_sha256']}
            else:
                source=source_roundtrip(workspace,out/'source-audit',replay['modified_paths'])
                result=validate_target(pathlib.Path(replay['replay'])/'input',json.loads((original/'input/case.json').read_text()),out/'target',
                    meter,record['candidate']['candidate_sha256'],record['environment_sha256'],kind='candidate',environment=record['environment'])
            same_environment=result.get('validation_environment_sha256')==baseline_result.get('validation_environment_sha256')
            accepted=(bool(replay['modified_paths']) and freeze['original_control']['failure_reproduced']
                and baseline_result['status']=='build_failed' and result['status']=='success' and same_environment)
            save(out/'combined.json',{'label':label,'audit':replay,'source_roundtrip':source,'build':result,
                 'same_validation_environment':same_environment,'repair_verified':accepted})
            print(label+' repair_verified='+str(accepted)+' build='+result['status'],flush=True)
        shutil.copytree(native/'validation',dest/'validation',symlinks=True)
        return
    label='A' if args.phase=='A' else 'B'
    sys.path.insert(0,freeze['agent_snapshots'][label])
    from src.case_loader import Workspace
    from src.common import json_bytes
    from src.budget import Ledger,CaseBudget
    from src.providers import Provider
    from src.controller import run,SYSTEM
    from src.tool_registry import specs
    from src.runtime_config import PROFILES
    expected=('https://api.deepseek.com','deepseek-flash','responses','native','DEEPSEEK_API_KEY',{'reasoning':{'effort':'none'}})
    if PROFILES['deepseek']!=expected:
        raise ValueError('frozen_provider_profile_changed')
    stage={'smoke':'smoke','A':'case1','B':'case2'}[args.phase]
    marker=dest/(args.phase+'.attempted')
    with marker.open('x') as stream:
        stream.write('single_attempt_no_restart\n')
    key=credentials()
    ledger=Ledger(paths['ledger'],max_cny=3,max_attempts=30,provider_limits={'deepseek':30})
    workspace=native/'runs'/(paths['run_prefix']+args.phase)
    instruction=None
    if args.phase=='smoke':
        (workspace/'work/repo/input').mkdir(parents=True)
        (workspace/'input').mkdir()
        (workspace/'output').mkdir()
        save(workspace/'input/task.json',{'schema_version':'0.1','case_id':'synthetic-interface','platform':{'source_arch':'x86_64','target_arch':'aarch64'}})
        (workspace/'input/initial-build.log').write_text('Synthetic interface test: obsolete migration label before must become after. No build is performed.\n')
        (workspace/'work/repo/input/probe.txt').write_bytes(b'before\n')
        instruction=SYSTEM+'\nSynthetic communication check only: read input/probe.txt, apply a unique local edit before to after using the observed hash, then finish alone. Do not claim target build success.'
    out=workspace/'output/runtime-state'
    out.mkdir(parents=True,exist_ok=True)
    base,model,protocol,mode,_,parameters=PROFILES['deepseek']
    provider=Provider(base,key,model,provider_id='deepseek',protocol=protocol,mode=mode,parameters=parameters,timeout=60,tool_specs=specs())
    wire=[]
    actual_opener=provider.opener
    class RecordedOpener:
        def open(self,request,timeout):
            body=request.data
            if key.encode() in body:
                raise ValueError('credential_in_request_body')
            row={'attempt':len(wire)+1,'actual_body_bytes':len(body),'actual_body_sha256':sha(body),
                 'max_output':json.loads(body).get('max_output_tokens'),'timeout':timeout}
            wire.append(row)
            save(out/'wire.json',wire)
            (out/('request-'+str(len(wire))+'.json')).write_bytes(body)
            return actual_opener.open(request,timeout=timeout)
    provider.opener=RecordedOpener()
    before=ledger.summary()['attempts']
    print('starting '+args.phase+'; isolated_snapshot='+label,flush=True)
    report=run(Workspace.load(workspace,development=False),provider,ledger,
        CaseBudget(seconds=600,token_limit=80000,state_path=out/'case-budget.json'),out,
        stage=stage,input_price=2,output_price=8,pricing_basis=freeze['prices']['basis'],max_output=4096,
        max_attempts=6 if args.phase=='smoke' else 12,instruction=instruction,
        code_commit=freeze['baseline_commit'] if label=='A' else freeze['code_commit'],rag_enabled=True)
    after=ledger.summary()
    record={'phase':args.phase,'label':label,'stage':stage,'model':freeze['model'],'code_commit':report['code_commit'],
        'workspace':str(workspace),'termination':report['termination'],'candidate':report['candidate'],'environment':report['environment'],
        'environment_sha256':report['candidate']['environment_sha256'],'elapsed_seconds':report['elapsed_seconds'],
        'http_attempts':report['http_attempts'],'case_budget':report['case_budget'],'requests':report.get('requests',[]),
        'wire':wire,'global_budget':after,'ledger_delta':after['attempts']-before,'target_validation':'not_run'}
    if args.phase=='smoke':
        record['disk_check']=(workspace/'work/repo/input/probe.txt').read_bytes()==b'after\n'
        record['interface_passed']=record['disk_check'] and report['termination']['kind']=='model_finished'
    save(dest/(args.phase+'.json'),record)
    shutil.copytree(out,dest/'runtime'/args.phase)
    print(args.phase+' '+report['termination']['kind']+' http='+str(report['http_attempts'])+' modified='+str(report['candidate']['modified_paths']),flush=True)

if __name__=='__main__':
    try:
        main()
    except Exception as exc:
        # No raw repr/stack/credential-bearing transport data in console.
        print('host_harness_failure '+type(exc).__name__,flush=True)
        raise SystemExit(1)
