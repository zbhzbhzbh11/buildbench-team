import pathlib,importlib.util,unittest,subprocess
src=pathlib.Path(__file__).with_name('replay-v28-test-bootstrap-v2.py');spec=importlib.util.spec_from_file_location('bootstrap_previous',src);previous=importlib.util.module_from_spec(spec);spec.loader.exec_module(previous);prior=previous.prior
class BootstrapWithoutStaleSupport(previous.BootstrapWithNcursesChoice):
 def test_borrowed_support_does_not_require_obsolete_unpublished_helper(self):
  for key in ['lua-struct-e446c1cb600b','kdsoap-b4fa0f68d5ce','xsimd-f8500642f49b']:
   with self.subTest(candidate=key):
    item=prior.read(prior.N/'candidates'/key/'selection.json');deps=prior.read(item['verified_dependencies']['path']);self.assertNotIn('libsub-override-perl',{d['package'] for d in deps});strip=next(d for d in deps if d['package']=='libfile-stripnondeterminism-perl');self.assertNotIn('libsub-override-perl',subprocess.check_output(['dpkg-deb','-f',strip['path'],'Depends'],text=True));_,cfg,_=prior.env['profile'](prior.read(item['official_contract']['path']),item);support=[t for line in cfg.decode().splitlines() if line.startswith('Support:') for t in line.split()[1:]];self.assertNotIn('libsub-override-perl',support,'Obsolete borrowed Support entry is not a source or locked package dependency')
if __name__=='__main__':unittest.main()
