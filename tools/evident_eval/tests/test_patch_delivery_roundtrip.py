"""Real offline quilt export after model-fixture edits; no package build."""
import hashlib
import json
import pathlib
import shutil
import subprocess
import tarfile
import tempfile
import unittest

from tools.evident_eval import controlled_runtime as runtime
from tools.evident_eval.tests.test_success_trace_replay import REPO, load_agent


@unittest.skipUnless(shutil.which('dpkg-source'), 'Linux dpkg-source required')
class PatchDeliveryRoundtrip(unittest.TestCase):
    def test_refused_bad_patch_can_be_corrected_then_exported_and_cleanly_unpacked(self):
        files_class = load_agent(REPO/'agents/evident-buildbench', '_quilt_guard_fixture')['file_tools'].Files
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            upstream = root/'guard-probe-1.0'; upstream.mkdir()
            (upstream/'data').write_bytes(b'before\n')
            ws = root/'workspace'; tree = ws/'work/repo'
            (ws/'input/source').mkdir(parents=True); (ws/'output').mkdir()
            with tarfile.open(ws/'input/source/guard-probe_1.0.orig.tar.gz', 'w:gz') as archive:
                archive.add(upstream, arcname=upstream.name)
            shutil.copytree(upstream, tree)
            (tree/'debian/source').mkdir(parents=True)
            (tree/'debian/source/format').write_text('3.0 (quilt)\n')
            (tree/'debian/changelog').write_text('guard-probe (1.0-1) unstable; urgency=medium\n\n  * Fixture.\n\n -- Test <test@example.invalid>  Thu, 22 Oct 2026 00:00:00 +0000\n')
            (tree/'debian/control').write_text('Source: guard-probe\nSection: misc\nPriority: optional\nMaintainer: Test <test@example.invalid>\nStandards-Version: 4.6.2\n\nPackage: guard-probe\nArchitecture: any\nDescription: offline source delivery fixture\n')
            (tree/'debian/rules').write_text('#!/usr/bin/make -f\n'); (tree/'debian/rules').chmod(0o755)
            (tree/'debian/patches').mkdir()
            patch = tree/'debian/patches/change.patch'
            original = '--- a/data\n+++ b/data\n@@ -1 +1 @@\n-before\n+after\n'
            valid = '--- a/data\n+++ b/data\n@@ -1 +1,2 @@\n-before\n+after\n+tail\n'
            patch.write_text(original); (tree/'debian/patches/series').write_text('change.patch\n')
            (ws/'input/case.json').write_text(json.dumps({'package': {'name': 'guard-probe', 'version': '1.0-1'}}))
            # Apply original series to clean base exactly once, never reapply an
            # edited patch to an already-applied tree as a validation shortcut.
            applied = subprocess.run(['dpkg-source', '--before-build', str(tree)], cwd=root,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            self.assertEqual(applied.returncode, 0, applied.stdout.decode())
            self.assertEqual((tree/'data').read_bytes(), b'after\n')
            files = files_class(tree)
            old_hash = hashlib.sha256(patch.read_bytes()).hexdigest()
            with self.assertRaisesRegex(ValueError, 'patch'):
                files.replace('debian/patches/change.patch', valid.replace('+1,2', '+1,1'), old_hash)
            self.assertEqual(patch.read_text(), original)
            files.replace('debian/patches/change.patch', valid, old_hash)
            # A second explicit model-fixture edit keeps its candidate coherent;
            # the host never repairs the patch or the source on its behalf.
            files.replace_text('data', 'after\n', 'after\ntail\n', hashlib.sha256(b'after\n').hexdigest())
            delivery = runtime._export_candidate(ws, {'controlled_runtime': {}})
            self.assertEqual(delivery['status'], 'verified', delivery)
            runtime.verified_delivery(ws, delivery)
            self.assertEqual((ws/'output/agent-delivery/roundtrip/data').read_bytes(), b'after\ntail\n')
            self.assertEqual(patch.read_text(), valid)
            self.assertEqual((tree/'debian/patches/series').read_text(), 'change.patch\n')


if __name__ == '__main__':
    unittest.main()
