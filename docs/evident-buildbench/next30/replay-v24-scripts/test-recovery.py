import pathlib,tempfile,json,os,importlib.util,unittest
from unittest.mock import patch
spec=importlib.util.spec_from_file_location('recover_module',os.environ['EVIDENT_POSTFLIGHT_RECOVERY']);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
class Checks:
 def __init__(self):self.calls=[];self.bad_artifact=False
 def validate(self,freeze,out):self.calls.append('validate');return {'source_identity':freeze['source_identity'],'contract':{}}
 def artifacts(self,context,out):
  self.calls.append('artifacts')
  if self.bad_artifact:raise ValueError('binary_identity_mismatch')
  return [{'name':'fixture.deb','sha256':'fixture-only'}]
class Recovery(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.root=pathlib.Path(self.temp.name);self.out=self.root/'native/runs/fixture-obs-v4';self.out.mkdir(parents=True);self.mirror=self.root/'mirror/fixture-obs-v4';self.mirror.mkdir(parents=True);case=self.out/'case';case.mkdir();(case/'input.txt').write_text('unchanged')
  from tools.evident_eval.locked_builder import tree_manifest
  freeze={'prepared_input_tree_sha256':tree_manifest(case)['sha256'],'candidate':{'id':'fixture'},'case_id':'fixture','started_at_utc':'2026-10-17T00:00:00+00:00','preparation_seconds':1,'source_identity':{'tree':{'sha256':'fixture-tree'}}};(self.out/'freeze.json').write_text(json.dumps(freeze));result=self.out/'obs-results';result.mkdir();(result/'build-result.json').write_text(json.dumps({'status':'succeeded','duration_seconds':5,'build_exit_code':0,'artifact_validation_passed':True}));(result/'build-diagnostics.json').write_text(json.dumps({'execution':{'reached_real_build':True,'stage':'completed'}}));(result/'build.log').write_text('completed backend');self.checks=Checks()
 def tearDown(self):self.temp.cleanup()
 def recover(self):
  with patch('subprocess.Popen',side_effect=AssertionError('must not rebuild finished Case')):return m.recover_finished(self.out,self.mirror,self.checks)
 def test_finished_backend_is_postflight_validated_without_rebuild(self):
  receipt=self.recover();self.assertEqual(receipt['status'],'succeeded');self.assertEqual(self.checks.calls,['validate','artifacts']);self.assertIsNone(receipt['postflight_and_total_seconds']);self.assertTrue(receipt['recovered_postflight']);self.assertTrue((self.mirror/'receipt.json').is_file())
 def test_changed_prepared_input_is_rejected(self):
  (self.out/'case/input.txt').write_text('tampered')
  with self.assertRaisesRegex(ValueError,'prepared_input_changed'):self.recover()
  self.assertFalse((self.out/'receipt.json').exists());self.assertEqual(self.checks.calls,[])
 def test_running_backend_cannot_be_adjudicated(self):
  (self.out/'obs-results/build-result.json').write_text(json.dumps({'status':'running'}))
  with self.assertRaisesRegex(ValueError,'backend_not_terminal'):self.recover()
  self.assertFalse((self.out/'receipt.json').exists())
 def test_artifact_failure_does_not_inherit_backend_success(self):
  self.checks.bad_artifact=True;receipt=self.recover();self.assertEqual(receipt['status'],'invalid_artifacts');self.assertEqual(receipt['backend_result']['status'],'succeeded');self.assertIn('binary_identity_mismatch',receipt['artifact_error'])
 def test_existing_receipt_is_never_overwritten(self):
  p=self.out/'receipt.json';p.write_text('old evidence')
  with self.assertRaises(FileExistsError):self.recover()
  self.assertEqual(p.read_text(),'old evidence')
 def test_lost_supervision_cannot_hide_guard_overrun(self):
  p=self.out/'obs-results/build-result.json';backend=json.loads(p.read_text());backend['duration_seconds']=5000;p.write_text(json.dumps(backend));receipt=self.recover();self.assertEqual(receipt['status'],'inconclusive_unsupervised_guard');self.assertEqual(receipt['backend_result']['status'],'succeeded')
if __name__=='__main__':unittest.main(verbosity=2)
