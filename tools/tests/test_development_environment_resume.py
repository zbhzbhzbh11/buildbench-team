"""Environment resume is evidence-bound; these fixtures never send requests."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools import development_round_contract as c
from tools import formal_case_validation as v
from tools import threecase_evaluation_validation as val


class ResumeFixture:
    """Disposable receipts with actual files, hashes, clocks and launch argv.

    Only the unrelated original-build validation is stubbed in unit tests.
    A real retained-original proof is also validated in the development run.
    """
    def __init__(self, root):
        from tools.tests.test_development_round_contract import DevelopmentContractTests
        base = DevelopmentContractTests('test_exact_contract_loads_and_does_not_create_budget_or_workspace')
        base.setUp()
        self.base = base
        self.root = base.root
        self.prior = base.contract
        self.prior['input_from_original'] = True
        self.contract = deepcopy(self.prior)
        self.contract.update(round_id='round-0002', prior_round_id='round-0001',
            root=str(self.root/'rounds/round-0002'), native_root=str(self.root/'native/round-0002'),
            result_path=str(self.root/'rounds/round-0002/round-result.json'))
        self.contract['partitions'] = {}
        for i in range(4):
            label = 'smoke' if i == 0 else f'case{i}'
            part = deepcopy(self.prior['partitions']['round-0001:'+label])
            part.update(round_id='round-0002', local_path=str(Path(self.contract['native_root']) /
                ('smoke' if i == 0 else f'cases/{i}/workspace') / 'output/runtime-state/budget-ledger.json'))
            self.contract['partitions']['round-0002:'+label] = part
        self.nonce = '1'*32
        self.paths = {}
        self.refs = {}
        self.write_ref('prior_contract', Path(self.prior['root'])/'contract.json', self.prior)
        result = dict(schema_version='agent-development-round-result.1',round_id='round-0001',
            status='blocked',completed_cases=0,verified_fixes=0,agent_version=self.prior['agent']['version'],
            agent_commit=self.prior['agent']['commit'],cases=[dict(case_index=i,case_id=ident,
                status='not_run_due_to_stop',closed=False,verified_fix=False) for i,ident in enumerate(self.prior['case_ids'],1)],
            round_contract=self.refs['prior_contract'],development_budget={'identity':{'nonce':self.nonce}},
            decision_provisional=False,failures=[str(Path(self.prior['root'])/'evidence/deps-case1.failure.json')])
        self.write(result['failures'][0],dict(phase='deps',case_index=1,stage='operation',
            type='ValidationHardStop',reason='dependency_probe_environment_failure'))
        self.write_ref('prior_result', self.prior['result_path'], result)
        registry = dict(development={'round_id':'round-0001','contract_path':self.refs['prior_contract']['path'],
            'contract_sha256':self.refs['prior_contract']['sha256']},cases=[])
        for i, ident in enumerate(self.prior['case_ids'],1):
            ws = Path(self.prior['native_root'])/f'cases/{i}/workspace'
            ledger = ws/'output/runtime-state/budget-ledger.json'
            self.write(ledger, {'records':[]})
            registry['cases'].append(dict(index=i,case_id=ident,workspace=str(ws),status='not_started',
                attempt=None,ledger_path=str(ledger),checkpoint_ledger_sha256=c.sha(ledger),
                source_ledger_path=str(ledger),source_ledger_sha256=c.sha(ledger),
                case_budget_path=str(ledger.with_name('case-budget.json')),checkpoint_case_budget_sha256=None))
        self.write_ref('prior_registry',Path(self.prior['root'])/'evidence/model-registry.json',registry)
        self.native = self.root/'recovery-native'
        self.recovery = self.root/'recovery'
        config = v.build_configuration()
        row = dict(case_id='one',arch='amd64',metadata={'case_id':'one','platform':{
            'distribution':'ubuntu','series':'focal','target_arch':'amd64'}},candidate_sha256='2'*64,
            prepared={'repo':str(self.root/'original/repo')})
        row['build_profile'] = v.build_profile(row['metadata'])
        artifacts = self.native/'dependencies/1/artifacts'
        toolchain = {}
        for name in val.TOOLCHAIN:
            self.write(artifacts/name, name, raw=True)
            toolchain[name] = c.sha(artifacts/name)
        self.write(artifacts/'target-architecture.txt','amd64\n',raw=True)
        image = {'Id':'sha256:'+'3'*64,'Os':'linux','Architecture':'amd64','RepoDigests':['ubuntu@sha256:'+'4'*64]}
        control = {'result':{'image':image,'toolchain':toolchain,'validation_environment_sha256':'5'*64}}
        self.prepared = dict(fixed={'agent_commit':self.prior['agent']['commit'],
            'agent_version':self.prior['agent']['version'],'files':self.prior['agent']['files'],
            'package':self.prior['agent']['package_path'],'package_sha256':self.prior['agent']['package_sha256']},
            cases=[row,{**row,'case_id':'two'},{**row,'case_id':'three'}],controls=[control]*3,
            build_configuration=config,references={})
        self.prepared_path = Path(self.prior['root'])/'evidence/prepared.json'
        self.write(self.prepared_path,self.prepared)
        command = v.docker_command(Path(row['prepared']['repo'])/'input',artifacts,row['metadata'],
            'bb-production-deps-offline',1800,configuration=config)
        command[-1]=val.dependencies_script()
        launch = dict(container='bb-production-deps-offline',command=command,case_id='one',
            candidate_sha256=row['candidate_sha256'],profile=row['build_profile'],
            build_configuration_sha256=v.tree_digest(config),script_sha256=v.digest(command[-1].encode()),HTTP=0,target_full_builds=0)
        self.write(artifacts.parent/'launch.json',launch)
        self.write(artifacts.parent/'attempt.json',{'once':True,'case_id':'one','HTTP':0,'target_full_builds':0})
        self.write(artifacts.parent/'dependencies.log','dependency installation completed\n',raw=True)
        self.clock(artifacts.parent/'host-clock.json')
        self.clock(artifacts.parent/'docker-clock.json')
        self.clock(artifacts.parent/'resources.json',resources=True)
        self.clock(self.native/'complete-host-clock.json')
        self.write_ref('recovery_complete_clock',self.native/'complete-host-clock.json',
            c.read(self.native/'complete-host-clock.json'))
        dependency = dict(passed=True,HTTP=0,target_full_builds=0,cleanup_confirmed=True,toolchain=toolchain,
            image={'image':image},command=command,original_script_sha256=v.digest(v.BUILD_SCRIPT.encode()),
            probe_script_sha256=v.digest(command[-1].encode()),case_id='one',original_candidate_sha256=row['candidate_sha256'],
            actual_resources={'NanoCpus':2000000000,'CpusetCpus':'','Memory':4294967296,'PidsLimit':1024},
            validation_environment_sha256='5'*64,
            evidence_sha256={str(p):c.sha(p) for p in artifacts.parent.rglob('*') if p.is_file()})
        self.dep_path = artifacts.parent/'result.json'
        self.write(self.dep_path,dependency)
        failed_root = Path(self.prior['native_root'])/'dependencies/1'
        self.clock(failed_root/'host-clock.json');self.clock(failed_root/'docker-clock.json')
        self.clock(failed_root/'resources.json',resources=True)
        self.write(failed_root/'dependencies.log','Could not handshake: The TLS connection was non-properly terminated.\n',raw=True)
        old_launch=deepcopy(launch)
        old_launch['command']=v.docker_command(Path(row['prepared']['repo'])/'input',failed_root/'artifacts',
            row['metadata'],old_launch['container'],1800,configuration=config)
        old_launch['command'][-1]=val.dependencies_script()
        self.write(failed_root/'launch.json',old_launch)
        self.write(failed_root/'attempt.json',{'once':True,'case_id':'one','HTTP':0,'target_full_builds':0})
        self.write_ref('prior_dependency',failed_root/'result.json',dict(passed=False,cleanup_confirmed=True,
            failure={'type':'ValidationHardStop','reason':'dependency_probe_environment_failure'},
            evidence_sha256={str(p):c.sha(p) for p in failed_root.rglob('*') if p.is_file()}))
        self.write_ref('recovery_helper',self.root/'probe.py','offline probe',raw=True)
        self.write_ref('recovery_wrapper',self.root/'wrapper.ps1','offline wrapper',raw=True)
        self.write_ref('recovery_launcher',self.recovery/'launcher-binding.json',dict(HTTP=0,target_full_builds=0,
            helper_sha256=self.refs['recovery_helper']['sha256'],wrapper_sha256=self.refs['recovery_wrapper']['sha256']))
        binding = dict(authorization_quote='代理节点已更新',prior_round='round-0001',native_root=str(self.native),
            identity=self.prepared['fixed'],helper_sha256=self.refs['recovery_helper']['sha256'],HTTP=0,target_full_builds=0,
            prior_hashes={**{x['path']:x['sha256'] for x in [self.refs['prior_contract'],self.refs['prior_result']]},
                str(self.prepared_path):c.sha(self.prepared_path)},budget_before={'identity':{'nonce':self.nonce}})
        self.write_ref('recovery_binding',self.recovery/'binding.json',binding)
        recovery = dict(passed=True,failure=None,HTTP=0,target_full_builds=0,budget_unchanged=True,
            closed_evidence_unchanged=True,native_root=str(self.native),dependency_receipt=str(self.dep_path),
            dependency_receipt_sha256=c.sha(self.dep_path),clocks={str(self.native/'complete-host-clock.json'):{}})
        self.write_ref('recovery_result',self.recovery/'result.json',recovery)
        self.clock(self.recovery/'windows.json')
        windows = c.read(self.recovery/'windows.json')
        windows.update(passed=True,started=True,exit_code=0,HTTP=0,target_full_builds=0,timed_out=False,
            errors=[],invalid_values=False,cleanup={'windows_proxy_exit_confirmed':True,'parent_serial_lock_closed':True},
            command=['wsl.exe','-d','Ubuntu-24.04','-u','han','--exec','python3','-B',
                self.refs['recovery_helper']['path'],self.native.name])
        self.write_ref('recovery_windows',self.recovery/'windows.json',windows)
        self.proof = dict(schema_version='agent-development-environment-resume.1',round_id='round-0002',
            prior_round_id='round-0001',budget_nonce=self.nonce,authorization_quote='代理节点已更新',references=self.refs)
        self.proof_path=Path(self.contract['root'])/'environment-resume.json'
        self.sync()

    @staticmethod
    def write(path,value,raw=False):
        path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(value if raw else json.dumps(value),encoding='utf-8')

    def write_ref(self,key,path,value,raw=False):
        path=Path(path);self.write(path,value,raw)
        self.paths[key]=path;self.refs[key]={'path':str(path),'sha256':c.sha(path)}

    def clock(self,path,resources=False):
        samples=[dict(wall=100.0,mono=10.0),dict(wall=101.0,mono=11.0),dict(wall=102.0,mono=12.0)]
        if resources:samples=[dict(wall_clock=x['wall'],monotonic=x['mono']) for x in samples]
        self.write(path,{'clock_samples' if resources else 'samples':samples,'threshold_seconds':.1,'passed':True})

    def change(self,key,edit):
        data=c.read(self.paths[key]);edit(data);self.write_ref(key,self.paths[key],data);self.sync()

    def sync(self):
        self.write(self.proof_path,self.proof)
        self.contract['environment_resume']={'path':str(self.proof_path),'sha256':c.sha(self.proof_path)}

    def close(self):self.base.doCleanups()


class EnvironmentResumeTests(unittest.TestCase):
    def setUp(self):
        self.fixture=ResumeFixture(None);self.addCleanup(self.fixture.close)
        self.original_guard=patch.object(val,'check_original_material',return_value={'passed':True})
        self.guard=self.original_guard.start();self.addCleanup(self.original_guard.stop)

    def validate(self):
        from tools.development_environment_resume import validate_environment_resume
        return validate_environment_resume(self.fixture.contract)

    def test_valid_resume_is_readonly_and_expands_hash_manifest(self):
        from tools.development_environment_resume import environment_resume_references
        before={str(p):c.sha(p) for p in self.fixture.root.rglob('*') if p.is_file()}
        self.assertEqual(self.validate(),self.fixture.proof)
        refs=environment_resume_references(self.fixture.contract)
        self.assertIn(str(self.fixture.native/'complete-host-clock.json'),refs)
        self.assertIn(str(self.fixture.dep_path),refs)
        self.assertEqual(self.guard.call_count,6)
        self.assertEqual(before,{str(p):c.sha(p) for p in self.fixture.root.rglob('*') if p.is_file()})

    def test_plain_passed_flag_cannot_hide_clock_jump(self):
        path=self.fixture.native/'complete-host-clock.json'
        data=c.read(path);data['samples'][1]['wall']+=.735;self.fixture.write(path,data)
        self.fixture.refs['recovery_complete_clock']['sha256']=c.sha(path);self.fixture.sync()
        with self.assertRaisesRegex(ValueError,'clock'):self.validate()

    def test_complete_native_clock_must_be_hash_bound_in_proof(self):
        self.fixture.refs.pop('recovery_complete_clock');self.fixture.sync()
        with self.assertRaises(ValueError):self.validate()

    def test_all_three_original_controls_are_mandatory(self):
        prepared=c.read(self.fixture.prepared_path);prepared['controls'].pop()
        self.fixture.write(self.fixture.prepared_path,prepared)
        self.fixture.change('recovery_binding',lambda d:d['prior_hashes'].update(
            {str(self.fixture.prepared_path):c.sha(self.fixture.prepared_path)}))
        with self.assertRaises(ValueError):self.validate()

    def test_windows_first_interval_and_endpoint_drift_are_not_excluded(self):
        self.fixture.change('recovery_windows',lambda d:d['samples'][0].update(wall=99.265))
        with self.assertRaisesRegex(ValueError,'clock'):self.validate()

    def test_monotonic_reversal_is_rejected_even_when_summary_passed(self):
        self.fixture.change('recovery_windows',lambda d:d['samples'][1].update(wall=99,mono=9))
        with self.assertRaisesRegex(ValueError,'clock'):self.validate()

    def test_duplicate_monotonic_sample_is_rejected(self):
        self.fixture.change('recovery_windows',lambda d:d['samples'][1].update(wall=100,mono=10))
        with self.assertRaisesRegex(ValueError,'clock'):self.validate()

    def test_provisional_prior_result_cannot_authorize_resume(self):
        self.fixture.change('prior_result',lambda d:d.update(decision_provisional=True))
        self.fixture.change('recovery_binding',lambda d:d['prior_hashes'].update(
            {self.fixture.refs['prior_result']['path']:self.fixture.refs['prior_result']['sha256']}))
        with self.assertRaises(ValueError):self.validate()

    def test_failure_pointer_cannot_conceal_clock_or_identity_failure(self):
        failure_path=Path(self.fixture.prior['root'])/'evidence/deps-case1.failure.json'
        self.fixture.write(failure_path,dict(phase='deps',case_index=1,stage='operation',
            type='ClockGateError',reason='complete_100ms_clock_gate_failed'))
        with self.assertRaises(ValueError):self.validate()

    def test_prior_dependency_cannot_hide_a_target_full_build(self):
        failed=c.read(self.fixture.paths['prior_dependency'])
        launch_path=self.fixture.paths['prior_dependency'].parent/'launch.json'
        launch=c.read(launch_path);launch['target_full_builds']=1;self.fixture.write(launch_path,launch)
        failed['evidence_sha256'][str(launch_path)]=c.sha(launch_path)
        self.fixture.write_ref('prior_dependency',self.fixture.paths['prior_dependency'],failed);self.fixture.sync()
        with self.assertRaises(ValueError):self.validate()

    def test_old_dependency_command_cannot_rebind_original_source(self):
        failed=c.read(self.fixture.paths['prior_dependency'])
        launch_path=self.fixture.paths['prior_dependency'].parent/'launch.json'
        launch=c.read(launch_path);launch['command'][launch['command'].index('-v')+1]='other-source:/source:ro'
        self.fixture.write(launch_path,launch);failed['evidence_sha256'][str(launch_path)]=c.sha(launch_path)
        self.fixture.write_ref('prior_dependency',self.fixture.paths['prior_dependency'],failed);self.fixture.sync()
        with self.assertRaises(ValueError):self.validate()

    def test_windows_cleanup_false_is_rejected(self):
        self.fixture.change('recovery_windows',lambda d:d['cleanup'].update(parent_serial_lock_closed=False))
        with self.assertRaises(ValueError):self.validate()

    def test_unrelated_windows_helper_receipt_is_rejected(self):
        self.fixture.change('recovery_windows',lambda d:d['command'].__setitem__(-1,'other-generation'))
        with self.assertRaises(ValueError):self.validate()

    def test_partial_parent_window_cannot_hide_native_cleanup(self):
        self.fixture.change('recovery_windows',lambda d:d['samples'].pop())
        with self.assertRaisesRegex(ValueError,'coverage'):self.validate()

    def test_host_code_hash_cannot_be_rebound(self):
        self.fixture.write(self.fixture.paths['recovery_helper'],'changed',raw=True)
        with self.assertRaises(ValueError):self.validate()

    def test_resource_uses_clock_samples_not_cpu_samples(self):
        path=self.fixture.native/'dependencies/1/resources.json'
        data=c.read(path);data['clock_samples'][1]['wall_clock']+=.735
        data['samples']=[{'wall':100,'mono':10},{'wall':101,'mono':11}];self.fixture.write(path,data)
        dep=c.read(self.fixture.dep_path);dep['evidence_sha256'][str(path)]=c.sha(path);self.fixture.write(self.fixture.dep_path,dep)
        self.fixture.change('recovery_result',lambda d:d.update(dependency_receipt_sha256=c.sha(self.fixture.dep_path)))
        with self.assertRaisesRegex(ValueError,'clock'):self.validate()

    def test_started_case_or_attempt_is_rejected(self):
        self.fixture.change('prior_registry',lambda d:d['cases'][0].update(attempt={'started':True}))
        with self.assertRaises(ValueError):self.validate()

    def test_case_budget_marker_even_with_clean_registry_is_rejected(self):
        path=Path(c.read(self.fixture.paths['prior_registry'])['cases'][0]['case_budget_path'])
        self.fixture.write(path,{})
        with self.assertRaises(ValueError):self.validate()

    def test_nonempty_case_ledger_is_rejected(self):
        path=Path(c.read(self.fixture.paths['prior_registry'])['cases'][0]['ledger_path'])
        self.fixture.write(path,{'records':[{'sent':True}]})
        with self.assertRaises(ValueError):self.validate()

    def test_recovery_cannot_reopen_completed_case(self):
        self.fixture.change('prior_result',lambda d:d.update(completed_cases=1))
        with self.assertRaises(ValueError):self.validate()

    def test_identity_or_history_changes_are_rejected(self):
        for key in ('agent','history_source','case_ids','round_limits'):
            with self.subTest(key=key):
                old=deepcopy(self.fixture.contract[key]);self.fixture.contract[key]={} if key!='case_ids' else ['other']
                with self.assertRaises(ValueError):self.validate()
                self.fixture.contract[key]=old

    def test_other_hard_stop_cannot_be_reclassified_as_environment_resume(self):
        self.fixture.change('prior_dependency',lambda d:d['failure'].update(reason='complete_100ms_clock_gate_failed'))
        with self.assertRaises(ValueError):self.validate()

    def test_cleanup_or_zero_cost_flags_are_required(self):
        self.fixture.change('recovery_result',lambda d:d.update(HTTP=1))
        with self.assertRaises(ValueError):self.validate()

    def test_invalid_proof_sha_and_native_receipt_sha_rejected(self):
        self.fixture.contract['environment_resume']['sha256']='0'*64
        with self.assertRaises(ValueError):self.validate()
        self.fixture.sync();self.fixture.change('recovery_result',lambda d:d.update(dependency_receipt_sha256='0'*64))
        with self.assertRaises(ValueError):self.validate()

    def test_required_original_guard_cannot_be_skipped(self):
        self.guard.side_effect=val.ValidationHardStop('retained_original_source_changed')
        with self.assertRaises(ValueError):self.validate()

    def test_no_mutable_budget_file_is_exported(self):
        from tools.development_environment_resume import environment_resume_references
        budget=self.fixture.root/'total-budget.json';self.fixture.write(budget,{'old':True})
        self.fixture.change('recovery_binding',lambda d:d['prior_hashes'].update({str(budget):c.sha(budget)}))
        self.fixture.write(budget,{'legitimate_new_round':True})
        self.assertNotIn(str(budget),environment_resume_references(self.fixture.contract))

if __name__=='__main__':unittest.main()
