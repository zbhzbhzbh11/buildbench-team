from contextlib import nullcontext
from pathlib import Path
import tempfile
import unittest

from tools.evident_eval import case_catalog as c, hosted_budget_period as budget
from tools.evident_eval.case_batch import ref
from tools.evident_eval.source import save
from tools.evident_eval.tests.test_hosted_budget_period import IncrementalBudgetTests, record


class AmendedPeriodTests(IncrementalBudgetTests):
    def amendment(self):
        from tools.evident_eval.hosted_budget_amendment import BudgetAmendment
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        package = Path(budget.__file__).parent.resolve()
        self.config['allowed_roots'] = [str(root),str(package)]
        self.config['hosted_rounds'] = {'batch_root':str(root/'batch'),
            'incremental_gateway':{'authority_authorization':{'sha256':'4'*64}}}
        save(root/'batch/freeze.json',{'config':self.config,'simulation':False})
        gateway = root/'gateway.py';gateway.write_text('# reviewed')
        writer = root/'writer.py';writer.write_text('# sole writer')
        source = root/'human.json';save(source,{'instruction':'add 80'})
        review = root/'review.json'
        save(review,dict(schema='buildbench-budget-cap-runtime-review-v1',effective_gateway=ref(gateway),native_writer=ref(writer),
            runner_modules=[ref(package/name) for name in ('hosted_budget_amendment.py','hosted_budget_period.py','hosted_cohort_successor.py')]))
        proof = root/'amendment.json'
        save(proof,dict(schema='buildbench-incremental-budget-cap-amendment-v1',scope='shared_incremental_release_runner_period',
            explicit_human_authorization=True,authority_id=self.period['authority_id'],period_id=self.period['period_id'],
            authority_lock=self.period['authority_lock'],successor_grant_sha256=self.period['successor_grant_sha256'],
            native_authorization_sha256='4'*64,prior_state_sha256='5'*64,previous_combined_cap_cny='120',
            effective_combined_cap_cny='200',additional_cap_cny='80',freeze_set=[ref(root/'batch/freeze.json')],
            authorization_evidence=ref(source),native_writer=ref(writer),effective_gateway=ref(gateway),runner_review=ref(review)))
        self.authorization['budget_amendment'] = ref(proof)
        return BudgetAmendment(self.config,self.authorization,self.period)

    def test_foreign_partition_freeze_is_not_read_through_this_partition_roots(self):
        from tools.evident_eval.hosted_budget_amendment import BudgetAmendment
        self.amendment()
        amendment_path = Path(self.authorization['budget_amendment']['path'])
        proof = c.read(amendment_path)
        foreign = tempfile.TemporaryDirectory()
        self.addCleanup(foreign.cleanup)
        foreign_freeze = Path(foreign.name).resolve()/'batch/freeze.json'
        save(foreign_freeze, {'config': {'foreign': True}})
        proof['freeze_set'].append(ref(foreign_freeze))
        save(amendment_path, proof)
        self.authorization['budget_amendment'] = ref(amendment_path)
        result = BudgetAmendment(self.config,self.authorization,self.period)
        self.assertEqual(result.reference, self.authorization['budget_amendment'])

    def runtime_repair(self):
        from tools.evident_eval.hosted_budget_amendment import BudgetAmendment
        self.amendment()
        cap_path = Path(self.authorization['budget_amendment']['path'])
        cap = c.read(cap_path)
        original_review_path = Path(cap['runner_review']['path'])
        original_review = c.read(original_review_path)
        original_review['runner_modules'][0]['sha256'] = '0'*64
        save(original_review_path, original_review)
        cap['runner_review'] = ref(original_review_path)
        save(cap_path, cap)
        self.authorization['budget_amendment'] = ref(cap_path)
        root = cap_path.parent
        package = Path(budget.__file__).parent.resolve()
        review = dict(schema='buildbench-budget-cap-runtime-review-v2',
            scope='runner_source_repair_same_native_authority', explicit_human_authorization=True,
            supersedes=cap['runner_review'], budget_amendment=ref(cap_path),
            effective_gateway=cap['effective_gateway'], native_writer=cap['native_writer'],
            authorization_evidence=cap['authorization_evidence'],
            runner_modules=[ref(package/name) for name in ('hosted_budget_amendment.py',
                'hosted_budget_period.py', 'hosted_cohort_successor.py', 'hosted_tariff_renewal.py')])
        path = root/'repair-review-v2.json'
        save(path, review)
        self.authorization['budget_runtime_review'] = ref(path)
        return BudgetAmendment, path, review

    def test_explicit_runtime_review_repairs_source_binding_without_changing_registered_cap(self):
        constructor, _, _ = self.runtime_repair()
        registered_cap = dict(self.authorization['budget_amendment'])
        result = constructor(self.config,self.authorization,self.period)
        result.check_snapshot(dict(effective_combined_cap_cny='200',budget_cap_amendment=registered_cap))
        self.assertEqual(result.reference, registered_cap)
        self.authorization.pop('budget_runtime_review')
        with self.assertRaisesRegex(ValueError, 'incremental_cap_amendment_runner_source_changed'):
            constructor(self.config,self.authorization,self.period)

    def test_runtime_review_cannot_change_native_authority_or_original_review(self):
        constructor, path, review = self.runtime_repair()
        for field, value in [('supersedes', {}), ('budget_amendment', {}), ('native_writer', {}),
                             ('effective_gateway', {}), ('explicit_human_authorization', False)]:
            with self.subTest(field=field):
                save(path, dict(review, **{field:value}))
                self.authorization['budget_runtime_review'] = ref(path)
                with self.assertRaisesRegex(ValueError, 'incremental_cap_runtime_repair'):
                    constructor(self.config,self.authorization,self.period)

    def test_effective_200_keeps_all_prior_requests_and_locks(self):
        amendment = self.amendment()
        gate = budget.IncrementalRequestGate(self.config,self.authorization,self.period,self.old,self.closing,
                                              clock=lambda:self.now,budget_amendment=amendment)
        self.live.update(effective_combined_cap_cny='200',budget_cap_amendment=amendment.reference)
        self.live['requests'].append(record('prior-runner','runner200','settled','125'))
        totals = gate.totals(self.live)
        self.assertEqual(str(totals['committed']),'128')
        self.assertEqual(str(totals['effective_combined_cap_cny']),'200')
        self.assertEqual(str(totals['effective_runner_cap_cny']),'200')
        self.assertEqual(str(totals['legacy_open_holds']),'2')
        self.live['requests'].append(record('too-much','runner200','settled','73'))
        with self.assertRaisesRegex(ValueError,'incremental_period_exhausted'):
            gate.totals(self.live)

    def test_unamended_native_snapshot_is_not_effective_200(self):
        amendment = self.amendment()
        gate = budget.IncrementalRequestGate(self.config,self.authorization,self.period,self.old,self.closing,
                                              clock=lambda:self.now,budget_amendment=amendment)
        with self.assertRaisesRegex(ValueError,'incremental_native_cap_amendment_not_active'):
            gate.totals(self.live)
