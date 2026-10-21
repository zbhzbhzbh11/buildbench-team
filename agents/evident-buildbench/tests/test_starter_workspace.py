"""Published rc.4 task.json layout, independent from development case.json."""
import json
import pathlib
import tempfile
import unittest
from src.case_adapter import CaseContext
from src.controller import AutoRepairClient


class StarterWorkspace(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=pathlib.Path(self.tmp.name)
        for name in ['input','work/repo/input','work/repo/config','output']:(self.root/name).mkdir(parents=True)
        (self.root/'input/task.json').write_text(json.dumps({'schema_version':'0.1','case_id':'synthetic-example','worktree':'/workspace/work/repo','initial_build_log':'/workspace/input/initial-build.log'}))
        (self.root/'input/initial-build.log').write_text('error: synthetic recipe failure\n')
        self.manifest={'schema_version':'1.0','case_id':'synthetic-asset','package_type':'rpm','build':{'architecture':'x86_64','recipe':'input/fixture.spec'},'patch_policy':{'allowed_paths':['input/**'],'forbidden_paths':['manifest.json','config/**','dependencies/**']}}
        (self.root/'work/repo/manifest.json').write_text(json.dumps(self.manifest));(self.root/'work/repo/input/fixture.spec').write_text('synthetic before\n');(self.root/'work/repo/config/buildconfig').write_text('frozen\n')

    def test_actual_starter_task_layout_uses_declared_target_without_inventing_source_arch(self):
        ctx=CaseContext.load(self.root)
        self.assertEqual(ctx.case_id,'synthetic-example');self.assertEqual(ctx.target_arch,'x86_64');self.assertEqual(ctx.source_arch,'unspecified')
        self.assertEqual(ctx.raw['workspace_layout'],'starter_kit_task');self.assertEqual(ctx.raw['package_type'],'rpm')

    def test_sdk_policy_allows_recipe_edit_and_rejects_config_or_manifest_changes(self):
        ctx=CaseContext.load(self.root);client=AutoRepairClient(ctx,None)
        for name in ['config/buildconfig','manifest.json']:
            raw=client.files.read(name)
            result=client.dispatch('modify_file_tool',json.dumps({'file_path':name,'expected_hash':raw['sha256'],'new_content':'forbidden\n'}))
            self.assertFalse(result['success']);self.assertEqual(client.files.read(name)['sha256'],raw['sha256'])
        raw=client.files.read('input/fixture.spec')
        result=client.dispatch('modify_file_tool',json.dumps({'file_path':'input/fixture.spec','expected_hash':raw['sha256'],'new_content':'synthetic after\n'}))
        self.assertTrue(result['success'])

    def test_missing_or_symlinked_manifest_and_unsupported_target_remain_rejected(self):
        manifest=self.root/'work/repo/manifest.json';manifest.unlink()
        with self.assertRaises(ValueError):CaseContext.load(self.root)
        manifest.symlink_to(self.root/'input/task.json')
        with self.assertRaises(ValueError):CaseContext.load(self.root)
        manifest.unlink();self.manifest['build']['architecture']='riscv32';manifest.write_text(json.dumps(self.manifest))
        with self.assertRaisesRegex(ValueError,'unsupported_architecture'):CaseContext.load(self.root)

