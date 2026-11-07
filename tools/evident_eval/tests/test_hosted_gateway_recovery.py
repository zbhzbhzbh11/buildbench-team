from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

from tools.evident_eval import case_catalog as c, hosted_budget_amendment as amendment
from tools.evident_eval.case_batch import ref
from tools.evident_eval.hosted_budget_amendment import BudgetAmendment
from tools.evident_eval.source import save
from tools.evident_eval.tests import test_hosted_budget_amendment as amendment_tests
from tools.evident_eval.tests import test_hosted_budget_period as period_tests


class GatewayRecoveryTests(unittest.TestCase):
    setUp = period_tests.IncrementalBudgetTests.setUp

    def recovery(self, *, runtime_v2=False):
        self.config['agent'] = {'zip': {'sha256': 'a'*64}}
        if runtime_v2:
            self.amendment = lambda: amendment_tests.AmendedPeriodTests.amendment(self)
            amendment_tests.AmendedPeriodTests.runtime_repair(self)
        else:
            amendment_tests.AmendedPeriodTests.amendment(self)
        cap = c.read(self.authorization['budget_amendment']['path'])
        root = Path(self.authorization['budget_amendment']['path']).parent
        replacement = root/'connectivity-fixed.py'
        replacement.write_text('# bounded balance-read retry only')
        review = root/'connectivity-code-review.json'
        save(review, {'review': 'same native authority; bounded read-only balance retry'})
        proof = dict(schema='buildbench-gateway-connectivity-repair-v1',
            explicit_human_authorization=True, scope='balance_read_only_retry_same_authority',
            original_gateway=cap['effective_gateway'], native_writer=cap['native_writer'],
            budget_amendment=self.authorization['budget_amendment'],
            freeze_sha256=c.sha(root/'batch/freeze.json'), config_sha256=c.digest(self.config),
            model=deepcopy(self.config['model']), agent_zip_sha256='a'*64,
            authorization_evidence=cap['authorization_evidence'], replacement_gateway=ref(replacement),
            runner_module=ref(Path(amendment.__file__).resolve()), code_review=ref(review))
        path = root/'connectivity-repair.json'
        save(path, proof)
        self.authorization['gateway_recovery'] = ref(path)
        return path, proof

    def test_recovery_selects_only_reviewed_gateway_and_preserves_native_cap_for_v1_and_v2(self):
        for runtime_v2 in (False, True):
            with self.subTest(runtime_v2=runtime_v2):
                self.setUp()
                _, proof = self.recovery(runtime_v2=runtime_v2)
                result = BudgetAmendment(self.config, self.authorization, self.period)
                self.assertEqual(result.effective_gateway, proof['replacement_gateway'])
                self.assertEqual(result.native_writer, proof['native_writer'])
                self.assertEqual(result.reference, proof['budget_amendment'])
                result.check_snapshot(dict(effective_combined_cap_cny='200',
                    budget_cap_amendment=proof['budget_amendment']))

    def test_recovery_rejects_scope_or_frozen_authority_changes(self):
        path, proof = self.recovery()
        changes = [('schema', 'other'), ('scope', 'arbitrary_gateway'),
            ('explicit_human_authorization', False), ('freeze_sha256', '0'*64),
            ('config_sha256', '0'*64), ('model', {'model': 'different'}),
            ('agent_zip_sha256', '0'*64), ('native_writer', {}),
            ('budget_amendment', {}), ('original_gateway', {}), ('runner_module', {})]
        for field, value in changes:
            with self.subTest(field=field):
                save(path, dict(proof, **{field:value}))
                self.authorization['gateway_recovery'] = ref(path)
                with self.assertRaises(ValueError):
                    BudgetAmendment(self.config, self.authorization, self.period)

    def test_recovery_rejects_unverified_source_and_missing_evidence(self):
        path, proof = self.recovery()
        for field in ('replacement_gateway', 'runner_module', 'code_review', 'authorization_evidence'):
            with self.subTest(field=field):
                bad = deepcopy(proof)
                bad[field]['sha256'] = '0'*64
                save(path, bad)
                self.authorization['gateway_recovery'] = ref(path)
                with self.assertRaises(ValueError):
                    BudgetAmendment(self.config, self.authorization, self.period)

    def test_recovery_rejects_outside_roots_non_python_and_other_runner_module(self):
        path, proof = self.recovery()
        root = path.parent
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        foreign = Path(outside.name).resolve()/'gateway.py'; foreign.write_text('# outside')
        non_python = root/'gateway.txt'; non_python.write_text('# invalid extension')
        other_runner = root/'hosted_budget_amendment.py'; other_runner.write_text('# wrong module')
        for field, value in [('replacement_gateway',ref(foreign)),
                             ('replacement_gateway',ref(non_python)), ('runner_module',ref(other_runner))]:
            with self.subTest(field=field, path=value['path']):
                save(path, dict(proof, **{field:value}))
                self.authorization['gateway_recovery'] = ref(path)
                with self.assertRaises(ValueError):
                    BudgetAmendment(self.config, self.authorization, self.period)

    def test_recovery_does_not_bypass_existing_gateway_review(self):
        _, proof = self.recovery()
        Path(proof['original_gateway']['path']).write_text('# changed old reviewed gateway')
        with self.assertRaises(ValueError):
            BudgetAmendment(self.config, self.authorization, self.period)

    def test_recovery_sources_are_rechecked_before_accepting_snapshot(self):
        for field in ('replacement_gateway', 'code_review', 'authorization_evidence'):
            with self.subTest(field=field):
                self.setUp()
                _, proof = self.recovery()
                result = BudgetAmendment(self.config, self.authorization, self.period)
                Path(proof[field]['path']).write_text('# changed after admission')
                with self.assertRaises(ValueError):
                    result.check_snapshot(dict(effective_combined_cap_cny='200',
                        budget_cap_amendment=proof['budget_amendment']))
