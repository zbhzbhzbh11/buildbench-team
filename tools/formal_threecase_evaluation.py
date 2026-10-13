"""Fixed-version serial production evaluation host (never modifies Agent)."""
from __future__ import annotations
import hashlib
import json
import pathlib
import os
import math
import sys
import io
import tarfile
import zipfile
import shutil
import subprocess
import time
import argparse
import importlib.util
from functools import lru_cache
from decimal import Decimal

REPO = pathlib.Path(__file__).resolve().parents[1]
ROOT = REPO.parent
OLD = ROOT / 'tmp/fullfile-startup-loop-20261012T134244Z'
PRIOR = OLD / 'case-preflight'
COMMIT = '572af2c9e216b8c53479d2d823f92e991368ceca'
PACKAGE_SHA = '301a202c73dde32b1ef116d92284f5b13a847d6be4c2743de3812f4959bd608f'
PACKAGE = ROOT / '测试结果/fullfile-startup-acceptance-20261012/my-agent-0.4.12.zip'
INDEX_SHA = '41144cd742667d742b8f08e661afd30862530fbe34139d173d0950f36cecb9f8'
CASE_IDS = ('launchpad-focal-arm64-amd64-cysignals-efa90da21cf9',
    'launchpad-jammy-arm64-amd64-libbpp-raa-dbef5d241db0',
    'launchpad-mantic-amd64-arm64-r-cran-digest-7a42effc961f')
HISTORY = {'http':94, 'known_tokens':797917, 'cost_cny':'1.769378', 'full_builds':12}
HOST_FILES = ('formal_threecase_evaluation.py','threecase_evaluation_runtime.py',
    'threecase_evaluation_validation.py','threecase_generation_binding.py','run_formal_threecase_phase.ps1',
    'formal_case_validation.py','deepseek_context_experiment.py','loop_budget.py')
ANCESTOR_EXPERIMENT = ROOT/'tmp/formal-threecase-eval-20261013-6bbfc5d0'
AUTHORIZED_EXPERIMENT = ROOT/'tmp/formal-threecase-eval-resume-20261013-01'
PHASES = ('prepare','pre-freeze','freeze','post-freeze','startup','smoke','deps','model','candidate','close','report')

def read(path):
    def pairs(items):
        if len(items) != len(dict(items)): raise ValueError('duplicate_json_keys')
        return dict(items)
    return json.loads(pathlib.Path(path).read_text(encoding='utf-8'),object_pairs_hook=pairs,
        parse_constant=lambda _: (_ for _ in ()).throw(ValueError('nonfinite_json')))

def sha(path): return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()
def save_new(path, value):
    path = pathlib.Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write('\n'); stream.flush(); os.fsync(stream.fileno())
def file_map(root):
    root = pathlib.Path(root)
    result = {}
    for p in root.rglob('*'):
        if p.is_symlink(): raise ValueError('source_link_rejected')
        if p.is_file(): result[p.relative_to(root).as_posix()] = sha(p)
    return result
def phase_stem(phase, index=0): return phase + ('-case' + str(index) if index else '')
def phase_receipt_name(phase,index=0):
    # freeze.json is the immutable contract, never the lifecycle receipt.
    return 'freeze-phase.json' if phase=='freeze' else phase_stem(phase,index)+'.json'
def wsl_path(path):
    value=str(pathlib.Path(path)).replace('\\','/')
    if len(value)>2 and value[1:3]==':/': return '/mnt/'+value[0].lower()+value[2:]
    return value
def verify_package(package, source, expected, digest):
    if sha(package) != digest: raise ValueError('package_sha_changed')
    with zipfile.ZipFile(package) as archive:
        names = [n for n in archive.namelist() if not n.endswith('/')]
        if len(names) != len(set(names)): raise ValueError('duplicate_package_member')
        if any(pathlib.PurePosixPath(n).is_absolute() or '..' in pathlib.PurePosixPath(n).parts for n in names):
            raise ValueError('unsafe_package_member')
        actual = {n:hashlib.sha256(archive.read(n)).hexdigest() for n in names}
    if actual != expected: raise ValueError('package_namespace_or_files_changed')
    if file_map(source) != expected: raise ValueError('agent_source_changed')
    return actual
def check_clock(record):
    pairs = record.get('samples', [])
    if len(pairs) < 2: raise ValueError('complete_clock_failed:missing_samples')
    converted = []
    for p in pairs:
        wall, mono = p.get('wall'), p.get('mono')
        if (isinstance(wall,bool) or isinstance(mono,bool) or not isinstance(wall,(float,int))
                or not isinstance(mono,(float,int)) or not math.isfinite(wall) or not math.isfinite(mono)):
            raise ValueError('complete_clock_failed:invalid_sample')
        converted.append((wall,mono))
    maximum = 0
    for (w0,m0),(w1,m1) in zip(converted,converted[1:]):
        if m1 <= m0: raise ValueError('complete_clock_failed:non_increasing_monotonic')
        maximum=max(maximum,abs((w1-w0)-(m1-m0)))
    if maximum > .1 or record.get('passed') is not True:
        raise ValueError('complete_clock_failed:actual_interval')
    return {'passed':True,'max_interval_drift_seconds':maximum,'samples':len(pairs),
        'seconds':converted[-1][1]-converted[0][1]}
def completed_phase(root, phase, index=0, *, round_contract=None):
    root=pathlib.Path(root); stem=phase_stem(phase,index)
    try:
        record=read(root/phase_receipt_name(phase,index)); windows=read(root/('windows-'+stem+'.json'))
        check_clock(windows);check_clock(read(root/(stem+'-full-host-clock.json')))
        if (record.get('passed') is not True or windows.get('exit_code')!=0
                or record.get('phase')!=phase or windows.get('phase')!=phase
                or (record.get('case_index') or 0)!=index or (windows.get('case_index') or 0)!=index):
            raise ValueError('phase_identity_or_exit_failed')
        native=read(root/(stem+'.attempted.json'))
        if (native.get('once') is not True or native.get('phase')!=phase or (native.get('case_index') or 0)!=index
                or (root/(stem+'.failure.json')).exists()):
            raise ValueError('native_phase_identity_or_failure')
        marker=read(root/('windows-'+stem+'.attempted.json'))
        expected=['-d','Ubuntu-24.04','-u','han','--exec','python3','-B',wsl_path(REPO/'tools/formal_threecase_evaluation.py'),
            '--experiment',wsl_path(root.parent),phase]+(['--case',str(index)] if index else [])
        if round_contract is not None:
            expected += ['--round-contract',wsl_path(round_contract)]
        command=windows.get('command',[])
        cleanup=windows.get('cleanup',{})
        if (windows.get('schema_version')!='formal-threecase-windows-clock.1' or windows.get('verdict_saved') is not True
                or windows.get('started') is not True or windows.get('timed_out') is not False or windows.get('errors')!=[]
                or cleanup.get('windows_proxy_exit_confirmed') is not True or cleanup.get('parent_serial_lock_closed') is not True
                or cleanup.get('interrupted') is not False or not command or not command[0].lower().endswith('wsl.exe') or command[1:]!=expected
                or marker.get('once') is not True or marker.get('phase')!=phase or (marker.get('case_index') or 0)!=index):
            raise ValueError('windows_phase_lifecycle_or_command_untrusted')
        binding=marker.get('binding',{})
        if (binding.get('experiment')!=wsl_path(root.parent) or binding.get('host_sha256')!=sha(REPO/'tools/formal_threecase_evaluation.py')
                or binding.get('wrapper_sha256')!=sha(REPO/'tools/run_formal_threecase_phase.ps1')):
            raise ValueError('windows_attempt_host_identity_changed')
        if round_contract is not None:
            from tools.development_round_contract import load_contract
            contract=load_contract(round_contract)
            reference={'path':wsl_path(round_contract),'sha256':sha(round_contract),'round_id':contract['round_id'],
                'authority_sha256':contract['loop_authority_sha256']}
            if binding.get('round_contract')!=reference or native.get('round_contract')!=reference:
                raise ValueError('round_contract_phase_binding_changed')
        for kind,suffix in (('stdout','.log'),('stderr','.stderr.log')):
            log=windows.get('logs',{}).get(kind,{})
            if log.get('saved') is not True or sha(root/('launch-'+stem+suffix))!=log.get('sha256'):
                raise ValueError('windows_actual_log_changed')
        if phase=='freeze':
            contract=read(root/'freeze.json');seal=read(root/'freeze-seal.json');digest=sha(root/'freeze.json')
            if (record.get('result',{}).get('freeze_sha256')!=digest or seal.get('sha256')!=digest
                    or record['result'].get('host_commit')!=contract.get('host_commit')):
                raise ValueError('freeze_phase_contract_binding_changed')
        return record
    except OSError as exc: raise ValueError('phase_not_closed:'+stem) from exc
def require_case_order(root, index, *, case_ids=CASE_IDS, round_contract=None):
    if index not in (1,2,3): raise ValueError('invalid_case_index')
    for prior in range(1,index):
        try: completed_phase(root,'close',prior,round_contract=round_contract)
        except ValueError as exc:
            if 'clock' in str(exc): raise
            raise ValueError('prior_case_not_closed') from exc
        path=pathlib.Path(root)/('case-'+str(prior)+'-result.json');case=read(path)
        closure=read(pathlib.Path(root)/(phase_stem('close',prior)+'.json'))
        if (case.get('closed') is not True or case.get('case_index')!=prior or case.get('case_id')!=case_ids[prior-1]
                or closure['result'].get('case_result_sha256')!=sha(path)):
            raise ValueError('prior_case_not_closed')

def require_prior_phase_closure(root,active,*,round_contract=None):
    """No new operation follows a failed or interrupted parent/native phase."""
    root=pathlib.Path(root)
    if (root.parent/'hard-stop.json').exists() or list(root.glob('*.failure.json')):
        raise ValueError('evaluation_already_hard_stopped')
    if (root/('windows-'+active+'.json')).exists():
        raise ValueError('windows_phase_already_ended_no_retry')
    phases={}
    for path in root.glob('*.attempted.json'):
        if path.name in (active+'.attempted.json','windows-'+active+'.attempted.json'):continue
        record=read(path);phase=record.get('phase');index=record.get('case_index') or 0
        if phase not in PHASES or type(index) is not int or index not in (0,1,2,3) or record.get('once') is not True:
            raise ValueError('prior_attempt_identity_untrusted')
        stem=phase_stem(phase,index)
        if path.name not in (stem+'.attempted.json','windows-'+stem+'.attempted.json'):
            raise ValueError('prior_attempt_filename_identity_changed')
        phases[stem]=(phase,index)
    for path in root.glob('windows-*.json'):
        if path.name.endswith('.attempted.json'):continue
        verdict=read(path)
        if verdict.get('passed') is not True or verdict.get('exit_code')!=0:
            raise ValueError('prior_windows_phase_failed')
        stem=phase_stem(verdict.get('phase'),verdict.get('case_index') or 0)
        if stem not in phases:raise ValueError('prior_windows_attempt_missing')
    for phase,index in phases.values():completed_phase(root,phase,index,round_contract=round_contract)
def grade_case(model, candidate):
    model_status=model.get('termination',{}).get('kind','missing_model_report')
    verified=candidate.get('candidate_verified') is True
    return {'verified_fix':model_status=='model_finished' and verified,
        'candidate_verified':verified,'model_status':model_status,'candidate_status':candidate.get('outcome','not_run')}
def effective_model_report(agent_report,accounting):
    if accounting.get('timed_out') is True and accounting.get('accounting_closed') is True:
        result={'termination':{'kind':'model_timeout','origin':'host_process_deadline'},'formal_report_present':agent_report is not None}
        if agent_report is not None: result['agent_report']=agent_report
        return result
    if agent_report is None: raise ValueError('formal_model_report_missing_due_to_host_failure')
    return agent_report
def expansion_decision(rows, hard_stop=None):
    if hard_stop or len(rows)!=3 or any(r.get('closed') is not True for r in rows): return 'blocked'
    if any(r.get('systemic_blocker') for r in rows) or not any(r.get('verified_fix') for r in rows): return 'no_go_24'
    return 'go_24'

@lru_cache(maxsize=1)
def prior_host():
    sys.dont_write_bytecode=True
    path=PRIOR/'threecase_host.py'
    spec=importlib.util.spec_from_file_location('immutable_startup_contracts',path)
    mod=importlib.util.module_from_spec(spec)
    sys.path.insert(0,str(path.parent))
    try: spec.loader.exec_module(mod)
    finally: sys.path.pop(0)
    return mod

def modules():
    if str(REPO) not in sys.path: sys.path.insert(0,str(REPO))
    from tools import threecase_evaluation_runtime as runtime
    from tools import threecase_evaluation_validation as validation
    from tools import formal_case_validation as validator
    return runtime,validation,validator

def git(*args): return subprocess.check_output(['git',*args],cwd=REPO,text=True,timeout=30).strip()
def fixed_identity(snapshot=None):
    if git('branch','--show-current')!='feature/fullfile-evident-success-first': raise ValueError('wrong_feature_branch')
    raw=subprocess.check_output(['git','archive',COMMIT,'agent'],cwd=REPO,timeout=30)
    expected={}
    with tarfile.open(fileobj=io.BytesIO(raw)) as archive:
        for member in archive.getmembers():
            if member.isfile(): expected[member.name.removeprefix('agent/')]=hashlib.sha256(archive.extractfile(member).read()).hexdigest()
    if len(expected)!=61: raise ValueError('pinned_agent_file_count_changed')
    current=file_map(REPO/'agent')
    caches={n:d for n,d in current.items() if '__pycache__' in pathlib.PurePosixPath(n).parts or n.endswith('.pyc')}
    source={n:d for n,d in current.items() if n not in caches}
    if source!=expected: raise ValueError('agent_source_changed')
    # Ignored interpreter caches are recorded separately, never enter the package
    # or frozen snapshot. Source files and the exact archive remain strict.
    with zipfile.ZipFile(PACKAGE) as archive:
        members=[n for n in archive.namelist() if not n.endswith('/')]
        actual={n:hashlib.sha256(archive.read(n)).hexdigest() for n in members}
        if len(members)!=len(actual) or actual!=expected or sha(PACKAGE)!=PACKAGE_SHA:
            raise ValueError('package_namespace_or_files_changed')
    if snapshot: verify_package(PACKAGE,snapshot,expected,PACKAGE_SHA)
    return {'agent_commit':COMMIT,'agent_version':'0.4.12','files':expected,'package':str(PACKAGE),
        'package_sha256':PACKAGE_SHA,'ignored_caches_outside_snapshot':caches}

def verify_old_index():
    if sha(OLD/'evidence-index.json')!=INDEX_SHA: raise ValueError('immutable_history_index_changed')
    index=read(OLD/'evidence-index.json')
    for name,entry in index['files'].items():
        p=OLD/name
        if sha(p)!=entry['sha256'] or p.stat().st_size!=entry['bytes']: raise ValueError('immutable_history_evidence_changed:'+name)
    return {'sha256':INDEX_SHA,'files':len(index['files'])}

def current_hosts(): return {name:sha(REPO/'tools'/name) for name in HOST_FILES}
def runtime_env():
    authority=read(OLD/'budget-identity.json')
    key=pathlib.Path('/home/han/.config/buildbench/deepseek.key').read_text().strip()
    model={'provider':'deepseek','model':'deepseek-flash','base_url':'https://api.deepseek.com',
        'protocol':'responses','mode':'native','parameters':{'reasoning':{'effort':'none'}},'stream':False}
    if hashlib.sha256(json.dumps(model,sort_keys=True,separators=(',',':')).encode()).hexdigest()!=authority['provider_identity']:
        raise ValueError('configured_provider_identity_changed')
    if not key: raise ValueError('configured_credential_missing')
    return {'BB_AGENT_ALLOW_NETWORK':'1','BB_AGENT_PROVIDER':'deepseek','DEEPSEEK_API_KEY':key,
        'BB_AGENT_MAX_ATTEMPTS':'12','BB_AGENT_MAX_SECONDS':'600','BB_AGENT_TOKEN_LIMIT':'80000',
        'BB_AGENT_MAX_OUTPUT':'4096','BB_AGENT_MAX_CNY':'1','BB_AGENT_RAG':'1',
        'BB_AGENT_INPUT_CNY_PER_M':'2','BB_AGENT_OUTPUT_CNY_PER_M':'8',
        'BB_AGENT_CODE_COMMIT':COMMIT,'BB_AGENT_PRICING_BASIS':authority['pricing_basis'],
        'BB_AGENT_CHECKPOINT_ROUNDS':'2','BB_AGENT_CONVERGENCE_FRACTION':'0.35'}

def smoke_actions_valid(runtime):
    history=read(pathlib.Path(runtime)/'history.json')
    actions=[x for x in history if x.get('type')=='function_call']
    return bool(actions and actions[-1].get('name')=='finish'
        and any(x.get('name') in ('read_file','read_source') for x in actions)
        and any(x.get('name')=='apply_edits' for x in actions)
        and any(read(p).get('status')=='committed' for p in pathlib.Path(runtime).rglob('journal.json')))

def workspace_binding(workspace):
    _,_,v=modules();workspace=pathlib.Path(workspace)
    return {'immutable_input_files':file_map(workspace/'input'),
        'initial_repo_tree_sha256':v.tree_digest(v.tree_state(workspace/'work/repo'))}
def verify_workspace(workspace,binding,*,source_must_be_original):
    _,_,v=modules();workspace=pathlib.Path(workspace)
    if file_map(workspace/'input')!=binding['immutable_input_files']: raise ValueError('production_immutable_input_changed')
    if source_must_be_original and v.tree_digest(v.tree_state(workspace/'work/repo'))!=binding['initial_repo_tree_sha256']:
        raise ValueError('production_workspace_source_changed')

def historical_windows(path):
    record=read(path);check_clock(record)
    cleanup=record.get('cleanup',{})
    if (record.get('verdict_saved') is not True or record.get('exit_code')!=0 or record.get('timed_out') is not False
            or record.get('errors')!=[] or cleanup.get('windows_proxy_exit_confirmed') is not True or cleanup.get('interrupted') is not False):
        raise ValueError('historical_windows_lifecycle_untrusted')
    stem=pathlib.Path(path).stem.removeprefix('windows-')
    command=record.get('command',[])
    if '-B' not in command: raise ValueError('historical_windows_command_untrusted')
    helper=pathlib.Path(command[command.index('-B')+1])
    # The cysignals receipt was inherited byte-for-byte by the later host;
    # its actual launch logs still belong to the original command's host.
    origin=helper.parent/'evidence'
    if helper.name!='threecase_host.py' or not helper.is_file() or ROOT/'tmp' not in helper.parents:
        raise ValueError('historical_windows_host_path_untrusted')
    if sha(origin/pathlib.Path(path).name)!=sha(path): raise ValueError('historical_windows_inherited_receipt_changed')
    for kind,suffix in (('stdout','.log'),('stderr','.stderr.log')):
        entry=record.get('logs',{}).get(kind,{})
        if entry.get('saved') is not True or sha(origin/('launch-'+stem+suffix))!=entry.get('sha256'):
            raise ValueError('historical_windows_log_changed')
    record['audited_actual_logs']={str(origin/('launch-'+stem+suffix)):sha(origin/('launch-'+stem+suffix))
        for suffix in ('.log','.stderr.log')}
    return record

class Evaluation:
    case_ids=CASE_IDS
    def __init__(self, experiment):
        self.root=pathlib.Path(experiment).resolve()
        if self.root!=AUTHORIZED_EXPERIMENT.resolve(): raise ValueError('unauthorized_experiment_root')
        self.raw=self.root/'evidence'
        self.native=pathlib.Path.home()/self.root.name
        self.agent=self.native/'agent'; self.registry=self.raw/'model-registry.json'
    def completed(self,phase,index=0):return completed_phase(self.raw,phase,index)
    def prior_closure(self,active):return require_prior_phase_closure(self.raw,active)
    def phase_binding(self):return {}
    def environment(self):return runtime_env()
    def runtime_options(self,index):return {}
    def ensure_build_meter(self):
        if not (self.raw/'build-meter.json').is_file():raise ValueError('registered_build_meter_missing')
    def build_meter(self,index):
        return modules()[2].BuildMeter(self.raw/'build-meter.json',max_build_calls=6)
    def prepared(self): return read(self.raw/'prepared.json')
    def case_workspace(self,index):
        if index not in (1,2,3):raise ValueError('invalid_case_index')
        state=read(self.registry);cases=state.get('cases',[])
        if len(cases)!=3 or tuple(row.get('case_id') for row in cases)!=self.case_ids:
            raise ValueError('inherited_case_identity_changed')
        item=cases[index-1]
        if item.get('index')!=index:raise ValueError('inherited_case_order_changed')
        return pathlib.Path(item['workspace'])
    def guard(self):
        frozen=read(self.raw/'freeze.json')
        if sha(self.raw/'freeze.json')!=read(self.raw/'freeze-seal.json')['sha256']: raise ValueError('freeze_changed')
        if sha(self.raw/'prepared.json')!=frozen['prepared_sha256'] or current_hosts()!=frozen['host_files']: raise ValueError('frozen_host_or_inputs_changed')
        fixed_identity(self.agent)
        if git('rev-parse','HEAD')!=frozen['host_commit']: raise ValueError('host_commit_changed')
        for p,digest in self.prepared()['references'].items():
            if sha(p)!=digest: raise ValueError('original_bound_evidence_changed:'+p)
        if prior_host().verify_stable_environment()!=frozen['clock_stability']: raise ValueError('clock_stability_environment_changed')
        if hashlib.sha256(runtime_env()['DEEPSEEK_API_KEY'].encode()).hexdigest()!=frozen['credential_identity_sha256']:
            raise ValueError('frozen_credential_changed')
        r,val,v=modules();sys.path.insert(0,str(self.agent))
        from tools import threecase_generation_binding as binding
        binding.verify_binding(self.prepared()['generation_inheritance'],generation_root=self.root,
            registry_path=self.registry,meter_path=self.raw/'build-meter.json')
        registry=r._registry(self.registry)
        for item in registry['cases']:
            verify_workspace(item['workspace'],self.prepared()['production_workspace_bindings'][str(item['index'])],
                source_must_be_original=item['status']=='not_started')
        meter=read(self.raw/'build-meter.json');prefix=self.prepared()['original_build_prefix']
        if meter['max_build_calls']!=6 or meter['attempts'][:3]!=prefix or len(meter['attempts'])>6: raise ValueError('build_meter_identity_changed')
        if (self.raw/'build-meter.json.running').exists(): raise ValueError('uncertain_full_build_cleanup')
        if v.build_configuration()!=frozen['build_configuration']: raise ValueError('build_configuration_changed')
        for row,control in zip(frozen['cases'],self.prepared()['controls']):
            val.check_original_material(control,row,frozen['build_configuration'])
            val.current_image(row,control['result']['image'])
        return frozen
    def prepare(self):
        fixed=fixed_identity();oldindex=verify_old_index();p=read(ANCESTOR_EXPERIMENT/'evidence/prepared.json')
        rows=p['cases']
        if tuple(row['case_id'] for row in rows)!=CASE_IDS: raise ValueError('fixed_case_order_changed')
        if self.native.exists(): raise ValueError('fresh_native_root_required')
        self.native.mkdir(mode=0o700)
        self.agent.mkdir()
        with zipfile.ZipFile(PACKAGE) as archive: archive.extractall(self.agent)
        fixed_identity(self.agent);sys.path.insert(0,str(self.agent))
        r,val,v=modules();contracts=p['contracts'];controls=p['controls'];refs=dict(p['references'])
        for path,digest in refs.items():
            if sha(path)!=digest:raise ValueError('original_bound_evidence_changed:'+path)
        for i,row in enumerate(rows,1):
            contract_path=PRIOR/'evidence/cases'/str(i)/'case-ready.json';contract=read(contract_path)
            if (contract['passed'] is not True or contract['case_id']!=CASE_IDS[i-1]
                    or contract['code_commit']!=COMMIT or contract['production_instruction'] is not None
                    or contract['same_B_smoke']['package_sha256']!=PACKAGE_SHA): raise ValueError('case_ready_identity_changed')
            if contract!=contracts[i-1]:raise ValueError('inherited_case_ready_changed')
            control=controls[i-1]
            val.check_original_material(control,row,p['build_configuration'])
            for path,digest in contract['same_B_smoke']['evidence_sha256'].items():
                if sha(path)!=digest: raise ValueError('prior_success_smoke_material_changed')
                refs[path]=digest
        from tools import threecase_generation_binding as binding
        inherited=binding.bind_generation(self.raw,ANCESTOR_EXPERIMENT,generation_root=self.root,
            fixed_case_ids=CASE_IDS,history=HISTORY)
        refs.update(inherited['ancestor_reference_sha256'])
        refs[str(self.raw/'inheritance.json')]=inherited['inheritance_sha256']
        workspace_bindings=p['production_workspace_bindings']
        for i in (1,2,3):
            target=pathlib.Path(inherited['workspaces'][str(i)])
            verify_workspace(target,workspace_bindings[str(i)],source_must_be_original=True)
            original=pathlib.Path(rows[i-1]['prepared']['workspace'])
            if workspace_binding(target)!=workspace_binding(original):
                raise ValueError('canonical_production_source_differs_from_original')
        meter=read(self.raw/'build-meter.json')
        if len(meter['attempts'])!=3 or meter['max_build_calls']!=6: raise ValueError('original_build_prefix_not_three_of_six')
        smoke=self.native/'smoke'
        (smoke/'input').mkdir(parents=True);(smoke/'work/repo/input').mkdir(parents=True)
        save_new(smoke/'input/task.json',{'schema_version':'0.1','case_id':'synthetic-interface',
            'platform':{'source_arch':'x86_64','target_arch':'aarch64'}})
        (smoke/'input/initial-build.log').write_text('probe.txt:1: error: migration label before is obsolete; use after. Synthetic communication only, no build.\n',encoding='utf-8')
        (smoke/'work/repo/input/probe.txt').write_bytes(b'before\n')
        from tools.loop_budget import SharedLoopBudget
        authority=read(OLD/'budget-identity.json')
        shared=SharedLoopBudget(OLD/'shared-http-ledger.json',**authority,create=False)
        shared_before=shared.summary()
        save_new(self.raw/'prepared.json',{'fixed':fixed,'cases':rows,'contracts':contracts,'controls':controls,
            'references':refs,'old_index':oldindex,'build_configuration':p['build_configuration'],
            'original_build_prefix':meter['attempts'],'history':HISTORY,'shared_before':shared_before,
            'production_workspace_bindings':workspace_bindings,
            'generation_inheritance':inherited,
            'smoke_inheritance':{'old_interface_evidence_valid':True,'production_host_changed':True,
                'requires_new_smoke':True,'new_smoke_limit_http':6,'new_smoke_limit_cny':3},
            'runtime_public_environment':{k:value for k,value in runtime_env().items() if k!='DEEPSEEK_API_KEY'}})
        return {'HTTP':0,'target_full_builds':0,'three_originals_inherited':True}
    def clock_probe(self):
        prior_host().verify_stable_environment()
        with prior_host().ClockObservation(self.raw/(self.active+'-inner-clock.json')): time.sleep(30)
        score=check_clock(read(self.raw/(self.active+'-inner-clock.json')))
        if score['seconds']<30: raise ValueError('full_30second_clock_not_observed')
        return score
    def freeze(self):
        completed_phase(self.raw,'prepare');completed_phase(self.raw,'pre-freeze')
        fixed_identity(self.agent)
        if git('status','--porcelain'): raise ValueError('freeze_requires_clean_committed_host')
        frozen={'schema_version':'formal-fixed-threecase-freeze.1','agent_commit':COMMIT,
            'host_commit':git('rev-parse','HEAD'),'host_files':current_hosts(),
            'prepared_sha256':sha(self.raw/'prepared.json'),'cases':self.prepared()['cases'],
            'build_configuration':self.prepared()['build_configuration'],
            'clock_stability':prior_host().verify_stable_environment()}
        frozen['credential_identity_sha256']=hashlib.sha256(runtime_env()['DEEPSEEK_API_KEY'].encode()).hexdigest()
        frozen['smoke_input_files']=file_map(self.native/'smoke'/'input')
        frozen['smoke_original_source_sha256']=sha(self.native/'smoke/work/repo/input/probe.txt')
        save_new(self.raw/'freeze.json',frozen);save_new(self.raw/'freeze-seal.json',{'sha256':sha(self.raw/'freeze.json')})
        self.guard();return {'freeze_sha256':sha(self.raw/'freeze.json'),'host_commit':frozen['host_commit']}
    def startup(self):
        self.guard();self.completed('post-freeze')
        r,_,_=modules();checks={}
        for i in (1,2,3):
            checks[str(i)]=r.run_official(self.case_workspace(i),self.agent,self.native/'startup'/str(i),
                environment=self.environment(),registry_path=self.registry,case_index=i,mode='preflight',**self.runtime_options(i))
            if checks[str(i)]['actual_http']!=0 or not checks[str(i)]['accounting_closed']: raise ValueError('preflight_not_no_send')
        return {'HTTP':0,'checks':checks}
    def smoke(self):
        self.guard();completed_phase(self.raw,'startup');r,_,_=modules()
        frozen=read(self.raw/'freeze.json')
        if file_map(self.native/'smoke/input')!=frozen['smoke_input_files'] or sha(self.native/'smoke/work/repo/input/probe.txt')!=frozen['smoke_original_source_sha256']:
            raise ValueError('smoke_frozen_input_changed')
        result=r.run_smoke(self.agent,self.native/'smoke',self.raw/'smoke-runtime',
            environment=runtime_env(),shared_config={'path':str(OLD/'shared-http-ledger.json'),
            'authority':read(OLD/'budget-identity.json'),'generation':self.root.name+'-smoke','create':False},
            generation=self.root.name+'-smoke')
        result['independent_actions_valid']=smoke_actions_valid(self.native/'smoke/output/runtime-state')
        result['passed']=result.get('interface_passed') is True and result['independent_actions_valid'] and result.get('accounting_closed') is True
        save_new(self.raw/'smoke-acceptance.json',result)
        if result['passed'] is not True: raise ValueError('fresh_preparation_smoke_acceptance_failed')
        return result
    def case_gate(self,index):
        self.guard();self.completed('smoke');require_case_order(self.raw,index,case_ids=self.case_ids,
            round_contract=getattr(self,'contract_path',None))
        if read(self.raw/'smoke.json')['result'].get('passed') is not True: raise ValueError('fresh_smoke_acceptance_not_passed')
    def deps(self,index):
        self.case_gate(index);_,val,_=modules();p=self.prepared()
        return val.probe_dependencies(p['cases'][index-1],p['controls'][index-1],p['build_configuration'],
            self.native/'dependencies'/str(index),prior_host().ClockObservation,val.contracts().DockerClockObservation)
    def model(self,index):
        self.case_gate(index);self.completed('deps',index);r,_,_=modules()
        result=r.run_official(self.case_workspace(index),self.agent,self.native/'runtime'/str(index),
            environment=self.environment(),registry_path=self.registry,case_index=index,**self.runtime_options(index))
        work=self.case_workspace(index)
        verify_workspace(work,self.prepared()['production_workspace_bindings'][str(index)],source_must_be_original=False)
        _,_,v=modules();result['post_model_repo_tree_sha256']=v.tree_digest(v.tree_state(work/'work/repo'))
        return result
    def candidate(self,index):
        self.case_gate(index);self.completed('model',index);_,val,v=modules();p=self.prepared()
        self.ensure_build_meter()
        expected=read(self.raw/(phase_stem('model',index)+'.json'))['result']['post_model_repo_tree_sha256']
        if v.tree_digest(v.tree_state(self.case_workspace(index)/'work/repo'))!=expected:
            raise ValueError('candidate_source_changed_after_model')
        return val.validate_candidate(pathlib.Path(p['cases'][index-1]['prepared']['workspace']),
            self.case_workspace(index),p['cases'][index-1],p['controls'][index-1],p['build_configuration'],
            self.native/'candidate'/str(index),self.build_meter(index),
            prior_host().ClockObservation,val.contracts().DockerClockObservation)
    def close(self,index):
        self.case_gate(index);self.completed('candidate',index)
        workspace=self.case_workspace(index)
        report_path=workspace/'output/runtime-state/run-report.json'
        candidate=read(self.native/'candidate'/str(index)/'result.json')
        accounting=read(self.native/'runtime'/str(index)/'runtime-receipt.json')
        report=effective_model_report(read(report_path) if report_path.exists() else None,accounting)
        grade=grade_case(report,candidate)
        result={'closed':True,'case_index':index,'case_id':self.case_ids[index-1],**grade,
            'model':report,'candidate':candidate,'accounting':accounting,'workspace':str(workspace)}
        path=self.raw/('case-'+str(index)+'-result.json');save_new(path,result)
        return {**grade,'case_result_sha256':sha(path)}
    def report(self):
        rows=[];hard=sorted(self.raw.glob('*.failure.json'));delivery=None
        try:
            delivery=fixed_identity(self.agent)
            if (self.raw/'freeze.json').exists():
                frozen=read(self.raw/'freeze.json')
                if current_hosts()!=frozen['host_files'] or git('rev-parse','HEAD')!=frozen['host_commit']:
                    raise ValueError('delivery_host_or_commit_differs_from_tested')
        except (ValueError,OSError,subprocess.SubprocessError) as exc:
            delivery={'passed':False,'reason':str(exc)}
        for i in (1,2,3):
            path=self.raw/('case-'+str(i)+'-result.json')
            if path.exists():
                row=read(path)
                try: completed_phase(self.raw,'close',i)
                except ValueError: row['closed']=False
            else: row={'case_id':CASE_IDS[i-1],'closed':False,'verified_fix':False,'model_status':'not_run_due_to_stop'}
            rows.append(row)
        result={'cases':rows,'completed':sum(x['closed'] for x in rows),
            'verified':sum(x['closed'] and x.get('verified_fix',False) for x in rows),
            'expansion_decision':expansion_decision(rows,hard_stop=bool(hard) or delivery.get('passed') is False),'failures':[str(p) for p in hard],
            'agent_commit':COMMIT,'package_sha256':PACKAGE_SHA,'history':HISTORY,'decision_provisional':True,
            'delivery_identity':delivery,
            'decision_requires_evidence_review':'Root reviews full terminal/tool/candidate evidence before final expansion-decision.json'}
        save_new(self.raw/'evaluation-result.json',result);return result
    def run(self,phase,index=0):
        self.raw.mkdir(parents=True,exist_ok=True);self.active=phase_stem(phase,index)
        if phase!='report':self.prior_closure(self.active)
        save_new(self.raw/(self.active+'.attempted.json'),{'once':True,'phase':phase,'case_index':index,**self.phase_binding()})
        failure=None;result=None;stage='clock_entry'
        try:
            with prior_host().ClockObservation(self.raw/(self.active+'-full-host-clock.json')):
                stage='operation'
                try:
                    if phase=='prepare': result=self.prepare()
                    elif phase in ('pre-freeze','post-freeze'):
                        if phase=='post-freeze': self.guard();self.completed('freeze')
                        else: self.completed('prepare')
                        result=self.clock_probe()
                    elif phase in ('freeze','startup','smoke','report'): result=getattr(self,phase)()
                    else: result=getattr(self,phase)(index)
                except BaseException as exc:
                    failure={'phase':phase,'case_index':index,'stage':stage,'type':type(exc).__name__,'reason':str(exc)}
                stage='clock_exit'
            stage='clock_verification'
            check_clock(read(self.raw/(self.active+'-full-host-clock.json')))
            if failure is None:
                receipt={'phase':phase,'case_index':index,'passed':True,'result':result,**self.phase_binding()}
                stage='phase_receipt'
                save_new(self.raw/phase_receipt_name(phase,index),receipt)
                stage='phase_output'
                print(json.dumps({'phase':phase,'case_index':index,'passed':True},ensure_ascii=False),flush=True)
        except BaseException as exc:
            failure={'phase':phase,'case_index':index,'stage':stage,'type':type(exc).__name__,
                'reason':str(exc),'prior_failure':failure}
        if failure:
            save_new(self.raw/(self.active+'.failure.json'),failure);raise ValueError(json.dumps(failure,ensure_ascii=False))
        return receipt

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--experiment',required=True)
    parser.add_argument('--round-contract')
    parser.add_argument('phase',choices=PHASES)
    parser.add_argument('--case',dest='index',type=int,default=0)
    args=parser.parse_args()
    if (args.phase in ('deps','model','candidate','close'))!=(args.index in (1,2,3)): parser.error('phase/case mismatch')
    if args.round_contract:
        if str(REPO) not in sys.path:sys.path.insert(0,str(REPO))
        from tools.development_threecase_round import DevelopmentEvaluation
        evaluation=DevelopmentEvaluation(args.experiment,args.round_contract)
    else:evaluation=Evaluation(args.experiment)
    evaluation.run(args.phase,args.index)

if __name__=='__main__': main()
