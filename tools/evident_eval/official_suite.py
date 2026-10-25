"""准备与串行执行固定官方十例；默认不执行模型或构建。"""
import argparse
import contextlib
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import time
import urllib.parse
import zipfile
from .source import sha, save, inventory, exact_inventory
from .child_environment import child_environment
from . import official
from .model_config import local_settings, bb_environment, model_credential, stdin_credential, local_chat_ready
from .official_feedback import run_feedback_episode as _run_feedback_episode


def run_feedback_episode(run,row,config,baseline,env,mark,phase_runner=None):
    if config.get('repair_protocol')=='agent-feedback-v2':
        from .official_feedback_v2 import run_episode
        return run_episode(run,row,config,baseline,env,mark,phase_runner or phase)
    return _run_feedback_episode(run,row,config,baseline,env,mark,phase_runner or phase)


def feedback_entry_ready(run,config):
    if config.get('repair_protocol') not in ('agent-feedback-v1','agent-feedback-v2'):return config.get('repair_rounds',1)==1
    required=('local_eval.py','feedback.py','runtime.py')+ (('managed.py',) if config.get('repair_protocol')=='agent-feedback-v2' else ())
    return all((Path(run)/'agent/src'/name).is_file() and not (Path(run)/'agent/src'/name).is_symlink()
               and (Path(run)/'agent/src'/name).stat().st_size>0 for name in required)


def model_settings(config):
    identities={'novacode':('gpt-5.6-luna','https://ai.novacode.top/v1/responses'),
                'deepseek':('deepseek-flash','https://api.deepseek.com/responses')}
    # Historical frozen batches without a provider retain their original default.
    # prepare() explicitly selects official for every new unconfigured batch.
    name=config.get('provider','novacode')
    extra={}
    local_chat=config.get('model_protocol')=='chat_completions' and name!='official'
    if config.get('model_protocol') not in (None,'responses','chat_completions'):
        raise ValueError('unsupported_model_protocol')
    if local_chat:
        extra=local_settings(config);model=extra['model'];endpoint=extra['endpoint']
    elif name=='official':
        base=config.get('base_url');model=config.get('model')
        if not all(isinstance(value,str) and value.strip() for value in (base,model)):
            raise ValueError('official_configuration_missing')
        base=base.rstrip('/')
        try:
            parsed=urllib.parse.urlsplit(base)
            valid=(parsed.scheme in ('http','https') and parsed.hostname and
                   not parsed.username and not parsed.password and not parsed.query and not parsed.fragment and
                   parsed.path.endswith('/v1') and not any(ch.isspace() for ch in base))
            parsed.port
        except ValueError:valid=False
        if not valid:raise ValueError('official_base_url_invalid')
        endpoint=base+'/chat/completions'
        if config.get('endpoint',endpoint)!=endpoint:raise ValueError('model_profile_mismatch')
        if config.get('reasoning_effort') is not None:
            raise ValueError('provider_runtime_profile_mismatch')
        extra['base_url']=base
    else:
        if name not in identities:raise ValueError('unsupported_model_profile')
        model,endpoint=identities[name]
        if config.get('model',model)!=model or config.get('endpoint',endpoint)!=endpoint:
            raise ValueError('model_profile_mismatch')
        if config.get('reasoning_effort','none')!='none':raise ValueError('provider_runtime_profile_mismatch')
    if not local_chat and config.get('billing_mode','usage_only')!='usage_only':raise ValueError('usage_only_profile_required')
    if config.get('max_output_tokens',16000)!=16000:
        raise ValueError('provider_runtime_profile_mismatch')
    if config.get('concurrent_cases',1)!=1 or config.get('memory_gib',8)!=8:
        raise ValueError('unsupported_resource_profile')
    seconds=config.get('agent_seconds',1200)
    if type(seconds) is not int or not 1<=seconds<=1200:raise ValueError('invalid_agent_seconds')
    rounds=config.get('repair_rounds',3)
    if type(rounds) is not int or not 1<=rounds<=3:raise ValueError('invalid_repair_rounds')
    protocol=config.get('repair_protocol','agent-feedback-v1')
    if protocol not in ('agent-feedback-v1','agent-feedback-v2'):raise ValueError('unsupported_repair_protocol')
    limits={}
    if config.get('cpu_quota') is not None:limits['EVIDENT_OFFICIAL_CPUS']=str(config['cpu_quota'])
    if config.get('cpuset_cpus') is not None:limits['EVIDENT_OFFICIAL_CPUSET_CPUS']=config['cpuset_cpus']
    official.resource_arguments(limits)
    return {**extra,'provider':name,'model':model,'endpoint':endpoint,'billing_mode':extra.get('billing_mode','usage_only'),
            'agent_seconds':seconds,'repair_rounds':rounds,'repair_protocol':protocol,'concurrent_cases':1,'memory_gib':8,
            'cpu_quota':config.get('cpu_quota'),'cpuset_cpus':config.get('cpuset_cpus')}


def agent_environment(run,config,environ=None,token_file=None):
    selected=model_settings(config)
    env=child_environment(environ)
    for name in tuple(env):
        if name.startswith(('DEEPSEEK_','NOVACODE_','LONGCAT_','BB_MODEL_','EVIDENT_OFFICIAL_CPU')) or name=='EVIDENT_LOCAL_REPAIR_CONTEXT':
            env.pop(name)
    env.update(PYTHONPATH=str(Path(run)/'implementation'),PYTHONDONTWRITEBYTECODE='1',
               EVIDENT_PROVIDER=selected['provider'],EVIDENT_LEDGER=str(Path(run)/'model-ledger.json'),
               EVIDENT_RUN_SECONDS=str(selected['agent_seconds']))
    if selected.get('model_protocol')=='chat_completions':
        env.update(bb_environment(selected,token_file or config.get('key_file')))
    elif selected['provider']=='official':
        env.update(BB_MODEL_BASE_URL=selected['base_url'],BB_MODEL_NAME=selected['model'],
                   BB_MODEL_TOKEN_FILE=config['key_file'])
    else:
        prefix=selected['provider'].upper()
        env.update({prefix+'_MODEL':selected['model'],prefix+'_RESPONSES_URL':selected['endpoint'],
                    prefix+'_BILLING_MODE':selected['billing_mode'],prefix+'_API_KEY_FILE':config['key_file']})
    if selected['cpu_quota'] is not None:env['EVIDENT_OFFICIAL_CPUS']=str(selected['cpu_quota'])
    if selected['cpuset_cpus'] is not None:env['EVIDENT_OFFICIAL_CPUSET_CPUS']=selected['cpuset_cpus']
    return env


def check_selection(rows):
    ids=[row['case_id'] for row in rows]
    if len(ids)!=10 or len(set(ids))!=10 or any(not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*',x) for x in ids):
        raise ValueError('expected_ten_unique_cases')


def execution_allowed(run, execute):
    return bool(execute and not (Path(run)/'STOP').exists())


def pending_case(row):
    if row['phase']=='completed':return False
    if row['phase']!='prepared':raise ValueError('manual_recovery_required:'+row['phase'])
    return True


def verify_freeze(run):
    run=Path(run);freeze=json.loads((run/'freeze.json').read_text(encoding='utf-8'))
    for name,expected in freeze.get('trees',{}).items():
        try:
            relative=Path(name)
            if relative.is_absolute() or '..' in relative.parts:raise ValueError('unsafe_tree')
            tree=run/relative
            if any(p.is_symlink() for p in (tree,*tree.parents) if p!=run and run in p.parents):
                raise ValueError('tree_alias')
            if exact_inventory(tree)!=expected:raise ValueError('tree_mismatch')
        except (OSError,ValueError) as error:
            raise ValueError('frozen_tree_changed:'+name) from error
    for name,digest in freeze['files'].items():
        file=official.inside(run,name)
        if not file.is_file() or sha(file)!=digest:raise ValueError('frozen_file_changed:'+name)
    return freeze


def checked_inputs(case, metadata):
    checks=json.loads((Path(case)/'checksums/source-input.sha256.json').read_text(encoding='utf-8'))
    if checks['aggregate_sha256']!=metadata['integrity']['source_input_aggregate_sha256']:raise ValueError('source_aggregate_mismatch')
    paths=[]
    for item in checks['files']:
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.+_~-]*',item['path']):raise ValueError('unsafe_source_name')
        p=Path(case)/'source/input'/item['path']
        if p.is_symlink() or not p.is_file() or p.stat().st_size!=item['bytes'] or sha(p)!=item['sha256']:
            raise ValueError('source_hash_mismatch:'+item['path'])
        paths.append(p)
    return paths


def prepare(repo, dataset, selection, agent_zip, run, key_file=None, bundle=official.BUNDLE, model_profile=None):
    repo,dataset,selection,agent_zip,run=map(lambda p:Path(p).resolve(),(repo,dataset,selection,agent_zip,run))
    supplied=json.loads(Path(model_profile).read_text(encoding='utf-8')) if model_profile else {}
    supplied.setdefault('provider','official')
    if supplied['provider']=='official':
        for field,variable in (('base_url','BB_MODEL_BASE_URL'),('model','BB_MODEL_NAME')):
            if field not in supplied:supplied[field]=os.environ.get(variable)
    selected=model_settings(supplied)
    is_official=selected['provider']=='official'
    key_env=selected.get('key_env')
    if model_profile and not is_official and not supplied.get('key_file') and not key_env:raise ValueError('model_profile_key_required')
    if key_env and key_file:raise ValueError('credential_profile_mismatch')
    if model_profile and key_file is not None and str(key_file)!=supplied.get('key_file'):
        if supplied.get('key_file'):raise ValueError('credential_profile_mismatch')
    key_file=None if key_env else (key_file or supplied.get('key_file') or (os.environ.get('BB_MODEL_TOKEN_FILE') if is_official else '/root/.config/buildbench/novacode.key'))
    if not key_file and not key_env:raise ValueError('official_configuration_missing')
    if key_file and not Path(key_file).is_absolute():raise ValueError('absolute_credential_path_required')
    with selection.open(encoding='utf-8-sig') as stream:rows=list(csv.DictReader(stream))
    check_selection(rows)
    if run.exists():raise ValueError('preserve_existing_run')
    if sys.version_info<(3,11):raise ValueError('python311_required')
    for command in ('dpkg-source','git','tar','xz'):
        if not shutil.which(command):raise ValueError('missing_host_tool:'+command)
    if key_file:
        if not Path(key_file).is_file() or Path(key_file).stat().st_size==0:raise ValueError('credential_file_unavailable')
        if Path(key_file).is_symlink():raise ValueError('credential_symlink_not_allowed')
        if not is_official and Path(key_file).stat().st_mode&0o077:raise ValueError('credential_permissions_required_600')
    run.mkdir(parents=True);(run/'STOP').write_text('Prepared only. Explicit authorization required before removing this file.\n')
    shutil.copy2(selection,run/'case-list.csv');shutil.copy2(agent_zip,run/'agent.zip')
    if model_profile:shutil.copy2(model_profile,run/'model-profile.json')
    with zipfile.ZipFile(run/'agent.zip') as z:
        if z.testzip() is not None:raise ValueError('corrupt_agent_zip')
        for item in z.infolist():
            target=official.inside(run/'agent',item.filename)
            if item.is_dir():target.mkdir(parents=True,exist_ok=True)
            else:
                target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(z.read(item))
    implementation=run/'implementation/tools/evident_eval';implementation.mkdir(parents=True)
    for path in (repo/'tools/evident_eval').glob('*.py'):shutil.copy2(path,implementation/path.name)
    for path in (repo/'tools/evident_eval').glob('*.pl'):shutil.copy2(path,implementation/path.name)
    (run/'implementation/tools/__init__.py').write_text('')
    progress=[];case_rows=[]
    for index,row in enumerate(rows,1):
        cid=row['case_id'];direction=row['direction'].replace(' -> ','-to-');public=dataset/direction/cid
        metadata=json.loads((public/'case.json').read_text(encoding='utf-8'))
        if metadata['case_id']!=cid:raise ValueError('public_case_identity_mismatch')
        profile=official.pin_profile(bundle,cid)
        profile.update(cpu_quota=selected['cpu_quota'],cpuset_cpus=selected['cpuset_cpus'])
        if profile['script_sha256']!=official.SCRIPT_SHA256:raise ValueError('official_script_changed')
        manifest=official.verify_profile(profile)
        if manifest['build']['architecture']!=row['target_architecture']:raise ValueError('target_architecture_mismatch')
        workspace=run/'cases'/cid/'workspace';source=workspace/'input/source'
        source.mkdir(parents=True);(workspace/'work').mkdir();(workspace/'output').mkdir()
        for path in checked_inputs(public,metadata):shutil.copy2(path,source/path.name)
        shutil.copy2(public/'case.json',workspace/'input/case.json')
        shutil.copy2(public/'logs/target-failure.log',workspace/'input/initial-build.log')
        dscs=list(source.glob('*.dsc'))
        if len(dscs)!=1:raise ValueError('expected_one_original_dsc')
        with (workspace/'output/extraction.log').open('wb') as log:
            subprocess.run(['dpkg-source','-x',str(dscs[0]),str(workspace/'work/repo')],
                stdout=log,stderr=subprocess.STDOUT,timeout=300,check=True,env=child_environment())
        shutil.copytree(workspace/'work/repo',workspace/'original-source',symlinks=True)
        for path in (workspace/'input').rglob('*'):
            if path.is_file():path.chmod(0o444)
        case_rows.append({**row,'order':index,'workspace':str(workspace),'profile':profile,
                          'initial_tree':inventory(workspace/'work/repo'),
                          'initial_exact_tree':exact_inventory(workspace/'work/repo')})
        if selected['repair_protocol']=='agent-feedback-v2':
            from .acceptance import default_manifest
            initial_hash=hashlib.sha256(json.dumps(case_rows[-1]['initial_tree'],sort_keys=True).encode()).hexdigest()
            case_rows[-1]['acceptance_manifest']=default_manifest(cid,initial_hash)
            save(run/'acceptance'/f'{cid}.json',case_rows[-1]['acceptance_manifest'])
        progress.append({'case_id':cid,'phase':'prepared'})
        print('PREPARED '+cid,flush=True)
    config={'schema':'evident.official10.v1',**selected,'key_file':str(key_file) if key_file else None,'cases':case_rows,
            'agent_zip_sha256':sha(run/'agent.zip'),'dataset':str(dataset)}
    if model_profile:config['model_profile_sha256']=sha(run/'model-profile.json')
    save(run/'run-config.json',config);save(run/'progress.json',progress);save(run/'results.json',[])
    pins={}
    for base in (run/'agent',run/'implementation'):
        for path in base.rglob('*'):
            if path.is_file():pins[path.relative_to(run).as_posix()]=sha(path)
    for name in ('run-config.json','case-list.csv','agent.zip'):pins[name]=sha(run/name)
    if model_profile:pins['model-profile.json']=sha(run/'model-profile.json')
    for row in case_rows:
        ws=Path(row['workspace'])
        for base in (ws/'input',ws/'original-source'):
            for path in base.rglob('*'):
                if path.is_file() and not path.is_symlink():pins[path.relative_to(run).as_posix()]=sha(path)
    for path in (run/'acceptance').glob('*.json'):pins[path.relative_to(run).as_posix()]=sha(path)
    trees={base.relative_to(run).as_posix():exact_inventory(base)
           for base in (run/'agent',run/'implementation',
                        *(Path(row['workspace'])/name for row in case_rows for name in ('input','original-source')))}
    save(run/'freeze.json',{'files':pins,'trees':trees,'prepared_at':time.strftime('%Y-%m-%dT%H:%M:%S%z')})
    return check_ready(run)


def check_ready(run):
    run=Path(run);freeze=verify_freeze(run)
    config=json.loads((run/'run-config.json').read_text(encoding='utf-8'));check_selection(config['cases'])
    progress={row['case_id']:row for row in json.loads((run/'progress.json').read_text(encoding='utf-8'))} if (run/'progress.json').exists() else {}
    for row in config['cases']:
        if progress.get(row['case_id'],{}).get('phase')=='prepared':verify_prepared_case(row)
    selected=model_settings(config)
    if config.get('model_profile_sha256'):
        profile=json.loads((run/'model-profile.json').read_text(encoding='utf-8'))
        checked_profile={**selected,**profile} if selected['provider']=='official' else profile
        profile_key=profile.get('key_file',config['key_file']) if selected['provider']=='official' else profile.get('key_file')
        if sha(run/'model-profile.json')!=config['model_profile_sha256'] or model_settings(checked_profile)!=selected or profile_key!=config['key_file']:
            raise ValueError('frozen_model_profile_mismatch')
    missing=[name for name in ('dpkg-source','git','tar','xz','docker') if not shutil.which(name)]
    if selected['cpuset_cpus'] and not shutil.which('taskset'):missing.append('taskset')
    cpus=set()
    for part in (selected['cpuset_cpus'] or '').split(','):
        if not part:continue
        bounds=list(map(int,part.split('-')));cpus.update(range(bounds[0],bounds[-1]+1))
    cpu_ok=not cpus or cpus.issubset(os.sched_getaffinity(0))
    if selected.get('key_env'):
        key_ok=hasattr(os,'memfd_create') and bool(os.environ.get(selected['key_env'],'').strip())
    else:
        key=Path(config['key_file'])
        key_ok=key.is_file() and not key.is_symlink() and key.stat().st_size>0 and (selected['provider']=='official' or not key.stat().st_mode&0o077)
    for row in config['cases']:official.verify_profile(row['profile'])
    feedback_ready=feedback_entry_ready(run,config)
    adapter=run/'agent/src/official_provider.py'
    model_ready=selected['provider']!='official' or (adapter.is_file() and not adapter.is_symlink() and adapter.stat().st_size>0)
    chat_ready=selected.get('model_protocol')!='chat_completions' or local_chat_ready(run)
    return {'ready':not missing and key_ok and cpu_ok and feedback_ready and model_ready and chat_ready and sys.version_info>=(3,11),'cases':len(config['cases']),
            'frozen_files':len(freeze['files']),'missing_tools':missing,'credential_present_secure':bool(key_ok),
            'stopped':(run/'STOP').exists(),'provider':selected['provider'],'model':selected['model'],
            'endpoint':selected['endpoint'],'billing_mode':selected['billing_mode'],
            'cpu_quota':selected['cpu_quota'],'cpuset_cpus':selected['cpuset_cpus'],'cpu_available':cpu_ok,
            'repair_rounds':config.get('repair_rounds',1),
            'repair_protocol':config.get('repair_protocol','legacy-single'),
            'feedback_backend_ready':feedback_ready,
            'official_model_adapter_ready':model_ready,
            'local_chat_adapter_ready':chat_ready,
            'model_requests_this_check':0,'case_builds_this_check':0}


def cancel_process_tree(process):
    # 监督入口的 worker 有独立进程组，需记录并终止完整子树。
    parents={};starts={}
    for path in Path('/proc').glob('[0-9]*/stat'):
        try:
            rest=path.read_text().rsplit(')',1)[1].split();pid=int(path.parent.name)
            parents[pid]=int(rest[1]);starts[pid]=rest[19]
        except (OSError,ValueError,IndexError):continue
    descendants=[process.pid]
    for parent in descendants:descendants.extend(pid for pid,ppid in parents.items() if ppid==parent and pid not in descendants)
    for pid in reversed(descendants):
        try:
            now=Path('/proc')/str(pid)/'stat'
            if now.read_text().rsplit(')',1)[1].split()[19]==starts.get(pid):os.kill(pid,signal.SIGKILL)
        except (OSError,IndexError):pass
    process.wait(timeout=10)


def cleanup_phase(output):
    for path in Path(output).rglob('job.json'):
        row=json.loads(path.read_text());job=row.get('job','')
        if not re.fullmatch('[a-f0-9]{32}',job) or row.get('docker_host')!=official.SOCKET:
            raise ValueError('invalid_scoped_cleanup_identity')
        env=dict(child_environment(),DOCKER_HOST=official.SOCKET)
        ids=subprocess.run(['docker','ps','-q','--filter','label=evident.baseline.official='+job],
                           env=env,capture_output=True,text=True,timeout=10,check=True).stdout.split()
        if ids:subprocess.run(['docker','kill',*ids],env=env,capture_output=True,timeout=10,check=True)


def phase(run, command, cwd, environment, log, output, timeout):
    started=time.monotonic()
    from .outcome_bridge import phase_fds
    inherited=phase_fds(environment)
    with Path(log).open('wb') as stream:
        process=subprocess.Popen(command,cwd=cwd,env=environment,stdout=stream,stderr=subprocess.STDOUT,start_new_session=True,pass_fds=inherited)
        try:
            while process.poll() is None:
                if (run/'STOP').exists():raise InterruptedError('user_stop')
                if time.monotonic()-started>timeout:raise TimeoutError('phase_timeout')
                time.sleep(.25)
            return process.returncode
        finally:
            if process.poll() is None:cancel_process_tree(process)
            cleanup_phase(output)


def execute(run):
    run=Path(run)
    if not execution_allowed(run,True):return {'status':'stopped','model_requests':0,'case_builds':0}
    ready=check_ready(run)
    if not ready['ready']:raise ValueError('run_not_ready')
    config=json.loads((run/'run-config.json').read_text(encoding='utf-8'))
    with model_credential(config) as token_file:
        return _execute(run,config,token_file)


def _execute(run,config,token_file):
    if config.get('repair_rounds',1)>1 and config.get('repair_protocol') not in ('agent-feedback-v1','agent-feedback-v2'):
        raise ValueError('retired_outer_protocol_prepare_new_run')
    progress=json.loads((run/'progress.json').read_text(encoding='utf-8'));results=json.loads((run/'results.json').read_text(encoding='utf-8'))
    env=agent_environment(run,config,token_file=token_file)
    for row,state in zip(config['cases'],progress):
        if not execution_allowed(run,True):break
        if not pending_case(state):continue
        cid=row['case_id'];workspace=Path(row['workspace']);out=workspace.parent
        verify_freeze(run)
        verify_prepared_case(row)
        record={'case_id':cid,'model':config['model'],'official_status':'not_submitted'}
        def mark(value):state['phase']=value;save(run/'progress.json',progress)
        try:
            mark('baseline_running')
            base=[sys.executable,'-B','-m','tools.evident_eval.official','--case-id',cid,
                  '--bundle',row['profile']['bundle_root'],'--validate']
            if row['profile'].get('failure_capture'):
                from .official_feedback_v2 import environment_identity
                from .official_feedback import candidate_hash
                capture={**row['profile']['failure_capture'],'environment':environment_identity(row['profile']),
                         'candidate_hash':candidate_hash(workspace/'work/repo')}
                save(out/'baseline-capture-config.json',capture)
                base+=['--capture-config',str(out/'baseline-capture-config.json')]
            limit=official.verify_profile(row['profile'])['build']['timeout_seconds']+240
            phase(run,[*base,'--output',str(out/'baseline')],run/'implementation',env,out/'baseline-console.log',out/'baseline',limit)
            baseline=json.loads((out/'baseline/feedback.json').read_text(encoding='utf-8'));record['baseline']=baseline
            if baseline['status']!='build_failed':record['status']='baseline_already_passes' if baseline['status']=='success' else 'environment_blocked'
            elif config.get('repair_protocol') in ('agent-feedback-v1','agent-feedback-v2'):
                def round_mark(event):
                    state.update(event);save(run/'progress.json',progress)
                record.update(run_feedback_episode(run,row,config,baseline,env,round_mark))
            else:
                mark('agent_running');env['BB_WORKSPACE']=str(workspace)
                agent_command=[sys.executable,'-B','-m','src.main']
                if config.get('cpuset_cpus'):agent_command=['taskset','--cpu-list',config['cpuset_cpus'],*agent_command]
                rc=phase(run,agent_command,run/'agent',env,out/'agent-console.log',workspace/'output',config.get('agent_seconds',1200)+50)
                result_file=workspace/'output/case-result.json'
                if not result_file.is_file():record.update(status='agent_failed',agent_exit_code=rc)
                else:
                    agent=json.loads(result_file.read_text(encoding='utf-8'));record['agent']=agent
                    if agent.get('candidate_status')!='modified':record['status']='no_candidate_change'
                    else:
                        mark('candidate_running')
                        phase(run,[*base,'--workspace',str(workspace),'--output',str(out/'candidate')],
                              run/'implementation',env,out/'candidate-console.log',out/'candidate',limit)
                        candidate=json.loads((out/'candidate/feedback.json').read_text(encoding='utf-8'));record['candidate']=candidate
                        record['status']='target_build_verified_pending_review' if candidate['status']=='success' else 'candidate_not_verified'
                        record['pending_checks']=['functional','abi','source_regression','patch_review']
            save(out/'result.json',record);results.append(record);save(run/'results.json',results);mark('completed')
        except BaseException as error:
            state['error_type']=type(error).__name__;save(run/'progress.json',progress)
            (run/'STOP').write_text('Interrupted stage preserved; review before resuming.\n')
            raise
    return {'status':'stopped' if (run/'STOP').exists() else 'finished','completed_cases':len(results),'selected_cases':10}


def verify_prepared_case(row):
    tree=Path(row['workspace'])/'work/repo'
    if 'initial_exact_tree' in row:
        try:matched=not any(p.is_symlink() for p in (tree,*tree.parents)) and exact_inventory(tree)==row['initial_exact_tree']
        except (OSError,ValueError):matched=False
    else:matched=inventory(tree)==row['initial_tree']
    if not matched:raise ValueError('prepared_candidate_changed:'+row['case_id'])


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--run',type=Path,required=True)
    mode=p.add_mutually_exclusive_group(required=True)
    mode.add_argument('--prepare',action='store_true');mode.add_argument('--check-ready',action='store_true')
    mode.add_argument('--preflight',action='store_true');mode.add_argument('--execute',action='store_true')
    p.add_argument('--repo',type=Path);p.add_argument('--dataset',type=Path);p.add_argument('--selection',type=Path)
    p.add_argument('--agent-zip',type=Path);p.add_argument('--key-file')
    p.add_argument('--credential-stdin',action='store_true',help='本地 key_env 配置：从标准输入读取临时 JSON 凭据，不保存密钥。')
    p.add_argument('--model-profile',type=Path,
                   help='可选模型配置文件；新批次默认 official，读取 BB_MODEL_*。本地模型需显式指定 profile。')
    args=p.parse_args();run=args.run.resolve()
    if args.execute and not execution_allowed(run,True):print('STOPPED: no model requests or builds.');return 0
    credential_context=contextlib.nullcontext()
    if args.credential_stdin:
        profile=args.model_profile if args.prepare else run/'run-config.json'
        if profile is None:p.error('credential-stdin requires a local model profile')
        credential_context=stdin_credential(json.loads(profile.read_text(encoding='utf-8')),sys.stdin)
    with credential_context:return _main_args(args,run,p)


def _main_args(args,run,p):
    if args.prepare:
        if not all((args.repo,args.dataset,args.selection,args.agent_zip)):p.error('prepare requires repo, dataset, selection, agent-zip')
        result=prepare(args.repo,args.dataset,args.selection,args.agent_zip,run,args.key_file,model_profile=args.model_profile)
    elif args.check_ready:result=check_ready(run)
    else:
        import fcntl
        with (run/'runtime.lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            if args.execute:result=execute(run)
            else:
                check_ready(run);config=json.loads((run/'run-config.json').read_text(encoding='utf-8'))
                output=run/('readiness-preflight-'+time.strftime('%Y%m%dT%H%M%S'))
                receipts=[official.preflight(row['profile'],output/row['case_id']) for row in config['cases']]
                result={'passed':len(receipts),'cases':10,'model_requests':0,'case_builds':0};save(output/'summary.json',result)
    print(json.dumps(result,ensure_ascii=False,indent=2));return 0


if __name__=='__main__':sys.exit(main())
