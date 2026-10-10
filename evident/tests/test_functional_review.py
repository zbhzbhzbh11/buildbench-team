import unittest
from tools.validation.functional_review import classify_functional_review


class FunctionalReviewTests(unittest.TestCase):
    def setUp(self):
        self.build=dict(status='succeeded',artifacts_checked=True,candidate_sha256='a',environment_fingerprint='e')
        self.review=dict(candidate_sha256='a',risks=['api_contract'],affected_contracts=['api::a','api::b'],intent_complete=True,original_checks_preserved=True)
    def checks(self,contracts,status='passed'):
        return dict(candidate_sha256='a',environment_fingerprint='e',results=[dict(id='trusted',status=status,trusted=True,covers_contracts=contracts,covers_risks=['api_contract'],expected_basis='original-contract',tests_run=1)])

    def test_no_checks_and_zero_tests_are_pending(self):
        self.assertEqual(classify_functional_review(self.build,self.review,{})['status'],'pending')
        c=self.checks(['api::a','api::b']);c['results'][0]['tests_run']=0
        self.assertFalse(classify_functional_review(self.build,self.review,c)['effective_repair'])

    def test_same_label_does_not_cover_second_contract(self):
        r=classify_functional_review(self.build,self.review,self.checks(['api::a']))
        self.assertEqual(r['status'],'pending');self.assertIn('api::b',r['missing_coverage'])

    def test_trusted_contract_failure_regression(self):
        self.assertEqual(classify_functional_review(self.build,self.review,self.checks(['api::a'],'failed'))['status'],'regression_found')

    def test_environment_or_candidate_invalidates(self):
        for field in ['candidate_sha256','environment_fingerprint']:
            c=self.checks(['api::a','api::b']);c[field]='other'
            self.assertEqual(classify_functional_review(self.build,self.review,c)['status'],'pending')

    def test_self_report_environment_error_and_untrusted_not_verified(self):
        c=self.checks(['api::a','api::b']);c['results'][0]['trusted']=False
        self.assertFalse(classify_functional_review(self.build,self.review,c)['effective_repair'])
        self.assertEqual(classify_functional_review(self.build,self.review,self.checks(['api::a','api::b'],'environment_error'))['status'],'pending')

    def test_complete_evidence_can_verify(self):
        self.assertTrue(classify_functional_review(self.build,self.review,self.checks(['api::a','api::b']))['effective_repair'])

    def test_loop_does_not_stop_on_regression_or_missing_intent(self):
        from client import build_stop_action
        b={**self.build,'functional_review':{'status':'regression_found'}}
        self.assertEqual(build_stop_action(b),'continue')
        b['functional_review']={'status':'pending','needs_intent':True}
        self.assertEqual(build_stop_action(b),'continue')
        b['functional_review']={'status':'pending','needs_intent':False}
        self.assertEqual(build_stop_action(b),'finish')
