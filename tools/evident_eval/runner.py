"""Single-writer host queue. No diagnosis and no host-written repair patches."""
import argparse, csv, datetime, hashlib, json, os, pathlib, shutil, subprocess, sys, tempfile, zipfile
from .source import prepare_case, export_worktree, export_original_source, make_bundle, save, sha, inventory, clean_replay
from .model_config import local_settings, bb_environment, memory_token, local_chat_ready
REPO=pathlib.Path(__file__).resolve().parents[2]
def workspace_root(repo):
    repo=pathlib.Path(repo)
    return next((p for p in repo.parents if (p/'数据集').is_dir() and (p/'文档').is_dir()),repo.parent)
ROOT=workspace_root(REPO)
SOURCE_EXPORT_CASE_FAILURES={
    'source_command_failed','expected_one_export_dsc','package_identity_changed','dsc_checksum_mismatch',
    'missing_source_files','roundtrip_file_or_mode_changed','patch_sequence_changed'
}

def git(*args):
    marker=REPO/'.git';d=marker.read_text().strip().split(': ',1)[1] if marker.is_file() else str(marker)
    if d.startswith('D:'):d='/mnt/d'+d[2:]
    return subprocess.check_output(['git','--git-dir='+d,'--work-tree='+str(REPO),*args],cwd=REPO).decode().strip()
def selected_provider(config):
    provider=config.get('provider')
    if provider is None:return {'name':'deepseek'}
    if not isinstance(provider,dict):raise ValueError('provider_config_invalid')
    return provider

def chat_settings(config):
    provider=selected_provider(config)
    source={**provider,'provider':provider['name'],'model_protocol':'chat_completions'}
    for field in ('billing_mode','https_proxy'):
        if field in config:source[field]=config[field]
    if 'transport_retries' in config:source['timeout_retries']=config['transport_retries']
    pricing=config.get('pricing',{})
    if pricing:
        if pricing.get('currency')!='CNY':raise ValueError('provider_pricing_invalid')
        for target,field in (('input_cny_per_m','uncached_input_cny_per_m'),
                             ('cached_input_cny_per_m','cached_input_cny_per_m'),('output_cny_per_m','output_cny_per_m')):
            if field in pricing:source[target]=pricing[field]
    return local_settings(source)

def provider_parameters(config):
    provider=selected_provider(config)
    if provider['name']=='deepseek':
        if provider.get('model','deepseek-flash')!='deepseek-flash' or provider.get('protocol','responses')!='responses':raise ValueError('provider_config_invalid')
        prices=config.get('pricing',{})
        if 'uncached_input_cny_per_m' not in prices:return {}
        if prices.get('currency')!='CNY':raise ValueError('provider_pricing_invalid')
        return {'endpoint':'https://api.deepseek.com/responses','model':'deepseek-flash',
                'input_cny_per_m':str(prices['uncached_input_cny_per_m']),
                'cached_input_cny_per_m':str(prices['cached_input_cny_per_m']),
                'output_cny_per_m':str(prices['output_cny_per_m'])}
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
    if provider.get('protocol')=='chat_completions':
        chat_settings(config)
        path=provider.get('key_file')
        key=pathlib.Path(path).read_text(encoding='utf-8').strip() if path else os.environ.get(provider['name'].upper()+'_API_KEY','')
        if not key:raise ValueError('credential_unavailable')
        return key
    if provider['name']=='longcat':
        if provider.get('model')!='LongCat-2.0' or provider.get('protocol')!='responses':raise ValueError('configured_profile_changed')
        key=os.environ.get('LONGCAT_API_KEY','')
        if not key:raise ValueError('credential_unavailable')
        return key
    if provider['name']!='deepseek':raise ValueError('provider_not_supported')
    import re,shlex
    p=pathlib.Path.home()/'.config/buildbench';text=(p/'deepseek-env.sh').read_text()
    for name,value in [('BB_DEV_MODEL_NAME','deepseek-flash'),('BB_DEV_MODEL_BASE_URL','https://api.deepseek.com')]:
        m=re.search(r'^\s*(?:export\s+)?'+name+'=(.*)$',text,re.M)
        if not m or shlex.split(m[1],comments=True)!=[value]:raise ValueError('configured_profile_changed')
    return (p/'deepseek.key').read_text().strip()

def provider_environment(config,key=None,*,token_file=None):
    provider=selected_provider(config)
    if provider.get('protocol')=='chat_completions':
        env=bb_environment(chat_settings(config),token_file)
        if 'limit_cny' in config.get('budget',{}):env['EVIDENT_BUDGET_LIMIT_CNY']=str(config['budget']['limit_cny'])
        return env
    env={'EVIDENT_PROVIDER':provider['name']}
    if provider['name']=='longcat':
        provider_parameters(config)
        env.update(LONGCAT_API_KEY=key,LONGCAT_MODEL='LongCat-2.0',
            LONGCAT_RESPONSES_URL=provider['endpoint'],LONGCAT_INPUT_CNY_PER_M='2',
            LONGCAT_CACHED_INPUT_CNY_PER_M='0.04',LONGCAT_OUTPUT_CNY_PER_M='8')
        env.pop('DEEPSEEK_API_KEY',None)
    else:
        env['DEEPSEEK_API_KEY']=key;prices=provider_parameters(config)
        if prices:env.update(DEEPSEEK_INPUT_CNY_PER_M=prices['input_cny_per_m'],DEEPSEEK_CACHED_INPUT_CNY_PER_M=prices['cached_input_cny_per_m'],DEEPSEEK_OUTPUT_CNY_PER_M=prices['output_cny_per_m'])
    if 'limit_cny' in config.get('budget',{}):env['EVIDENT_BUDGET_LIMIT_CNY']=str(config['budget']['limit_cny'])
    return env
def package_path(run):
    config=json.loads((run/'run-config.json').read_text())
    return run/config.get('agent_package','agent-0.1.0.zip')
def budget_ledger_path(run,config):
    if config.get('validation_mode')=='practical-v29' and (not config.get('ledger_path') or not pathlib.Path(config['ledger_path']).is_file()):
        raise ValueError('existing_cumulative_ledger_required')
    path=pathlib.Path(config.get('ledger_path',pathlib.Path(run)/'model-ledger.json'))
    return path if path.is_absolute() else pathlib.Path(run)/path

def run_inputs(config):
    if config.get('practical_selection'):
        path=pathlib.Path(config['practical_selection'])
        if sha(path)!=config.get('practical_selection_sha256'):raise ValueError('practical_selection_changed')
        return json.loads(path.read_text())
    if config.get('selection_path'):
        from .selection import load_fixed30
        from .environment_alignment import local_path
        return load_fixed30(local_path(config['selection_path']),config['selection_sha256'],ROOT/'数据集')
    fixed=json.loads((REPO/'docs/evident-buildbench/fixed24.json').read_text())
    return [{'case':entry['case'],'archive':str(ROOT/'数据集/buildbench-development-cases-v0.1.zip'),'group':'official_fixed24'} for entry in fixed['cases']]

def require_selection_mode(config):
    if config.get('selection_path') and (config.get('validation_mode')!='locked-local' or config.get('mode')!='development'):
        raise ValueError('fixed30_requires_locked_development')

def require_released_cases(config,case_ids):
    if config.get('validation_mode')!='locked-local':return
    path=pathlib.Path(config['environment_handoff'])
    if sha(path)!=config.get('environment_handoff_sha256'):raise ValueError('environment_handoff_changed')
    handoff=json.loads(path.read_text())
    if not handoff['measurement_gate']['status'].startswith('passed'):raise ValueError('measurement_gate_not_passed')
    allowed=handoff['next_agent_work_allowed']['case_runs_allowed']
    missing=[cid for cid in case_ids if cid not in allowed]
    if missing:raise ValueError('environment_not_released:'+','.join(missing))
def snapshot(run,native):
    package=package_path(run);dest=native/('agent-'+sha(package)[:16])
    if not dest.exists():
        dest.mkdir(parents=True)
        with zipfile.ZipFile(package) as z:z.extractall(dest)
    with zipfile.ZipFile(package) as z:
        for name in z.namelist():
            if not name.endswith('/') and (dest/name).read_bytes()!=z.read(name):raise ValueError('snapshot_package_mismatch')
    config=json.loads((run/'run-config.json').read_text())
    if selected_provider(config).get('protocol')=='chat_completions' and not local_chat_ready(dest,agent_directory=True):
        raise ValueError('local_chat_agent_required')
    return dest
def require_freeze(config,package,case_ids,current_commit,freeze_config=None):
    if config.get('frozen') is not True:raise ValueError('evaluation_requires_freeze')
    if config.get('code_commit')!=current_commit or config.get('package_sha256')!=sha(package) or config.get('case_ids')!=case_ids:raise ValueError('frozen_identity_mismatch')
    if config.get('mode') not in ('competition','development'):raise ValueError('frozen_mode_invalid')
    expected={'max_tool_rounds_per_attempt':30,'max_output_tokens':16000,'timeout_seconds':180,'transport_retries':2,'stagnation_rounds':7}
    if selected_provider(config).get('protocol')=='chat_completions':
        selected=chat_settings(config)
        expected['transport_retries']=selected['timeout_retries']
        if freeze_config is None or selected_provider(config)!=selected_provider(freeze_config) or selected!=chat_settings(freeze_config):
            raise ValueError('frozen_model_profile_changed')
    if any(config.get(k)!=v for k,v in expected.items()):raise ValueError('frozen_parameters_changed')
    if config['max_build_attempts']!=(3 if config['mode']=='development' else 0):raise ValueError('frozen_build_parameters_changed')
    if freeze_config is not None and freeze_config.get('ledger_path')!=config.get('ledger_path'):raise ValueError('frozen_ledger_path_changed')
    if config.get('validation_mode')=='practical-v29' and config!=freeze_config:raise ValueError('frozen_environment_or_profile_changed')
    if config.get('validation_mode') in ('locked-local','practical-v29') or (freeze_config or {}).get('validation_mode') in ('locked-local','practical-v29'):
        keys=('validation_mode','environment_handoff','environment_handoff_sha256','environment_catalog','environment_catalog_sha256','execution_templates','local_profiles','selection_path','selection_sha256','budget','pricing','provider','practical_catalog','practical_catalog_sha256','practical_selection','practical_selection_sha256','final_acceptance')
        if freeze_config is None or any(config.get(key)!=freeze_config.get(key) for key in keys):raise ValueError('frozen_environment_or_profile_changed')

def validation_builder(workspace,case,run,config,mode):
    if mode!='development':return None
    choice=config.get('validation_mode','exploratory')
    if choice=='practical-v29':
        from .practical import from_run
        return from_run(workspace,case,run,config)
    if choice=='locked-local':
        from .delivery import from_run
        return from_run(workspace,case,run,config)
    if choice!='exploratory':raise ValueError('unknown_validation_mode')
    from .validator import Builder
    return Builder(workspace,case,run,timeout=config.get('build_timeout_seconds',3600))
def recover_completed(workspace,cid):
    p=workspace/'output/case-result.json'
    if not p.is_file():raise ValueError('partial_agent_preserved_requires_recovery_audit:'+cid)
    result=json.loads(p.read_text())
    if result.get('case_id')!=cid or not result.get('model_status'):raise ValueError('completed_result_invalid')
    return result

def episode_usage(records,old_ids,cid):
    from decimal import Decimal
    rows=[r for r in records if r['id'] not in old_ids and r['stage']==cid]
    spent=sum((Decimal(str(r['cost_cny'])) for r in rows if r['status']=='settled'),Decimal(0))
    held=sum((Decimal(str(r['reservation_cny'])) for r in rows if r['status']!='settled'),Decimal(0))
    return {'http_calls':len(rows),'cost_cny':float(spent),'reserved_cny':float(held)}

def final_acceptance(result,builder,candidate):
    feedback=builder(candidate)
    result['episode_build_status']=result.get('build_status')
    result['final_acceptance']=feedback
    for key in ('candidate_hash','validator','source_export','build_receipt','verified_evidence_files','quality','valid_repair','package_build_status'):
        if key in feedback:result[key]=feedback[key]
    result['build_status']=feedback['status']
    return result
def finish_export(workspace,native,scope,cid):
    attempts=sorted((native/scope).glob(cid+'-export-*'))
    for p in attempts:
        audit=p/'source-audit.json'
        if audit.is_file():
            a=json.loads(audit.read_text())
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

def record_source_export(result,workspace,native,scope,cid,*,allow_original_fallback=True):
    if result.get('validator')=='final_source_locked_local':
        from .locked_builder import verify_dsc
        from .validator import candidate_digest
        from .delivery import verify_evidence_files
        if candidate_digest(workspace/'work/repo')!=result.get('candidate_hash'):raise ValueError('validated_candidate_changed')
        export=result.get('source_export') or {'status':'failed','error':result.get('build_status','unverified')}
        if export.get('status')=='verified':
            if export.get('candidate_hash')!=result.get('candidate_hash') or export.get('source_origin')=='original':
                raise ValueError('validated_export_candidate_mismatch')
            observed=verify_dsc(export['dsc'])
            receipt=json.loads(pathlib.Path(result['build_receipt']).read_text())
            if observed['dsc']['sha256']!=export.get('dsc_sha256') or receipt['source_identity']['dsc']['sha256']!=export['dsc_sha256']:
                raise ValueError('validated_source_changed')
            verify_evidence_files(result.get('verified_evidence_files',[]))
    else:export=finish_export(workspace,native,scope,cid)
    result['source_export']=export
    result['source_validation']=export['status']
    if export['status']=='verified':
        result['bundle_export']=export;result['bundle_source_origin']='candidate'
    elif allow_original_fallback:
        result['bundle_export']=export_original_source(workspace,native/scope/(cid+'-original-export'))
        result['bundle_source_origin']='original_fallback'
        result['valid_repair']=False
    else:
        result['bundle_source_origin']='unsubmittable_candidate';result['valid_repair']=False
    return result
def stage_agent(run):
    import re
    config=json.loads((run/'run-config.json').read_text())
    if config['frozen']:raise ValueError('cannot_change_frozen_agent')
    agent=REPO/'agents/evident-buildbench';version=re.search(r'^  version:\s*"([0-9A-Za-z.+-]+)"',(agent/'agent.yaml').read_text(),re.M)[1]
    dest=run/('submission-source-'+version)
    if dest.exists():raise ValueError('preserve_existing_submission_stage')
    dest.mkdir(parents=True)
    for name in ['agent.yaml','requirements.lock','README.md']:shutil.copy2(agent/name,dest/name)
    shutil.copytree(agent/'src',dest/'src',ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
    config.update(agent_version=version,agent_package='agent-'+version+'.zip',pilot_run_id='pilot-'+version)
    save(run/'run-config.json',config)
    return dest
def smoke(run,native):
    config=json.loads((run/'run-config.json').read_text())
    if selected_provider(config).get('protocol')=='chat_completions':
        with memory_token(credentials(config)) as token_file:return _smoke(run,native,token_file)
    return _smoke(run,native)

def _smoke(run,native,token_file=None):
    agent=snapshot(run,native);config=json.loads((run/'run-config.json').read_text());root=native/('smoke-'+config.get('agent_version','0.1.0'));(root/'input').mkdir(parents=True);(root/'work/repo').mkdir(parents=True);(root/'output').mkdir()
    save(root/'input/case.json',{'case_id':'generic-smoke','platform':{'source_arch':'aarch64','target_arch':'x86_64'},'release':{'version':'synthetic-smoke'}})
    (root/'work/repo/message.py').write_text('def message():\n    return "Helo"\n')
    (root/'input/initial-build.log').write_text('test_message.py:1: AssertionError: expected message() == "Hello" but got "Helo". Read message.py, correct this spelling, then finish.\n')
    key=None if token_file else credentials(config)
    env={**os.environ,'BB_WORKSPACE':str(root),'EVIDENT_LEDGER':str(budget_ledger_path(run,config))}
    if token_file:
        env={k:v for k,v in env.items() if not k.startswith(('BB_MODEL_','DEEPSEEK_','LONGCAT_','NOVACODE_'))}
    model_env=provider_environment(config,key,token_file=token_file)
    if model_env['EVIDENT_PROVIDER']=='longcat':env.pop('DEEPSEEK_API_KEY',None)
    env.update(model_env)
    with (run/'smoke-entrypoint.log').open('wb') as f:
        proc=subprocess.run([sys.executable,'-m','src.main'],cwd=agent,env=env,stdout=f,stderr=subprocess.STDOUT,timeout=1800)
    result=json.loads((root/'output/case-result.json').read_text());protocol=json.loads((root/'output/agent-result.json').read_text())
    actual=(root/'work/repo/message.py').read_text();compile(actual,'message.py','exec');ns={};exec(actual,ns)
    passed=proc.returncode==0 and result['model_status']=='completed' and ns['message']()=='Hello' and result['candidate_status']=='modified'
    report={'passed':passed,'exit_code':proc.returncode,'result':result,'protocol':protocol,'workspace':str(root),'package_sha256':sha(package_path(run))}
    if (run/'smoke-report.json').exists() and not (run/'smoke-0.1.0-report.json').exists():shutil.copy2(run/'smoke-report.json',run/'smoke-0.1.0-report.json')
    save(run/('smoke-'+config.get('agent_version','0.1.0')+'-report.json'),report);save(run/'smoke-report.json',report)
    if not passed:raise ValueError('real_smoke_not_passed')
    print('real smoke passed',result['budget'],flush=True)
def freeze(run,native,mode):
    config=json.loads((run/'run-config.json').read_text())
    if config['frozen']:raise ValueError('configuration_already_frozen')
    if config.get('selection_path'):
        require_selection_mode({**config,'mode':mode})
        inputs=run_inputs(config)
        if config['case_ids']!=[entry['case']['case_id'] for entry in inputs]:raise ValueError('fixed30_freeze_selection_mismatch')
        require_released_cases(config,config['case_ids'])
    config.update(frozen=True,mode=mode,code_commit=git('rev-parse','HEAD'),package_sha256=sha(package_path(run)),
                  native_root=str(native),max_build_attempts=3 if mode=='development' else 0,max_tool_rounds_per_attempt=30,stagnation_rounds=7,
                  per_case_cost_limit=None,build_timeout_seconds=3600)
    config.setdefault('ledger_path',str((run/'model-ledger.json').resolve()))
    config['mode_reason']='Native Linux/Docker and target images available; generic apt-based host builder, not official frozen dependency environment. Environment faults recorded separately.' if mode=='development' else 'Only partial locked development environments available; competition one-pass mode, official webpage validates all final trees.'
    if config.get('validation_mode')=='locked-local':config['mode_reason']='Released per-Case frozen profiles and final-source validation; local differences and official unknowns retained.'
    save(run/'run-config.json',config);save(run/'freeze.json',config)
    save(run/'pending.json',{cid:{'status':'pending'} for cid in config['case_ids']})
    return config
def run_cases(run,native,ids,pilot=False):
    agent=snapshot(run,native);sys.path.insert(0,str(agent))
    from src.case_adapter import CaseContext
    from src.controller import AutoRepairClient
    from src.budget import Ledger
    from src.provider import Provider,provider_from_environment
    from .validator import Builder
    config=json.loads((run/'run-config.json').read_text());require_selection_mode(config);inputs=run_inputs(config)
    cases={entry['case']['case_id']:entry['case'] for entry in inputs};archives={entry['case']['case_id']:entry['archive'] for entry in inputs}
    ledger=Ledger(budget_ledger_path(run,config),config.get('budget',{}).get('limit_cny',30))
    if not pilot:
        freeze_config=json.loads((run/'freeze.json').read_text())
        require_freeze(config,package_path(run),list(cases),git('rev-parse','HEAD'),freeze_config)
    scope=config.get('pilot_run_id','pilot') if pilot else ('fixed30' if config.get('selection_path') else 'fixed24');status_path=run/(scope+'-results.json');rows=json.loads(status_path.read_text()) if status_path.exists() else []
    pending_ids=[cid for cid in ids if not any(row['case_id']==cid for row in rows)]
    if not pending_ids:return rows
    if any(cid not in cases for cid in pending_ids):raise ValueError('case_not_in_selection')
    require_released_cases(config,pending_ids)
    mode=config['mode'] if config['frozen'] else 'development'
    builders={cid:validation_builder(native/scope/cid,cases[cid],run,config,mode) for cid in pending_ids}
    key=credentials(config)
    for cid in ids:
        if any(x['case_id']==cid for x in rows):continue
        workspace=native/scope/cid
        if workspace.exists():
            result=recover_completed(workspace,cid);before=json.loads((workspace/'output/host-start.json').read_text())['budget_before']
        else:
            prepare_case(archives[cid],cases[cid],workspace)
            before=ledger.summary();mode=config['mode'] if config['frozen'] else 'development'
            save(workspace/'output/host-start.json',{'budget_before':before,'ledger_record_ids_before':[r['id'] for r in ledger.load()['records']],'code_commit':git('rev-parse','HEAD'),'scope':scope})
            context=CaseContext.load(workspace,mode)
            builder=builders[cid]
            if selected_provider(config).get('protocol')=='chat_completions':
                with memory_token(key) as token_file:
                    provider=provider_from_environment(ledger,workspace/'output/wire',provider_environment(config,token_file=token_file))
                provider.max_output=config['max_output_tokens'];provider.timeout=config['timeout_seconds']
            else:
                provider=Provider(key,ledger,workspace/'output/wire',retries=config['transport_retries'],max_output=config['max_output_tokens'],timeout=config['timeout_seconds'],**provider_parameters(config))
            client=AutoRepairClient(context,provider,max_rounds=config['max_tool_rounds_per_attempt'],max_builds=config.get('max_build_attempts') or 3,feedback_backend=builder)
            if hasattr(builder,'initial_feedback'):
                initial_feedback=builder.initial_feedback(client.initial_hash)
                client.state.update_feedback(initial_feedback,client.initial_hash)
            result=client.run()
        if config.get('validation_mode')=='practical-v29':
            from .validator import candidate_digest
            final_acceptance(result,builders[cid],candidate_digest(workspace/'work/repo'))
        after=ledger.summary();result.update(direction=cases[cid]['platform']['direction'],code_commit=config.get('code_commit',git('rev-parse','HEAD')),
            http_calls=after['http_calls']-before['http_calls'],cost_cny=round(after['spent_cny']-before['spent_cny'],8),reserved_cny=round(after['reserved_cny']-before['reserved_cny'],8),
            workspace=str(workspace),official_status='not_submitted',original_control=(
                {'receipt':builders[cid].profile.get('original_receipt','public original failure evidence reused; see frozen selection'),'verification':builders[cid].verification}
                if hasattr(builders[cid],'profile') else 'public historical failure log; local same-environment original control absent'))
        if config.get('validation_mode')=='practical-v29':
            start=json.loads((workspace/'output/host-start.json').read_text())
            result.update(episode_usage(ledger.load()['records'],start['ledger_record_ids_before'],cid))
        save(workspace/'output/case-result.json',result)
        result['clean_replay']=clean_replay(workspace,workspace/'output/clean-replay')
        record_source_export(result,workspace,native,scope,cid,allow_original_fallback=config.get('validation_mode')!='practical-v29')
        rows.append(result);save(status_path,rows);save(workspace/'output/case-result.json',result)
        save(run/'ledger-summary.json',after)
        print(scope,cid,result['model_status'],result['candidate_status'],result['build_status'],result['http_calls'],result['cost_cny'],flush=True)
        if not pilot:
            pending=json.loads((run/'pending.json').read_text());pending[cid]={'status':'terminal','model_status':result['model_status']};save(run/'pending.json',pending)
        if result['model_status']=='budget_exhausted':break
    return rows
def bundle(run,native):
    config=json.loads((run/'run-config.json').read_text());selection=run_inputs(config)
    scope='fixed30' if config.get('selection_path') else 'fixed24';rows=json.loads((run/(scope+'-results.json')).read_text())
    if len(rows)!=len(selection) or {x['case_id'] for x in rows}!=set(config['case_ids']):raise ValueError(scope+'_incomplete')
    official={entry['case']['case_id'] for entry in selection if entry['group']=='official_fixed24'}
    rows=[row for row in rows if row['case_id'] in official]
    if len(rows)!=24 or len(official)!=24:raise ValueError('official_fixed24_incomplete')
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
        config=json.loads((run/'run-config.json').read_text());run_cases(run,native,config['pilot_case_ids'] if args.action=='pilot' else config['case_ids'],args.action=='pilot')
if __name__=='__main__':main()
