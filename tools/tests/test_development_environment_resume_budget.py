"""A validated infrastructure recovery cannot reseed production accounting."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch

from tools.tests import test_development_loop_budget as fixtures
from tools import development_round_contract as contracts
from src.common import BudgetError, write_json


class EnvironmentResumeBudgetTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.DevelopmentLoopBudgetTests(methodName='runTest')
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.shared = self.fixture.shared
        self.root = self.fixture.root
        self.prior_id, self.prior_path, self.prior = self.fixture.round()
        self.fixture.send(self.fixture.adapter(self.prior_id), unknown=True)
        self.close_prior()
        self.binding_path = self.root / 'recovery-binding.json'
        write_json(self.binding_path, {'budget_before': self.shared.summary()})
        self.proof_path = self.root / 'environment-proof.json'
        self.proof = {
            'schema_version': 'agent-development-environment-resume.1',
            'round_id': 'round-0002', 'prior_round_id': self.prior_id,
            'budget_nonce': self.shared.identity['nonce'],
            'references': {
                'prior_contract': self.reference(self.prior_path),
                'prior_result': self.reference(Path(self.prior['result_path'])),
                'recovery_binding': self.reference(self.binding_path),
            },
        }
        write_json(self.proof_path, self.proof)

    @staticmethod
    def reference(path):
        return {'path': str(path), 'sha256': contracts.sha(path)}

    def close_prior(self):
        status, sha = self.fixture.result(self.prior_id, completed=0, stop=True)
        self.shared.close_round(self.prior_id, status, sha)

    def validated_proof(self, contract):
        # Evidence validation is tested separately with real diagnostic fixtures.
        # These budget unit tests isolate the guards after that strict API.
        reference = contract['environment_resume']
        if reference != self.reference(self.proof_path):
            raise ValueError('immutable proof changed')
        return json.loads(self.proof_path.read_text())

    def validator(self):
        module = types.ModuleType('tools.development_environment_resume')
        module.validate_environment_resume = self.validated_proof
        plain = types.ModuleType('development_environment_resume')
        plain.validate_environment_resume = self.validated_proof
        return patch.dict(sys.modules, {'tools.development_environment_resume': module,
            'development_environment_resume': plain})

    def prepare_contract(self, *, proof=True, change_agent=None, index=2):
        def capture(ident, path):
            value = json.loads(Path(path).read_text())
            value['agent'] = deepcopy(self.prior['agent'])
            if change_agent:
                change_agent(value['agent'])
            if proof:
                value['environment_resume'] = self.reference(self.proof_path)
            write_json(path, value)
            return value
        with patch.object(self.shared, 'register_round', side_effect=capture):
            ident, path, _ = self.fixture.round(index)
        return ident, path

    def register(self, path):
        # Contract extension validation has its own real evidence integration
        # suite. Keep real budget reservation, persistent reads and state here.
        with self.validator(), patch.object(contracts, 'load_contract',
                side_effect=lambda value: json.loads(Path(value).read_text())):
            return self.shared.register_round(json.loads(Path(path).read_text())['round_id'], path)

    def test_same_agent_with_valid_recovery_preserves_unknown_charge_and_old_bytes(self):
        _, path = self.prepare_contract()
        before = json.loads(self.fixture.path.read_text())
        old_local = {entry['local_path']: Path(entry['local_path']).read_bytes()
                     for entry in before['generations'].values()}
        result = self.register(path)
        self.assertEqual(result['environment_resume'], self.reference(self.proof_path))
        with self.validator():
            reopened = self.fixture.m.DevelopmentLoopBudget(self.fixture.path,
                authority_path=self.fixture.authority)
            summary = reopened.summary()
        self.assertEqual(summary['actual_http'], 1)
        self.assertEqual(summary['unknown_reserved_cny'], .001384)
        after = json.loads(self.fixture.path.read_text())
        for key in ('identity', 'records', 'builds'):
            self.assertEqual(after[key], before[key])
        self.assertEqual(after['rounds'][self.prior_id], before['rounds'][self.prior_id])
        for local, raw in old_local.items():
            self.assertEqual(Path(local).read_bytes(), raw)

    def test_same_agent_without_proof_and_partial_agent_identity_changes_stay_denied(self):
        _, path = self.prepare_contract(proof=False)
        with self.assertRaises(BudgetError): self.register(path)
        for field, replacement in (('version', '0.5.99'), ('commit', 'd' * 40),
                                   ('package_sha256', 'd' * 64)):
            _, path = self.prepare_contract(change_agent=lambda agent: agent.update({field: replacement}))
            with self.subTest(field=field), self.assertRaises(BudgetError):
                self.register(path)

    def test_proof_nonce_and_closed_result_binding_are_checked_against_real_ledger(self):
        _, path = self.prepare_contract()
        for change in (lambda d: d.update(budget_nonce='9' * 32),
                       lambda d: d['references']['prior_result'].update(sha256='d' * 64),
                       lambda d: d['references']['prior_contract'].update(sha256='d' * 64)):
            original = deepcopy(self.proof)
            change(self.proof)
            write_json(self.proof_path, self.proof)
            value = json.loads(path.read_text())
            value['environment_resume'] = self.reference(self.proof_path)
            write_json(path, value)
            with self.assertRaises(BudgetError): self.register(path)
            self.proof = original
            write_json(self.proof_path, self.proof)

    def test_any_case_reservation_even_cancelled_blocks_same_agent_recovery(self):
        state = json.loads(self.fixture.path.read_text())
        entry = state['rounds'][self.prior_id]
        entry.update(status='open', result_sha256=None)
        entry.pop('result_status', None)
        write_json(self.fixture.path, state)
        adapter = self.fixture.adapter(self.prior_id, 'case1')
        attempt = adapter.reserve('deepseek', 'case1', 100, 20, 2, 8, 'frozen conservative ceiling')
        adapter.cancel_unsent(attempt)
        self.close_prior()
        _, path = self.prepare_contract()
        with self.assertRaises(BudgetError): self.register(path)

    def test_completed_evaluation_and_any_prior_candidate_build_block_exception(self):
        prior_result = Path(self.prior['result_path']).read_bytes()
        for mode in ('completed', 'build'):
            with self.subTest(mode=mode):
                original = json.loads(self.fixture.path.read_text())
                state = deepcopy(original)
                entry = state['rounds'][self.prior_id]
                entry.update(status='open', result_sha256=None)
                entry.pop('result_status', None)
                write_json(self.fixture.path, state)
                if mode == 'completed':
                    self.fixture.close(self.prior_id)
                else:
                    meter = self.fixture.m.DevelopmentBuildMeter(self.shared, self.prior_id,
                        self.fixture.data['case_ids'][0])
                    ident = meter.reserve('candidate', json.dumps({'case_id': self.fixture.data['case_ids'][0],
                        'candidate_sha256': 'e' * 64, 'environment_sha256': 'f' * 64}))
                    meter.start(ident)
                    meter.finish(ident, 'failed', release=True)
                    self.close_prior()
                self.proof['references']['prior_result'] = self.reference(Path(self.prior['result_path']))
                write_json(self.proof_path, self.proof)
                _, path = self.prepare_contract()
                with self.assertRaises(BudgetError): self.register(path)
                write_json(self.fixture.path, original)
                # Restore exactly the prior temporary result for the next case.
                Path(self.prior['result_path']).write_bytes(prior_result)

    def test_proof_is_persistent_immutable_and_cannot_be_removed_by_unused_rebinding(self):
        _, path = self.prepare_contract()
        self.register(path)
        saved = self.proof_path.read_bytes()
        self.proof_path.write_text('{}')
        with self.validator(), self.assertRaises(BudgetError): self.shared.summary()
        self.proof_path.write_bytes(saved)
        value = json.loads(path.read_text())
        value.pop('environment_resume')
        write_json(path, value)
        with self.assertRaises(BudgetError): self.register(path)

    def test_preserved_prefix_cannot_be_erased_even_with_matching_local_ledger(self):
        _, path = self.prepare_contract()
        self.register(path)
        state = json.loads(self.fixture.path.read_text())
        record = state['records'][0]
        local_path = Path(state['generations'][record['generation']]['local_path'])
        local = json.loads(local_path.read_text())
        local['records'] = []
        write_json(local_path, local)
        state['records'] = []
        write_json(self.fixture.path, state)
        with self.validator(), self.assertRaises(BudgetError):
            self.shared.summary()

    def test_current_round_can_spend_without_rechecking_admission_capacity(self):
        _, path = self.prepare_contract()
        self.register(path)
        with self.validator():
            self.fixture.send(self.fixture.adapter('round-0002', 'case1'))
            summary = self.shared.summary()
        self.assertEqual(summary['actual_http'], 2)
        self.assertEqual(summary['unknown_reserved_cny'], .001384)

    def test_complete_round_money_reservation_has_exact_six_yuan_boundary(self):
        for input_tokens, permitted in ((11999308, True), (11999309, False)):
            with self.subTest(input_tokens=input_tokens):
                state = json.loads(self.fixture.path.read_text())
                saved_state = deepcopy(state)
                saved_binding = self.binding_path.read_bytes()
                smoke_path = Path(state['generations'][self.prior_id + ':smoke']['local_path'])
                saved_smoke = smoke_path.read_bytes()
                state['rounds'][self.prior_id].update(status='open', result_sha256=None)
                state['rounds'][self.prior_id].pop('result_status', None)
                write_json(self.fixture.path, state)
                adapter = self.fixture.adapter(self.prior_id)
                ident = adapter.reserve('deepseek', 'smoke', 100, 20, 2, 8, 'frozen conservative ceiling')
                adapter.mark_sent(ident, body_sha256='c' * 64, input_bytes=100)
                adapter.settle(ident, usage={'input_tokens':input_tokens, 'output_tokens':0})
                self.close_prior()
                write_json(self.binding_path, {'budget_before':self.shared.summary()})
                self.proof['references']['recovery_binding'] = self.reference(self.binding_path)
                write_json(self.proof_path, self.proof)
                _, path = self.prepare_contract()
                if permitted:
                    self.register(path)
                else:
                    with self.assertRaisesRegex(BudgetError, 'capacity_insufficient'):
                        self.register(path)
                write_json(self.fixture.path, saved_state)
                smoke_path.write_bytes(saved_smoke)
                self.binding_path.write_bytes(saved_binding)

    def test_real_immutable_evidence_loader_and_budget_registration_integrate(self):
        from tools.tests.test_development_environment_resume import ResumeFixture
        from tools import threecase_evaluation_validation as val
        from src.budget import Ledger
        fixture = ResumeFixture(None)
        self.addCleanup(fixture.close)
        authority = Path(fixture.prior['loop_authority_path'])
        total = self.fixture.m.DevelopmentLoopBudget(fixture.root / 'total-budget.json',
            authority_path=authority, create=True)
        for entry in fixture.prior['partitions'].values():
            path = Path(entry['local_path'])
            if path.exists(): path.unlink()  # This fixture owns an empty receipt.
            Ledger(path, entry['max_cny'], entry['max_http'], {'deepseek':entry['max_http']})
        fixture.write_ref('prior_contract', fixture.paths['prior_contract'], fixture.prior)
        total.register_round('round-0001', fixture.paths['prior_contract'])
        nonce = total.identity['nonce']
        fixture.nonce = nonce
        fixture.proof['budget_nonce'] = nonce
        fixture.change('prior_result', lambda value: value.update(
            version=fixture.prior['agent']['version'], host_commit=fixture.prior['host_commit'],
            development_budget={'identity':{'nonce':nonce}}))
        total.close_round('round-0001', 'blocked', contracts.sha(fixture.paths['prior_result']))
        registry = contracts.read(fixture.paths['prior_registry'])
        for row in registry['cases']:
            row['checkpoint_ledger_sha256'] = contracts.sha(row['ledger_path'])
            row['source_ledger_sha256'] = contracts.sha(row['source_ledger_path'])
        fixture.write_ref('prior_registry', fixture.paths['prior_registry'], registry)
        def update_binding(value):
            value['budget_before'] = total.summary()
            for key in ('prior_contract', 'prior_result'):
                value['prior_hashes'][fixture.refs[key]['path']] = fixture.refs[key]['sha256']
        fixture.change('recovery_binding', update_binding)
        for entry in fixture.contract['partitions'].values():
            Ledger(entry['local_path'], entry['max_cny'], entry['max_http'], {'deepseek':entry['max_http']})
        path = Path(fixture.contract['root'])/'contract.json'
        fixture.write(path, fixture.contract)
        with patch.object(val, 'check_original_material', return_value={'passed':True}):
            self.assertEqual(contracts.load_contract(path), fixture.contract)
            total.register_round('round-0002', path)
            reopened = self.fixture.m.DevelopmentLoopBudget(fixture.root/'total-budget.json',
                authority_path=authority)
            self.assertEqual(reopened.summary()['actual_http'], 0)
        # The only test stub is the unrelated retained-original build identity.
        # Schema, immutable SHA evidence, native clocks and budget are real.

    def test_unsettled_smoke_in_preserved_snapshot_blocks_recovery_admission(self):
        state = json.loads(self.fixture.path.read_text())
        saved_round = deepcopy(state['rounds'][self.prior_id])
        state['rounds'][self.prior_id].update(status='open', result_sha256=None)
        state['rounds'][self.prior_id].pop('result_status', None)
        write_json(self.fixture.path, state)
        adapter = self.fixture.adapter(self.prior_id)
        adapter.reserve('deepseek', 'smoke', 100, 20, 2, 8, 'frozen conservative ceiling')
        state = json.loads(self.fixture.path.read_text())
        state['rounds'][self.prior_id] = saved_round
        write_json(self.fixture.path, state)
        write_json(self.binding_path, {'budget_before': self.shared.summary()})
        self.proof['references']['recovery_binding'] = self.reference(self.binding_path)
        write_json(self.proof_path, self.proof)
        _, path = self.prepare_contract()
        with self.assertRaisesRegex(BudgetError, 'active_operation'): self.register(path)

    def prepare_build_capacity(self, count):
        state = json.loads(self.fixture.path.read_text())
        state['rounds'][self.prior_id].update(status='open', result_sha256=None)
        state['rounds'][self.prior_id].pop('result_status', None)
        write_json(self.fixture.path, state)
        def build(ident, case):
            meter = self.fixture.m.DevelopmentBuildMeter(self.shared, ident, case)
            attempt = meter.reserve('candidate', json.dumps({'case_id':case,
                'candidate_sha256':'e'*64, 'environment_sha256':'f'*64}))
            meter.start(attempt)
            meter.finish(attempt, 'failed', release=True)
        for case in self.fixture.data['case_ids']: build(self.prior_id, case)
        self.fixture.close(self.prior_id)
        prior_index = 2
        if count == 4:
            ident, _, _ = self.fixture.round(2)
            build(ident, self.fixture.data['case_ids'][0])
            self.fixture.close(ident)
            prior_index = 3
        self.prior_id, self.prior_path, self.prior = self.fixture.round(prior_index)
        self.close_prior()
        write_json(self.binding_path, {'budget_before':self.shared.summary()})
        self.proof.update(round_id=f'round-{prior_index+1:04d}', prior_round_id=self.prior_id,
            references={'prior_contract':self.reference(self.prior_path),
                'prior_result':self.reference(Path(self.prior['result_path'])),
                'recovery_binding':self.reference(self.binding_path)})
        write_json(self.proof_path, self.proof)
        return self.prepare_contract(index=prior_index+1)[1]

    def test_three_remaining_candidate_builds_are_sufficient_without_reseeding(self):
        path = self.prepare_build_capacity(3)
        self.register(path)
        with self.validator(): self.assertEqual(self.shared.summary()['build_calls'], 3)

    def test_two_remaining_candidate_builds_cannot_admit_a_new_complete_round(self):
        path = self.prepare_build_capacity(4)
        with self.assertRaisesRegex(BudgetError, 'capacity_insufficient'): self.register(path)


if __name__ == '__main__':
    unittest.main()
