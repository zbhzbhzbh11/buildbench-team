import json
import pathlib
import tempfile
import unittest

from tools.evident_eval.delivery import DeliveryBuilder
from tools.evident_eval.validator import candidate_digest


class Delivery(unittest.TestCase):
    def test_supplied_delivery_must_match_candidate_and_dsc_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            root=pathlib.Path(directory);ws=self.workspace(root);builder=self.builder(ws,root)
            audit={'candidate_hash':'different','dsc':'missing','dsc_sha256':'unverified'}
            with self.assertRaisesRegex(ValueError,'delivered_candidate_mismatch'):
                builder(candidate_digest(ws/'work/repo'),exported_source=audit)
    def workspace(self,root):
        ws=root/'ws'
        for part in ('work/repo/debian','original-source/debian','input/source','output'):(ws/part).mkdir(parents=True,exist_ok=True)
        for part in ('work/repo','original-source'):(ws/part/'debian/rules').write_text('%:\n\tdh $@\n')
        (ws/'input/case.json').write_text(json.dumps({'package':{'name':'toy','version':'1.0'}}))
        return ws

    def builder(self,ws,root,allowed=('toy',)):
        return DeliveryBuilder(ws,{'case_id':'toy','package':{'name':'toy','version':'1.0'},'dependencies':[]},root/'run',
                               execution_template={},allowed_case_ids=allowed)

    def test_not_allowed_case_stops_before_export(self):
        with tempfile.TemporaryDirectory() as directory:
            root=pathlib.Path(directory);ws=self.workspace(root)
            with self.assertRaisesRegex(ValueError,'environment_not_released'):self.builder(ws,root,())

    def test_obvious_bypass_never_becomes_valid_build_success(self):
        with tempfile.TemporaryDirectory() as directory:
            root=pathlib.Path(directory);ws=self.workspace(root)
            (ws/'work/repo/debian/rules').write_text('%:\n\tdh $@\noverride_dh_auto_test:\n\t:\n')
            feedback=self.builder(ws,root)(candidate_digest(ws/'work/repo'))
            self.assertEqual(feedback['status'],'review_rejected')
            self.assertFalse(feedback['valid_repair'])
            self.assertFalse((ws/'output/delivery-001/export').exists())

    def test_export_error_returns_feedback_and_never_falls_back(self):
        with tempfile.TemporaryDirectory() as directory:
            root=pathlib.Path(directory);ws=self.workspace(root)
            (ws/'work/repo/fix.c').write_text('int fixed;\n')
            feedback=self.builder(ws,root)(candidate_digest(ws/'work/repo'))
            self.assertEqual(feedback['status'],'source_export_failed')
            self.assertEqual(feedback['source_origin'],'candidate')
            self.assertIn('log_path',feedback)
            self.assertNotIn('original_fallback',json.dumps(feedback))

    def test_same_candidate_and_environment_does_not_repeat_failed_export(self):
        with tempfile.TemporaryDirectory() as directory:
            root=pathlib.Path(directory);ws=self.workspace(root);(ws/'work/repo/fix.c').write_text('int fixed;\n')
            builder=self.builder(ws,root);h=candidate_digest(ws/'work/repo');first=builder(h);again=builder(h)
            self.assertTrue(again['duplicate_validation'])
            self.assertEqual(again['status'],first['status'])
            self.assertFalse((ws/'output/delivery-002/export').exists())
