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
PREFLIGHT_BUDGET={k:v for k,v in BUDGET.items() if k not in ('A','B')}
PREFLIGHT_BUDGET.update(total_http=6,smoke_attempts=2,directed_tests=8,repair_hypotheses=3)
STABILITY_BUDGET={**PREFLIGHT_BUDGET,'directed_tests':12,'configuration_version':'schema-cysignals-stability.1'}


def preflight_paths(root,home,run_id):
    paths=experiment_paths(root,home,run_id)
    return {key:pathlib.Path(str(value).replace('deepseek-repair-workflow-','cysignals-preflight-unblock-'))
            for key,value in paths.items()}


def stability_paths(root,home,run_id):
    return {key:pathlib.Path(str(value).replace('cysignals-preflight-unblock-','schema-cysignals-stability-'))
            for key,value in preflight_paths(root,home,run_id).items()}


def resolve_preflight_paths(root,home,run_id):
    choices=[preflight_paths(root,home,run_id),stability_paths(root,home,run_id)]
    existing=[p for p in choices if p['raw'].exists()]
    if len(existing)!=1:raise ValueError('unique_preflight_run_required')
    return existing[0]


def preflight_budget(paths):
    preparation=json.loads((paths['raw']/'preparation.json').read_text())
    if preparation.get('budget_version')=='schema-cysignals-stability.1':return STABILITY_BUDGET
    if preparation.get('budget_version'):raise ValueError('unsupported_preflight_budget_version')
    return PREFLIGHT_BUDGET


def require_prepared_case(phase,prepared_from):
    if phase in ('prepare','freeze','A','B','validate') and not prepared_from:
        raise ValueError('production_case_ready_required')


def assert_timing_resolution(evidence,configuration):
    if evidence.get('root_cause_status') in ('confirmed','restored_conditions_verified'):return
    if (evidence.get('root_cause_status')!='bounded_mitigation_verified'
            or evidence.get('configuration')!=configuration or not evidence.get('observation_control_passed')
            or not evidence.get('planned_matrix_completed') or not re.fullmatch(r'[a-f0-9]{64}',evidence.get('mitigation_evidence_sha256',''))):
        raise ValueError('doctest_preflight_unresolved')


def check_preflight_accounting(paths):
    require_accounting(paths)
    ledger=json.loads(paths['ledger'].read_text())
    meter=json.loads(paths['meter'].read_text())
    if (ledger.get('limits',{}).get('max_attempts')!=6 or ledger['limits'].get('max_cny')!='3'
            or ledger['limits'].get('provider_limits')!={'deepseek':6} or meter.get('max_build_calls')!=4):
        raise ValueError('preflight_accounting_caps_changed')
    builds={entry['id']:entry for entry in meter['attempts']}
    markers=[p for pattern in ('diagnostic-*.attempted','final-*.attempted') for p in paths['raw'].glob(pattern)]
    if len(builds)<len(markers):
        raise ValueError('preflight_build_meter_reset')
    for pattern in ('diagnostic-*.json','final-*.json'):
        for path in paths['raw'].glob(pattern):
            result=json.loads(path.read_text())['result']
            entry=builds.get(result['attempt_id'])
            if not entry or entry.get('status')!=result['status'] or entry.get('cleanup_confirmed')!=result.get('cleanup_confirmed'):
                raise ValueError('preflight_build_history_changed')
    # A previous completed attempt anchors the append-only prefix. A deleted or
    # replaced ledger cannot grant back calls already present in its evidence.
    for name in ('smoke-1.json','smoke-2.json'):
        if (paths['raw']/name).exists():
            previous=json.loads((paths['raw']/name).read_text())['global_budget']['records']
            if ledger['records'][:len(previous)]!=previous:
                raise ValueError('preflight_ledger_history_changed')
    if (paths['raw']/'preparation.json').exists() and preflight_budget(paths)==STABILITY_BUDGET:
        for name,cap in (('directed-tests.json',12),('hypotheses.json',3)):
            record=json.loads((paths['raw']/name).read_text())
            if record.get('max_attempts')!=cap or type(record.get('attempts')) is not list or len(record['attempts'])>cap:
                raise ValueError('stability_resource_budget_changed')
        directed=json.loads((paths['raw']/'directed-tests.json').read_text())['attempts']
        for evidence in paths['raw'].glob('directed-*.json'):
            if not re.fullmatch(r'directed-[1-9][0-9]*\.json',evidence.name):continue
            saved=json.loads(evidence.read_text());index=saved['attempt']-1
            if index>=len(directed) or directed[index]!=saved:raise ValueError('directed_budget_history_changed')


def interface_conditions(commit,agent_hashes,schema,knowledge,synthetic,environment,accounting,*,budget=None):
    return {'schema_version':'deepseek-interface-freeze.1','code_commit':commit,'agent_hashes':agent_hashes,
            'tool_schema_sha256':schema,'knowledge_sha256':knowledge,'synthetic_input_sha256':synthetic,
            'synthetic_environment_sha256':environment,'accounting_identity_sha256':accounting,
            'model':MODEL,'budget':budget or PREFLIGHT_BUDGET,'rag':True}


def assert_interface_conditions(freeze,current):
    keys=('schema_version','code_commit','agent_hashes','tool_schema_sha256','knowledge_sha256','synthetic_input_sha256',
          'synthetic_environment_sha256','accounting_identity_sha256','model','budget','rag')
    if (freeze.get('schema_version')!='deepseek-interface-freeze.1' or freeze.get('model')!=MODEL
            or freeze.get('budget') not in (PREFLIGHT_BUDGET,STABILITY_BUDGET) or any(freeze.get(k)!=current.get(k) for k in keys)):
        raise ValueError('interface_frozen_conditions_changed')


def assert_preflight_ready(controls,interface,smoke):
    if len(controls)!=2:
        raise ValueError('two_original_controls_required')
    if (not controls[0]['result'].get('attempt_id') or not controls[1]['result'].get('attempt_id')
            or controls[0]['result']['attempt_id']==controls[1]['result']['attempt_id']
            or not controls[0]['result'].get('source_dir') or not controls[1]['result'].get('source_dir')
            or controls[0]['result']['source_dir']==controls[1]['result']['source_dir']):
        raise ValueError('independent_original_controls_required')
    keys=('source_tree_sha256','candidate_sha256','environment_sha256','validation_environment_sha256',
          'build_configuration_sha256','profile')
    for control in controls:
        result=control['result']
        signatures=control.get('shared_error_signatures',[])
        if (not control.get('failure_reproduced') or result.get('status')!='build_failed' or result.get('phase')!='build'
                or not result.get('cleanup_confirmed') or not all(result.get(k) for k in keys)
                or not signatures or not all(s.startswith("help2man: can't get ") and '`--help' in s for s in signatures)):
            raise ValueError('initial_causal_failure_not_reproduced')
    if (any(controls[0]['result'][k]!=controls[1]['result'][k] for k in keys)
            or controls[0]['shared_error_signatures']!=controls[1]['shared_error_signatures']):
        raise ValueError('original_controls_are_not_stable')
    if (not smoke.get('interface_passed') or smoke.get('code_commit')!=interface['code_commit']
            or smoke.get('agent_hashes')!=interface['agent_hashes']):
        raise ValueError('same_B_interface_smoke_required')


def make_synthetic(work):
    (work/'input').mkdir(parents=True)
    (work/'work/repo/input').mkdir(parents=True)
    (work/'output').mkdir()
    save_new(work/'input/task.json',{'schema_version':'0.1','case_id':'synthetic-interface',
        'platform':{'source_arch':'x86_64','target_arch':'aarch64'}})
    (work/'input/initial-build.log').write_text('probe.txt:1: error: migration label before is obsolete; use after. Synthetic communication only, no build.\n')
    (work/'work/repo/input/probe.txt').write_bytes(b'before\n')


def load_snapshot(path):
    for name in list(sys.modules):
        if name=='src' or name.startswith('src.'):
            del sys.modules[name]
    sys.path.insert(0,str(path))


def current_interface(paths,freeze):
    from .formal_case_validation import tree_digest,tree_state
    load_snapshot(freeze['agent_snapshots']['B'])
    from src.case_loader import Workspace
    from src.controller import input_identity
    from src.environment_profile import profile
    from src.tool_registry import specs
    from src.common import json_bytes
    work=Workspace.load(paths['native']/'synthetic-template',development=False)
    synthetic=tree_digest({'input':input_identity(work),'source':tree_digest(tree_state(work.repo)),
        'instruction_policy':'read actual probe and log; typed candidate; unique before-to-after; finish alone'})
    accounting_facts={'preparation_sha256':sha_file(paths['raw']/'preparation.json'),
        'ledger':str(paths['ledger']),'meter':str(paths['meter']),'budget':preflight_budget(paths)}
    if preflight_budget(paths)==STABILITY_BUDGET:
        from .formal_case_validation import normalize_configuration
        build_freeze=paths['raw']/'build-freeze.json'
        normalize_configuration(json.loads(build_freeze.read_text())['configuration'])
        accounting_facts['build_freeze_sha256']=sha_file(build_freeze)
    accounting=tree_digest(accounting_facts)
    return interface_conditions(freeze['code_commit'],{'B':helpers.fingerprint(pathlib.Path(freeze['agent_snapshots']['B']))},
        helpers.sha(json_bytes(specs())),sha_file(pathlib.Path(freeze['agent_snapshots']['B'])/'src/knowledge/entries.json'),
        synthetic,helpers.sha(json_bytes(profile(work.metadata,work.repo/'input'))),accounting,budget=preflight_budget(paths))


def ready_material(paths):
    from .formal_case_validation import normalize_configuration,tree_digest,tree_state
    check_preflight_accounting(paths)
    raw=paths['raw']
    interface=json.loads((raw/'interface-freeze.json').read_text())
    assert_interface_conditions(interface,current_interface(paths,interface))
    if interface['host_hashes']!={n:sha_file(REPO/'tools'/n) for n in interface['host_hashes']}:
        raise ValueError('frozen_host_code_changed')
    smoke_name='smoke-2.json' if (raw/'smoke-2.json').exists() else 'smoke-1.json'
    smoke=json.loads((raw/smoke_name).read_text())
    controls=[json.loads((raw/(name+'.json')).read_text()) for name in ('final-1','final-2')]
    assert_preflight_ready(controls,interface,smoke)
    build_freeze=json.loads((raw/'build-freeze.json').read_text())
    configuration=normalize_configuration(build_freeze['configuration'])
    if build_freeze.get('host_hashes')!=interface['host_hashes']:raise ValueError('build_host_freeze_changed')
    from src.case_loader import Workspace
    from src.controller import input_identity
    from src.environment_profile import profile
    from src.common import json_bytes
    inputs=[]
    for name,control in zip(('final-1','final-2'),controls):
        result=control['result']
        work=Workspace.load(paths['native']/name,development=False)
        if (str(work.repo/'input')!=result['source_dir']
                or tree_digest(tree_state(work.repo/'input'))!=result['source_tree_sha256']
                or helpers.sha(json_bytes(profile(work.metadata,work.repo/'input')))!=result['environment_sha256']
                or tree_digest(configuration)!=result['build_configuration_sha256']):
            raise ValueError('control_source_or_configuration_changed')
        inputs.append(input_identity(work))
    if inputs[0]!=inputs[1]:
        raise ValueError('control_inputs_changed')
    timing=json.loads((raw/'root-cause-status.json').read_text())
    assert_timing_resolution(timing,configuration)
    if timing.get('root_cause_status')=='bounded_mitigation_verified':
        if sha_file(raw/'timing-evidence.json')!=timing['mitigation_evidence_sha256']:raise ValueError('mitigation_evidence_changed')
    regression=json.loads((raw/'offline-verification.json').read_text())
    package=json.loads((raw/'package-verification.json').read_text())
    if (regression.get('host_hashes')!=interface['host_hashes'] or regression.get('failures')!=0
            or regression.get('platforms')!=['Windows','Linux/Python3.11']
            or not package.get('check_passed') or not package.get('byte_match') or not package.get('sensitive_scan_passed')
            or package.get('agent_sha256')!=interface['agent_hashes']['B']):
        raise ValueError('fresh_regression_and_package_required')
    names=['preparation.json','model-ledger.json','build-meter.json','interface-freeze.json',smoke_name,
           'build-freeze.json','root-cause-status.json','offline-verification.json','package-verification.json']
    names += [name+suffix for name in ('final-1','final-2') for suffix in ('.json','.attempted')]
    names += ['validation/'+name+'/'+file for name in ('final-1','final-2') for file in ('validation.json','target-build.log')]
    if timing.get('root_cause_status')=='bounded_mitigation_verified':names+=['timing-evidence.json','directed-tests.json','hypotheses.json']
    return {'schema_version':'cysignals-case-ready.2','local_case_tests_can_start':True,'real_AB_status':'not_run',
        'permission':'prepared_only; future_model_and_candidate_build_budget_requires_user_authorization',
        'baseline_commit':BASELINE,'code_commit':interface['code_commit'],'agent_hashes':interface['agent_hashes'],
        'interface':interface,'smoke':smoke,'original_controls':controls,'input_sha256':inputs[0],'build_configuration':configuration,
        'evidence_hashes':{n:sha_file(raw/n) for n in names},'preflight_run_id':json.loads((raw/'preparation.json').read_text())['run_id']}


def check_case_ready(root,home,run_id):
    paths=resolve_preflight_paths(root,home,run_id)
    ready=json.loads((paths['raw']/'case-ready.json').read_text())
    if ready!=ready_material(paths):
        raise ValueError('prepared_case_evidence_changed')
    preparation=json.loads((paths['raw']/'preparation.json').read_text())
    for record in preparation['history']:
        for name,expected in record['files'].items():
            if sha_file(pathlib.Path(record['root'])/name)!=expected:
                raise ValueError('historical_evidence_changed')
    return ready,paths


def preflight_interface(paths,phase):
    """Independent interface-only permission. Never reads a Case freeze/control."""
    dest,native=paths['raw'],paths['native']
    preparation=json.loads((dest/'preparation.json').read_text())
    for record in preparation['history']:
        for name,expected in record['files'].items():
            if sha_file(pathlib.Path(record['root'])/name)!=expected:
                raise ValueError('historical_evidence_changed')
    check_preflight_accounting(paths)
    if phase=='case-ready':
        save_new(dest/'case-ready.json',ready_material(paths))
        print('local_case_tests_can_start=true; real_AB_status=not_run',flush=True)
        return
    host_hashes={name:sha_file(REPO/'tools'/name) for name in ('formal_case_validation.py','deepseek_repair_workflow_experiment.py')}
    if phase=='interface-freeze':
        if subprocess.check_output(['git','status','--porcelain'],cwd=REPO,text=True).strip():
            raise ValueError('interface_freeze_requires_committed_code')
        commit=subprocess.check_output(['git','rev-parse','HEAD'],cwd=REPO,text=True).strip()
        helpers.snapshot(commit,native/'agents/B')
        make_synthetic(native/'synthetic-template')
        freeze={'code_commit':commit,'agent_snapshots':{'B':str(native/'agents/B')}}
        freeze.update(current_interface(paths,freeze))
        freeze.update(host_hashes=host_hashes,prices={'input_cny_per_m':2,'output_cny_per_m':8,
            'basis':'https://api-docs.deepseek.com/zh-cn/quick_start/pricing/ checked 2026-10-10; peak non-cache conservative estimate'},
            shared_model_ledger=str(paths['ledger']),shared_build_meter=str(paths['meter']),
            permission='synthetic_smoke_only; real_AB_not_authorized')
        save_new(dest/'interface-freeze.json',freeze)
        print('interface_frozen_B '+commit,flush=True)
        return
    if phase!='smoke':
        raise ValueError('preflight_mode_cannot_execute_real_AB')
    freeze=json.loads((dest/'interface-freeze.json').read_text())
    assert_interface_conditions(freeze,current_interface(paths,freeze))
    if freeze['host_hashes']!=host_hashes:
        raise ValueError('frozen_host_code_changed')
    attempts=[n for n in (1,2) if (dest/('smoke-'+str(n)+'.attempted')).exists()]
    if len(attempts)>=2:
        raise ValueError('two_smoke_attempt_cap')
    if attempts:
        failed=json.loads((dest/'smoke-1.json').read_text())
        diagnosis=json.loads((dest/'smoke-1-diagnosis.json').read_text())
        if failed.get('interface_passed') or diagnosis.get('failure_evidence_sha256')!=sha_file(dest/'smoke-1.json'):
            raise ValueError('second_smoke_requires_preserved_diagnosed_failure')
        evidence=pathlib.Path(diagnosis['offline_regression_path'])
        if sha_file(evidence)!=diagnosis['offline_regression_sha256'] or not diagnosis.get('offline_regression_passed'):
            raise ValueError('second_smoke_requires_offline_regression')
    ledger=json.loads(paths['ledger'].read_text())
    if len(ledger['records'])>=6:
        raise ValueError('shared_http_budget_exhausted')
    execute_model_phase(paths,freeze,'smoke',attempt_name='smoke-'+str(len(attempts)+1),ledger_cap=6)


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
    if freeze.get('baseline_commit')!=BASELINE or freeze.get('model')!=MODEL or freeze.get('budget')!=BUDGET or freeze.get('case_id')!=CASE_ID or any(freeze.get(k)!=current.get(k) for k in keys):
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
                    record['candidate']['candidate_sha256'],record['environment_sha256'],kind='candidate',environment=record['environment'],
                    configuration=freeze.get('build_configuration'),resource_observation=True)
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


def execute_model_phase(paths,freeze,phase,*,attempt_name=None,ledger_cap=30):
    dest,native=paths['raw'],paths['native']
    from .formal_case_validation import tree_digest,tree_state
    from src.controller import input_identity
    label='A' if phase=='A' else 'B'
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
    name=attempt_name or phase
    work=native/'runs'/name
    instruction=None
    if phase=='smoke':
        make_synthetic(work)
        instruction=SYSTEM+'\nSynthetic communication test: read input/probe.txt and actual log line 1; record a typed candidate diagnosis (standalone record_diagnosis or inline apply_edits.diagnosis) citing log line 1 and observed source/hash, with hypothesis_status, next_action=candidate and candidate_plan; apply the unique before-to-after edit, then finish alone. No target build is performed.'
    else:
        current_work=Workspace.load(work,development=False)
        if input_identity(current_work)!=freeze['input_sha256'] or tree_digest({'input/'+p:v for p,v in tree_state(current_work.repo/'input').items()})!=freeze['candidate_sha256']:
            raise ValueError('model_run_not_clean_frozen_input')
    save_new(dest/(name+'.attempted'),{'single_attempt':True})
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
    ledger=Ledger(paths['ledger'],max_cny=3,max_attempts=ledger_cap,provider_limits={'deepseek':ledger_cap})
    before=ledger.summary()['attempts']
    calls=min(6 if phase=='smoke' else 12,ledger_cap-before)
    if calls<=0:raise ValueError('http_budget_exhausted')
    print('starting '+phase+' frozen_snapshot='+label,flush=True)
    report=run(Workspace.load(work,development=False),provider,ledger,
        CaseBudget(seconds=600,token_limit=80000,max_calls=calls,state_path=output/'case-budget.json'),
        output,stage={'smoke':'smoke','A':'case1','B':'case2'}[phase],max_attempts=calls,
        input_price=2,output_price=8,pricing_basis=freeze['prices']['basis'],max_output=4096,instruction=instruction,
        code_commit=BASELINE if label=='A' else freeze['code_commit'],rag_enabled=True)
    record={k:report[k] for k in ('code_commit','termination','candidate','environment','elapsed_seconds','http_attempts','case_budget','requests','progress')}
    record.update(phase=phase,attempt_name=name,agent_hashes=freeze['agent_hashes'],environment_sha256=report['candidate']['environment_sha256'],wire=wire,
        workflow=report.get('workflow'),workflow_metrics=workflow_metrics(report),global_budget=ledger.summary(),
        ledger_delta=ledger.summary()['attempts']-before,target_validation='not_run')
    if phase=='smoke':
        record['disk_check']=(work/'work/repo/input/probe.txt').read_bytes()==b'after\n'
        typed=any(d.get('next_action')=='candidate' and d.get('candidate_plan') for d in report['diagnosis'])
        record['typed_diagnosis_observed']=typed
        record['interface_passed']=record['disk_check'] and typed and report['termination']['kind']=='model_finished'
    save_new(dest/(name+'.json'),record)
    shutil.copytree(output,dest/'runtime'/name)
    print(name+' '+report['termination']['kind']+' http='+str(report['http_attempts'])+' modified='+str(report['candidate']['modified_paths']),flush=True)

    return record


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('phase',choices=('prepare','baseline','freeze','interface-freeze','case-ready','smoke','A','B','validate'))
    parser.add_argument('--run-id',required=True)
    parser.add_argument('--preflight',action='store_true',help='Independent six-HTTP synthetic interface budget; cannot run real A/B.')
    parser.add_argument('--stability',action='store_true',help='Versioned twelve-directed-test preflight contract.')
    parser.add_argument('--prepared-from',help='Future A/B preparation consumes the immutable two-control preflight manifest; requires a separate user budget.')
    args=parser.parse_args()
    if args.preflight:
        paths=(stability_paths if args.stability else preflight_paths)(ROOT,pathlib.Path.home(),args.run_id)
        return preflight_interface(paths,args.phase)
    if args.phase in ('interface-freeze','case-ready'):
        raise ValueError('interface_freeze_requires_preflight_mode')
    paths=experiment_paths(ROOT,pathlib.Path.home(),args.run_id)
    dest,native=paths['raw'],paths['native']
    from .formal_case_validation import (prepare_case,tree_state,tree_digest,clean_replay,source_roundtrip,
        validate_target,BuildMeter)
    if args.phase=='prepare':
        require_prepared_case(args.phase,args.prepared_from)
        if dest.exists() or native.exists():
            raise ValueError('new_run_directory_already_exists')
        ready,ready_paths=check_case_ready(ROOT,pathlib.Path.home(),args.prepared_from) if args.prepared_from else (None,None)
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
        if ready:
            from src.case_loader import Workspace
            from src.controller import input_identity
            if input_identity(Workspace.load(native/'original',development=False))!=ready['input_sha256']:
                raise ValueError('prepared_AB_input_changed')
            shutil.copytree(ready_paths['raw']/'validation/final-1',native/'validation/original')
            control=ready['original_controls'][0]
            control={**control,'result_sha256':sha_file(native/'validation/original/validation.json'),
                     'build_log_sha256':sha_file(native/'validation/original/target-build.log')}
            save_new(dest/'original-control.json',control)
            save_new(dest/'smoke.json',ready['smoke'])
        save_new(dest/'preparation.json',{'run_id':args.run_id,'history':association,'case':case,'preparation':prepared,
              'budget':BUDGET,'baseline_commit':BASELINE,'prepared_from':args.prepared_from,
              'preflight_manifest_sha256':sha_file(ready_paths['raw']/'case-ready.json') if ready else None,
              'dependency_resolution':'Actual toolchain digest must match the bound original controls.'})
        print('new_fixed_run_prepared; paid_http=0; target_builds=0',flush=True)
        return
    preparation=json.loads((dest/'preparation.json').read_text())
    require_prepared_case(args.phase,preparation.get('prepared_from'))
    check_history(preparation['history'])
    require_accounting(paths)
    ready=None
    if preparation.get('prepared_from'):
        ready,ready_paths=check_case_ready(ROOT,pathlib.Path.home(),preparation['prepared_from'])
        if sha_file(ready_paths['raw']/'case-ready.json')!=preparation['preflight_manifest_sha256']:
            raise ValueError('prepared_case_manifest_changed')
    meter=BuildMeter(paths['meter'],max_build_calls=4)
    sys.path.insert(0,str(native/'agents/A'))
    if args.phase=='baseline':
        if ready:
            raise ValueError('prepared_AB_reuses_two_controls_without_rebuilding')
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
        commit=ready['code_commit'] if ready else subprocess.check_output(['git','rev-parse','HEAD'],cwd=REPO,text=True).strip()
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
            'shared_model_ledger':str(paths['ledger']),'shared_build_meter':str(paths['meter']),
            'build_configuration':ready['build_configuration'] if ready else None})
        print('frozen_B '+commit,flush=True)
        return
    freeze=json.loads((dest/'freeze.json').read_text())
    if ready and (freeze['code_commit']!=ready['code_commit'] or freeze['agent_hashes']['B']!=ready['agent_hashes']['B']
                  or freeze.get('build_configuration')!=ready['build_configuration']):
        raise ValueError('prepared_AB_B_code_changed')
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
    execute_model_phase(paths,freeze,args.phase)


if __name__=='__main__':
    try:
        main()
    except Exception as exc:
        print('host_harness_failure '+type(exc).__name__,flush=True)
        raise SystemExit(1)
