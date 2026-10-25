import unittest,pathlib,tempfile,os,textwrap
SOURCE=pathlib.Path(os.environ['EVIDENT_REPLAY_PROFILE']).read_text()
BLOCK=textwrap.dedent(SOURCE[SOURCE.index(" series=contract['original_platform']['series']"):SOURCE.index(' configpath=case/')])
BASE=b'Required: fakeroot dpkg-dev\nPreinstall: libapparmor1 libgcc-s1 libgpg-error0\nSupport: libapparmor1\nbuildengine: debootstrap\nMacros:\n%ubuntu_version 2204\n%ubuntu_codename jammy\n'
class Profiles(unittest.TestCase):
 def derive(self,series):
  with tempfile.TemporaryDirectory() as d:
   p=pathlib.Path(d)/'template';p.write_bytes(BASE);env={'contract':{'original_platform':{'series':series}},'TEMPLATES':{'noble':p,'jammy':p}}
   exec(BLOCK,env);return env['cfg'],env['deltas']
 def test_kinetic_removes_only_borrowed_extra_preinstall(self):
  cfg,deltas=self.derive('kinetic');self.assertIn(b'Preinstall: libgcc-s1 libgpg-error0',cfg);self.assertIn(b'Support: libapparmor1',cfg);self.assertTrue(any('libapparmor1' in s for s in deltas))
 def test_kinetic_records_preparation_engine_and_distribution(self):
  cfg,deltas=self.derive('kinetic');self.assertIn(b'buildengine: dsc',cfg);self.assertTrue(any('direct dsc' in s for s in deltas));self.assertTrue(any('kinetic' in s for s in deltas))
 def test_focal_keeps_preinstall_and_records_engine(self):
  cfg,deltas=self.derive('focal');self.assertIn(b'Preinstall: libapparmor1 libgcc-s1',cfg);self.assertTrue(any('direct dsc' in s for s in deltas))
 def test_other_profiles_keep_existing_behavior(self):
  cfg,_=self.derive('jammy');self.assertIn(b'Preinstall: libapparmor1 libgcc-s1',cfg);self.assertIn(b'buildengine: dsc',cfg)
  cfg,_=self.derive('noble');self.assertIn(b'buildengine: debootstrap',cfg);self.assertIn(b'Required: dpkg-dev',cfg)
if __name__=='__main__':unittest.main(verbosity=2)
