import os,json,pathlib,subprocess,sys,tempfile,unittest
from tools.evident_eval.host_tools import SOURCE_BRIDGE

class SourceModeBridgeTests(unittest.TestCase):
 def test_source_export_restores_linux_modes_after_shared_filesystem_changes(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=pathlib.Path(tmp);tree=root/'demo';(tree/'debian/source').mkdir(parents=True)
   (tree/'vendor').mkdir()
   (tree/'debian/source/format').write_text('3.0 (native)\n')
   (tree/'debian/changelog').write_text('demo (1.0) unstable; urgency=medium\n\n  * Test.\n\n -- Test <test@example.test>  Fri, 16 Oct 2026 00:00:00 +0000\n')
   (tree/'debian/control').write_text('Source: demo\nMaintainer: Test <test@example.test>\n\nPackage: demo\nArchitecture: all\nDescription: test\n test\n')
   (tree/'debian/rules').write_text('#!/bin/sh\nexit 0\n');(tree/'debian/rules').chmod(0o755)
   (tree/'debian/clean').write_text('demo.1\n');(tree/'debian/clean').chmod(0o644)
   subprocess.run(['dpkg-source','-b','demo'],cwd=root,check=True,capture_output=True)
   script=SOURCE_BRIDGE.replace("host=pathlib.Path('/host')",'host=pathlib.Path('+repr(str(root))+')')
   subprocess.run([sys.executable,'-c',script,'dpkg-source','-x','demo_1.0.dsc','repo'],cwd=root,check=True,capture_output=True)
   self.assertTrue((root/'repo/vendor').is_dir())
   self.assertEqual((root/'repo/debian/rules').stat().st_mode&0o777,0o755)
   self.assertEqual((root/'repo/debian/clean').stat().st_mode&0o777,0o644)
   modes=json.loads((root/'.evident-source-modes.json').read_text())
   self.assertEqual(modes['debian/clean'],0o644);self.assertEqual(modes['debian/rules'],0o755)
   (root/'repo/debian/clean').chmod(0o777);(root/'repo/debian/rules').chmod(0o777)
   subprocess.run([sys.executable,'-c',script,'dpkg-source','-b','repo'],cwd=root,check=True,capture_output=True,env={**os.environ,'EVIDENT_SHARED_FILESYSTEM_MODES':'1'})
   subprocess.run(['dpkg-source','-x','demo_1.0.dsc','roundtrip'],cwd=root,check=True,capture_output=True)
   self.assertEqual((root/'roundtrip/debian/clean').stat().st_mode&0o777,0o644)
   self.assertEqual((root/'roundtrip/debian/rules').stat().st_mode&0o777,0o755)
   (root/'repo/debian/clean').chmod(0o755);(root/'repo/debian/rules').chmod(0o755)
   environment={k:v for k,v in os.environ.items() if k!='EVIDENT_SHARED_FILESYSTEM_MODES'}
   subprocess.run([sys.executable,'-c',script,'dpkg-source','-b','repo'],cwd=root,check=True,capture_output=True,env=environment)
   subprocess.run([sys.executable,'-c',script,'dpkg-source','-x','demo_1.0.dsc','linux-roundtrip'],cwd=root,check=True,capture_output=True,env=environment)
   self.assertEqual((root/'linux-roundtrip/debian/clean').stat().st_mode&0o777,0o755)
   self.assertEqual((root/'linux-roundtrip/debian/rules').stat().st_mode&0o777,0o755)
   (root/'repo/debian/clean').chmod(0o444)
   subprocess.run([sys.executable,'-c',script,'sh','-c','chmod 755 repo/debian/clean'],cwd=root,check=True,capture_output=True,env=environment)
   self.assertEqual((root/'repo/debian/clean').stat().st_mode&0o777,0o755)

if __name__=='__main__':unittest.main()
