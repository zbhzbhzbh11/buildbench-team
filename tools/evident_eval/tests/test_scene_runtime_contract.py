"""Legacy hook names now use the explicit callable and truthful partial scenes."""
import hashlib,json,pathlib,subprocess,sys,tempfile,types,unittest
from unittest.mock import patch
from tools.evident_eval import failure_scene as legacy
from tools.evident_eval.layered_official import Capture
class RuntimeContract(unittest.TestCase):
    def test_B06_post_build_audit_failure_preserves_result_and_exception(self):
        for raises in (False,True):
            with self.subTest(raises=raises):
                expected=RuntimeError('original failure');result=object()
                def evaluate(*args):
                    if raises:raise expected
                    return result
                cli=types.SimpleNamespace(run_build=lambda:None,_evaluate_workspace=evaluate)
                popen=subprocess.Popen
                capture=legacy.install_official_hooks(cli,{},[])
                with patch.object(capture,'freeze',side_effect=OSError('audit full')):
                    if raises:
                        with self.assertRaises(RuntimeError) as caught:cli._evaluate_workspace(None,None,None)
                        self.assertIs(caught.exception,expected)
                    else:self.assertIs(cli._evaluate_workspace(None,None,None),result)
                self.assertIs(popen,subprocess.Popen)
    def test_B07_implicit_global_subprocess_hook_is_rejected(self):
        with self.assertRaisesRegex(ValueError,'explicit_official_run_build_seam_required'):
            legacy.install_official_hooks(types.SimpleNamespace(_evaluate_workspace=lambda:None),{},[])
    def test_B04_B07_failed_observer_preserves_direct_result(self):
        from tools.evident_eval.tests.test_layered_diagnostics import OfficialLayeredSeam
        OfficialLayeredSeam('test_actual_official_callable_preserves_argv_log_and_target_result_when_observer_fails').debug()
    def test_R09_R10_legacy_snapshot_is_readonly_and_role_is_preserved(self):
        from tools.evident_eval.tests.test_layered_diagnostics import LayeredDiagnostics
        LayeredDiagnostics('test_actual_backend_does_not_offer_legacy_freeze_hash_as_replay').debug()
        LayeredDiagnostics('test_partial_compiler_scene_keeps_role_alias_and_request_identity').debug()
    def test_B03_B07_wrong_entry_and_reentry_never_launch_another_target(self):
        fixture=pathlib.Path(__file__).parent/'fixtures/official_runtime';sys.path.insert(0,str(fixture));self.addCleanup(sys.path.remove,str(fixture))
        from build_case.manifest import BuildSettings
        from build_case.workspace import Workspace
        with tempfile.TemporaryDirectory() as tmp:
            root=pathlib.Path(tmp);(root/'x.spec').write_text('# synthetic');marker=root/'starts'
            script=root/'build';script.write_text('#!/bin/sh\necho start >> '+str(marker)+'\nexit 7\n');script.chmod(0o755)
            identity=dict(build_id='once',case_id='synthetic',candidate_hash='c',environment='e',origin='baseline',build_entry={'path':str(script),'sha256':hashlib.sha256(script.read_bytes()).hexdigest()})
            manifest=types.SimpleNamespace(case_id='synthetic',package_type='rpm',build=BuildSettings(root/'x.spec',root/'conf',(),'amd64',5,1,'chroot'))
            capture=Capture({**identity,'build_entry':{**identity['build_entry'],'sha256':'0'*64}},[])
            self.assertIsNone(capture.run_build(manifest,root,Workspace(root,root/'fs'),root/'bad.log',script).exit_code)
            self.assertFalse(marker.exists())
            capture=Capture(identity,[])
            first=capture.run_build(manifest,root,Workspace(root,root/'fs'),root/'build.log',script)
            self.assertEqual(first.exit_code,7)
            capture.run_build(manifest,root,Workspace(root,root/'fs'),root/'build.log',script)
            self.assertEqual(marker.read_text().splitlines(),['start'])