"""Hosted delivery follows the reference read/edit/finish contract."""
import json
import unittest
from src.tests import test_direct_controller as fixture


class DeliveryTests(unittest.TestCase):
    setUp=fixture.DirectTests.setUp
    run_script=fixture.DirectTests.run_script
    edit=fixture.DirectTests.edit

    def test_direct_delivery_commits_and_finishes_without_diagnostic_review_forms(self):
        report,_,_=self.run_script([{'action':'read_file','path':'input/value.c'},self.edit(),
            {'action':'finish','message':'Candidate ready; target build not run.'}],direct_delivery=True,
            candidate_review_enabled=True,repair_guards_enabled=True)
        self.assertEqual(self.file.read_bytes(),b'int value = 2;\n')
        self.assertEqual(report['termination']['kind'],'model_finished')
        self.assertEqual(report['delivery_profile'],'reference_direct_delivery')
        self.assertEqual(report['independent_reviews'],[])
        self.assertEqual(report['target_validation'],'not_run')

    def test_direct_delivery_does_not_authorize_unread_edit(self):
        report,_,_=self.run_script([self.edit(),{'action':'finish'}],direct_delivery=True)
        self.assertEqual(self.file.read_bytes(),b'int value = 1;\n')
        self.assertFalse(report['tool_results'][0]['ok'])

    def test_stagnation_requests_actual_finish_before_returning_completed(self):
        report,provider,_=self.run_script([{'action':'read_file','path':'input/value.c'}]*4+
            [{'action':'finish','message':'No additional evidence; build unverified.'}],
            direct_delivery=True,repeated_action_limit=2,tokens=240000)
        self.assertEqual(report['termination']['kind'],'model_finished')
        self.assertEqual([t['name'] for t in json.loads(provider.bodies[-1])['tools']],['finish'])
        self.assertEqual(report['candidate']['modified_paths'],[])

    def test_hosted_tools_have_no_diagnostic_or_review_form_fields(self):
        from src.hosted_delivery import delivery_specs
        from src.direct_controller import specs
        tools=delivery_specs(specs())
        self.assertNotIn('review_candidate',[t['name'] for t in tools])
        for tool in tools:
            self.assertFalse(set(tool['parameters']['properties']) &
                             {'analysis','inquiry','basis','issue_reviews','source_claims','behavior_checks'})

