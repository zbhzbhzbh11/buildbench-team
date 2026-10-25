import hashlib
import json
import pathlib
import tempfile
import unittest
import struct
from unittest.mock import patch
from tools.evident_eval import local_profile


class LocalProfile(unittest.TestCase):
    def test_micro_receipt_cannot_hide_changed_binary_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            root=pathlib.Path(directory);dsc=root/'source/input/toy.dsc';dsc.parent.mkdir(parents=True);dsc.write_text('fixture')
            artifact=root/'toy.deb';artifact.write_bytes(b'tampered')
            micro={'command':['docker','run','-v',str(root)+':/results'],'source_identity':{'dsc':{'path':str(dsc),'sha256':'original-source'},'tree':{'sha256':'original-tree'}},
                   'artifacts':[{'name':'toy.deb','sha256':hashlib.sha256(b'original').hexdigest()}]}
            with patch('tools.evident_eval.locked_builder.verify_dsc',return_value={'dsc':{'sha256':'original-source'},'source_files':[]}),patch('tools.evident_eval.locked_builder.tree_manifest',return_value={'sha256':'original-tree','entries':[]}):
                with self.assertRaisesRegex(ValueError,'local_micro_artifact_changed'):
                    local_profile.verify_micro_materials(micro,{})

    def test_riscv_machine_number_does_not_hide_a_float_abi_mismatch(self):
        header=bytearray(64);header[:6]=b'\x7fELF\x02\x01';struct.pack_into('<H',header,18,243);struct.pack_into('<I',header,48,5)
        self.assertEqual(local_profile.riscv_elf_abi(bytes(header))['abi'],'lp64d')
        struct.pack_into('<I',header,48,1)
        with self.assertRaisesRegex(ValueError,'elf_abi_mismatch'):local_profile.riscv_elf_abi(bytes(header))

    def test_library_probe_uses_the_frozen_image_interpreter_and_checks_candidate_elf(self):
        check={'executable':'usr/lib/example.so','image_program':'/usr/bin/python3',
               'arguments':['-I','-c','import ctypes; ctypes.CDLL("/payload/usr/lib/example.so")'],
               'environment':{'LD_LIBRARY_PATH':'/payload/usr/lib'},'expected_output':'loaded','timeout_seconds':30}
        local_profile.validate_functional_check(check)
        self.assertEqual(local_profile.functional_argv(check)[0],'/usr/bin/python3')
        for changed in [{**check,'executable':'../../outside'}, {**check,'image_program':'relative-program'},
                        {**check,'environment':{'LD_PRELOAD':'unbound'}},{**check,'expected_output':''}]:
            with self.subTest(changed=changed),self.assertRaises(ValueError):local_profile.validate_functional_check(changed)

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

    def test_cmake_failure_matches_a_bounded_diagnostic_block(self):
        text="-- No package 'gtk-sharp-3.0' found\nCMake Error at FindPkgConfig.cmake:603 (message):\n  A required package was not found\n"
        self.assertTrue(local_profile.failure_matches(text,['gtk-sharp-3.0','FindPkgConfig']))
        self.assertFalse(local_profile.failure_matches('cmake -Dnote="CMake Error at FindPkgConfig gtk-sharp-3.0"',['gtk-sharp-3.0','FindPkgConfig']))

    def test_frozen_material_tamper_is_not_accepted_on_matching_file_size(self):
        with tempfile.TemporaryDirectory() as directory:
            path=pathlib.Path(directory)/'material';path.write_bytes(b'old')
            record={'path':str(path),'bytes':3,'sha256':hashlib.sha256(b'old').hexdigest()}
            local_profile.verify_records([record]);path.write_bytes(b'new')
            with self.assertRaisesRegex(ValueError,'local_material_changed'):local_profile.verify_records([record])
