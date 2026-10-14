import pathlib,tempfile,unittest,json,hashlib
from tools.evident_eval.runner import require_freeze, recover_completed
class Resume(unittest.TestCase):
    def test_evaluation_without_freeze_rejected(self):
        with tempfile.TemporaryDirectory() as t:
            p=pathlib.Path(t)/'package';p.write_bytes(b'a')
            with self.assertRaises(ValueError):require_freeze({'frozen':False},p,['a'],'commit')
    def test_replaced_package_cannot_reuse_frozen_result_identity(self):
        with tempfile.TemporaryDirectory() as t:
            p=pathlib.Path(t)/'package';p.write_bytes(b'a')
            c={'frozen':True,'code_commit':'commit','package_sha256':hashlib.sha256(b'b').hexdigest(),'case_ids':['a']}
            with self.assertRaises(ValueError):require_freeze(c,p,['a'],'commit')
    def test_completed_agent_recovers_without_any_model_rerun(self):
        with tempfile.TemporaryDirectory() as t:
            p=pathlib.Path(t);(p/'output').mkdir()
            (p/'output/case-result.json').write_text(json.dumps({'case_id':'a','model_status':'completed','candidate_status':'modified'}))
            r=recover_completed(p,'a');self.assertEqual(r['model_status'],'completed')
    def test_partial_agent_workspace_never_restarted(self):
        with tempfile.TemporaryDirectory() as t:
            with self.assertRaises(ValueError):recover_completed(pathlib.Path(t),'a')
