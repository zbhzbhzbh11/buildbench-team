import json
import pathlib
import tempfile
import unittest
from unittest.mock import patch
from tools.evident_eval import official


class OfficialTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=pathlib.Path(self.temp.name);self.bundle=self.root/'bundle'
        self.case=self.bundle/'cases/synthetic-case'
        for name in ('config','dependencies','input'):(self.case/name).mkdir(parents=True,exist_ok=True)
        (self.bundle/'tools').mkdir();(self.bundle/'tools/build-case-docker').write_text('official fixture')
        (self.case/'config/buildconfig').write_text('original config')
        (self.case/'config/dependency-lock.json').write_text('{}')
        (self.case/'dependencies/a.deb').write_bytes(b'frozen dependency')
        (self.case/'input/p.dsc').write_text('Source: p\nVersion: 1\n\nsource fixture')
        manifest={'case_id':'synthetic-case','build':{'architecture':'aarch64','recipe':'input/p.dsc',
            'buildconfig':'config/buildconfig','dependency_lock':'config/dependency-lock.json',
            'dependency_dirs':['dependencies'],'timeout_seconds':3600}}
        (self.case/'manifest.json').write_text(json.dumps(manifest))
        self.profile=official.pin_profile(self.bundle,'synthetic-case')

    def test_config_lock_and_script_are_pinned(self):
        self.assertEqual(official.verify_profile(self.profile)['case_id'],'synthetic-case')
        (self.case/'config/buildconfig').write_text('changed')
        with self.assertRaisesRegex(ValueError,'material_changed'):official.verify_profile(self.profile)

    def test_missing_case_cannot_borrow_configuration(self):
        with self.assertRaisesRegex(ValueError,'official_material_unavailable'):
            official.pin_profile(self.bundle,'another-case')

    def test_stage_preserves_materials_and_replaces_only_source(self):
        exported=self.root/'export';exported.mkdir();(exported/'p.dsc').write_text('Source: p\nVersion: 1\n\nrepaired source')
        staged=official.stage_case(self.profile,exported,self.root/'stage')
        self.assertEqual((staged/'manifest.json').read_bytes(),(self.case/'manifest.json').read_bytes())
        self.assertEqual((staged/'dependencies/a.deb').read_bytes(),b'frozen dependency')
        self.assertEqual((staged/'input/p.dsc').read_bytes(),(exported/'p.dsc').read_bytes())
        self.assertTrue((self.case/'input/p.dsc').read_text().endswith('source fixture'))
        with self.assertRaisesRegex(ValueError,'preserve_existing'):official.stage_case(self.profile,exported,staged)

    def test_status_requires_expected_identity_and_artifact_acceptance(self):
        result={'case_id':'synthetic-case','target_arch':'aarch64','status':'succeeded',
                'build_exit_code':0,'artifact_validation_passed':True,'artifacts':[]}
        self.assertEqual(official.result_status(result,{},self.profile),'environment_error')
        result['artifacts']=[{'kind':'binary'}]
        self.assertEqual(official.result_status(result,{},self.profile),'success')
        result['build_exit_code']=1
        self.assertEqual(official.result_status(result,{},self.profile),'environment_error')
        result['case_id']='other'
        with self.assertRaisesRegex(ValueError,'identity_mismatch'):official.result_status(result,{},self.profile)

    def test_preparation_failure_is_not_source_failure(self):
        result={'case_id':'synthetic-case','target_arch':'aarch64','status':'failed'}
        self.assertEqual(official.result_status(result,{'execution':{'stage':'bootstrap'}},self.profile),'environment_error')
        self.assertEqual(official.result_status(result,{'execution':{'stage':'package_build','reached_real_build':True}},self.profile),'build_failed')
        result['timed_out']=True
        self.assertEqual(official.result_status(result,{},self.profile),'timeout')

    def test_resource_wrapper_uses_no_cpu_quota_and_checks_image(self):
        argv=official.docker_arguments(['run','--rm',official.IMAGE], 'job')
        self.assertIn('--network=none',argv)
        self.assertFalse(any(x.startswith('--cpus') or x.startswith('--cpuset') for x in argv))
        self.assertIn('--memory=8g',argv)
        with self.assertRaisesRegex(ValueError,'runtime_identity_changed'):
            official.docker_arguments(['run','--rm','wrong-image'],'job')

    def test_paths_and_source_recipe_cannot_escape(self):
        for value in ('../private','/etc/passwd'):
            with self.assertRaises(ValueError):official.inside(self.case,value)
        exported=self.root/'export';exported.mkdir();(exported/'other.dsc').write_text('wrong case')
        with self.assertRaisesRegex(ValueError,'source_recipe_mismatch'):
            official.stage_case(self.profile,exported,self.root/'stage')

    def test_explicit_resource_profile_reaches_container_arguments(self):
        with patch.dict('os.environ',{'EVIDENT_OFFICIAL_CPUS':'2','EVIDENT_OFFICIAL_CPUSET_CPUS':'0,2'}):
            argv=official.docker_arguments(['run','--rm',official.IMAGE],'job')
        self.assertIn('--cpus=2',argv)
        self.assertIn('--cpuset-cpus=0,2',argv)
        self.assertIn('--memory=8g',argv)

    def test_invalid_resource_configuration_fails_before_docker(self):
        with patch.dict('os.environ',{'EVIDENT_OFFICIAL_CPUS':'-1'}):
            with self.assertRaises(ValueError):
                official.docker_arguments(['run','--rm',official.IMAGE],'job')

    def test_no_mode_cannot_start_any_official_process(self):
        with patch('sys.argv',['official','--case-id','synthetic-case']), \
             patch.object(official,'pin_profile') as pin,patch.object(official,'validate') as build:
            with self.assertRaises(SystemExit) as error:official.main()
        self.assertEqual(error.exception.code,2)
        pin.assert_not_called();build.assert_not_called()

    def test_candidate_cannot_change_package_identity(self):
        exported=self.root/'export';exported.mkdir()
        (exported/'p.dsc').write_text('Source: other\nVersion: 1\n')
        with self.assertRaisesRegex(ValueError,'source_identity_changed'):
            official.stage_case(self.profile,exported,self.root/'stage')

    def test_export_rejection_writes_feedback_without_starting_target_build(self):
        output=self.root/'rejected';ws=self.root/'workspace';(ws/'work/repo').mkdir(parents=True)
        with patch.object(official,'preflight'),patch.object(official,'export_worktree',side_effect=ValueError('package_identity_changed')), \
             patch.object(official,'run_logged') as build:
            result=official.validate(self.profile,output,workspace=ws)
        self.assertEqual(result['status'],'candidate_rejected')
        self.assertEqual(result['reason'],'package_identity_changed')
        self.assertEqual(json.loads((output/'feedback.json').read_text()),result)
        self.assertIn('package_identity_changed',pathlib.Path(result['log_path']).read_text())
        build.assert_not_called()

    @unittest.skipUnless(__import__('shutil').which('dpkg-source'),'Debian source tooling required')
    def test_invalid_candidate_source_returns_real_export_log_for_next_attempt(self):
        ws=self.root/'invalid-source';(ws/'work/repo/debian').mkdir(parents=True)
        (ws/'input/source').mkdir(parents=True)
        (ws/'work/repo/debian/changelog').write_text('not a valid Debian changelog\n')
        (ws/'work/repo/debian/control').write_text('Source: p\n')
        output=self.root/'rejected-source'
        with patch.object(official,'preflight'),patch.object(official,'run_logged') as build:
            result=official.validate(self.profile,output,workspace=ws)
        self.assertEqual(result['status'],'candidate_rejected')
        self.assertEqual(result['reason'],'source_command_failed')
        self.assertIn('dpkg-source',pathlib.Path(result['log_path']).read_text())
        self.assertFalse(result['target_build_started']);build.assert_not_called()

    def test_artifact_tampering_is_not_accepted_as_success(self):
        output=self.root/'run'
        def fake_run(command,environment,log,timeout):
            self.assertIn('--worker-mode',command)
            self.assertIn('isolated-chroot',command)
            result=output/'official-output';result.mkdir()
            (result/'p.deb').write_bytes(b'tampered')
            data={'case_id':'synthetic-case','target_arch':'aarch64','status':'succeeded',
                  'build_exit_code':0,'artifact_validation_passed':True,
                  'artifacts':[{'kind':'binary','path':'p.deb','sha256':'0'*64,'size_bytes':8}]}
            (result/'build-result.json').write_text(json.dumps(data))
            (result/'build-diagnostics.json').write_text('{}')
            return {'exit_code':0,'timed_out':False}
        with patch.object(official,'preflight'),patch.object(official,'execution_environment',return_value={}), \
             patch.object(official,'run_logged',side_effect=fake_run):
            with self.assertRaisesRegex(ValueError,'artifact_changed'):official.validate(self.profile,output)
        self.assertFalse((output/'feedback.json').exists())


if __name__=='__main__':unittest.main()
