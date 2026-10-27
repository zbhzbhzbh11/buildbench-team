"""Real dpkg-source roundtrip with the archived pybigwig patch, without a package build."""
import hashlib
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

from tools.evident_eval import official_feedback_v2, source


@unittest.skipUnless(shutil.which('dpkg-source') and shutil.which('tar'),'requires dpkg-source and tar')
class QuiltRecovery(unittest.TestCase):
    def test_recorded_bad_edit_blocked_then_source_change_exports_and_replays(self):
        agent=pathlib.Path(__file__).resolve().parents[3]/'agents/evident-buildbench'
        sys.path.insert(0,str(agent));self.addCleanup(lambda:sys.path.remove(str(agent)))
        from src.file_tools import Files, tree_hash
        from src.quilt_policy import QuiltEditError
        fixture=agent/'tests/fixtures/pybigwig-quilt'
        original=(fixture/'original.patch').read_bytes()
        self.assertEqual(hashlib.sha256(original).hexdigest(),'f8e11c45cc4c7135c73c738a29c0024e50b80d6da8b3c49daaa15805faa084e2')
        recorded=json.loads((fixture/'first-edit.json').read_text())
        # Synthetic upstream containing the exact real patch context. This test
        # deliberately asserts source export, not libBigWig linking behavior.
        upstream=('\n'*5+'import glob\nimport sys\n\nsrcs = [x for x in \n'
                  '    glob.glob("libBigWig/*.c")]\nsrcs.append("pyBigWig.c")\n\nlibs=["m", "z"]\n\n'
                  "# do not link to python on mac, see https://github.com/deeptools/pyBigWig/issues/58\n"
                  "if 'dynamic_lookup' not in (sysconfig.get_config_var('LDSHARED') or ''):\n    pass\n")
        with tempfile.TemporaryDirectory() as folder:
            root=pathlib.Path(folder);workspace=root/'workspace';repo=workspace/'work/repo'
            (repo/'debian/source').mkdir(parents=True);(repo/'debian/patches').mkdir()
            (workspace/'input/source').mkdir(parents=True);up=root/'toy-1.0';up.mkdir()
            (up/'setup.py').write_text(upstream);(repo/'setup.py').write_text(upstream)
            subprocess.run(['tar','czf',str(workspace/'input/source/toy_1.0.orig.tar.gz'),'-C',str(root),'toy-1.0'],check=True)
            patch=repo/'debian/patches/prepareForExternalLibBigWig.patch';patch.write_bytes(original)
            (patch.parent/'series').write_text(patch.name+'\n')
            (repo/'debian/source/format').write_text('3.0 (quilt)\n')
            (repo/'debian/control').write_text('Source: toy\nSection: devel\nPriority: optional\nMaintainer: Test <test@example.invalid>\nStandards-Version: 4.5.0\n\nPackage: toy\nArchitecture: any\nDescription: fixture\n offline\n')
            (repo/'debian/changelog').write_text('toy (1.0-1) unstable; urgency=medium\n\n  * Fixture.\n\n -- Test <test@example.invalid>  Tue, 27 Oct 2026 00:00:00 +0000\n')
            (repo/'debian/rules').write_text('#!/usr/bin/make -f\n%:\n\tdh $@\n');(repo/'debian/rules').chmod(0o755)
            source.command(['dpkg-source','--before-build',str(repo)],root,root/'apply.log')
            (workspace/'input/case.json').write_text(json.dumps({'package':{'name':'toy','version':'1.0-1'}}))
            shutil.copytree(repo,workspace/'original-source')
            caps=official_feedback_v2.host_capabilities(workspace,'toy',source.inventory(repo))
            self.assertEqual(caps['source_difference_export']['status'],'available')
            files=Files(repo);read=files.read('debian/patches/'+patch.name);before=tree_hash(repo)
            with self.assertRaises(QuiltEditError) as caught:
                files.edit(read['path'],read['version_id'],recorded['arguments']['replacements'])
            error=caught.exception.result(caps)
            self.assertEqual(error['suggested_source_paths'],['setup.py'])
            self.assertEqual(tree_hash(repo),before);self.assertFalse(error['changed'])
            read=files.read(error['suggested_source_paths'][0]);changed=read['content']+'# offline export candidate\n'
            files.replace('setup.py',changed,read['sha256']);before_export=source.inventory(repo)
            exported=source.export_worktree(workspace,root/'export')
            self.assertEqual(exported['status'],'verified')
            replay=root/'export/roundtrip'
            self.assertEqual((replay/'setup.py').read_text(),changed)
            self.assertEqual((replay/'debian/patches'/patch.name).read_bytes(),original)
            series=(replay/'debian/patches/series').read_text().splitlines()
            self.assertEqual(series[0],patch.name);self.assertEqual(len(series),2)
            self.assertEqual(source.inventory(repo),before_export)
            self.assertTrue(source.clean_replay(workspace,root/'clean-replay')['verified'])
