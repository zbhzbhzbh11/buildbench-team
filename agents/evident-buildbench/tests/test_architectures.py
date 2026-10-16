import json
import pathlib
import tempfile
import unittest
from src.case_adapter import CaseContext


class Architectures(unittest.TestCase):
    def workspace(self,root,target):
        for name in ['input','work/repo','output']:(root/name).mkdir(parents=True)
        (root/'input/case.json').write_text(json.dumps({'case_id':'local-noble-x86_64-riscv64-testcase','platform':{'source_arch':'amd64','target_arch':target}}))
        (root/'input/initial-build.log').write_text('error: original failure\n')

    def test_real_riscv64_name_is_accepted_without_granting_build_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            root=pathlib.Path(directory);self.workspace(root,'riscv64')
            context=CaseContext.load(root,'development')
            self.assertEqual((context.source_arch,context.target_arch),('x86_64','riscv64'))
            self.assertEqual(context.target_profile['debian_arch'],'riscv64')
            self.assertEqual(context.target_profile['execution_platform'],'linux/riscv64')
            self.assertIsNone(context.target_profile['observed_abi'])

    def test_unspecified_or_32bit_riscv_is_not_promoted_to_64bit(self):
        for target in ['riscv','riscv32','riscv64gc','unknown']:
            with self.subTest(target=target),tempfile.TemporaryDirectory() as directory:
                root=pathlib.Path(directory);self.workspace(root,target)
                with self.assertRaisesRegex(ValueError,'unsupported_architecture'):CaseContext.load(root)

    def test_case_id_still_rejects_path_separators(self):
        with tempfile.TemporaryDirectory() as directory:
            root=pathlib.Path(directory);self.workspace(root,'riscv64')
            path=root/'input/case.json';case=json.loads(path.read_text())
            for cid in ['../case','case/escape','case\\escape']:
                case['case_id']=cid;path.write_text(json.dumps(case))
                with self.assertRaisesRegex(ValueError,'invalid_case_id'):CaseContext.load(root)

    def test_two_existing_architectures_keep_their_execution_contract(self):
        for target,debian,canonical in [('amd64','amd64','x86_64'),('arm64','arm64','aarch64')]:
            with self.subTest(target=target),tempfile.TemporaryDirectory() as directory:
                root=pathlib.Path(directory);self.workspace(root,target)
                context=CaseContext.load(root)
                self.assertEqual(context.target_profile['canonical_arch'],canonical)
                self.assertEqual(context.target_profile['debian_arch'],debian)
