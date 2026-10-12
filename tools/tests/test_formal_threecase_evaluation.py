"""Serial orchestration, provenance and fair result grading regression."""
import hashlib
import importlib.util
import json
import pathlib
import tempfile
import unittest
import zipfile
from types import SimpleNamespace
from unittest import mock

SOURCE = pathlib.Path(__file__).parents[1] / 'formal_threecase_evaluation.py'
spec = importlib.util.spec_from_file_location('formal_threecase_evaluation_tested', SOURCE)
h = importlib.util.module_from_spec(spec)
spec.loader.exec_module(h)


class EvaluationContracts(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.temp.name)
        self.addCleanup(self.temp.cleanup)

    def test_package_namespace_and_source_commit_are_exact(self):
        agent = self.root / 'agent'; agent.mkdir()
        (agent / 'agent.yaml').write_bytes(b'version: 0.4.12\n')
        (agent / 'src').mkdir(); (agent / 'src/main.py').write_bytes(b'# pinned\n')
        expected = h.file_map(agent)
        package = self.root / 'agent.zip'
        with zipfile.ZipFile(package, 'w') as z:
            for name in expected: z.write(agent / name, name)
        self.assertEqual(h.verify_package(package, agent, expected, h.sha(package)), expected)
        (agent / 'src/main.py').write_bytes(b'# changed\n')
        with self.assertRaisesRegex(ValueError, 'agent_source_changed'):
            h.verify_package(package, agent, expected, h.sha(package))

    def test_cache_and_prefix_pollution_rejected(self):
        agent = self.root / 'agent'; agent.mkdir()
        (agent / 'main.py').write_bytes(b'x')
        expected = h.file_map(agent)
        for name in ('agent/main.py', '__pycache__/main.pyc'):
            package = self.root / (str(len(name)) + '.zip')
            with zipfile.ZipFile(package, 'w') as z: z.writestr(name, b'x')
            with self.assertRaisesRegex(ValueError, 'package_namespace_or_files_changed'):
                h.verify_package(package, agent, expected, h.sha(package))

    def test_duplicate_archive_members_rejected(self):
        package = self.root / 'duplicate.zip'
        with zipfile.ZipFile(package, 'w') as z:
            z.writestr('main.py', b'x'); z.writestr('main.py', b'x')
        with self.assertRaisesRegex(ValueError, 'duplicate_package_member'):
            h.verify_package(package, self.root, {}, h.sha(package))

    def receipt(self, phase, index=0, passed=True):
        stem = h.phase_stem(phase, index)
        h.save_new(self.root/(stem+'.attempted.json'),{'once':True,'phase':phase,'case_index':index})
        h.save_new(self.root / (stem + '.json'), {'phase': phase, 'case_index': index, 'passed': passed,'result':{}})
        logs={}
        for kind,suffix in (('stdout','.log'),('stderr','.stderr.log')):
            path=self.root/('launch-'+stem+suffix);path.write_bytes(b'actual log\n')
            logs[kind]={'saved':True,'sha256':h.sha(path)}
        h.save_new(self.root/('windows-'+stem+'.attempted.json'),{'once':True,'phase':phase,'case_index':index,
            'binding':{'experiment':h.wsl_path(self.root.parent),'wrapper_sha256':h.sha(h.REPO/'tools/run_formal_threecase_phase.ps1'),
                'host_sha256':h.sha(h.REPO/'tools/formal_threecase_evaluation.py')}})
        h.save_new(self.root / ('windows-' + stem + '.json'), {
            'phase': phase, 'case_index': index, 'passed': passed, 'exit_code': 0,
            'schema_version':'formal-threecase-windows-clock.1','verdict_saved':True,'errors':[],
            'started':True,'timed_out':False,'logs':logs,
            'command':['wsl.exe','-d','Ubuntu-24.04','-u','han','--exec','python3','-B',h.wsl_path(h.REPO/'tools/formal_threecase_evaluation.py'),
                '--experiment',h.wsl_path(self.root.parent),phase]+(['--case',str(index)] if index else []),
            'cleanup':{'windows_proxy_exit_confirmed':True,'parent_serial_lock_closed':True,'interrupted':False},
            'samples': [{'wall': 10, 'mono': 1}, {'wall': 11, 'mono': 2}]})
        h.save_new(self.root / (stem + '-full-host-clock.json'), {
            'passed': passed, 'samples': [{'wall': 10, 'mono': 1}, {'wall': 11, 'mono': 2}]})

    def test_next_case_requires_closure_not_previous_success(self):
        self.receipt('close', 1)
        result={'case_index':1,'case_id':h.CASE_IDS[0],'closed':True,'verified_fix':False,'model_status':'budget_exhausted'}
        h.save_new(self.root / 'case-1-result.json',result)
        receipt=self.root/'close-case1.json';record=h.read(receipt)
        record['result']['case_result_sha256']=h.sha(self.root/'case-1-result.json');receipt.write_text(json.dumps(record))
        h.require_case_order(self.root, 2)
        with self.assertRaisesRegex(ValueError, 'prior_case_not_closed'):
            h.require_case_order(self.root, 3)

    def test_clock_boolean_cannot_hide_jump(self):
        self.receipt('close', 1)
        clock = self.root / 'close-case1-full-host-clock.json'
        clock.write_text(json.dumps({'passed': True, 'samples': [{'wall': 10, 'mono': 1}, {'wall': 11.2, 'mono': 2}]}))
        with self.assertRaisesRegex(ValueError, 'complete_clock_failed'):
            h.require_case_order(self.root, 2)

    def test_windows_log_and_lifecycle_cannot_be_faked(self):
        for defect in ('log','timed_out','verdict_saved','command'):
            with self.subTest(defect=defect), tempfile.TemporaryDirectory() as temp:
                old=self.root;self.root=pathlib.Path(temp);self.receipt('startup')
                path=self.root/'windows-startup.json';record=h.read(path)
                if defect=='log': (self.root/'launch-startup.log').write_bytes(b'changed')
                elif defect=='timed_out': record['timed_out']=True
                elif defect=='verdict_saved': record['verdict_saved']=False
                else: record['command']=['different-program']
                path.write_text(json.dumps(record))
                with self.assertRaises(ValueError): h.completed_phase(self.root,'startup')
                self.root=old

    def test_workspace_identity_is_checked_after_clone(self):
        work=self.root/'case';(work/'input').mkdir(parents=True);(work/'work/repo/input').mkdir(parents=True)
        (work/'input/initial-build.log').write_bytes(b'failure\n');(work/'work/repo/input/x.c').write_bytes(b'original\n')
        binding=h.workspace_binding(work)
        h.verify_workspace(work,binding,source_must_be_original=True)
        (work/'work/repo/input/x.c').write_bytes(b'external patch\n')
        with self.assertRaisesRegex(ValueError,'production_workspace_source_changed'):
            h.verify_workspace(work,binding,source_must_be_original=True)
        (work/'input/initial-build.log').write_bytes(b'new instructions\n')
        with self.assertRaisesRegex(ValueError,'production_immutable_input_changed'):
            h.verify_workspace(work,binding,source_must_be_original=False)

    def test_python_entry_cannot_change_experiment_to_reseed(self):
        with self.assertRaisesRegex(ValueError,'unauthorized_experiment_root'):
            h.Evaluation(self.root/'another-generation')

    def test_phase_receipt_does_not_replace_windows_closure(self):
        self.receipt('startup')
        (self.root / 'windows-startup.json').unlink()
        with self.assertRaises(ValueError): h.completed_phase(self.root, 'startup')

    def test_partial_build_success_preserves_model_error(self):
        model = {'termination': {'kind': 'provider_error'}, 'http_attempts': 2}
        candidate = {'candidate_verified': True, 'net_modified': True}
        result = h.grade_case(model, candidate)
        self.assertFalse(result['verified_fix'])
        self.assertTrue(result['candidate_verified'])
        self.assertEqual(result['model_status'], 'provider_error')

    def test_host_timeout_keeps_agent_report_but_cannot_be_success(self):
        original={'termination':{'kind':'model_finished'}}
        report=h.effective_model_report(original,{'timed_out':True,'accounting_closed':True})
        self.assertEqual(report['agent_report'],original)
        self.assertFalse(h.grade_case(report,{'candidate_verified':True})['verified_fix'])

    def test_inherited_windows_receipt_uses_its_original_command_logs(self):
        origin=self.root/'tmp/original';(origin/'evidence').mkdir(parents=True)
        helper=origin/'threecase_host.py';helper.write_bytes(b'# original host\n')
        logs={}
        for kind,suffix in (('stdout','.log'),('stderr','.stderr.log')):
            log=origin/'evidence'/('launch-baseline-case1'+suffix);log.write_bytes(b'original launch\n')
            logs[kind]={'saved':True,'sha256':h.sha(log)}
        receipt={'passed':True,'verdict_saved':True,'exit_code':0,'timed_out':False,'errors':[],
            'command':['python3','-B',str(helper),'baseline','--case','1'],'logs':logs,
            'cleanup':{'windows_proxy_exit_confirmed':True,'interrupted':False},
            'samples':[{'wall':1,'mono':1},{'wall':2,'mono':2}]}
        source=origin/'evidence/windows-baseline-case1.json';h.save_new(source,receipt)
        copied=self.root/'inherited/windows-baseline-case1.json';copied.parent.mkdir();copied.write_bytes(source.read_bytes())
        with mock.patch.object(h,'ROOT',self.root): result=h.historical_windows(copied)
        self.assertEqual(len(result['audited_actual_logs']),2)

    def test_finish_alone_is_not_verified_fix(self):
        self.assertFalse(h.grade_case({'termination': {'kind': 'model_finished'}}, {'candidate_verified': False})['verified_fix'])
        self.assertTrue(h.grade_case({'termination': {'kind': 'model_finished'}}, {'candidate_verified': True})['verified_fix'])

    def test_expansion_uses_verified_evidence_and_infra_status(self):
        closed = [{'closed': True, 'verified_fix': False} for _ in range(3)]
        self.assertEqual(h.expansion_decision(closed), 'no_go_24')
        closed[0]['verified_fix'] = True
        self.assertEqual(h.expansion_decision(closed), 'go_24')
        self.assertEqual(h.expansion_decision(closed, hard_stop='clock'), 'blocked')
        closed[2]['closed'] = False
        self.assertEqual(h.expansion_decision(closed), 'blocked')

    def test_attempt_marker_cannot_be_reused(self):
        h.save_new(self.root / 'model-case1.attempted.json', {'case_index': 1})
        with self.assertRaises(FileExistsError):
            h.save_new(self.root / 'model-case1.attempted.json', {'case_index': 1})

    def test_freeze_contract_and_actual_phase_receipt_do_not_collide(self):
        root=self.root/'experiment'
        class Clock:
            def __init__(self,path):self.path=path
            def __enter__(self):return self
            def __exit__(self,*args):h.save_new(self.path,{'passed':True,'samples':[{'wall':1,'mono':1},{'wall':2,'mono':2}]})
        with mock.patch.object(h,'AUTHORIZED_EXPERIMENT',root), mock.patch.object(h,'prior_host',return_value=SimpleNamespace(ClockObservation=Clock)):
            evaluation=h.Evaluation(root)
            def freeze():
                h.save_new(evaluation.raw/'freeze.json',{'schema_version':'immutable-freeze-fixture','agent_commit':h.COMMIT})
                return {'freeze_sha256':h.sha(evaluation.raw/'freeze.json')}
            with mock.patch.object(evaluation,'freeze',side_effect=freeze):receipt=evaluation.run('freeze')
        self.assertTrue(receipt['passed'])
        self.assertEqual(h.read(evaluation.raw/'freeze.json')['schema_version'],'immutable-freeze-fixture')
        self.assertEqual(h.read(evaluation.raw/'freeze-phase.json'),receipt)

    def test_runtime_provider_identity_is_frozen_model_not_key_digest(self):
        model={'provider':'deepseek','model':'deepseek-flash','base_url':'https://api.deepseek.com','protocol':'responses',
            'mode':'native','parameters':{'reasoning':{'effort':'none'}},'stream':False}
        identity=hashlib.sha256(json.dumps(model,sort_keys=True,separators=(',',':')).encode()).hexdigest()
        with mock.patch.object(h,'read',return_value={'provider_identity':identity,'pricing_basis':'frozen'}), \
             mock.patch.object(pathlib.Path,'read_text',return_value='fake-not-a-real-key\n'):
            env=h.runtime_env()
        self.assertEqual(env['BB_AGENT_PROVIDER'],'deepseek')
        self.assertEqual(env['BB_AGENT_PRICING_BASIS'],'frozen')

    def test_smoke_needs_actual_read_committed_transaction_and_independent_finish(self):
        runtime=self.root/'runtime';runtime.mkdir()
        history=[{'type':'function_call','name':'read_file','call_id':'a'},
                 {'type':'function_call','name':'apply_edits','call_id':'b'},
                 {'type':'function_call','name':'finish','call_id':'c'}]
        h.save_new(runtime/'history.json',history)
        h.save_new(runtime/'transactions/x/journal.json',{'status':'committed'})
        self.assertTrue(h.smoke_actions_valid(runtime))
        history[-1]['name']='read_file'; (runtime/'history.json').write_text(json.dumps(history))
        self.assertFalse(h.smoke_actions_valid(runtime))

    def test_raw_clock_missing_or_nonfinite_fails(self):
        for samples in ([], [{'wall': 1, 'mono': 1}], [{'wall': 1, 'mono': 1}, {'wall': float('nan'), 'mono': 2}]):
            with self.assertRaisesRegex(ValueError, 'complete_clock_failed'):
                h.check_clock({'passed': True, 'samples': samples})

if __name__ == '__main__': unittest.main()
