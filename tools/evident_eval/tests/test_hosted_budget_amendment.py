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
