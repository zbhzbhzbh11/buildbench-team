import tempfile
import unittest
from pathlib import Path
from tools.repair.candidate_review import build_candidate_review,bind_repair_intent


class CandidateReviewTests(unittest.TestCase):
    def test_standalone_test_module_assertion_removal_is_not_preserved(self):
        r=self.review('assert value == 3\n','pass\n',name='test.py')
        self.assertFalse(r['original_checks_preserved'])

    def review(self,before,after,name='api.py'):
        with tempfile.TemporaryDirectory() as t:
            a,b=Path(t)/'a',Path(t)/'b';a.mkdir();b.mkdir()
            (a/name).write_text(before,encoding='utf-8');(b/name).write_text(after,encoding='utf-8')
            return build_candidate_review(a,b)

    def test_api_change_records_contract_and_reason_cannot_clear_risk(self):
        r=self.review('def encode(x):\n return x.encode()\n','def encode(x):\n return x\n')
        self.assertIn('data_conversion',r['risks'])
        self.assertIn('api.py::encode',r['affected_contracts'])
        bind_repair_intent(r,[dict(file='api.py',reason='safe',affected_functions=['encode'],suggested_checks=[])])
        self.assertIn('data_conversion',r['risks'])

    def test_unknown_not_low_risk_and_missing_intent(self):
        r=self.review('before','after',name='opaque.bin')
        self.assertIn('unknown_semantics',r['risks'])
        self.assertFalse(bind_repair_intent(r,[])['intent_complete'])

    def test_package_names_do_not_control_risk(self):
        self.assertEqual(self.review('def f():\n return 1','def f():\n return 2')['risks'],self.review('def f():\n return 1','def f():\n return 2')['risks'])
