import pathlib,importlib.util,unittest
src=pathlib.Path(__file__).with_name('replay-v28-test-bootstrap-v3.py');spec=importlib.util.spec_from_file_location('bootstrap_old',src);previous=importlib.util.module_from_spec(spec);spec.loader.exec_module(previous);prior=previous.prior
class BootstrapWithoutUnpublishedCompletion(previous.BootstrapWithoutStaleSupport):
 def test_borrowed_shell_completion_is_not_a_source_build_requirement(self):
  probe=prior.read(prior.R/'bash-completion-support-probe-v1.json');self.assertEqual(len(probe['rows']),2)
  for row in probe['rows']:
   with self.subTest(candidate=row['candidate_id']):
    self.assertTrue(row['bash_completion_absent_from_locked_pool']);self.assertTrue(row['dsc_requirement_absent']);self.assertEqual(row['payload_strong_dependency_references'],[]);item=prior.read(prior.N/'candidates'/row['candidate_id']/'selection.json');_,cfg,_=prior.env['profile'](prior.read(item['official_contract']['path']),item);support=[t for line in cfg.decode().splitlines() if line.startswith('Support:') for t in line.split()[1:]];self.assertNotIn('bash-completion',support,'Extra borrowed shell-completion support blocks exact published source closure before compilation')
if __name__=='__main__':unittest.main()
