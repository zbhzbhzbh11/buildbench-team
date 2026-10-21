"""Single-writer host queue. No diagnosis and no host-written repair patches."""
import argparse, csv, datetime, hashlib, json, os, pathlib, shutil, subprocess, sys, tempfile, zipfile
from .source import prepare_case, export_worktree, export_original_source, make_bundle, save, sha, inventory, clean_replay
from .environment import load_cases, normalize_arch
REPO=pathlib.Path(__file__).resolve().parents[2]
ROOT=REPO.parents[1] if len(REPO.parents)>1 else REPO.parent
SOURCE_EXPORT_CASE_FAILURES={
    'source_command_failed','expected_one_export_dsc','package_identity_changed','dsc_checksum_mismatch',
    'missing_source_files','roundtrip_file_or_mode_changed','patch_sequence_changed'
}

def git(*args):
    marker=REPO/'.git';d=marker.read_text(encoding='utf-8-sig').strip().split(': ',1)[1]
    if d.startswith('D:'):d='/mnt/d'+d[2:]
    return subprocess.check_output(['git','--git-dir='+d,'--work-tree='+str(REPO),*args],cwd=REPO).decode().strip()
def selected_provider(config):
    provider=config.get('provider')
    if provider is None:return {'name':'deepseek'}
    if not isinstance(provider,dict):raise ValueError('provider_config_invalid')
    return provider

def provider_parameters(config):
    provider=selected_provider(config)
    if provider['name']=='deepseek':return {}
    if provider['name']!='longcat' or provider.get('model')!='LongCat-2.0' or provider.get('protocol')!='responses':
        raise ValueError('provider_config_invalid')
    endpoint=provider.get('endpoint')
    if endpoint!='https://api.longcat.chat/openai/v1/responses':raise ValueError('provider_config_invalid')
    pricing=config.get('pricing',{})
    if pricing.get('currency')!='CNY' or pricing.get('uncached_input_cny_per_m')!=2 or pricing.get('cached_input_cny_per_m')!=0.04 or pricing.get('output_cny_per_m')!=8:
        raise ValueError('provider_pricing_invalid')
    return {'endpoint':endpoint,'model':'LongCat-2.0','input_cny_per_m':'2',
            'cached_input_cny_per_m':'0.04','output_cny_per_m':'8'}

def credentials(config=None):
    provider=selected_provider(config or {})
    if provider['name']=='longcat':
        if provider.get('model')!='LongCat-2.0' or provider.get('protocol')!='responses':raise ValueError('configured_profile_changed')
        key=os.environ.get('LONGCAT_API_KEY','')
        if not key:raise ValueError('credential_unavailable')
        return key
    if provider['name']!='deepseek':raise ValueError('provider_not_supported')
    import re,shlex
    p=pathlib.Path.home()/'.config/buildbench';text=(p/'deepseek-env.sh').read_text(encoding='utf-8-sig')
    for name,value in [('BB_DEV_MODEL_NAME','deepseek-flash'),('BB_DEV_MODEL_BASE_URL','https://api.deepseek.com')]:
        m=re.search(r'^\s*(?:export\s+)?'+name+'=(.*)$',text,re.M)
        if not m or shlex.split(m[1],comments=True)!=[value]:raise ValueError('configured_profile_changed')
    return (p/'deepseek.key').read_text(encoding='utf-8-sig').strip()

def provider_environment(config,key):
    provider=selected_provider(config)
    env={'EVIDENT_PROVIDER':provider['name']}
    if provider['name']=='longcat':
        provider_parameters(config)
        env.update(LONGCAT_API_KEY=key,LONGCAT_MODEL='LongCat-2.0',
            LONGCAT_RESPONSES_URL=provider['endpoint'],LONGCAT_INPUT_CNY_PER_M='2',
            LONGCAT_CACHED_INPUT_CNY_PER_M='0.04',LONGCAT_OUTPUT_CNY_PER_M='8')
        env.pop('DEEPSEEK_API_KEY',None)
    else:env['DEEPSEEK_API_KEY']=key
    return env
def package_path(run):
    config=json.loads((run/'run-config.json').read_text(encoding='utf-8-sig'))
    return run/config.get('agent_package','agent-0.1.0.zip')

def evaluation_cases(config,run):
    value=config.get('case_manifest')
    path=pathlib.Path(value) if value else REPO/'docs/evident-buildbench/fixed24.json'
    if not path.is_absolute():path=pathlib.Path(run)/path
    if config.get('case_manifest_sha256') and sha(path)!=config['case_manifest_sha256']:
        raise ValueError('case_manifest_identity_changed')
    return load_cases(path)

def evaluation_scope(config,pilot):
    if not config.get('case_manifest'):
        return config.get('pilot_run_id','pilot') if pilot else 'fixed24'
    import re
    scope=config.get('result_scope','')
    if not isinstance(scope,str) or not re.fullmatch(r'[a-z0-9][a-z0-9-]*',scope) or scope=='fixed24':
        raise ValueError('custom_cases_require_separate_result_scope')
    return scope+'-pilot' if pilot else scope
def budget_ledger_path(run,config):
    path=pathlib.Path(config.get('ledger_path',pathlib.Path(run)/'model-ledger.json'))
    return path if path.is_absolute() else pathlib.Path(run)/path
def snapshot(run,native):
    package=package_path(run);dest=native/('agent-'+sha(package)[:16])
    if not dest.exists():
        dest.mkdir(parents=True)
        with zipfile.ZipFile(package) as z:z.extractall(dest)
    with zipfile.ZipFile(package) as z:
        for name in z.namelist():
            if not name.endswith('/') and (dest/name).read_bytes()!=z.read(name):raise ValueError('snapshot_package_mismatch')
    return dest
def frozen_output_limit(config, freeze_config=None):
    """Keep old runs at 16k; one separately frozen seq/core host-only supplement.

    This changes the transport's output allowance, not Agent tools or strategy.
    The original experiment, qualified ZIP and shared ledger remain identifiable.
    """
    profile = config.get('output_limit_supplement')
    original_profile = (freeze_config or {}).get('output_limit_supplement')
    if profile is None and original_profile is None:
        return 16000
    if not isinstance(profile, dict) or freeze_config is None or profile != original_profile:
        raise ValueError('frozen_output_supplement_changed')
    ids = {'launchpad-jammy-arm64-amd64-libbpp-seq-3d3d20403502',
           'launchpad-jammy-arm64-amd64-libbpp-core-13069fd09280'}
    if (profile.get('profile') != 'seq-core-whole-file-v1'
            or len(config['case_ids']) != 2 or set(config['case_ids']) != ids
            or config.get('result_scope') != 'deepseek-seq-core-output-supplement'
            or config['mode'] != 'development'
            or config.get('provider') != {'name': 'deepseek', 'model': 'deepseek-flash',
                'protocol': 'responses', 'endpoint': 'https://api.deepseek.com/responses'}
            or config.get('controlled_runtime', {}).get('delivery_policy') != 'after_delivery'
            or config['controlled_runtime'].get('agent_total_seconds') != 1200):
        raise ValueError('invalid_output_supplement_scope')
    parent_path = pathlib.Path(profile.get('parent_freeze', ''))
    if not parent_path.is_file() or sha(parent_path) != profile.get('parent_freeze_sha256'):
        raise ValueError('output_supplement_parent_changed')
    parent = json.loads(parent_path.read_text(encoding='utf-8-sig'))
    if (parent.get('frozen') is not True or parent.get('max_output_tokens') != 16000
            or parent.get('output_limit_supplement') is not None
            or not ids.issubset(parent.get('case_ids', []))
            or any(parent.get(field) != config.get(field) for field in
                ('package_sha256', 'ledger_path', 'provider', 'source_archive',
                 'source_archive_sha256', 'hosted_smoke_receipt', 'hosted_smoke_receipt_sha256'))):
        raise ValueError('output_supplement_parent_identity_mismatch')
    return 196608


def require_freeze(config,package,case_ids,current_commit,freeze_config=None):
    if config.get('frozen') is not True:raise ValueError('evaluation_requires_freeze')
    if config.get('code_commit')!=current_commit or config.get('package_sha256')!=sha(package) or config.get('case_ids')!=case_ids:raise ValueError('frozen_identity_mismatch')
    if config.get('mode') not in ('competition','development'):raise ValueError('frozen_mode_invalid')
    expected={'max_tool_rounds_per_attempt':30,'max_output_tokens':frozen_output_limit(config,freeze_config),
              'timeout_seconds':180,'transport_retries':2,'stagnation_rounds':7}
    if any(config.get(k)!=v for k,v in expected.items()):raise ValueError('frozen_parameters_changed')
    deferred=config.get('controlled_runtime',{}).get('delivery_policy')=='after_delivery'
    if config['max_build_attempts']!=(3 if config['mode']=='development' and not deferred else 0):raise ValueError('frozen_build_parameters_changed')
    if freeze_config is not None and freeze_config.get('ledger_path')!=config.get('ledger_path'):raise ValueError('frozen_ledger_path_changed')
    if config.get('case_manifest') or (freeze_config or {}).get('case_manifest'):
        if freeze_config is None:raise ValueError('frozen_custom_identity_missing')
        for field in ('case_manifest','case_manifest_sha256','build_profiles','build_profiles_sha256',
                      'source_archive','source_archive_sha256','result_scope'):
            if field not in config or field not in freeze_config or config[field]!=freeze_config[field]:
                raise ValueError('frozen_custom_identity_changed:'+field)
def recover_completed(workspace,cid):
    p=workspace/'output/case-result.json'
    if not p.is_file():raise ValueError('partial_agent_preserved_requires_recovery_audit:'+cid)
    result=json.loads(p.read_text(encoding='utf-8-sig'))
    if result.get('case_id')!=cid or not result.get('model_status'):raise ValueError('completed_result_invalid')
    return result
def finish_export(workspace,native,scope,cid):
    attempts=sorted((native/scope).glob(cid+'-export-*'))
    for p in attempts:
        audit=p/'source-audit.json'
        if audit.is_file():
            a=json.loads(audit.read_text(encoding='utf-8-sig'))
            h=hashlib.sha256(json.dumps(inventory(workspace/'work/repo'),sort_keys=True).encode()).hexdigest()
            if a['candidate_hash']!=h:raise ValueError('completed_candidate_changed')
            return a
    # Preserve a partial export and create an additional export attempt; never rerun the Agent.
    destination=native/scope/(cid+'-export-%03d'%(len(attempts)+1))
    try:
        return export_worktree(workspace,destination)
    except ValueError as exc:
        message=str(exc);code=message.split(':',1)[0]
        if code not in SOURCE_EXPORT_CASE_FAILURES:raise
        log=message.split(':',1)[1] if code=='source_command_failed' else str(destination/('roundtrip.log' if code.startswith('roundtrip') or code.startswith('patch_sequence') else 'source-build.log'))
        return {'status':'failed','error':code,'message':message,'log':log}

def record_source_export(result,workspace,native,scope,cid):
    export=finish_export(workspace,native,scope,cid);result['source_export']=export
    result['source_validation']=export['status']
    if export['status']=='verified':
        result['bundle_export']=export;result['bundle_source_origin']='candidate'
    else:
        result['bundle_export']=export_original_source(workspace,native/scope/(cid+'-original-export'))
        result['bundle_source_origin']='original_fallback'
    return result
def stage_agent(run):
    import re
    config=json.loads((run/'run-config.json').read_text(encoding='utf-8-sig'))
    if config['frozen']:raise ValueError('cannot_change_frozen_agent')
    agent=REPO/'agents/evident-buildbench';version=re.search(r'^  version:\s*"([0-9.]+)"',(agent/'agent.yaml').read_text(encoding='utf-8-sig'),re.M)[1]
    dest=run/('submission-source-'+version)
    if dest.exists():raise ValueError('preserve_existing_submission_stage')
    dest.mkdir(parents=True)
    for name in ['agent.yaml','requirements.lock','README.md']:shutil.copy2(agent/name,dest/name)
    shutil.copytree(agent/'src',dest/'src',ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
    config.update(agent_version=version,agent_package='agent-'+version+'.zip',pilot_run_id='pilot-'+version)
    save(run/'run-config.json',config)
    return dest
def smoke(run,native):
    agent=snapshot(run,native);config=json.loads((run/'run-config.json').read_text(encoding='utf-8-sig'));root=native/('smoke-'+config.get('agent_version','0.1.0'));(root/'input').mkdir(parents=True);(root/'work/repo').mkdir(parents=True);(root/'output').mkdir()
    save(root/'input/case.json',{'case_id':'generic-smoke','platform':{'source_arch':'aarch64','target_arch':'x86_64'},'release':{'version':'synthetic-smoke'}})
    (root/'work/repo/message.py').write_text('def message():\n    return "Helo"\n')
    (root/'input/initial-build.log').write_text('test_message.py:1: AssertionError: expected message() == "Hello" but got "Helo". Read message.py, correct this spelling, then finish.\n')
    key=credentials(config)
    env={**os.environ,'BB_WORKSPACE':str(root),'EVIDENT_LEDGER':str(budget_ledger_path(run,config))}
    model_env=provider_environment(config,key)
    if model_env['EVIDENT_PROVIDER']=='longcat':env.pop('DEEPSEEK_API_KEY',None)
    env.update(model_env)
    entry_config=root/'entrypoint-config.json'
    save(entry_config,{'mode':'development','agent_timeout_seconds':1200,'model_timeout_seconds':600})
    with (run/'smoke-entrypoint.log').open('wb') as f:
        proc=subprocess.run([sys.executable,'-m','src.main','--run-config',str(entry_config)],cwd=agent,env=env,stdout=f,stderr=subprocess.STDOUT,timeout=1800)
    result=json.loads((root/'output/case-result.json').read_text(encoding='utf-8-sig'));protocol=json.loads((root/'output/agent-result.json').read_text(encoding='utf-8-sig'))
    actual=(root/'work/repo/message.py').read_text(encoding='utf-8-sig');compile(actual,'message.py','exec');ns={};exec(actual,ns)
    passed=proc.returncode==0 and result['model_status']=='completed' and ns['message']()=='Hello' and result['candidate_status']=='modified'
    report={'passed':passed,'exit_code':proc.returncode,'result':result,'protocol':protocol,'workspace':str(root),'package_sha256':sha(package_path(run))}
    if (run/'smoke-report.json').exists() and not (run/'smoke-0.1.0-report.json').exists():shutil.copy2(run/'smoke-report.json',run/'smoke-0.1.0-report.json')
    save(run/('smoke-'+config.get('agent_version','0.1.0')+'-report.json'),report);save(run/'smoke-report.json',report)
    if not passed:raise ValueError('real_smoke_not_passed')
    print('real smoke passed',result['budget'],flush=True)
def freeze(run,native,mode):
    config=json.loads((run/'run-config.json').read_text(encoding='utf-8-sig'))
    if config['frozen']:raise ValueError('configuration_already_frozen')
    config.update(frozen=True,mode=mode,code_commit=git('rev-parse','HEAD'),package_sha256=sha(package_path(run)),
                  native_root=str(native),max_build_attempts=3 if mode=='development' else 0,max_tool_rounds_per_attempt=30,stagnation_rounds=7,
                  per_case_cost_limit=None,build_timeout_seconds=3600)
    config.setdefault('ledger_path',str((run/'model-ledger.json').resolve()))
    if config.get('case_manifest'):
        evaluation_scope(config,False)
        path=pathlib.Path(config['case_manifest'])
        if not path.is_absolute():path=run/path
        config['case_manifest_sha256']=sha(path)
        if list(evaluation_cases(config,run))!=config['case_ids']:raise ValueError('case_manifest_order_mismatch')
        config['build_profiles_sha256']=hashlib.sha256(json.dumps(config.get('build_profiles',{}),sort_keys=True).encode()).hexdigest()
        if not config.get('source_archive'):raise ValueError('custom_cases_require_source_archive')
        archive=pathlib.Path(config['source_archive'])
        if not archive.is_absolute():archive=run/archive
        config['source_archive_sha256']=sha(archive)
        config.setdefault('build_profiles',{})
    config['mode_reason']='Native Linux/Docker and target images available; generic apt-based host builder, not official frozen dependency environment. Environment faults recorded separately.' if mode=='development' else 'Only partial locked development environments available; competition one-pass mode, official webpage validates all final trees.'
    save(run/'run-config.json',config);save(run/'freeze.json',config)
    save(run/'pending.json',{cid:{'status':'pending'} for cid in config['case_ids']})
    return config
def run_cases(run,native,ids,pilot=False):
    if json.loads((pathlib.Path(run)/'run-config.json').read_text(encoding='utf-8-sig')).get('controlled_runtime'):
        from .controlled_runtime import run_cases as controlled_cases
        return controlled_cases(run,native,ids,pilot=pilot)
    agent=snapshot(run,native);sys.path.insert(0,str(agent))
    from src.case_adapter import CaseContext
    from src.controller import AutoRepairClient
    from src.budget import Ledger
    from src.provider import Provider
    from .validator import Builder
    config=json.loads((run/'run-config.json').read_text(encoding='utf-8-sig'));cases=evaluation_cases(config,run)
    ledger=Ledger(budget_ledger_path(run,config),30)
    if config.get('build_profiles_sha256') and hashlib.sha256(json.dumps(config.get('build_profiles',{}),sort_keys=True).encode()).hexdigest()!=config['build_profiles_sha256']:
        raise ValueError('build_profile_identity_changed')
    if not pilot:
        freeze_config=json.loads((run/'freeze.json').read_text(encoding='utf-8-sig'))
        require_freeze(config,package_path(run),list(cases),git('rev-parse','HEAD'),freeze_config)
    if config.get('source_archive_sha256'):
        archive=pathlib.Path(config['source_archive'])
        if not archive.is_absolute():archive=run/archive
        if sha(archive)!=config['source_archive_sha256']:raise ValueError('source_archive_identity_changed')
    scope=evaluation_scope(config,pilot);status_path=run/(scope+'-results.json');rows=json.loads(status_path.read_text(encoding='utf-8-sig')) if status_path.exists() else []
    key=credentials(config)
    for cid in ids:
        if any(x['case_id']==cid for x in rows):continue
        workspace=native/scope/cid
        if workspace.exists():
            result=recover_completed(workspace,cid);before=json.loads((workspace/'output/host-start.json').read_text(encoding='utf-8-sig'))['budget_before']
        else:
            archive=pathlib.Path(config.get('source_archive',ROOT/'数据集/buildbench-development-cases-v0.1.zip'))
            if not archive.is_absolute():archive=run/archive
            prepare_case(archive,cases[cid],workspace)
            before=ledger.summary();mode=config['mode'] if config['frozen'] else 'development'
            save(workspace/'output/host-start.json',{'budget_before':before,'code_commit':git('rev-parse','HEAD'),'scope':scope})
            target=normalize_arch(cases[cid]['platform']['target_arch'])
            environment=config.get('build_profiles',{}).get(target)
            if config.get('case_manifest') and mode=='development' and environment is None:raise ValueError('custom_case_target_profile_missing')
            context=CaseContext.load(workspace,mode);builder=Builder(workspace,cases[cid],run,timeout=config.get('build_timeout_seconds',3600),environment=environment) if mode=='development' else None
            provider=Provider(key,ledger,workspace/'output/wire',retries=config['transport_retries'],max_output=config['max_output_tokens'],timeout=config['timeout_seconds'],**provider_parameters(config))
            client=AutoRepairClient(context,provider,max_rounds=config['max_tool_rounds_per_attempt'],max_builds=config.get('max_build_attempts') or 3,feedback_backend=builder)
            result=client.run()
        after=ledger.summary();result.update(direction=cases[cid]['platform']['direction'],code_commit=config.get('code_commit',git('rev-parse','HEAD')),
            http_calls=after['http_calls']-before['http_calls'],cost_cny=round(after['spent_cny']-before['spent_cny'],8),reserved_cny=round(after['reserved_cny']-before['reserved_cny'],8),
            workspace=str(workspace),official_status='not_submitted',original_control='public historical failure log; local same-environment original control absent')
        save(workspace/'output/case-result.json',result)
        result['clean_replay']=clean_replay(workspace,workspace/'output/clean-replay')
        record_source_export(result,workspace,native,scope,cid)
        rows.append(result);save(status_path,rows);save(workspace/'output/case-result.json',result)
        save(run/'ledger-summary.json',after)
        print(scope,cid,result['model_status'],result['candidate_status'],result['build_status'],result['http_calls'],result['cost_cny'],flush=True)
        if not pilot:
            pending=json.loads((run/'pending.json').read_text(encoding='utf-8-sig'));pending[cid]={'status':'terminal','model_status':result['model_status']};save(run/'pending.json',pending)
        if result['model_status']=='budget_exhausted':break
    return rows
def bundle(run,native):
    config=json.loads((run/'run-config.json').read_text(encoding='utf-8-sig'));rows=json.loads((run/'fixed24-results.json').read_text(encoding='utf-8-sig'))
    if len(rows)!=24 or {x['case_id'] for x in rows}!=set(config['case_ids']):raise ValueError('fixed24_incomplete')
    exports=[(x['case_id'],x.get('bundle_export') or x['source_export']) for x in rows]
    path=ROOT/'submissions/development-validation'/run.name/(run.name+'.zip')
    result=make_bundle(exports,path)
    result['original_fallback_case_ids']=[x['case_id'] for x in rows if x.get('bundle_source_origin')=='original_fallback']
    save(run/'bundle.json',result);print(result,flush=True)
def main():
    p=argparse.ArgumentParser();p.add_argument('action',choices=['stage','smoke','pilot','freeze','evaluate','bundle']);p.add_argument('--run',type=pathlib.Path,required=True);p.add_argument('--mode',choices=['competition','development'],default='development');args=p.parse_args()
    run=args.run.resolve();native=pathlib.Path.home()/run.name;native.mkdir(exist_ok=True)
    if args.action=='stage':print(stage_agent(run))
    elif args.action=='smoke':smoke(run,native)
    elif args.action=='freeze':freeze(run,native,args.mode)
    elif args.action=='bundle':bundle(run,native)
    else:
        config=json.loads((run/'run-config.json').read_text(encoding='utf-8-sig'));run_cases(run,native,config['pilot_case_ids'] if args.action=='pilot' else config['case_ids'],args.action=='pilot')
if __name__=='__main__':main()
