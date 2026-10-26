from pathlib import Path
import tempfile
import unittest

from tools.evident_eval import coverage_handoff as h,case_batch as b,case_catalog as c
from tools.evident_eval.source import save
from tools.evident_eval.tests.test_case_catalog import file_ref


class HandoffTests(unittest.TestCase):
    def test_only_runner_pointer_is_replaced_and_published_versions_are_immutable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);shared=root/'shared';shared.mkdir()
            file_ref(shared/'materials.json',b'upstream owner bytes')
            artifact=file_ref(root/'artifact.json',b'{}')
            h.publish_runner(root/'versions',status='working',version='v1',code_commit='a'*40,
                artifacts=[artifact],completed_scope=[],pending_items=['material final'],shared_root=shared)
            old=(root/'versions/runner-entry-v1.json').read_bytes()
            h.publish_runner(root/'versions',status='final',version='v2',code_commit='a'*40,
                artifacts=[artifact],completed_scope=['offline check'],pending_items=[],shared_root=shared)
            self.assertEqual((root/'versions/runner-entry-v1.json').read_bytes(),old)
            self.assertEqual((shared/'materials.json').read_bytes(),b'upstream owner bytes')
            self.assertEqual(c.read(shared/'runner.json')['version'],'v2')
            self.assertFalse(list(shared.glob('*.tmp')))
            with self.assertRaisesRegex(ValueError,'must_not_be_overwritten'):
                h.publish_runner(root/'versions',status='final',version='v2',code_commit='a'*40,
                    artifacts=[artifact],completed_scope=[],pending_items=[],shared_root=shared)

    def test_working_corrupt_or_changed_artifacts_are_never_adopted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);artifact=file_ref(root/'artifact.json',b'{}');entry=root/'materials.json'
            value=dict(status='working',version='v1',updated_at='2026-10-26T00:00:00Z',artifacts=[artifact])
            save(entry,value)
            with self.assertRaisesRegex(ValueError,'final_version'):h.read_final(entry,root)
            value['status']='final';save(entry,value)
            adopted=h.read_final(entry,root)
            value['version']='v2';save(entry,value)
            self.assertEqual(adopted['version'],'v1')
            Path(artifact['path']).write_bytes(b'drift')
            with self.assertRaisesRegex(ValueError,'identity_mismatch'):h.read_final(entry,root)


if __name__=='__main__':unittest.main()
