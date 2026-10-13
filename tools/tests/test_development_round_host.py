"""Offline round-host contracts; no runtime, clock gate or Docker operation."""
import importlib
from copy import deepcopy
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

from tools.tests import test_development_loop_budget as budget_fixture
from tools.tests import test_formal_threecase_evaluation as phase_fixture
from tools import formal_threecase_evaluation as legacy
from tools import development_round_contract as contract


class DevelopmentRoundHostTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue((legacy.REPO / 'tools/development_threecase_round.py').is_file(),
            'explicit development evaluation host is missing')
        self.host = importlib.import_module('tools.development_threecase_round')
        self.fixture = budget_fixture.DevelopmentLoopBudgetTests(methodName='runTest')
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.round_id, self.path, self.data = self.fixture.round()

    def test_authenticated_round_uses_fresh_contract_paths_and_runtime_identity(self):
        subject = self.host.DevelopmentEvaluation(self.data['root'], self.path)
        self.assertEqual(subject.native, Path(self.data['native_root']))
        self.assertEqual(subject.case_ids, tuple(self.data['case_ids']))
        self.assertEqual(subject.development(2), {
            'authority_path': str(self.fixture.authority), 'round_id': self.round_id,
            'contract_path': str(self.path), 'contract_sha256': legacy.sha(self.path),
            'partition_id': self.round_id + ':case2', 'agent_commit': self.data['agent']['commit']})
        with self.assertRaisesRegex(ValueError, 'development_experiment_root_changed'):
            self.host.DevelopmentEvaluation(self.fixture.root, self.path)
        with self.assertRaisesRegex(ValueError, 'unauthorized_experiment_root'):
            legacy.Evaluation(self.data['root'])

    def test_windows_phase_requires_exact_round_flag_and_contract_binding(self):
        subject = self.host.DevelopmentEvaluation(self.data['root'], self.path)
        fixture = phase_fixture.EvaluationContracts(methodName='runTest')
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.root = subject.raw
        subject.raw.mkdir(parents=True)
        fixture.receipt('prepare')
        with self.assertRaisesRegex(ValueError, 'windows_phase_lifecycle_or_command_untrusted'):
            subject.completed('prepare')
        windows = subject.raw / 'windows-prepare.json'
        record = legacy.read(windows)
        record['command'].extend(['--round-contract', legacy.wsl_path(self.path)])
        windows.write_text(json.dumps(record), encoding='utf-8')
        reference = subject.contract_reference()
        for name in ('prepare.attempted.json', 'windows-prepare.attempted.json'):
            target = subject.raw / name
            marker = legacy.read(target)
            if name.startswith('windows'):
                marker['binding']['round_contract'] = reference
            else:
                marker['round_contract'] = reference
            target.write_text(json.dumps(marker), encoding='utf-8')
        self.assertTrue(subject.completed('prepare')['passed'])
        marker = legacy.read(subject.raw / 'windows-prepare.attempted.json')
        marker['binding']['round_contract']['sha256'] = 'f' * 64
        (subject.raw / 'windows-prepare.attempted.json').write_text(json.dumps(marker), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'round_contract_phase_binding_changed'):
            subject.completed('prepare')

    def test_round_decision_requires_two_verified_closed_fixes(self):
        rows = [{'closed': True, 'verified_fix': False} for _ in range(3)]
        rows[0]['verified_fix'] = True
        self.assertEqual(contract.expansion_decision(rows), 'no_go_24')
        rows[1]['verified_fix'] = True
        self.assertEqual(contract.expansion_decision(rows), 'go_24')
        rows[2]['systemic_blocker'] = True
        self.assertEqual(contract.expansion_decision(rows), 'no_go_24')
        rows[2]['closed'] = False
        self.assertEqual(contract.expansion_decision(rows), 'blocked')

    def test_report_is_provisional_until_parent_clock_and_root_adjudication(self):
        subject=self.host.DevelopmentEvaluation(self.data['root'],self.path)
        subject.raw.mkdir(parents=True)
        with patch.object(subject,'identity',return_value={'agent_commit':self.data['agent']['commit']}):
            result=subject.report()
        self.assertTrue(result['decision_provisional'])
        self.assertEqual(result['completed_cases'],0)
        self.assertEqual(result['status'],'blocked')
        self.assertEqual(legacy.read(subject.raw/'evaluation-result.json'),result)
        self.assertFalse(Path(self.data['result_path']).exists(),
            'canonical result is reserved for final root adjudication after full phase clocks')
        self.assertEqual(subject.shared().summary()['rounds'][self.round_id]['status'],'open')

    def test_clone_copies_only_original_input_and_source_without_old_runtime_state(self):
        original = self.fixture.root / 'original'
        (original / 'input').mkdir(parents=True)
        (original / 'work/repo/input').mkdir(parents=True)
        (original / 'output/runtime-state').mkdir(parents=True)
        (original / 'input/task.json').write_bytes(b'{"case_id":"original"}')
        (original / 'work/repo/input/source.c').write_bytes(b'int original = 1;\n')
        (original / 'output/runtime-state/budget-ledger.json').write_bytes(b'closed old budget')
        target = self.fixture.root / 'fresh'
        self.host.clone_original_workspace(original, target)
        self.assertEqual((target / 'input/task.json').read_bytes(), b'{"case_id":"original"}')
        self.assertEqual((target / 'work/repo/input/source.c').read_bytes(), b'int original = 1;\n')
        self.assertFalse((target / 'output').exists())
        self.assertEqual((original / 'output/runtime-state/budget-ledger.json').read_bytes(), b'closed old budget')
        with self.assertRaisesRegex(ValueError, 'fresh_case_workspace_required'):
            self.host.clone_original_workspace(original, target)

    def test_prepare_creates_new_canonical_zero_ledgers_from_original_workspaces(self):
        self.prepare_original_workspace_fixture()

    def test_case_only_originals_prepare_without_manufacturing_task_metadata(self):
        try:
            self.prepare_original_workspace_fixture(metadata='case.json')
        except FileNotFoundError as exc:
            self.fail('Official case-only input caused a fabricated task-path requirement: ' + str(exc))

    def test_prepare_uses_case_metadata_when_valid_task_disagrees(self):
        self.prepare_original_workspace_fixture(metadata='case.json', conflicting_task=True)

    def test_prepare_refuses_wrong_case_even_when_task_matches_the_contract(self):
        with self.assertRaisesRegex(ValueError, 'development_cloned_case_identity_changed'):
            self.prepare_original_workspace_fixture(metadata='case.json', wrong_case=True)

    def test_case_metadata_precedence_does_not_relax_frozen_input_hashes(self):
        from tools import threecase_evaluation_runtime as runtime
        original = self.fixture.root / 'metadata-original'
        (original / 'input').mkdir(parents=True)
        (original / 'work/repo/input').mkdir(parents=True)
        (original / 'work/repo/input/source.c').write_bytes(b'int value = 1;\n')
        (original / 'input/initial-build.log').write_bytes(b'source.c: error: original failure\n')
        (original / 'input/case.json').write_text('{"case_id":"bound-case"}', encoding='utf-8')
        task = original / 'input/task.json'
        task.write_text('{"case_id":"lower-priority-task"}', encoding='utf-8')
        binding = legacy.workspace_binding(original)
        target = self.fixture.root / 'metadata-copy'
        self.host.clone_original_workspace(original, target)
        legacy.verify_workspace(target, binding, source_must_be_original=True)
        self.assertEqual(runtime.workspace_case_id(target), 'bound-case')
        (target / 'input/task.json').write_text('{"case_id":"changed-task"}', encoding='utf-8')
        self.assertEqual(runtime.workspace_case_id(target), 'bound-case')
        with self.assertRaisesRegex(ValueError, 'production_immutable_input_changed'):
            legacy.verify_workspace(target, binding, source_must_be_original=True)
        self.assertEqual(task.read_text(encoding='utf-8'), '{"case_id":"lower-priority-task"}')

    def prepare_original_workspace_fixture(self, *, metadata='task.json', conflicting_task=False, wrong_case=False,
                                           http_unlimited=False):
        fixture = budget_fixture.DevelopmentLoopBudgetTests(methodName='runTest')
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        data=deepcopy(self.data)
        if http_unlimited:
            from tools.tests.test_development_http_amendment import write_http_amendment
            amendment,_=write_http_amendment(fixture.shared,fixture.authority)
            fixture.shared.activate_http_amendment(amendment)
            data['http_amendment']={'path':str(amendment),'sha256':legacy.sha(amendment)}
            data['round_limits']=deepcopy(contract.UNLIMITED_ROUND_LIMITS)
            for entry in data['partitions'].values():entry['max_http']=None
        root=fixture.root/'rounds'/self.round_id
        native=fixture.root/'native'/self.round_id
        data.update(root=str(root),native_root=str(native),result_path=str(root/'round-result.json'),
            loop_authority_path=str(fixture.authority),loop_authority_sha256=legacy.sha(fixture.authority))
        rows=[]
        for index,case_id in enumerate(data['case_ids'],1):
            original=fixture.root/'original'/str(index)
            (original/'input').mkdir(parents=True)
            (original/'work/repo/input').mkdir(parents=True)
            (original/'output/runtime-state').mkdir(parents=True)
            selected_id='wrong-case' if wrong_case and index==1 else case_id
            (original/'input'/metadata).write_text(json.dumps({'case_id':selected_id}),encoding='utf-8')
            if conflicting_task or wrong_case:
                (original/'input/task.json').write_text(json.dumps({'case_id':case_id if wrong_case else 'task-conflict'}),encoding='utf-8')
            (original/'input/initial-build.log').write_text('source.c:1: error: original failure\n',encoding='utf-8')
            (original/'work/repo/input/source.c').write_bytes(b'int original = 1;\n')
            (original/'output/runtime-state/closed.json').write_bytes(b'old closed runtime')
            rows.append({'case_id':case_id,'prepared':{'workspace':str(original)}})
        prior=fixture.root/'prepared-original.json'
        prior.write_text(json.dumps({'cases':rows,'contracts':[], 'controls':[{'result':{'image':{}}} for _ in rows],
            'references':{str(fixture.history):legacy.sha(fixture.history)},'build_configuration':{}}),encoding='utf-8')
        data['history_source']={name+suffix:(str(prior) if name=='legacy_prepared' else str(fixture.history))
            if suffix=='_path' else legacy.sha(prior if name=='legacy_prepared' else fixture.history)
            for name in ('legacy_prepared','legacy_results') for suffix in ('_path','_sha256')}
        root.mkdir(parents=True)
        package=root/'agent.zip'
        with zipfile.ZipFile(package,'w') as archive:
            archive.writestr('agent.yaml','version: '+data['agent']['version']+'\n')
            archive.writestr('src/main.py','# offline entrypoint\n')
        with zipfile.ZipFile(package) as archive:
            data['agent'].update(package_path=str(package),package_sha256=legacy.sha(package),
                files={name:__import__('hashlib').sha256(archive.read(name)).hexdigest() for name in archive.namelist()})
        for entry in data['partitions'].values():
            index=entry['case_index']
            home=native/('smoke' if index==0 else f'cases/{index}/workspace')
            entry['local_path']=str(home/'output/runtime-state/budget-ledger.json')
        path=root/'contract.json';path.write_text(json.dumps(data),encoding='utf-8')
        subject=self.host.DevelopmentEvaluation(root,path)
        self.addCleanup(lambda:sys.path.remove(str(subject.agent)) if str(subject.agent) in sys.path else None)
        fake_identity={'agent_version':data['agent']['version'],'agent_commit':data['agent']['commit'],
            'package_sha256':data['agent']['package_sha256'],'files':data['agent']['files']}
        # Only external Git/package and retained-build validation are substituted;
        # clone, registry seeds, local limits and shared registration are real.
        with patch.object(subject,'identity',return_value=fake_identity), \
             patch.object(subject,'environment',return_value={'BB_AGENT_CODE_COMMIT':data['agent']['commit']}), \
             patch.object(legacy,'git',return_value=data['host_commit']), \
             patch.object(legacy.modules()[1],'check_original_material',return_value=None):
            result=subject.prepare()
        self.assertEqual(result['HTTP'],0)
        self.assertEqual(result['target_full_builds'],0)
        registry=legacy.modules()[0]._registry(subject.registry)
        self.assertEqual([entry['status'] for entry in registry['cases']],['not_started']*3)
        for index,row in enumerate(registry['cases'],1):
            home=native/'cases'/str(index)/'workspace'
            self.assertEqual(Path(row['workspace']),home)
            state=legacy.read(row['ledger_path'])
            self.assertEqual(state['records'],[])
            self.assertEqual(state['limits'],legacy.modules()[0]._ledger_limits(None if http_unlimited else 12))
            self.assertFalse((home/'output/runtime-state/closed.json').exists())
            self.assertEqual((home/'input'/metadata).read_bytes(),
                (fixture.root/'original'/str(index)/'input'/metadata).read_bytes())
            if metadata=='case.json' and not conflicting_task:
                self.assertFalse((home/'input/task.json').exists())
            self.assertEqual((fixture.root/'original'/str(index)/'output/runtime-state/closed.json').read_bytes(),b'old closed runtime')
        total=subject.shared().summary()
        self.assertEqual(total['actual_http'],0)
        self.assertEqual(total['known_actual_tokens'],0)
        self.assertEqual(len(total['partitions']),4)
        self.assertEqual(legacy.read(native/'smoke/output/runtime-state/budget-ledger.json')['limits'],
            legacy.modules()[0]._ledger_limits(None if http_unlimited else 6,'3'))
        self.assertEqual(subject.prepared()['development'],subject.phase_binding())
        frozen={'round_contract':subject.contract_reference(),'prepared_sha256':legacy.sha(subject.raw/'prepared.json'),
            'http_amendment':data.get('http_amendment'),
            'host_files':subject.current_hosts(),'host_commit':data['host_commit'],'cases':rows,
            'build_configuration':{},'clock_stability':{'offline-fixture':True},
            'credential_identity_sha256':__import__('hashlib').sha256(b'offline-credential').hexdigest(),
            'total_budget_identity':{**total['identity'],'nonce':'f'*32}}
        legacy.save_new(subject.raw/'freeze.json',frozen)
        legacy.save_new(subject.raw/'freeze-seal.json',{'sha256':legacy.sha(subject.raw/'freeze.json')})
        with patch.object(subject,'identity',return_value=fake_identity), \
             patch.object(subject,'environment',return_value={'DEEPSEEK_API_KEY':'offline-credential'}), \
             patch.object(legacy,'git',side_effect=lambda *args:'' if args[0]=='status' else data['host_commit']), \
             patch.object(legacy,'prior_host',return_value=SimpleNamespace(verify_stable_environment=lambda:{'offline-fixture':True})), \
             patch.object(legacy.modules()[1],'check_original_material',return_value=None), \
             patch.object(legacy.modules()[1],'current_image',return_value=None), \
             patch.object(legacy.modules()[2],'build_configuration',return_value={}):
            with self.assertRaisesRegex(ValueError,'development_total_budget_identity_changed'):
                subject.guard()
