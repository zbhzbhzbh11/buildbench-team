"""Offline real freeze/write/read/post-freeze lifecycle and failure boundaries.

Only external clocks, credentials, Git and original-image validation are faked.
The host freeze/guard/run/completion code, ledgers, registry and file writes are
real. No HTTP, Docker, build, service or production generation is launched.
"""
import contextlib
import json
import pathlib
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

from tools import formal_threecase_evaluation as h


class FixtureClock:
    def __init__(self,path): self.path=path
    def __enter__(self): return self
    def __exit__(self,*args):
        h.save_new(self.path,{'passed':True,'samples':[{'wall':1,'mono':1},{'wall':32,'mono':32}]})


class FreezeLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.home=pathlib.Path(self.temp.name);self.root=self.home/'generation'
        self.stack=contextlib.ExitStack();self.addCleanup(self.stack.close)
        self.stack.enter_context(mock.patch.object(h,'AUTHORIZED_EXPERIMENT',self.root))
        self.stack.enter_context(mock.patch.object(sys,'path',[str(h.REPO/'agent'),*sys.path]))
        self.e=h.Evaluation(self.root);self.e.raw.mkdir(parents=True)
        self.e.native=self.home/'native';self.e.agent=self.e.native/'agent';self.e.agent.mkdir(parents=True)
        self.e.registry=self.e.raw/'model-registry.json'
        self.stack.enter_context(mock.patch.object(h,'prior_host',return_value=SimpleNamespace(
            ClockObservation=FixtureClock,verify_stable_environment=lambda:{'configuration_sha256':'a'*64})))
        self.stack.enter_context(mock.patch.object(h,'fixed_identity',return_value={'agent_commit':h.COMMIT}))
        self.stack.enter_context(mock.patch.object(h,'git',side_effect=lambda *args:
            '' if args==('status','--porcelain') else 'c'*40))
        self.stack.enter_context(mock.patch.object(h,'runtime_env',return_value={'DEEPSEEK_API_KEY':'offline-fixture-key'}))
        self.stack.enter_context(mock.patch.object(h.time,'sleep'))
        runtime,validation,v=h.modules();self.v=v
        self.stack.enter_context(mock.patch.object(validation,'check_original_material',return_value={'passed':True}))
        self.stack.enter_context(mock.patch.object(validation,'current_image',return_value={'image':{}}))
        from src.budget import Ledger
        bindings=[];rows=[];source_bindings={}
        for i,case_id in enumerate(h.CASE_IDS,1):
            source=self.home/('old-ledger-'+str(i)+'.json');Ledger(source,1,12,{'deepseek':12})
            workspace=self.e.native/'cases'/str(i)/'workspace'
            (workspace/'input').mkdir(parents=True);(workspace/'work/repo/input').mkdir(parents=True)
            (workspace/'input/initial-build.log').write_bytes(b'original failure\n')
            (workspace/'work/repo/input/x.c').write_bytes(b'original source\n')
            bindings.append({'index':i,'case_id':case_id,'source_ledger_path':str(source),
                'source_ledger_sha256':h.sha(source),'workspace':str(workspace),
                'ledger_path':str(workspace/'output/runtime-state/budget-ledger.json'),
                'case_budget_path':str(workspace/'output/runtime-state/case-budget.json')})
            rows.append({'index':i,'case_id':case_id})
            source_bindings[str(i)]=h.workspace_binding(workspace)
        runtime.initialize_case_registry(self.e.registry,bindings,h.HISTORY)
        prefix=[{'id':str(i),'kind':'baseline','status':'build_failed','cleanup_confirmed':True} for i in (1,2,3)]
        h.save_new(self.e.raw/'build-meter.json',{'schema_version':'formal-build-meter.1','max_build_calls':6,'attempts':prefix})
        registry=h.read(self.e.registry)
        owner_path=self.e.native/'evaluation-owner.json'
        inheritance={'schema_version':'fixed-threecase-generation-inheritance.1',
            'generation_root':str(self.root),'ancestor_root':str(self.home/'ancestor'),
            'canonical_native_root':str(self.e.native),'registry_path':str(self.e.registry),
            'meter_path':str(self.e.raw/'build-meter.json'),
            'workspaces':{str(i):item['workspace'] for i,item in enumerate(registry['cases'],1)},
            'inherited_nonce':registry['nonce'],'history':h.HISTORY,
            'source_registry_sha256':h.sha(self.e.registry),'source_meter_sha256':h.sha(self.e.raw/'build-meter.json'),
            'ancestor_report_index_path':str(self.home/'index.json'),'ancestor_report_index_sha256':'b'*64,
            'owner_nonce':'d'*32,'owner_path':str(owner_path),'original_build_prefix':prefix,
            'canonical_cases':[{k:item[k] for k in ('index','case_id','workspace','source_ledger_path',
                'source_ledger_sha256','ledger_path','case_budget_path')} for item in registry['cases']]}
        h.save_new(owner_path,inheritance)
        inheritance.update(owner_sha256=h.sha(owner_path),ancestor_reference_sha256={str(owner_path):h.sha(owner_path)})
        h.save_new(self.e.raw/'inheritance.json',inheritance)
        inheritance['inheritance_sha256']=h.sha(self.e.raw/'inheritance.json')
        h.save_new(self.e.raw/'prepared.json',{'cases':rows,'controls':[{'result':{'image':{}}} for _ in rows],
            'build_configuration':v.build_configuration(),'references':{},'original_build_prefix':prefix,
            'generation_inheritance':inheritance,
            'production_workspace_bindings':source_bindings})
        (self.e.native/'smoke/input').mkdir(parents=True);(self.e.native/'smoke/work/repo/input').mkdir(parents=True)
        (self.e.native/'smoke/input/task.json').write_bytes(b'{"case_id":"synthetic-interface"}\n')
        (self.e.native/'smoke/work/repo/input/probe.txt').write_bytes(b'before\n')
        self.ledger_before={item['ledger_path']:h.sha(item['ledger_path']) for item in bindings}
        self.meter_before=h.sha(self.e.raw/'build-meter.json')
        for phase in ('prepare','pre-freeze'):
            h.save_new(self.e.raw/(phase+'.attempted.json'),{'once':True,'phase':phase,'case_index':0})
            h.save_new(self.e.raw/(phase+'.json'),{'phase':phase,'case_index':0,'passed':True,'result':{}})
            h.save_new(self.e.raw/(phase+'-full-host-clock.json'),{'passed':True,'samples':[{'wall':1,'mono':1},{'wall':32,'mono':32}]})
            self.windows(phase)

    def windows(self,phase,passed=True):
        logs={}
        for kind,suffix in (('stdout','.log'),('stderr','.stderr.log')):
            path=self.e.raw/('launch-'+phase+suffix);path.write_bytes(b'offline launch\n')
            logs[kind]={'saved':True,'sha256':h.sha(path)}
        h.save_new(self.e.raw/('windows-'+phase+'.attempted.json'),{'once':True,'phase':phase,'case_index':0,
            'binding':{'experiment':h.wsl_path(self.root),'host_sha256':h.sha(h.REPO/'tools/formal_threecase_evaluation.py'),
                'wrapper_sha256':h.sha(h.REPO/'tools/run_formal_threecase_phase.ps1')}})
        h.save_new(self.e.raw/('windows-'+phase+'.json'),{'schema_version':'formal-threecase-windows-clock.1',
            'passed':passed,'phase':phase,'case_index':0,'exit_code':0 if passed else 1,'verdict_saved':True,
            'started':True,'timed_out':False,'errors':[],'logs':logs,
            'cleanup':{'windows_proxy_exit_confirmed':True,'parent_serial_lock_closed':True,'interrupted':False},
            'command':['wsl.exe','-d','Ubuntu-24.04','-u','han','--exec','python3','-B',
                h.wsl_path(h.REPO/'tools/formal_threecase_evaluation.py'),'--experiment',h.wsl_path(self.root),phase],
            'samples':[{'wall':1,'mono':1},{'wall':32,'mono':32}]})

    def assert_budgets_unchanged(self):
        for path,digest in self.ledger_before.items(): self.assertEqual(h.sha(path),digest)
        self.assertEqual(h.sha(self.e.raw/'build-meter.json'),self.meter_before)
        self.assertTrue(all(item['status']=='not_started' for item in h.read(self.e.registry)['cases']))

    def test_real_freeze_completion_and_post_freeze_preserve_budgets(self):
        self.e.run('freeze');self.windows('freeze')
        contract=h.read(self.e.raw/'freeze.json');receipt=h.completed_phase(self.e.raw,'freeze')
        self.assertEqual(contract['agent_commit'],h.COMMIT)
        self.assertEqual(receipt['result']['freeze_sha256'],h.sha(self.e.raw/'freeze.json'))
        self.e.run('post-freeze');self.windows('post-freeze')
        self.assertTrue(h.completed_phase(self.e.raw,'post-freeze')['passed'])
        self.assert_budgets_unchanged()

    def test_receipt_partial_write_latches_failure_and_blocks_next_phase(self):
        original=h.save_new
        def save(path,value):
            if pathlib.Path(path).name=='freeze-phase.json':
                pathlib.Path(path).write_bytes(b'{');raise OSError('injected_partial_receipt_write')
            return original(path,value)
        with mock.patch.object(h,'save_new',side_effect=save):
            with self.assertRaises((ValueError,OSError)):self.e.run('freeze')
        self.assertTrue((self.e.raw/'freeze.failure.json').is_file())
        self.assertEqual((self.e.raw/'freeze-phase.json').read_bytes(),b'{')
        contract_sha=h.sha(self.e.raw/'freeze.json')
        with self.assertRaises(ValueError):self.e.run('startup')
        self.assertFalse((self.e.raw/'startup.attempted.json').exists())
        self.assertEqual(h.sha(self.e.raw/'freeze.json'),contract_sha)
        self.assert_budgets_unchanged()

    def test_clock_exit_failure_is_persisted(self):
        class BrokenExit(FixtureClock):
            def __exit__(self,*args): raise OSError('injected_clock_write_failure')
        with mock.patch.object(h,'prior_host',return_value=SimpleNamespace(
                ClockObservation=BrokenExit,verify_stable_environment=lambda:{'configuration_sha256':'a'*64})):
            with self.assertRaises((ValueError,OSError)):self.e.run('freeze')
        self.assertTrue((self.e.raw/'freeze.failure.json').exists())
        self.assertFalse((self.e.raw/'freeze-phase.json').exists())
        self.assert_budgets_unchanged()

    def test_missing_raw_clock_is_persisted(self):
        class MissingClock(FixtureClock):
            def __exit__(self,*args):return None
        with mock.patch.object(h,'prior_host',return_value=SimpleNamespace(
                ClockObservation=MissingClock,verify_stable_environment=lambda:{'configuration_sha256':'a'*64})):
            with self.assertRaises((ValueError,OSError)):self.e.run('freeze')
        self.assertTrue((self.e.raw/'freeze.failure.json').exists())
        self.assertFalse((self.e.raw/'freeze-phase.json').exists())

    def test_existing_hard_stop_blocks_operation_before_attempt(self):
        h.save_new(self.root/'hard-stop.json',{'reason':'previous_host_failure'})
        with self.assertRaises(ValueError):self.e.run('freeze')
        self.assertFalse((self.e.raw/'freeze.attempted.json').exists())
        self.assert_budgets_unchanged()

    def test_unclosed_native_attempt_blocks_operation(self):
        h.save_new(self.e.raw/'startup.attempted.json',{'phase':'startup','case_index':0,'once':True})
        with self.assertRaises(ValueError):self.e.run('freeze')
        self.assertFalse((self.e.raw/'freeze.attempted.json').exists())

    def test_failed_windows_only_phase_blocks_operation(self):
        self.windows('startup',passed=False)
        with self.assertRaises(ValueError):self.e.run('freeze')
        self.assertFalse((self.e.raw/'freeze.attempted.json').exists())

    def test_failed_current_windows_phase_cannot_be_reentered(self):
        self.windows('freeze',passed=False)
        with self.assertRaises(ValueError):self.e.run('freeze')
        self.assertFalse((self.e.raw/'freeze.attempted.json').exists())
        self.assert_budgets_unchanged()

    def test_completed_current_windows_phase_cannot_be_reentered(self):
        self.windows('freeze')
        with self.assertRaises(ValueError):self.e.run('freeze')
        self.assertFalse((self.e.raw/'freeze.attempted.json').exists())

    def test_fresh_parent_attempt_still_allows_first_native_freeze(self):
        h.save_new(self.e.raw/'windows-freeze.attempted.json',{'once':True,'phase':'freeze','case_index':0,
            'binding':{'experiment':h.wsl_path(self.root),'host_sha256':h.sha(h.REPO/'tools/formal_threecase_evaluation.py'),
                'wrapper_sha256':h.sha(h.REPO/'tools/run_formal_threecase_phase.ps1')}})
        self.assertTrue(self.e.run('freeze')['passed'])
        self.assertTrue((self.e.raw/'freeze-phase.json').is_file())
        self.assert_budgets_unchanged()

    def test_wrong_receipt_hash_cannot_enter_post_freeze(self):
        self.e.run('freeze');self.windows('freeze')
        path=self.e.raw/'freeze-phase.json';value=h.read(path)
        value['result']['freeze_sha256']='0'*64;path.write_text(json.dumps(value),encoding='utf-8')
        with self.assertRaises(ValueError):h.completed_phase(self.e.raw,'freeze')
        with self.assertRaises(ValueError):self.e.run('post-freeze')
        self.assertFalse((self.e.raw/'post-freeze-inner-clock.json').exists())
        self.assert_budgets_unchanged()

    def test_changed_contract_and_matching_seal_still_fail_old_receipt(self):
        self.e.run('freeze');self.windows('freeze')
        contract=self.e.raw/'freeze.json';value=h.read(contract);value['extra']='tampered'
        contract.write_text(json.dumps(value),encoding='utf-8')
        (self.e.raw/'freeze-seal.json').write_text(json.dumps({'sha256':h.sha(contract)}),encoding='utf-8')
        with self.assertRaises(ValueError):h.completed_phase(self.e.raw,'freeze')

if __name__=='__main__':unittest.main()
