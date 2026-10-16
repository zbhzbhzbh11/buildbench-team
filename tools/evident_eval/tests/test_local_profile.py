import hashlib
import json
import pathlib
import tempfile
import unittest
from unittest.mock import patch
from tools.evident_eval import local_profile


class LocalProfile(unittest.TestCase):
    def test_declared_help_exit_status_is_exact_and_does_not_accept_other_failures(self):
        check={'expected_exit_code':1,'expected_output':'usage: asmixer'}
        self.assertTrue(local_profile.functional_result(1,'usage: asmixer',check))
        self.assertFalse(local_profile.functional_result(0,'usage: asmixer',check))
        self.assertFalse(local_profile.functional_result(2,'usage: asmixer',check))
        self.assertFalse(local_profile.functional_result(1,'other error',check))
        self.assertFalse(local_profile.functional_result(1,'help',{'expected_output':'help'}))

    def test_reproduced_build_failure_keeps_verified_local_environment_feedback(self):
        with tempfile.TemporaryDirectory() as directory:
            root=pathlib.Path(directory);out=root/'output/delivery-001';out.mkdir(parents=True)
            receipt=out/'receipt.json';receipt.write_text('{"build_status":"build_failed"}')
            builder=local_profile.LocalDeliveryBuilder.__new__(local_profile.LocalDeliveryBuilder)
            builder.workspace=root;builder.attempt=1;builder.local_results={};builder.verification={'scope':'local only'}
            builder.profile={'limits':['local timing differs']};builder.verifier_identity={'path':'fixture'}
            raw={'status':'build_failed','valid_repair':False,'build_receipt':str(receipt),'submitted_dsc_sha256':'a'*64,
                 'validation_level':'exploratory','verified_evidence_files':[]}
            with patch.object(builder,'check_profile_files'),patch.object(local_profile.DeliveryBuilder,'__call__',return_value=raw):
                feedback=builder('candidate')
            self.assertEqual(feedback['validation_level'],'verified-local-materialization')
            self.assertEqual(feedback['status'],'build_failed');self.assertFalse(feedback['valid_repair'])
            self.assertFalse(feedback['official_environment'])
            self.assertEqual(receipt.read_text(),'{"build_status":"build_failed"}')

    def test_unreleased_case_is_rejected_before_expensive_materialization_review(self):
        with patch.object(local_profile,'verify_profile') as verify:
            with self.assertRaisesRegex(ValueError,'environment_not_released'):
                local_profile.LocalDeliveryBuilder('/unused',{'case_id':'blocked'},'/unused',profile_path='/unused',profile_sha256='0'*64,allowed_case_ids=[])
        verify.assert_not_called()

    def test_profile_drift_is_rejected_before_any_docker_or_model_work(self):
        with tempfile.TemporaryDirectory() as directory:
            path=pathlib.Path(directory)/'profile.json';path.write_text('{}')
            with self.assertRaisesRegex(ValueError,'local_profile_sha256_mismatch'):
                local_profile.verify_profile(path,'0'*64,'case')

    def test_wrong_case_or_unreviewed_profile_cannot_be_released(self):
        for status,cid in [('pending','case'),('passed','different-case')]:
            with self.subTest(status=status,cid=cid),tempfile.TemporaryDirectory() as directory:
                path=pathlib.Path(directory)/'profile.json';path.write_text(json.dumps({'schema_version':'buildbench.local-materialized-profile.v1','case':{'case_id':cid},'acceptance':status}))
                with self.assertRaises(ValueError):local_profile.verify_profile(path,hashlib.sha256(path.read_bytes()).hexdigest(),'case')

    def test_original_failure_requires_actual_error_line(self):
        self.assertFalse(local_profile.failure_matches('cc -Dexample="comparison is always false"\n', ['comparison is always false']))
        self.assertTrue(local_profile.failure_matches('file.c:5: error: comparison is always false [-Werror=type-limits]\n', ['comparison is always false','type-limits']))

    def test_frozen_material_tamper_is_not_accepted_on_matching_file_size(self):
        with tempfile.TemporaryDirectory() as directory:
            path=pathlib.Path(directory)/'material';path.write_bytes(b'old')
            record={'path':str(path),'bytes':3,'sha256':hashlib.sha256(b'old').hexdigest()}
            local_profile.verify_records([record]);path.write_bytes(b'new')
            with self.assertRaisesRegex(ValueError,'local_material_changed'):local_profile.verify_records([record])
