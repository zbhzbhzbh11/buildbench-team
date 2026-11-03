"""Independent source-claim and behavior-check regressions; no model calls."""
import tempfile
import unittest
from pathlib import Path
from src.common import AgentError,digest
from src.source_tools import SourceTools
from src.repair_witness import validate_analysis,validate_review_witness

class WitnessTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.repo=self.root/'repo';self.repo.mkdir()
        self.path=self.repo/'value.c';self.path.write_text('int decode(int x) { return x + 1; }\n')
        self.log=self.root/'build.log';self.log.write_text('value.c:1: error: wrong value\n')
        self.tools=SourceTools(self.repo,self.root/'state')
        receipt=self.tools.read_file('value.c')
        self.claim={'path':'value.c','sha256':digest(self.path.read_bytes()),'offset':0,'quote':receipt['content']}
        self.analysis={'hypothesis':'The observed operation violates the caller expectation.',
            'alternatives':['The caller may supply a different input.'],'prediction':'The corrected expression must preserve the normal input.',
            'source_claims':[self.claim],'log_claims':[{'line':1,'sha256':digest(self.log.read_bytes()),'quote':self.log.read_text().strip()}]}
        self.checks=[{'kind':'normal','input':'input zero','expected':'1','predicted':'1','reason':'Observed default path'},
            {'kind':'boundary','input':'input negative one','expected':'0','predicted':'0','reason':'Signed boundary path'}]

    def validate(self,data=None):
        return validate_analysis(self.analysis if data is None else data,self.tools,log=self.log,visible_log_lines={1})

    def test_exact_observed_claim_and_log_are_accepted_as_provenance_only(self):
        result=self.validate();self.assertFalse(result['root_cause_verified'])
        self.assertEqual(result['source_claims'][0]['quote'],self.claim['quote'])

    def test_fabricated_quote_at_current_hash_is_rejected(self):
        self.analysis['source_claims']=[{**self.claim,'quote':'return x - 1;'}]
        with self.assertRaisesRegex(AgentError,'quote_mismatch'):self.validate()

    def test_valid_but_unobserved_source_is_rejected(self):
        self.tools._observed.clear()
        with self.assertRaisesRegex(AgentError,'unobserved_or_stale'):self.validate()

    def test_changed_source_invalidates_claim(self):
        self.path.write_text('int decode(int x) { return x - 1; }\n')
        with self.assertRaises(AgentError):self.validate()

    def test_fabricated_log_line_is_rejected(self):
        self.analysis['log_claims'][0]['quote']='value.c:1: error: missing header'
        with self.assertRaisesRegex(AgentError,'log_quote_mismatch'):self.validate()

    def test_unseen_log_line_cannot_support_claim(self):
        with self.assertRaisesRegex(AgentError,'log_not_visible'):
            validate_analysis(self.analysis,self.tools,log=self.log,visible_log_lines=set())

    def test_edit_without_analysis_is_rejected(self):
        with self.assertRaisesRegex(AgentError,'analysis_required'):self.validate({})

    def test_previous_failure_requires_explicit_reconsideration(self):
        with self.assertRaisesRegex(AgentError,'reconsideration_required'):
            validate_analysis(self.analysis,self.tools,log=self.log,visible_log_lines={1},previous_failure=True)
        self.analysis['reconsideration']='The new failure contradicts the prior value alignment assumption.'
        self.assertFalse(validate_analysis(self.analysis,self.tools,log=self.log,visible_log_lines={1},previous_failure=True)['root_cause_verified'])

    def test_concrete_review_checks_are_not_execution_proof(self):
        result=validate_review_witness({'source_claims':[self.claim],'behavior_checks':self.checks},self.tools)
        self.assertEqual(result['status'],'model_predicted_consistent');self.assertFalse(result['execution_verified'])

    def test_counterexample_blocks_ready_even_with_valid_quote(self):
        self.checks[0]['predicted']='7'
        with self.assertRaisesRegex(AgentError,'behavior_counterexample'):
            validate_review_witness({'source_claims':[self.claim],'behavior_checks':self.checks},self.tools)

    def test_review_requires_normal_and_non_normal_input(self):
        with self.assertRaisesRegex(AgentError,'behavior_coverage'):
            validate_review_witness({'source_claims':[self.claim],'behavior_checks':self.checks[:1]},self.tools)

    def test_boolean_offset_and_empty_quote_are_rejected(self):
        for update in ({'offset':True},{'quote':''}):
            self.analysis['source_claims']=[{**self.claim,**update}]
            with self.assertRaises(AgentError):self.validate()
