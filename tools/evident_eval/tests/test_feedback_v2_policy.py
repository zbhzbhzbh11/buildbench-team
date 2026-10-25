import pathlib,tempfile,unittest
try:
    from tools.evident_eval import acceptance
except ImportError:
    acceptance=None


class AcceptancePolicy(unittest.TestCase):
    def setUp(self):self.assertIsNotNone(acceptance,'versioned acceptance policy is not implemented')
    def manifest(self):
        return {'version':'fixture-v1','case_id':'toy','checks':[
            {'id':'build','required':True,'applicable':True},
            {'id':'functional','required':False,'applicable':True}]}
    def decide(self,**changes):
        args={'manifest':self.manifest(),'case_id':'toy','candidate':'new','initial':'old',
              'baseline_status':'build_failed','same_cause':True,
              'checks':{'build':{'status':'pass','candidate_hash':'new','evidence':'fixture/log'}}}
        args.update(changes);return acceptance.evaluate(**args)
    def test_A1_optional_unexecuted_does_not_prevent_scoped_confirmation(self):
        self.assertEqual(self.decide()['assessment'],'historical_repair')
    def test_A2_missing_required_or_manifest_stays_pending(self):
        for changes in ({'checks':{}},{'manifest':None},{'case_id':'wrong'}):
            with self.subTest(changes=changes):self.assertEqual(self.decide(**changes)['assessment'],'pending')
    def test_A3_optional_proven_defect_overrides_required_pass(self):
        checks={'build':{'status':'pass','candidate_hash':'new','evidence':'log'},
                'functional':{'status':'fail','candidate_hash':'new','evidence':'test/log'}}
        self.assertEqual(self.decide(checks=checks)['assessment'],'rejected')
    def test_A4_original_success_is_not_a_repair(self):
        self.assertEqual(self.decide(baseline_status='success')['assessment'],'baseline_already_passes')
    def test_A5_other_failure_and_unknown_cause_are_separate(self):
        self.assertEqual(self.decide(same_cause=False)['assessment'],'current_other_repair')
        self.assertEqual(self.decide(same_cause=None)['assessment'],'pending_history')
        self.assertEqual(self.decide(candidate='old')['assessment'],'no_net_repair')
    def test_V4_wrong_candidate_is_not_accepted(self):
        self.assertEqual(self.decide(checks={'build':{'status':'pass','candidate_hash':'stale','evidence':'log'}})['assessment'],'pending')
    def test_C2_C3_environment_failure_and_changed_provenance_cannot_be_reused(self):
        identity={k:'fixture' for k in acceptance.IDENTITY_FIELDS}
        stable={**identity,'status':'build_failed','stable_source_failure':True,'evidence_complete':True}
        self.assertTrue(acceptance.reusable(stable,identity))
        for status in ('environment_error','timeout','unknown'):
            self.assertFalse(acceptance.reusable({**stable,'status':status},identity))
        for key in acceptance.IDENTITY_FIELDS:
            self.assertFalse(acceptance.reusable(stable,{**identity,key:'changed'}))
    def test_T1_T3_T6_test_changes_require_actual_evidence_not_names(self):
        before={'tests/t.py':'def test_x():\n assert important()\n'}
        contract=[{'path':'tests/t.py','token':'assert important()','required':True}]
        self.assertEqual(acceptance.review_tests(before,{'tests/t.py':'pass\n'},contract)['status'],'rejected')
        self.assertEqual(acceptance.review_tests(before,{'tests/t.py':'pass\n'},[])['status'],'pending')
        self.assertEqual(acceptance.review_tests(before,{**before,'tests/new.py':'assert extra()\n'},[])['status'],'pass')
    def test_T2_T4_T5_replacement_needs_registration_and_matching_execution(self):
        before={'tests/t.py':'assert old()\n'}
        after={'tests/t.py':'assert corrected()\n','tests/new.py':'assert replacement()\n','tests/list':'new.py\n'}
        contract=[{'path':'tests/t.py','token':'assert old()','required':True,
                   'correction_evidence':'frozen-contract/line-1','replacement':{
                       'path':'tests/new.py','token':'assert replacement()',
                       'registration_path':'tests/list','registration_token':'new.py'}}]
        self.assertEqual(acceptance.review_tests(before,after,contract)['status'],'pending')
        evidence={'candidate_hash':'new','evidence':'fixture/registered-test.log','status':'pass'}
        self.assertEqual(acceptance.review_tests(before,after,contract,evidence,'new')['status'],'pass')
        self.assertEqual(acceptance.review_tests(before,after,contract,evidence,'other')['status'],'pending')
        del after['tests/list']
        self.assertEqual(acceptance.review_tests(before,after,contract)['status'],'rejected')

    def test_review_I4_comment_disable_and_test_entry_bypass(self):
        before={'tests/t.py':'assert important()\n'}
        contract=[{'path':'tests/t.py','token':'assert important()','required':True}]
        for text in ('# assert important()\n','if False:\n assert important()\n'):
            self.assertEqual(acceptance.review_tests(before,{'tests/t.py':text},contract)['status'],'rejected')
        result=acceptance.review_tests({'debian/rules':'override_dh_auto_test:\n\tdh_auto_test\n'},
                                      {'debian/rules':'override_dh_auto_test:\n\ttrue\n'},[])
        self.assertNotEqual(result['status'],'pass')
        before={'tests/t.py':'assert important()\nassert other()\n'}
        self.assertEqual(acceptance.review_tests(before,{'tests/t.py':'assert important()\n'},contract)['status'],'pending')


if __name__=='__main__':unittest.main()
