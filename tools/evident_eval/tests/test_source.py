import pathlib, tempfile, unittest, subprocess, json, sys
from tools.evident_eval.source import export_worktree, prepare_case, clean_replay

class Source(unittest.TestCase):
    def test_bundle_rejects_replaced_export_bytes(self):
        from tools.evident_eval.source import make_bundle,sha
        with tempfile.TemporaryDirectory() as directory:
            root=pathlib.Path(directory);dsc=root/'toy.dsc';dsc.write_bytes(b'verified')
            audit={'status':'verified','dsc':str(dsc),'dsc_sha256':sha(dsc),'source_files':[]}
            dsc.write_bytes(b'replaced')
            with self.assertRaisesRegex(ValueError,'changed'):
                make_bundle([('toy',audit)],root/'bundle.zip')

    def test_package_diff_ignore_must_not_discard_candidate_input(self):
        with tempfile.TemporaryDirectory() as t:
            p=pathlib.Path(t);repo=p/'ws/work/repo';(repo/'debian/source').mkdir(parents=True);(p/'ws/input/source').mkdir(parents=True)
            (repo/'debian/control').write_text('Source: toy\nSection: devel\nPriority: optional\nMaintainer: Test <test@example.com>\nStandards-Version: 4.5.0\n\nPackage: toy\nArchitecture: any\nDescription: toy\n toy\n')
            (repo/'debian/changelog').write_text('toy (1.0-1) unstable; urgency=medium\n\n  * Test.\n\n -- Test <test@example.com>  Wed, 14 Oct 2026 00:00:00 +0000\n')
            (repo/'debian/rules').write_text('#!/usr/bin/make -f\n%:\n\tdh $@\n');(repo/'debian/rules').chmod(0o755)
            (repo/'debian/source/format').write_text('3.0 (quilt)\n')
            (repo/'debian/source/options').write_text('extend-diff-ignore = "(^|/)Makefile\\.am$"\n')
            orig=p/'toy-1.0';orig.mkdir();(orig/'Makefile.am').write_text('original\n')
            subprocess.run(['tar','czf',str(p/'ws/input/source/toy_1.0.orig.tar.gz'),'-C',str(p),'toy-1.0'],check=True)
            (repo/'Makefile.am').write_text('candidate fix\n')
            (p/'ws/input/case.json').write_text(json.dumps({'package':{'name':'toy','version':'1.0-1'}}))
            result=export_worktree(p/'ws',p/'export')
            self.assertEqual((p/'export/roundtrip/Makefile.am').read_text(),'candidate fix\n')
            self.assertEqual(result['status'],'verified')

    def test_original_source_fallback_is_a_verified_bundle_input(self):
        import shutil, zipfile
        from tools.evident_eval.source import export_original_source, make_bundle
        with tempfile.TemporaryDirectory() as t:
            p=pathlib.Path(t);source=p/'toy';(source/'debian/source').mkdir(parents=True)
            (source/'debian/control').write_text('Source: toy\nSection: devel\nPriority: optional\nMaintainer: Test <test@example.com>\nStandards-Version: 4.5.0\n\nPackage: toy\nArchitecture: any\nDescription: toy\n toy\n')
            (source/'debian/changelog').write_text('toy (1.0) unstable; urgency=low\n\n  * Test.\n\n -- Test <test@example.com>  Wed, 14 Oct 2026 00:00:00 +0000\n')
            (source/'debian/rules').write_text('#!/usr/bin/make -f\n%:\n\tdh $@\n');(source/'debian/rules').chmod(0o755)
            (source/'debian/source/format').write_text('3.0 (native)\n');(source/'hello').write_text('baseline\n')
            subprocess.run(['dpkg-source','-b','toy'],cwd=p,check=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
            workspace=p/'workspace';(workspace/'input/source').mkdir(parents=True);(workspace/'input/case.json').parent.mkdir(parents=True,exist_ok=True)
            for artifact in p.glob('toy_*'):
                shutil.copy2(artifact,workspace/'input/source'/artifact.name)
            shutil.copytree(source,workspace/'original-source')
            (workspace/'input/case.json').write_text(json.dumps({'package':{'name':'toy','version':'1.0'}}))
            audit=export_original_source(workspace,p/'fallback')
            self.assertEqual(audit['status'],'verified')
            self.assertEqual(audit['source_origin'],'original')
            self.assertEqual((p/'fallback/roundtrip/hello').read_text(),'baseline\n')
            self.assertEqual(export_original_source(workspace,p/'fallback'),audit)
            bundle=make_bundle([('case-a',audit)],p/'bundle.zip')
            self.assertEqual(bundle['case_ids'],['case-a'])
            with zipfile.ZipFile(bundle['path']) as archive:
                self.assertEqual(archive.testzip(),None)
                manifest=json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['cases'][0]['case_id'],'case-a')

    def test_quilt_existing_patch_applied_once_after_export(self):
        with tempfile.TemporaryDirectory() as t:
            p=pathlib.Path(t);repo=p/'ws/work/repo';(repo/'debian/source').mkdir(parents=True);(p/'ws/input/source').mkdir(parents=True)
            (repo/'debian/control').write_text('Source: toy\nSection: devel\nPriority: optional\nMaintainer: Test <test@example.com>\nStandards-Version: 4.5.0\n\nPackage: toy\nArchitecture: any\nDescription: toy\n toy\n')
            (repo/'debian/changelog').write_text('toy (1.0-1) unstable; urgency=medium\n\n  * Test.\n\n -- Test <test@example.com>  Wed, 14 Oct 2026 00:00:00 +0000\n')
            (repo/'debian/rules').write_text('#!/usr/bin/make -f\n%:\n\tdh $@\n');(repo/'debian/rules').chmod(0o755)
            (repo/'debian/source/format').write_text('3.0 (quilt)\n');(repo/'hello').write_text('original\n')
            orig=p/'toy-1.0';orig.mkdir();(orig/'hello').write_text('original\n')
            subprocess.run(['tar','czf',str(p/'ws/input/source/toy_1.0.orig.tar.gz'),'-C',str(p),'toy-1.0'],check=True)
            (repo/'hello').write_text('first patch\n');(p/'ws/input/case.json').write_text(json.dumps({'package':{'name':'toy','version':'1.0-1'}}))
            first=export_worktree(p/'ws',p/'first')
            extracted=p/'second-ws/work/repo';extracted.parent.mkdir(parents=True)
            subprocess.run(['dpkg-source','-x',str(pathlib.Path(first['dsc'])),str(extracted)],check=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
            import shutil
            shutil.copytree(p/'ws/input',p/'second-ws/input');shutil.copytree(extracted,p/'second-ws/original-source',symlinks=True)
            (extracted/'hello').write_text('second patch\n')
            replay=clean_replay(p/'second-ws',p/'replay')
            self.assertTrue(replay['verified']);self.assertIn('+second patch',pathlib.Path(replay['diff']).read_text())
            second=export_worktree(p/'second-ws',p/'second')
            self.assertEqual((p/'second/roundtrip/hello').read_text(),'second patch\n')
            self.assertEqual(second['status'],'verified');self.assertEqual((p/'second/roundtrip/debian/rules').stat().st_mode&0o111,0o111)
