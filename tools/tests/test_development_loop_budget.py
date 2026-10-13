"""New development authority has real independent durable counters, no network."""
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'agent'))
sys.path.insert(0, str(ROOT / 'tools'))
from src.budget import Ledger, CaseBudget
from src.common import BudgetError, write_json


class DevelopmentLoopBudgetTests(unittest.TestCase):
    def setUp(self):
        module = ROOT / 'tools/development_loop_budget.py'
        self.assertTrue(module.exists(), 'independent authorized development budget is missing')
        spec = importlib.util.spec_from_file_location('development_budget_subject', module)
        self.m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.m)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.history = self.root / 'historic-ledger.json'
        self.history.write_text('{"sealed":true}\n')
        self.history_bytes = self.history.read_bytes()
        self.authority = self.root / 'authority.json'
        self.data = {'schema_version': 'agent-development-loop-authority.1',
            'loop_id': 'offline-loop', 'loop_root': str(self.root), 'native_loop_root': str(self.root / 'native'),
            'history': {'http': 118, 'known_tokens': 1019375, 'cost_cny': '2.272312', 'full_builds': 12},
            'history_evidence': {'path': str(self.history), 'sha256': hashlib.sha256(self.history_bytes).hexdigest()},
            'provider': {'identity_sha256': 'b' * 64, 'pricing_basis': 'frozen conservative ceiling'},
            'limits': {'max_http': 60, 'max_cny': '30', 'max_candidate_builds': 6},
            'round_limits': {'smoke_http': 6, 'smoke_cny': '3', 'case_http': 36, 'case_cny': '3',
                'per_case_http': 12, 'per_case_cny': '1', 'token_limit': 80000, 'seconds': 600, 'max_output': 4096},
            'case_ids': ['fixed-a', 'fixed-b', 'fixed-c'],
            'success_gate': {'completed_cases': 3, 'minimum_verified_fixes': 2, 'no_systemic_blocker': True}}
        write_json(self.authority, self.data)
        self.path = self.root / 'total-budget.json'
        self.shared = self.m.DevelopmentLoopBudget(self.path, authority_path=self.authority, create=True)

    def round(self, index=1):
        ident = f'round-{index:04d}'
        native = self.root / 'native' / ident
        native.mkdir(parents=True, exist_ok=True)
        entries = {}
        for i in range(4):
            suffix = 'smoke' if i == 0 else f'case{i}'
            local = native / ('smoke/output/runtime-state' if i == 0 else f'cases/{i}/workspace/output/runtime-state') / 'budget-ledger.json'
            calls, cost = (6, 3) if i == 0 else (12, 1)
            Ledger(local, cost, calls, {'deepseek': calls})
            entries[f'{ident}:{suffix}'] = {'round_id': ident, 'kind': 'smoke' if i == 0 else 'case',
                'case_index': i, 'case_id': None if i == 0 else self.data['case_ids'][i-1],
                'local_path': str(local), 'max_http': calls, 'max_cny': str(cost)}
        contract = {'schema_version': 'agent-development-round.1', 'round_id': ident,
            'root': str(self.root / 'rounds' / ident), 'native_root': str(native),
            'result_path': str(self.root / 'rounds' / ident / 'round-result.json'),
            'loop_authority_path': str(self.authority),
            'loop_authority_sha256': hashlib.sha256(self.authority.read_bytes()).hexdigest(),
            'agent': {'version': f'0.5.{index}', 'commit': hashlib.sha256(ident.encode()).hexdigest()[:40],
                'package_path': str(self.root / 'rounds' / ident / 'agent.zip'), 'package_sha256': 'a' * 64,
                'files': {'agent.yaml': 'a' * 64, 'src/main.py': 'b' * 64}},
            'host_commit': hashlib.sha256(('host-' + ident).encode()).hexdigest()[:40],
            'case_ids': self.data['case_ids'], 'round_limits': self.data['round_limits'],
            'history_source': {'legacy_prepared_path': str(self.history),
                'legacy_prepared_sha256': hashlib.sha256(self.history_bytes).hexdigest(),
                'legacy_results_path': str(self.history),
                'legacy_results_sha256': hashlib.sha256(self.history_bytes).hexdigest()},
            'prior_round_id': None if index == 1 else f'round-{index-1:04d}',
            'fix_hypothesis': 'Offline authorized reservation fixture', 'offline_evidence_sha256': 'a' * 64,
            'partitions': entries}
        path = self.root / 'rounds' / ident / 'contract.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        write_json(path, contract)
        self.shared.register_round(ident, path)
        return ident, path, contract

    def adapter(self, round_id, suffix='smoke'):
        entry = self.shared.summary()['partitions'][f'{round_id}:{suffix}']
        local = Ledger(entry['local_path'], entry['max_cny'], entry['max_http'], {'deepseek': entry['max_http']})
        return self.m.DevelopmentLedgerAdapter(self.shared, local, f'{round_id}:{suffix}')

    def send(self, adapter, *, unknown=False, input_bytes=100):
        stage = 'smoke' if adapter.partition_id.endswith(':smoke') else 'case1'
        ident = adapter.reserve('deepseek', stage, input_bytes, 20, 2, 8, 'frozen conservative ceiling')
        adapter.mark_sent(ident, body_sha256='c' * 64, input_bytes=input_bytes)
        adapter.settle(ident, error='timeout' if unknown else None,
            usage=None if unknown else {'input_tokens': 10, 'output_tokens': 5})
        return ident

    def close(self, ident):
        entry = self.shared.summary()['rounds'][ident]
        result = {'schema_version': 'agent-development-round-result.1', 'round_id': ident,
            'version': entry['agent']['version'], 'agent_commit': entry['agent']['commit'],
            'host_commit': entry['host_commit'], 'completed_cases': 3, 'status': 'no_go_24',
            'cases': [{'case_index': i, 'case_id': self.data['case_ids'][i-1], 'closed': True,
                       'verified_fix': False} for i in (1, 2, 3)]}
        path = Path(entry['result_path'])
        write_json(path, result)
        self.shared.close_round(ident, 'no_go_24', hashlib.sha256(path.read_bytes()).hexdigest())

    def test_history_is_reference_and_restarts_keep_real_totals(self):
        ident, _, _ = self.round()
        adapter = self.adapter(ident)
        self.send(adapter, unknown=True)
        reopened = self.m.DevelopmentLoopBudget(self.path, authority_path=self.authority)
        summary = reopened.summary()
        self.assertEqual(summary['actual_http'], 1)
        self.assertEqual(summary['known_actual_tokens'], 0)
        self.assertEqual(summary['history_plus_loop']['http'], 119)
        self.assertEqual(summary['history_plus_loop']['full_builds'], 12)
        self.assertAlmostEqual(summary['unknown_reserved_cny'], .001384)
        self.assertEqual(self.history.read_bytes(), self.history_bytes)
        self.assertTrue((self.root / 'total-budget.intent.json').exists())

    def test_smoke_and_three_case_partitions_have_independent_caps_and_group_intersection(self):
        ident, _, _ = self.round()
        smoke = self.adapter(ident)
        for _ in range(6): self.send(smoke)
        with self.assertRaises(BudgetError): self.send(smoke)
        for case in range(1, 4):
            adapter = self.adapter(ident, f'case{case}')
            for _ in range(12): self.send(adapter)
            with self.assertRaises(BudgetError): self.send(adapter)
        self.assertEqual(self.shared.summary()['actual_http'], 42)
        self.assertEqual(self.adapter(ident, 'case3').summary()['limits']['max_attempts'], 42)
        self.assertEqual(self.adapter(ident, 'case3').summary()['providers']['deepseek']['case1'], 12)

    def test_sixty_first_request_is_refused_across_closed_new_versions(self):
        for i in range(1, 11):
            ident, _, _ = self.round(i)
            adapter = self.adapter(ident)
            for _ in range(6): self.send(adapter)
            self.close(ident)
        ident, _, _ = self.round(11)
        adapter = self.adapter(ident)
        self.assertEqual(adapter.summary()['actual_http'], 60)
        self.assertFalse(adapter.preview('deepseek', 'smoke', 100, 20, 2, 8, 'frozen conservative ceiling')['fits'])
        with self.assertRaises(BudgetError): self.send(adapter)
        self.assertEqual(self.shared.summary()['history_plus_loop']['http'], 178)

    def test_sent_unknown_unsent_and_partial_two_file_transactions_fail_closed(self):
        ident, _, _ = self.round()
        adapter = self.adapter(ident)
        attempt = adapter.reserve('deepseek', 'smoke', 100, 20, 2, 8, 'frozen conservative ceiling')
        with self.assertRaises(BudgetError): self.send(self.adapter(ident, 'case1'))
        adapter.cancel_unsent(attempt)
        self.assertEqual(adapter.summary()['attempts'], 0)
        self.send(adapter, unknown=True)
        state_write = self.shared.store.write
        def partial(state):
            if state['records'][-1]['local_id'] is not None and not state['records'][-1]['settled']:
                raise BudgetError('synthetic_partial_write')
            state_write(state)
        with patch.object(self.shared.store, 'write', side_effect=partial), self.assertRaises(BudgetError):
            adapter.reserve('deepseek', 'smoke', 100, 20, 2, 8, 'frozen conservative ceiling')
        with self.assertRaises(BudgetError): self.shared.summary()
        with self.assertRaises(BudgetError): self.m.DevelopmentLoopBudget(self.path, authority_path=self.authority)

    def test_delete_recreate_move_authority_nonce_and_missing_local_are_refused(self):
        ident, _, _ = self.round()
        data = self.path.read_bytes()
        self.path.unlink()
        with self.assertRaises(BudgetError): self.m.DevelopmentLoopBudget(self.path, authority_path=self.authority, create=True)
        self.path.write_bytes(data)
        with self.assertRaises(BudgetError): self.m.DevelopmentLoopBudget(self.root / 'moved.json', authority_path=self.authority)
        intent = self.root / 'total-budget.intent.json'
        saved = intent.read_bytes()
        intent.write_text('{}')
        with self.assertRaises(BudgetError): self.shared.summary()
        intent.write_bytes(saved)
        entry = self.shared.summary()['partitions'][f'{ident}:case1']
        Path(entry['local_path']).unlink()
        with self.assertRaises(BudgetError): self.shared.summary()

    def test_round_requires_closed_previous_changed_agent_and_immutable_paths(self):
        ident, path, contract = self.round()
        with self.assertRaises(BudgetError): self.round(2)
        self.send(self.adapter(ident))
        changed = dict(contract, agent={'version': '0.5.999', 'commit': '9' * 40})
        write_json(path, changed)
        with self.assertRaises(BudgetError): self.shared.register_round(ident, path)
        write_json(path, contract)
        self.close(ident)
        next_id, _, _ = self.round(2)
        self.assertEqual(next_id, 'round-0002')
        with self.assertRaises(BudgetError): self.send(self.adapter(ident))

    def test_candidate_reservations_are_serial_persistent_per_case_and_global_six(self):
        for round_index in (1, 2):
            ident, _, _ = self.round(round_index)
            for index, case in enumerate(self.data['case_ids'], 1):
                meter = self.m.DevelopmentBuildMeter(self.shared, ident, case)
                attempt = meter.reserve('candidate', json.dumps({'case_id': case,
                    'candidate_sha256': 'e' * 64, 'environment_sha256': 'f' * 64}))
                with self.assertRaises((BudgetError, ValueError)): self.send(self.adapter(ident))
                meter.start(attempt)
                meter.finish(attempt, 'build_failed', release=True)
                with self.assertRaises((BudgetError, ValueError)):
                    meter.reserve('candidate', json.dumps({'case_id': case,
                        'candidate_sha256': 'e' * 64, 'environment_sha256': 'f' * 64}))
                self.assertEqual(meter.summary()['build_calls'], (round_index - 1) * 3 + index)
            self.close(ident)
        ident, _, _ = self.round(3)
        meter = self.m.DevelopmentBuildMeter(self.shared, ident, self.data['case_ids'][0])
        with self.assertRaises((BudgetError, ValueError)):
            meter.reserve('candidate', json.dumps({'case_id': self.data['case_ids'][0],
                'candidate_sha256': 'e' * 64, 'environment_sha256': 'f' * 64}))
        self.assertEqual(self.shared.summary()['history_plus_loop']['full_builds'], 18)

    def test_failed_cleanup_and_unsettled_model_block_build_and_round_close(self):
        ident, _, _ = self.round()
        adapter = self.adapter(ident)
        attempt = adapter.reserve('deepseek', 'smoke', 100, 20, 2, 8, 'frozen conservative ceiling')
        meter = self.m.DevelopmentBuildMeter(self.shared, ident, self.data['case_ids'][0])
        identity = json.dumps({'case_id': self.data['case_ids'][0], 'candidate_sha256': 'e' * 64,
            'environment_sha256': 'f' * 64})
        with self.assertRaises((BudgetError, ValueError)): meter.reserve('candidate', identity)
        adapter.mark_sent(attempt, body_sha256='c' * 64, input_bytes=100)
        with self.assertRaises(BudgetError): adapter.cancel_unsent(attempt)
        adapter.settle(attempt, error='model_connection_error')
        build = meter.reserve('candidate', identity)
        meter.start(build); meter.finish(build, 'timeout', release=False)
        self.assertTrue(meter.summary()['active_or_uncertain'])
        with self.assertRaises(BudgetError): self.close(ident)
        with self.assertRaises(BudgetError): self.send(adapter)

    def test_persisted_partition_cannot_migrate_even_to_an_empty_valid_ledger(self):
        ident, _, _ = self.round()
        replacement = self.root / 'elsewhere.json'
        Ledger(replacement, 1, 12, {'deepseek': 12})
        state = json.loads(self.path.read_text())
        state['generations'][f'{ident}:case1']['local_path'] = str(replacement)
        write_json(self.path, state)
        with self.assertRaises(BudgetError): self.shared.summary()

    def test_global_thirty_yuan_and_local_one_yuan_charge_do_not_refund_on_usage_overrun(self):
        for i in range(1, 11):
            ident, _, _ = self.round(i)
            adapter = self.adapter(ident)
            request = adapter.reserve('deepseek', 'smoke', 100, 20, 2, 8, 'frozen conservative ceiling')
            adapter.mark_sent(request, body_sha256='c' * 64, input_bytes=100)
            adapter.settle(request, {'input_tokens': 1500000, 'output_tokens': 0})
            self.close(ident)
        ident, _, _ = self.round(11)
        adapter = self.adapter(ident, 'case1')
        self.assertEqual(self.shared.summary()['cost_cny'], 30)
        self.assertEqual(adapter.summary()['remaining_cny'], 0)
        with self.assertRaises(BudgetError): self.send(adapter)

    def test_real_case_budget_unknown_charge_and_local_cap_survive_restart(self):
        ident, _, _ = self.round()
        adapter = self.adapter(ident, 'case1')
        path = Path(adapter.local.store.path).with_name('case-budget.json')
        case = CaseBudget(max_calls=12, state_path=path, clock=lambda: 0, wall_clock=lambda: 1000)
        local_request = adapter.reserve('deepseek', 'case1', 100, 20, 2, 8, 'frozen conservative ceiling')
        case_request = case.reserve(100, 20)
        adapter.mark_sent(local_request, body_sha256='c' * 64, input_bytes=100)
        adapter.settle(local_request, error='timeout')
        case.settle(case_request, error='timeout')
        recovered = CaseBudget(max_calls=12, state_path=path, clock=lambda: 0, wall_clock=lambda: 1000)
        self.assertEqual(recovered.summary()['unknown_reserved_tokens'], 632)
        self.assertEqual(adapter.summary()['actual_http'], 1)
        self.assertAlmostEqual(adapter.summary()['unknown_reserved_cny'], .001384)
        request = adapter.reserve('deepseek', 'case1', 100, 20, 2, 8, 'frozen conservative ceiling')
        adapter.mark_sent(request, body_sha256='c' * 64, input_bytes=100)
        adapter.settle(request, {'input_tokens': 500000, 'output_tokens': 0})
        self.assertEqual(adapter.summary()['remaining_cny'], 0)
        with self.assertRaises(BudgetError): self.send(adapter)

    def test_actual_round_contract_and_authority_bytes_cannot_change_after_binding(self):
        ident, path, contract = self.round()
        self.send(self.adapter(ident))
        contract['partitions'][f'{ident}:case1']['max_http'] = 13
        write_json(path, contract)
        with self.assertRaises(BudgetError): self.shared.summary()
        with self.assertRaises(BudgetError): self.shared.register_round(ident, path)
        self.data['provider']['identity_sha256'] = '9' * 64
        write_json(self.authority, self.data)
        with self.assertRaises(BudgetError): self.m.DevelopmentLoopBudget(self.path, authority_path=self.authority)

    def test_round_close_requires_actual_result_hash_and_closed_case_identities(self):
        ident, _, _ = self.round()
        with self.assertRaises(BudgetError): self.shared.close_round(ident, 'no_go_24', 'd' * 64)
        self.assertEqual(self.shared.summary()['rounds'][ident]['status'], 'open')

    def test_config_float_prices_bind_exact_value_and_identical_local_accounting(self):
        ident, _, _ = self.round()
        adapter = self.adapter(ident)
        request = adapter.reserve('deepseek', 'smoke', 100, 20, 2.0, 8.0, 'frozen conservative ceiling')
        adapter.mark_sent(request, body_sha256='c' * 64, input_bytes=100)
        adapter.settle(request, {'input_tokens': 10, 'output_tokens': 5})
        self.assertAlmostEqual(adapter.summary()['cost_cny'], .000060)
        with self.assertRaises(BudgetError): adapter.preview('deepseek', 'smoke', 100, 20, 2.1, 8.0, 'frozen conservative ceiling')

    def result(self, ident, *, completed=3, stop=False):
        entry = self.shared.summary()['rounds'][ident]
        rows = [{'case_index': i, 'case_id': self.data['case_ids'][i-1],
            'closed': not stop, 'verified_fix': False,
            **({'status': 'not_run_due_to_stop'} if stop else {})} for i in (1, 2, 3)]
        result = {'schema_version': 'agent-development-round-result.1', 'round_id': ident,
            'version': entry['agent']['version'], 'agent_commit': entry['agent']['commit'],
            'host_commit': entry['host_commit'], 'completed_cases': completed,
            'status': 'blocked' if stop else 'no_go_24', 'cases': rows}
        path = Path(entry['result_path'])
        write_json(path, result)
        return result['status'], hashlib.sha256(path.read_bytes()).hexdigest()

    def test_partial_case_result_with_valid_hash_cannot_close_round(self):
        ident, _, _ = self.round()
        self.send(self.adapter(ident, 'case1'))
        status, sha = self.result(ident, completed=2, stop=True)
        with self.assertRaises(BudgetError): self.shared.close_round(ident, status, sha)
        self.assertEqual(self.shared.summary()['rounds'][ident]['status'], 'open')
        status, sha = self.result(ident)
        self.shared.close_round(ident, status, sha)

    def test_zero_case_preproduction_stop_can_close_but_case_request_prevents_exception(self):
        ident, _, _ = self.round()
        self.send(self.adapter(ident))
        status, sha = self.result(ident, completed=0, stop=True)
        self.shared.close_round(ident, status, sha)
        next_id, _, _ = self.round(2)
        self.send(self.adapter(next_id, 'case1'))
        status, sha = self.result(next_id, completed=0, stop=True)
        with self.assertRaises(BudgetError): self.shared.close_round(next_id, status, sha)

    def test_registered_unused_new_round_cannot_rebind_back_to_previous_agent(self):
        ident, _, previous = self.round()
        self.close(ident)
        new_id, path, contract = self.round(2)
        contract['agent'] = previous['agent']
        write_json(path, contract)
        with self.assertRaises(BudgetError): self.shared.register_round(new_id, path)


if __name__ == '__main__': unittest.main()
