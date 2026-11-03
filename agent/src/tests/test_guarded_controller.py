"""Production guard integration with a scripted Provider and real ledgers."""
import json
import unittest
from src.common import digest
from src.tests import test_direct_controller as fixture

class GuardedTests(unittest.TestCase):
    setUp=fixture.DirectTests.setUp
    run_script=fixture.DirectTests.run_script
    edit=fixture.DirectTests.edit

    def analysis(self):
        return {'hypothesis':'The constant violates the declared input contract.',
            'alternatives':['A caller could be selecting the wrong declaration.'],
            'prediction':'The declared constant changes to two while syntax is preserved.',
            'source_claims':[{'path':'input/value.c','sha256':digest(self.file.read_bytes()),'offset':0,'quote':self.file.read_bytes().decode()}],
            'log_claims':[{'line':1,'sha256':digest((self.root/'input/initial-build.log').read_bytes()),
                          'quote':(self.root/'input/initial-build.log').read_text().strip()}]}

    def guarded_edit(self):
        return {**self.edit(),'analysis':self.analysis()}

    def review(self,history):
        packet=None
        for item in reversed(history):
            if item.get('type')=='function_call_output':
                value=json.loads(item['output'])
                if 'review_packet' in value:packet=value['review_packet'];break
        # A reread may be the last receipt; the edit receipt still carries its packet.
        if packet is None:
            raise AssertionError('Review packet must be available')
        return {'action':'review_candidate','decision':'ready','candidate_sha256':packet['candidate_sha256'],
            'reason':'author-secret-conclusion: value appears corrected',
            'source_claims':[{'path':'input/value.c','sha256':digest(self.file.read_bytes()),'offset':0,'quote':self.file.read_bytes().decode()}],
            'behavior_checks':[{'kind':kind,'input':arg,'expected':'2','predicted':'2','reason':'Declared constant remains selected.'} for kind,arg in [('normal','default selection'),('compatibility','alternate supported architecture')]],
            'issue_reviews':[{'issue_id':q['id'],'disposition':'addressed','reason':'The invalid constant is replaced.',
                             'evidence_ids':packet['inquiry']['available_evidence_ids'][:1]} for q in packet['inquiry']['issues']]}

    def test_observed_exact_edit_needs_reason_not_duplicate_analysis_form(self):
        report,_,_=self.run_script([{'action':'read_file','path':'input/value.c'},self.edit(),{'action':'finish'}],repair_guards_enabled=True)
        self.assertEqual(self.file.read_bytes(),b'int value = 2;\n')
        self.assertTrue(report['tool_results'][1]['ok'])
        self.assertEqual(report['edit_analyses'],[])

    def test_simple_edit_still_requires_observed_current_source(self):
        report,_,_=self.run_script([self.edit(),{'action':'finish'}],repair_guards_enabled=True)
        self.assertEqual(self.file.read_bytes(),b'int value = 1;\n')
        self.assertFalse(report['tool_results'][0]['ok'])

    def test_fabricated_analysis_quote_cannot_mutate_source(self):
        action=self.guarded_edit();action['analysis']['source_claims'][0]['quote']='int value = 9;\n'
        report,_,_=self.run_script([{'action':'read_file','path':'input/value.c'},action,{'action':'finish'}],repair_guards_enabled=True)
        self.assertEqual(self.file.read_bytes(),b'int value = 1;\n')
        self.assertIn('quote_mismatch',report['tool_results'][1]['error'])

    def test_observed_analysis_is_recorded_with_committed_candidate(self):
        report,_,_=self.run_script([{'action':'read_file','path':'input/value.c'},self.guarded_edit()],repair_guards_enabled=True,max_calls=2)
        self.assertEqual(self.file.read_bytes(),b'int value = 2;\n')
        self.assertEqual(len(report['edit_analyses']),1)
        self.assertFalse(report['edit_analyses'][0]['root_cause_verified'])

    def test_invalid_analysis_length_is_rejected_before_any_mutation(self):
        action=self.guarded_edit();action['analysis']['hypothesis']='x'*2500
        report,_,_=self.run_script([{'action':'read_file','path':'input/value.c'},action,{'action':'finish'}],repair_guards_enabled=True)
        self.assertEqual(self.file.read_bytes(),b'int value = 1;\n')
        self.assertFalse(report['tool_results'][1]['ok'])

    def test_ready_with_concrete_counterexample_is_rejected(self):
        def bad(history):
            result=self.review(history);result['behavior_checks'][0]['predicted']='0';return result
        report,_,_=self.run_script([{'action':'read_file','path':'input/value.c'},self.guarded_edit(),
            {'action':'read_file','path':'input/value.c'},bad],repair_guards_enabled=True,candidate_review_enabled=True,max_calls=4)
        self.assertIn('behavior_counterexample',report['tool_results'][-1]['error'])

    def test_log_hash_needed_for_claims_is_exposed_without_extra_tool_call(self):
        _,provider,_=self.run_script([{'action':'finish'}],repair_guards_enabled=True)
        initial=json.loads(json.loads(provider.bodies[0])['input'][0]['content'])
        self.assertEqual(initial['failure_log_sha256'],digest((self.root/'input/initial-build.log').read_bytes()))

    def test_bound_previous_failure_requires_reconsideration_before_new_edit(self):
        from src.attempt_context import source_identity
        history={'schema_version':'repair-history.1','case_id':'unseen-fixture','target_arch':'arm64',
            'source_sha256':source_identity(self.root/'work/repo'),'log_sha256':digest((self.root/'input/initial-build.log').read_bytes()),
            'original_failure':['previous root diagnostic'],
            'attempts':[{'failure_signature':['previous root diagnostic'],'hypotheses':['Prior calculation was incorrect.'],'diff':'-old\n+new\n',
                'observed_outcome':'failed','observed_failure_sha256':digest((self.root/'input/initial-build.log').read_bytes())}]}
        (self.root/'input/repair-history.json').write_text(json.dumps(history))
        report,_,_=self.run_script([{'action':'read_file','path':'input/value.c'},self.guarded_edit(),{'action':'finish'}],repair_guards_enabled=True)
        self.assertEqual(self.file.read_bytes(),b'int value = 1;\n')
        self.assertIn('reconsideration_required',report['tool_results'][1]['error'])
        self.assertEqual(report['attempt_context']['status'],'bound_untrusted_history')

    def test_unsafe_optional_history_keeps_existing_input_link_restrictions(self):
        from src.common import AgentError
        outside=self.root/'outside-history';outside.write_text('{}')
        try:(self.root/'input/repair-history.json').symlink_to(outside)
        except OSError:self.skipTest('File symlink creation not available')
        with self.assertRaises(AgentError):self.run_script([{'action':'finish'}],repair_guards_enabled=True)

    def test_optional_hardlinked_history_is_ignored_without_granting_authority(self):
        import os
        outside=self.root/'outside-history';outside.write_text('{}')
        try:os.link(outside,self.root/'input/repair-history.json')
        except OSError:self.skipTest('Hardlink creation not available')
        report,_,_=self.run_script([{'action':'finish'}],repair_guards_enabled=True)
        self.assertEqual(report['attempt_context']['status'],'ignored')
        self.assertFalse(report['attempt_context']['grants_source_observation'])
