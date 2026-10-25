import pathlib,importlib.util,unittest
src=pathlib.Path(__file__).with_name('replay-v28-test-bootstrap-v4.py');spec=importlib.util.spec_from_file_location('bootstrap_before_jpeg',src);previous=importlib.util.module_from_spec(spec);spec.loader.exec_module(previous);prior=previous.prior
class BootstrapWithJpegChoice(previous.BootstrapWithoutUnpublishedCompletion):
 def test_real_and_virtual_jpeg_provider_has_explicit_choice(self):
  probe=prior.read(prior.R/'jpeg-real-virtual-choice-probe-v1.json');metadata=[r['metadata'] for r in probe['locked_packages']];self.assertIn('Depends: libjpeg8-dev',metadata[0]);self.assertIn('libjpeg-turbo8-dev',metadata[1]);self.assertIn('Provides: libjpeg-dev',metadata[2]);item=prior.read(prior.N/'candidates'/probe['candidate_id']/'selection.json');_,cfg,_=prior.env['profile'](prior.read(item['official_contract']['path']),item);prefs=[t for line in cfg.decode().splitlines() if line.startswith('Prefer:') for t in line.split()[1:]];self.assertIn('libjpeg-dev',prefs,'Real/virtual JPEG provider choice blocks source dependency resolution')
if __name__=='__main__':unittest.main()
