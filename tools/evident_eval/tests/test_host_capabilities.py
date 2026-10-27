import pathlib
import shutil
import tempfile
import unittest

from tools.evident_eval import official_feedback_v2
from tools.evident_eval.source import inventory


class HostCapabilities(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=pathlib.Path(self.tmp.name)
        self.repo=self.root/'work/repo';(self.repo/'debian/source').mkdir(parents=True)
        (self.repo/'debian/source/format').write_text('3.0 (quilt)\n')
        (self.repo/'debian/patches').mkdir();(self.repo/'debian/patches/series').write_text('old\n')
        (self.repo/'debian/patches/old').write_text('fixture')
        (self.repo/'.pc').mkdir();(self.repo/'.pc/applied-patches').write_text('old\n')
        (self.root/'input/source').mkdir(parents=True);(self.root/'input/source/toy_1.orig.tar.gz').write_bytes(b'fixture-material')
        shutil.copytree(self.repo,self.root/'original-source');self.initial=inventory(self.repo)

    def capabilities(self):return official_feedback_v2.host_capabilities(self.root,'toy',self.initial)

    def test_only_prepared_unchanged_applied_quilt_declares_export(self):
        result=self.capabilities()
        self.assertEqual(result['source_difference_export']['status'],'available',result)
        self.assertEqual(result['source_difference_export']['scope'],'export_copy')
        self.assertFalse(result['source_difference_export']['old_patch_repair'])
        self.assertEqual(result['case_id'],'toy')
        self.assertNotIn(str(self.root),str(result))

    def test_missing_original_or_unapplied_or_changed_source_is_not_available(self):
        for target in ('input/source/toy_1.orig.tar.gz','work/repo/.pc/applied-patches','original-source/debian/source/format'):
            path=self.root/target;old=path.read_bytes();path.unlink()
            with self.subTest(target=target):
                self.assertEqual(self.capabilities()['source_difference_export']['status'],'unknown')
            path.write_bytes(old)
        (self.repo/'debian/patches/old').write_text('changed')
        self.assertEqual(self.capabilities()['source_difference_export']['status'],'unknown')

    def test_no_preparation_identity_or_nonquilt_does_not_infer_capability(self):
        self.assertEqual(official_feedback_v2.host_capabilities(self.root,'toy',None)['source_difference_export']['status'],'unknown')
        (self.repo/'debian/source/format').write_text('3.0 (native)\n')
        self.assertNotEqual(self.capabilities()['source_difference_export']['status'],'available')
