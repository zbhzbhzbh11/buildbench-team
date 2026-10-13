"""Offline development binding of the official main and persistent transport."""
import io
import json
import os
from pathlib import Path
import shutil
import sys
import tarfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'agent'))
sys.path.insert(0, str(ROOT))
from tools.tests import test_threecase_evaluation_runtime as runtime_fixture
from tools import threecase_evaluation_runtime as runtime
from src.budget import Ledger, CaseBudget
from src.common import BudgetError
from src import main
from src.controller import SYSTEM
from tools.development_loop_budget import DevelopmentLoopBudget


class DevelopmentRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.fixture = runtime_fixture.RuntimeTests(methodName='runTest')
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.root = self.fixture.root
        self.native = self.root / 'native/round-0001'
        self.native.mkdir(parents=True)
        self.fixture.snapshot.rename(self.native / 'agent')
        self.fixture.snapshot = self.native / 'agent'
        for item in self.fixture.bindings:
            old = Path(item['workspace'])
            workspace = self.native / 'cases' / str(item['index']) / 'workspace'
            workspace.parent.mkdir(parents=True)
            old.rename(workspace)
            item.update(workspace=str(workspace),
                ledger_path=str(workspace / 'output/runtime-state/budget-ledger.json'),
                case_budget_path=str(workspace / 'output/runtime-state/case-budget.json'))
        if not getattr(self, '_http_unlimited', False):
            self.fixture.initialize()
        self.authority_path = self.root / 'authority.json'
        history = self.root / 'history.json'
        history.write_text('{"sealed":true}\n', encoding='utf-8')
        self.authority = {'schema_version': 'agent-development-loop-authority.1',
            'loop_id': 'offline-runtime-loop', 'loop_root': str(self.root),
            'native_loop_root': str(self.root / 'native'),
            'history': {'http': 118, 'known_tokens': 1019375, 'cost_cny': '2.272312', 'full_builds': 12},
            'history_evidence': {'path': str(history), 'sha256': runtime.file_sha(history)},
            'provider': {'identity_sha256': 'b' * 64, 'pricing_basis': 'frozen ceiling'},
            'limits': {'max_http': 60, 'max_cny': '30', 'max_candidate_builds': 6},
            'round_limits': {'smoke_http': 6, 'smoke_cny': '3', 'case_http': 36, 'case_cny': '3',
                'per_case_http': 12, 'per_case_cny': '1', 'token_limit': 80000, 'seconds': 600, 'max_output': 4096},
            'case_ids': [item['case_id'] for item in self.fixture.bindings],
            'success_gate': {'completed_cases': 3, 'minimum_verified_fixes': 2, 'no_systemic_blocker': True}}
        self.authority_path.write_text(json.dumps(self.authority), encoding='utf-8')
        self.contract_path = self.root / 'rounds/round-0001/contract.json'
        self.contract_path.parent.mkdir(parents=True)
        package = self.contract_path.parent / 'agent.tar.gz'
        with tarfile.open(package, 'w:gz') as output:
            for file in self.fixture.snapshot.rglob('*'):
                if file.is_file(): output.add(file, arcname=file.relative_to(self.fixture.snapshot).as_posix())
        self.contract = {'schema_version': 'agent-development-round.1',
            'round_id': 'round-0001', 'root': str(self.root / 'rounds/round-0001'),
            'native_root': str(self.native), 'loop_authority_path': str(self.authority_path),
            'loop_authority_sha256': runtime.file_sha(self.authority_path),
            'host_commit': 'd' * 40,
            'result_path': str(self.contract_path.parent / 'round-result.json'),
            'history_source': {name + suffix: (str(history) if suffix == '_path' else runtime.file_sha(history))
                               for name in ('legacy_prepared', 'legacy_results') for suffix in ('_path', '_sha256')},
            'fix_hypothesis': 'offline binding', 'offline_evidence_sha256': 'e' * 64,
            'prior_round_id': None, 'round_limits': self.authority['round_limits'],
            'agent': {'version': 'offline-new-agent', 'commit': 'c' * 40,
                'package_path': str(package), 'package_sha256': runtime.file_sha(package),
                'files': {p.relative_to(self.fixture.snapshot).as_posix(): runtime.file_sha(p)
                          for p in self.fixture.snapshot.rglob('*') if p.is_file()}},
            'case_ids': [item['case_id'] for item in self.fixture.bindings],
            'partitions': {}}
        for item in self.fixture.bindings:
            key = f"round-0001:case{item['index']}"
            self.contract['partitions'][key] = dict(round_id='round-0001', kind='case',
                case_index=item['index'], case_id=item['case_id'], local_path=item['ledger_path'],
                max_http=12, max_cny='1')
        smoke = self.native / 'smoke/output/runtime-state/budget-ledger.json'
        Ledger(smoke, 3, 6, {'deepseek': 6})
        self.contract['partitions']['round-0001:smoke'] = dict(round_id='round-0001', kind='smoke',
            case_index=0, case_id=None, local_path=str(smoke), max_http=6, max_cny='3')
        self.contract_path.write_text(json.dumps(self.contract), encoding='utf-8')
        self.total = DevelopmentLoopBudget(self.root / 'total-budget.json',
            authority_path=self.authority_path, create=True)
        if getattr(self, '_http_unlimited', False):
            from tools.development_round_contract import HTTP_AUTHORIZATION_QUOTE, UNLIMITED_LIMITS, UNLIMITED_ROUND_LIMITS
            before = self.total.summary()
            amendment = self.root / 'http-unlimited-amendment.json'
            runtime.save_new(amendment, dict(schema_version='agent-development-http-amendment.1',
                authorization_quote=HTTP_AUTHORIZATION_QUOTE, loop_id=self.authority['loop_id'],
                loop_authority_path=str(self.authority_path), loop_authority_sha256=runtime.file_sha(self.authority_path),
                total_budget_path=str(self.root/'total-budget.json'), total_budget_nonce=before['identity']['nonce'],
                preactivation_total_sha256=runtime.file_sha(self.root/'total-budget.json'),
                preactivation_records_count=0,
                preactivation_records_sha256=runtime._sha(b'[]'),
                preactivation_totals=dict(actual_http=0,known_actual_tokens=0,cost_cny='0',build_calls=0),
                limits=UNLIMITED_LIMITS,round_limits=UNLIMITED_ROUND_LIMITS))
            self.total.activate_http_amendment(amendment)
            self.contract['http_amendment'] = dict(path=str(amendment),sha256=runtime.file_sha(amendment))
            self.contract['round_limits'] = UNLIMITED_ROUND_LIMITS
            for entry in self.contract['partitions'].values(): entry['max_http'] = None
            # These empty seeds belong solely to this disposable new fixture.
            smoke.unlink(); Ledger(smoke,3,None,None,stage_limits=None)
            for item in self.fixture.bindings:
                seed = Path(item['source_ledger_path']); seed.unlink()
                Ledger(seed,1,None,None,stage_limits=None)
                item['source_ledger_sha256'] = runtime.file_sha(seed)
            self.contract_path.write_text(json.dumps(self.contract),encoding='utf-8')
            runtime.initialize_case_registry(self.fixture.registry,self.fixture.bindings,self.authority['history'],
                development=dict(authority_path=str(self.authority_path),round_id='round-0001',
                    contract_path=str(self.contract_path),contract_sha256=runtime.file_sha(self.contract_path),
                    partition_id='round-0001:case1',agent_commit='c'*40))
        self.total.register_round('round-0001', self.contract_path)
        self.development = dict(authority_path=str(self.authority_path), round_id='round-0001',
            contract_path=str(self.contract_path), contract_sha256=runtime.file_sha(self.contract_path),
            partition_id='round-0001:case1', agent_commit='c' * 40)
        self.environment = {**self.fixture.environment, 'BB_AGENT_CODE_COMMIT': 'c' * 40}
        if getattr(self, '_http_unlimited', False): self.environment['BB_AGENT_MAX_ATTEMPTS']='unlimited'

    def prepare(self, *, development=None, environment=None, mode='case'):
        try:
            return runtime.prepare_official(self.fixture.bindings[0]['workspace'],
                self.fixture.snapshot, self.root / ('development-' + mode),
                environment=environment or self.environment, registry_path=self.fixture.registry,
                case_index=1, mode=mode,
                development=self.development if development is None else development)
        except TypeError as exc:
            self.fail('Official runtime lacks explicit development contract binding: ' + str(exc))

    def test_development_commit_is_bound_by_round_contract(self):
        config = self.prepare()
        self.assertEqual(config['environment']['BB_AGENT_CODE_COMMIT'], 'c' * 40)
        self.assertEqual(config['development'], self.development)

    def test_changed_commit_is_rejected_before_case_marker(self):
        with self.assertRaises(runtime.RuntimeBindingError):
            self.prepare(environment={**self.environment, 'BB_AGENT_CODE_COMMIT': 'd' * 40})
        self.assertFalse(Path(self.fixture.bindings[0]['ledger_path']).parent.joinpath('production-attempt.json').exists())

    def test_actual_main_charges_local_partition_and_total_before_transport(self):
        self.execute_official_main()

    def test_case_only_metadata_runs_the_actual_official_main(self):
        home = Path(self.fixture.bindings[0]['workspace']) / 'input'
        (home / 'task.json').rename(home / 'case.json')
        self.assertFalse((home / 'task.json').exists())
        try:
            self.execute_official_main()
        except runtime.RuntimeBindingError as exc:
            self.fail('Official case-only metadata was refused: ' + str(exc))
        self.assertFalse((home / 'task.json').exists())

    def test_case_metadata_wins_over_conflicting_valid_task_in_actual_main(self):
        home = Path(self.fixture.bindings[0]['workspace']) / 'input'
        (home / 'case.json').write_text('{"case_id":"case-1"}', encoding='utf-8')
        (home / 'task.json').write_text('{"case_id":"conflicting-task","extra":"task data"}', encoding='utf-8')
        try:
            self.execute_official_main()
        except runtime.RuntimeBindingError as exc:
            self.fail('Official case metadata precedence was refused: ' + str(exc))

    def test_wrong_case_metadata_cannot_be_overridden_by_matching_task(self):
        home = Path(self.fixture.bindings[0]['workspace']) / 'input'
        (home / 'case.json').write_text('{"case_id":"different-case"}', encoding='utf-8')
        with self.assertRaisesRegex(runtime.RuntimeBindingError, 'development_case_identity_changed'):
            self.prepare()
        self.assertFalse(Path(self.fixture.bindings[0]['ledger_path']).parent.joinpath('production-attempt.json').exists())

    def execute_official_main(self):
        config = self.prepare()
        seen = []
        class Response(io.BytesIO):
            def __enter__(self): return self
            def __exit__(self, *args): self.close()
        def opened(request, timeout=None):
            seen.append(self.total.summary()['actual_http'])
            self.assertEqual(json.loads(request.data)['instructions'], SYSTEM)
            return Response(json.dumps({'status': 'completed', 'output': [{
                'type': 'function_call', 'call_id': 'done', 'name': 'finish', 'arguments': '{}'}],
                'usage': {'input_tokens': 100, 'output_tokens': 10}}).encode())
        opener = type('Opener', (), {'open': staticmethod(opened)})()
        with patch.dict(os.environ, config['environment'], clear=True), \
                patch('urllib.request.build_opener', return_value=opener):
            undo = runtime.install_hooks(config)
            try: result = main.main()
            finally: undo()
        closed = runtime.close_official(config, result)
        self.assertEqual(seen, [1])
        self.assertEqual(closed['actual_http'], 1)
        self.assertEqual(self.total.summary()['actual_http'], 1)
        self.assertEqual(closed['development_budget']['known_actual_tokens'], 110)
        report = runtime._json(Path(config['workspace']) / 'output/runtime-state/run-report.json')
        self.assertEqual(report['code_commit'], 'c' * 40)
        self.assertEqual(report['case']['case_id'], 'case-1')
        local = runtime._json(config['ledger_path'])
        self.assertEqual(local['limits'], {'max_cny': '1', 'max_attempts': 12,
                                         'provider_limits': {'deepseek': 12}})
        with self.assertRaises(runtime.RuntimeBindingError):
            self.prepare()

    def test_actual_subprocess_preflight_preserves_total_seed_and_case_deadline(self):
        total_before = (self.root / 'total-budget.json').read_bytes()
        local = Path(self.fixture.bindings[0]['ledger_path'])
        local_before = local.read_bytes()
        result = runtime.run_official(self.fixture.bindings[0]['workspace'], self.fixture.snapshot,
            self.root / 'subprocess-preflight', environment=self.environment,
            registry_path=self.fixture.registry, case_index=1, mode='preflight', development=self.development)
        self.assertEqual(result['returncode'], 0)
        self.assertEqual(result['actual_http'], 0)
        self.assertEqual((self.root / 'total-budget.json').read_bytes(), total_before)
        self.assertEqual(local.read_bytes(), local_before)
        self.assertFalse(Path(self.fixture.bindings[0]['case_budget_path']).exists())

    def test_tampered_contract_sha_round_case_or_workspace_never_starts(self):
        for name,value in (('contract_sha256', 'd' * 64), ('round_id', 'round-0002'),
                           ('partition_id', 'round-0001:case2'), ('agent_commit', 'd' * 40)):
            with self.subTest(field=name), self.assertRaises(runtime.RuntimeBindingError):
                self.prepare(development={**self.development, name: value})
        task = Path(self.fixture.bindings[0]['workspace']) / 'input/task.json'
        task.write_text('{"case_id":"different-case"}', encoding='utf-8')
        with self.assertRaises(runtime.RuntimeBindingError): self.prepare()

    def test_snapshot_file_change_cannot_start(self):
        file = self.fixture.snapshot / 'src/main.py'
        file.write_bytes(file.read_bytes() + b'\n# changed after contract\n')
        with self.assertRaisesRegex(runtime.RuntimeBindingError, 'development_agent_snapshot_changed'):
            self.prepare()
        self.assertFalse(Path(self.fixture.bindings[0]['ledger_path']).parent.joinpath('production-attempt.json').exists())

    def pending_transport(self, config):
        import urllib.request
        adapter = runtime._development_adapter(config, Ledger)
        budget = CaseBudget(state_path=config['case_budget_path'], max_calls=12)
        adapter.reserve('deepseek', 'case1', 2, 512, 2, 8, 'frozen ceiling')
        budget.reserve(2, 512)
        recorder = runtime.TransportRecorder(config, lambda *args, **kwargs: io.BytesIO(b''),
            mark_sent=adapter.mark_sent)
        recorder.open(urllib.request.Request('https://api.deepseek.com/responses', b'{}'), 60)

    def test_postmortem_killed_no_response_keeps_total_local_and_token_unknown(self):
        config = self.prepare()
        self.pending_transport(config)
        runtime.save_new(Path(config['evidence']) / 'process.json', dict(timed_out=True,
            process_exit_confirmed=True, nonce=config['nonce'], case_id=config['case_id'],
            returncode=-9, deadline_seconds=600, command=[sys.executable, '-B', '-m', 'src.main'],
            cwd=config['agent_snapshot']))
        result = runtime.close_official(config, -9, timed_out=True)
        self.assertEqual(result['actual_http'], 1)
        self.assertTrue(result['postmortem_settled'])
        total = self.total.summary()
        self.assertEqual(total['actual_http'], 1)
        self.assertEqual(total['unknown_attempts'], 1)
        self.assertGreater(result['unknown_reserved_tokens'], 0)
        self.assertGreater(total['unknown_reserved_cny'], 0)
        wire = Path(config['evidence']) / 'wire'
        self.assertEqual(len(list(wire.glob('*.host-no-response.json'))), 1)
        self.assertEqual(list(wire.glob('*.response.json')), [])

    def test_missing_response_without_timeout_remains_hard_stop_after_accounting(self):
        config = self.prepare()
        self.pending_transport(config)
        with self.assertRaisesRegex(runtime.RuntimeBindingError, 'wire_response_or_failure_evidence_missing'):
            runtime.close_official(config, 1)
        self.assertEqual(self.total.summary()['unknown_attempts'], 1)
        self.assertTrue(self.total.summary()['records'][0]['settled'])

    def test_partial_total_local_reservation_prevents_any_opener(self):
        config = self.prepare()
        adapter = runtime._development_adapter(config, Ledger)
        with patch.object(adapter.local, 'reserve', side_effect=BudgetError('partial-local-write')):
            with self.assertRaises(BudgetError):
                adapter.reserve('deepseek', 'case1', 2, 512, 2, 8, 'frozen ceiling')
        with self.assertRaises(BudgetError):
            runtime.install_hooks(config)

    def test_twelve_actual_transport_requests_keep_fixed_case_cap(self):
        import urllib.request
        config = self.prepare()
        adapter = runtime._development_adapter(config, Ledger)
        budget = CaseBudget(state_path=config['case_budget_path'], max_calls=12)
        recorder = runtime.TransportRecorder(config, lambda *args, **kwargs: io.BytesIO(b'{}'),
            mark_sent=adapter.mark_sent)
        for _ in range(12):
            ident = adapter.reserve('deepseek', 'case1', 2, 512, 2, 8, 'frozen ceiling')
            token = budget.reserve(2, 512)
            response = recorder.open(urllib.request.Request('https://api.deepseek.com/responses', b'{}'), 60)
            response.read()
            adapter.settle(ident, {'input_tokens': 1, 'output_tokens': 1})
            budget.settle(token, {'input_tokens': 1, 'output_tokens': 1})
        with self.assertRaises(BudgetError):
            adapter.reserve('deepseek', 'case1', 2, 512, 2, 8, 'frozen ceiling')
        result = runtime.close_official(config, 0)
        self.assertEqual(result['actual_http'], 12)
        self.assertEqual(self.total.summary()['actual_http'], 12)

    def test_development_smoke_uses_the_same_total_without_production_case_start(self):
        workspace = self.native / 'smoke'
        source = Path(self.fixture.bindings[0]['workspace'])
        shutil.copytree(source / 'input', workspace / 'input')
        shutil.copytree(source / 'work', workspace / 'work')
        before = self.fixture.registry.read_bytes()
        class Response(io.BytesIO):
            def __enter__(self): return self
            def __exit__(self, *args): self.close()
        def opened(request, timeout=None):
            self.assertEqual(self.total.summary()['actual_http'], 1)
            self.assertIn(runtime.SMOKE_SUFFIX, json.loads(request.data)['instructions'])
            return Response(json.dumps({'status': 'completed', 'output': [{
                'type': 'function_call', 'call_id': 'done', 'name': 'finish', 'arguments': '{}'}],
                'usage': {'input_tokens': 100, 'output_tokens': 10}}).encode())
        opener = type('Opener', (), {'open': staticmethod(opened)})()
        config = {name: self.development[name] for name in ('authority_path', 'contract_path', 'contract_sha256')}
        config.update(path=str(self.root / 'total-budget.json'), generation='round-0001:smoke',
            partition_id='round-0001:smoke', create=False, dev=True)
        with patch('urllib.request.build_opener', return_value=opener):
            result = runtime.run_smoke(self.fixture.snapshot, workspace, self.root / 'smoke-evidence',
                config, 'round-0001:smoke', self.environment)
        self.assertEqual(result['actual_http'], 1)
        self.assertEqual(result['shared_after_actual_http'], 1)
        self.assertEqual(self.fixture.registry.read_bytes(), before)
        self.assertFalse(Path(self.fixture.bindings[0]['case_budget_path']).exists())


if __name__ == '__main__':
    unittest.main()
