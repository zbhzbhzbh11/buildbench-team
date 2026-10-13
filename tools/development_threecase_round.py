"""Authenticated new-version development rounds using the production lifecycle."""
from __future__ import annotations

import hashlib
import json
import pathlib
import shutil
import subprocess
import sys
import zipfile

from tools import formal_threecase_evaluation as host
from tools.development_round_contract import load_contract, load_authority, verify_agent_identity, expansion_decision


DEVELOPMENT_HOST_FILES = ('development_threecase_round.py', 'development_round_contract.py',
    'development_loop_budget.py', 'development_environment_resume.py')


def clone_original_workspace(original, target):
    """Copy original immutable inputs/source; no prior runtime or ledger is inherited."""
    original, target = pathlib.Path(original), pathlib.Path(target)
    if target.exists():raise ValueError('fresh_case_workspace_required')
    for directory in (original/'input', original/'work/repo'):
        if not directory.is_dir() or any(path.is_symlink() for path in (directory,*directory.rglob('*'))):
            raise ValueError('original_workspace_missing_or_linked')
    target.mkdir(parents=True)
    shutil.copytree(original/'input',target/'input')
    shutil.copytree(original/'work/repo',target/'work/repo')


class DevelopmentEvaluation(host.Evaluation):
    def __init__(self, experiment, round_contract):
        self.contract_path=pathlib.Path(round_contract)
        self.contract=load_contract(self.contract_path)
        self.contract_sha256=host.sha(self.contract_path)
        self.authority_path=pathlib.Path(self.contract['loop_authority_path'])
        self.authority=load_authority(self.authority_path)
        self.root=pathlib.Path(experiment).resolve()
        if self.root!=pathlib.Path(self.contract['root']):raise ValueError('development_experiment_root_changed')
        self.raw=self.root/'evidence'
        self.native=pathlib.Path(self.contract['native_root'])
        self.agent=self.native/'agent'
        self.registry=self.raw/'model-registry.json'
        self.case_ids=tuple(self.contract['case_ids'])

    def contract_reference(self):
        self.verify_contract()
        return {'path':host.wsl_path(self.contract_path),'sha256':self.contract_sha256,
            'round_id':self.contract['round_id'],'authority_sha256':self.contract['loop_authority_sha256']}

    def verify_contract(self):
        if host.sha(self.contract_path)!=self.contract_sha256 or load_contract(self.contract_path)!=self.contract:
            raise ValueError('development_round_contract_changed')

    def phase_binding(self):return {'round_contract':self.contract_reference()}
    def completed(self,phase,index=0):
        self.verify_contract()
        return host.completed_phase(self.raw,phase,index,round_contract=self.contract_path)
    def prior_closure(self,active):
        self.verify_contract()
        return host.require_prior_phase_closure(self.raw,active,round_contract=self.contract_path)
    def identity(self,snapshot=None):return verify_agent_identity(self.contract,snapshot)
    def current_hosts(self):
        return {name:host.sha(host.REPO/'tools'/name)
            for name in (*host.HOST_FILES,*DEVELOPMENT_HOST_FILES)}
    def shared(self):
        source=self.agent if self.agent.is_dir() else host.REPO/'agent'
        if str(source) not in sys.path:sys.path.insert(0,str(source))
        from tools.development_loop_budget import DevelopmentLoopBudget
        return DevelopmentLoopBudget(pathlib.Path(self.authority['loop_root'])/'total-budget.json',
            authority_path=self.authority_path,create=False)
    def development(self,index):
        self.verify_contract()
        return {'authority_path':str(self.authority_path),'round_id':self.contract['round_id'],
            'contract_path':str(self.contract_path),'contract_sha256':self.contract_sha256,
            'partition_id':self.contract['round_id']+(':smoke' if index==0 else ':case'+str(index)),
            'agent_commit':self.contract['agent']['commit']}
    def runtime_options(self,index):return {'development':self.development(index)}
    def environment(self):
        # The provider/key source remains the established production authority.
        # Rebind only the authenticated new Agent identity, never provider limits.
        environment=host.runtime_env()
        old=host.read(host.OLD/'budget-identity.json')
        if (old['provider_identity']!=self.authority['provider']['identity_sha256']
                or old['pricing_basis']!=self.authority['provider']['pricing_basis']):
            raise ValueError('development_provider_or_pricing_changed')
        environment['BB_AGENT_CODE_COMMIT']=self.contract['agent']['commit']
        if self.contract.get('http_amendment'):
            environment['BB_AGENT_MAX_ATTEMPTS']='unlimited'
        return environment
    def ensure_build_meter(self):
        self.shared().summary()
    def build_meter(self,index):
        from tools.development_loop_budget import DevelopmentBuildMeter
        return DevelopmentBuildMeter(self.shared(),self.contract['round_id'],self.case_ids[index-1])

    def prepare(self):
        self.verify_contract();fixed=self.identity()
        if host.git('rev-parse','HEAD')!=self.contract['host_commit']:
            raise ValueError('development_host_commit_changed')
        prior=host.read(self.contract['history_source']['legacy_prepared_path'])
        rows=prior['cases']
        if tuple(row['case_id'] for row in rows)!=self.case_ids:raise ValueError('development_case_order_changed')
        refs=dict(prior['references'])
        refs.update({str(self.contract_path):self.contract_sha256,
            str(self.authority_path):self.contract['loop_authority_sha256']})
        if self.contract.get('http_amendment'):
            refs[self.contract['http_amendment']['path']]=self.contract['http_amendment']['sha256']
        if 'environment_resume' in self.contract:
            from tools.development_environment_resume import environment_resume_references
            refs.update(environment_resume_references(self.contract))
        for kind in ('legacy_prepared','legacy_results'):
            refs[self.contract['history_source'][kind+'_path']]=self.contract['history_source'][kind+'_sha256']
        for path,digest in refs.items():
            if host.sha(path)!=digest:raise ValueError('original_bound_evidence_changed:'+path)
        if self.native.exists():raise ValueError('fresh_native_root_required')
        self.native.mkdir(parents=True,mode=0o700)
        self.agent.mkdir()
        with zipfile.ZipFile(self.contract['agent']['package_path']) as archive:archive.extractall(self.agent)
        self.identity(self.agent)
        if str(self.agent) not in sys.path:sys.path.insert(0,str(self.agent))
        runtime,validation,_=host.modules()
        from src.budget import Ledger
        bindings=[];workspace_bindings={}
        for index,(row,control) in enumerate(zip(rows,prior['controls']),1):
            validation.check_original_material(control,row,prior['build_configuration'])
            original=pathlib.Path(row['prepared']['workspace'])
            target=self.native/'cases'/str(index)/'workspace'
            clone_original_workspace(original,target)
            bound=host.workspace_binding(original)
            host.verify_workspace(target,bound,source_must_be_original=True)
            workspace_bindings[str(index)]=bound
            if runtime.workspace_case_id(target)!=self.case_ids[index-1]:
                raise ValueError('development_cloned_case_identity_changed')
            seed=self.raw/'seeds'/str(index)/'budget-ledger.json'
            calls=self.contract['partitions'][self.contract['round_id']+':case'+str(index)]['max_http']
            if calls is None:Ledger(seed,1,None,None,stage_limits=None)
            else:Ledger(seed,1,calls,{'deepseek':calls})
            refs[str(seed)]=host.sha(seed)
            local=target/'output/runtime-state'
            bindings.append(dict(index=index,case_id=self.case_ids[index-1],workspace=str(target),
                source_ledger_path=str(seed),source_ledger_sha256=host.sha(seed),
                ledger_path=str(local/'budget-ledger.json'),case_budget_path=str(local/'case-budget.json')))
        runtime.initialize_case_registry(self.registry,bindings,self.authority['history'],development=self.development(1))
        smoke=self.native/'smoke'
        (smoke/'input').mkdir(parents=True);(smoke/'work/repo/input').mkdir(parents=True)
        host.save_new(smoke/'input/task.json',{'schema_version':'0.1','case_id':'synthetic-interface',
            'platform':{'source_arch':'x86_64','target_arch':'aarch64'}})
        (smoke/'input/initial-build.log').write_text('probe.txt:1: error: migration label before is obsolete; use after. Synthetic communication only, no build.\n',encoding='utf-8')
        (smoke/'work/repo/input/probe.txt').write_bytes(b'before\n')
        smoke_calls=self.contract['round_limits']['smoke_http']
        if smoke_calls is None:Ledger(smoke/'output/runtime-state/budget-ledger.json',3,None,None,stage_limits=None)
        else:Ledger(smoke/'output/runtime-state/budget-ledger.json',3,smoke_calls,{'deepseek':smoke_calls})
        total=self.shared()
        total.register_round(self.contract['round_id'],self.contract_path)
        host.save_new(self.raw/'prepared.json',{'fixed':fixed,'cases':rows,'contracts':prior['contracts'],
            'controls':prior['controls'],'references':refs,'build_configuration':prior['build_configuration'],
            'history':self.authority['history'],'production_workspace_bindings':workspace_bindings,
            'development':self.phase_binding(),'shared_before':total.summary(),
            'smoke_inheritance':{'requires_new_smoke':True,'new_smoke_limit_http':smoke_calls,'new_smoke_limit_cny':3},
            'runtime_public_environment':{k:v for k,v in self.environment().items() if k!='DEEPSEEK_API_KEY'}})
        return {'HTTP':0,'target_full_builds':0,'three_originals_cloned':True,'round_id':self.contract['round_id']}

    def guard(self):
        self.verify_contract()
        frozen=host.read(self.raw/'freeze.json')
        if host.sha(self.raw/'freeze.json')!=host.read(self.raw/'freeze-seal.json')['sha256']:
            raise ValueError('freeze_changed')
        if (frozen.get('round_contract')!=self.contract_reference()
                or frozen.get('http_amendment')!=self.contract.get('http_amendment')
                or host.sha(self.raw/'prepared.json')!=frozen['prepared_sha256']
                or self.current_hosts()!=frozen['host_files']):raise ValueError('frozen_host_or_inputs_changed')
        self.identity(self.agent)
        if host.git('rev-parse','HEAD')!=self.contract['host_commit'] or frozen['host_commit']!=self.contract['host_commit']:
            raise ValueError('host_commit_changed')
        if host.git('status','--porcelain'):raise ValueError('frozen_host_requires_clean_committed_source')
        for path,digest in self.prepared()['references'].items():
            if host.sha(path)!=digest:raise ValueError('original_bound_evidence_changed:'+path)
        if host.prior_host().verify_stable_environment()!=frozen['clock_stability']:
            raise ValueError('clock_stability_environment_changed')
        if hashlib.sha256(self.environment()['DEEPSEEK_API_KEY'].encode()).hexdigest()!=frozen['credential_identity_sha256']:
            raise ValueError('frozen_credential_changed')
        if str(self.agent) not in sys.path:sys.path.insert(0,str(self.agent))
        runtime,validation,validator=host.modules()
        registry=runtime._registry(self.registry)
        if tuple(row['case_id'] for row in registry['cases'])!=self.case_ids:
            raise ValueError('development_registry_case_order_changed')
        for row in registry['cases']:
            index=row['index'];expected=self.native/'cases'/str(index)/'workspace'
            if pathlib.Path(row['workspace'])!=expected:raise ValueError('development_canonical_workspace_changed')
            host.verify_workspace(expected,self.prepared()['production_workspace_bindings'][str(index)],
                source_must_be_original=row['status']=='not_started')
        total=self.shared().summary()
        if total['identity']!=frozen.get('total_budget_identity'):
            raise ValueError('development_total_budget_identity_changed')
        for key,entry in self.contract['partitions'].items():
            actual=total['partitions'].get(key,{})
            if any(actual.get(name)!=value for name,value in entry.items()):
                raise ValueError('development_partition_binding_changed')
        if self.build_meter(1).summary()['active_or_uncertain']:raise ValueError('uncertain_full_build_cleanup')
        if validator.build_configuration()!=frozen['build_configuration']:raise ValueError('build_configuration_changed')
        for row,control in zip(frozen['cases'],self.prepared()['controls']):
            validation.check_original_material(control,row,frozen['build_configuration'])
            validation.current_image(row,control['result']['image'])
        return frozen

    def freeze(self):
        self.completed('prepare');self.completed('pre-freeze');self.identity(self.agent)
        if host.git('status','--porcelain'):raise ValueError('freeze_requires_clean_committed_host')
        if host.git('rev-parse','HEAD')!=self.contract['host_commit']:raise ValueError('host_commit_changed')
        frozen={'schema_version':'agent-development-round-freeze.1','agent_commit':self.contract['agent']['commit'],
            'agent_version':self.contract['agent']['version'],'host_commit':self.contract['host_commit'],
            'host_files':self.current_hosts(),'round_contract':self.contract_reference(),
            'http_amendment':self.contract.get('http_amendment'),
            'prepared_sha256':host.sha(self.raw/'prepared.json'),'cases':self.prepared()['cases'],
            'build_configuration':self.prepared()['build_configuration'],
            'clock_stability':host.prior_host().verify_stable_environment(),
            'credential_identity_sha256':hashlib.sha256(self.environment()['DEEPSEEK_API_KEY'].encode()).hexdigest(),
            'smoke_input_files':host.file_map(self.native/'smoke/input'),
            'smoke_original_source_sha256':host.sha(self.native/'smoke/work/repo/input/probe.txt'),
            'total_budget_identity':self.shared().summary()['identity']}
        host.save_new(self.raw/'freeze.json',frozen)
        host.save_new(self.raw/'freeze-seal.json',{'sha256':host.sha(self.raw/'freeze.json')})
        self.guard()
        return {'freeze_sha256':host.sha(self.raw/'freeze.json'),'host_commit':frozen['host_commit']}

    def smoke(self):
        self.guard();self.completed('startup')
        frozen=host.read(self.raw/'freeze.json');smoke=self.native/'smoke'
        if (host.file_map(smoke/'input')!=frozen['smoke_input_files']
                or host.sha(smoke/'work/repo/input/probe.txt')!=frozen['smoke_original_source_sha256']):
            raise ValueError('smoke_frozen_input_changed')
        dev=self.development(0)
        config={'path':str(pathlib.Path(self.authority['loop_root'])/'total-budget.json'),'dev':True,
            'create':False,'generation':dev['partition_id'],'partition_id':dev['partition_id'],
            'authority_path':dev['authority_path'],'contract_path':dev['contract_path'],
            'contract_sha256':dev['contract_sha256']}
        result=host.modules()[0].run_smoke(self.agent,smoke,self.raw/'smoke-runtime',config,
            dev['partition_id'],self.environment())
        result['independent_actions_valid']=host.smoke_actions_valid(smoke/'output/runtime-state')
        result['passed']=(result.get('interface_passed') is True and result['independent_actions_valid']
            and result.get('accounting_closed') is True)
        host.save_new(self.raw/'smoke-acceptance.json',result)
        if result['passed'] is not True:raise ValueError('fresh_preparation_smoke_acceptance_failed')
        return result

    def report(self):
        self.verify_contract();rows=[];hard=sorted(self.raw.glob('*.failure.json'))
        try:
            delivery=self.identity(self.agent)
            if (self.raw/'freeze.json').exists():self.guard()
        except (ValueError,OSError,subprocess.SubprocessError) as exc:
            delivery={'passed':False,'reason':str(exc)}
        for index,case_id in enumerate(self.case_ids,1):
            path=self.raw/f'case-{index}-result.json'
            if path.exists():
                row=host.read(path)
                try:self.completed('close',index)
                except ValueError:row['closed']=False
                if row.get('case_index')!=index or row.get('case_id')!=case_id:
                    raise ValueError('development_result_case_identity_changed')
                row['status']=row.get('candidate_status',row.get('model_status','completed'))
            else:row={'case_index':index,'case_id':case_id,'closed':False,'verified_fix':False,'status':'not_run_due_to_stop'}
            rows.append(row)
        status=expansion_decision(rows,hard_stop=bool(hard) or delivery.get('passed') is False)
        result={'schema_version':'agent-development-round-result.1','round_id':self.contract['round_id'],
            'version':self.contract['agent']['version'],'agent_version':self.contract['agent']['version'],
            'agent_commit':self.contract['agent']['commit'],'host_commit':self.contract['host_commit'],
            'completed_cases':sum(row['closed'] is True for row in rows),'cases':rows,'status':status,
            'verified_fixes':sum(row['closed'] is True and row.get('verified_fix') is True for row in rows),
            'round_contract':self.contract_reference(),'delivery_identity':delivery,'failures':[str(path) for path in hard],
            'history':self.authority['history'],'development_budget':self.shared().summary()}
        result.update(decision_provisional=True,
            decision_requires_evidence_review='Root reviews actual native/model/tool/candidate traces, systemic blockers and the completed parent Windows report clock before an independent final decision and budget.close_round.')
        # The enclosing native and parent Windows report clocks are still open.
        # Root writes the canonical contract result exactly once after closure
        # and independent evidence adjudication, then closes its shared round.
        host.save_new(self.raw/'evaluation-result.json',result)
        return result
