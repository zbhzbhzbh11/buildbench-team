import tempfile
import unittest
import shutil
import json
from unittest.mock import patch
from pathlib import Path
from tools import formal_case_validation as v

class HostEnvironmentTests(unittest.TestCase):
    def test_inert_marker_preserves_bytes_and_replay_rejects_edits(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); before=root/'before'; after=root/'after'
            (before/'input/vendor').mkdir(parents=True)
            raw=b'gitdir: ../../.git/modules/vendor\r\n'
            (before/'input/vendor/.git').write_bytes(raw)
            (before/'input/a.c').write_text('int a;\n')
            self.assertEqual(v.tree_state(before)['input/vendor/.git']['sha256'],v.digest(raw))
            shutil.copytree(before,after)
            (after/'input/a.c').write_text('int b;\n')
            result=v.clean_replay(before,after,root/'out')
            self.assertEqual((Path(result['replay'])/'input/vendor/.git').read_bytes(),raw)
            (after/'input/vendor/.git').write_bytes(b'gitdir: /outside\n')
            with self.assertRaises(ValueError):v.clean_replay(before,after,root/'other')

    def test_metadata_directory_and_absolute_marker_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); marker=root/'.git'; marker.mkdir()
            with self.assertRaises(ValueError):v.tree_state(root)
            marker.rmdir(); marker.write_bytes(b'gitdir: /outside\n')
            with self.assertRaises(ValueError):v.tree_state(root)

    def test_phase_budgets_and_preflight_are_bound(self):
        case={'platform':{'distribution':'ubuntu','series':'focal','target_arch':'amd64'}}
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            command=v.docker_command(root/'source',root/'out',case,'fixture',preparation_timeout=123)
            script=command[-1]
            self.assertIn('timeout 123 sh',script)
            self.assertIn('timeout 1800 sh',script)
            for token in ('tar -cf','dpkg-deb --version','python3 -c','gcc','GIT_DIR=/nonexistent-buildbench-git','preparation-start','build-end'):
                self.assertIn(token,script)
            with self.assertRaises(ValueError):v.docker_command(root/'source',root/'out',case,'fixture',preparation_timeout=0)

    def test_phase_timing_unknown_remains_null(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            self.assertEqual(v.phase_timings(root),{'preparation_seconds':None,'build_seconds':None,'clock':'linux_proc_uptime_monotonic'})
            (root/'preparation-start').write_text('1.00 99.00\n')
            (root/'preparation-end').write_text('4.25 100.00\n')
            self.assertEqual(v.phase_timings(root)['preparation_seconds'],3.25)
            (root/'preparation-end').write_text('invalid')
            self.assertIsNone(v.phase_timings(root)['preparation_seconds'])

    def test_preparation_failure_is_durable_and_workspace_not_reused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/'run'
            with self.assertRaises(OSError):v.prepare_case(Path(tmp)/'missing.zip',{},root)
            state=json.loads((root/'output/preparation.json').read_text(encoding='utf-8'))
            self.assertEqual(state['status'],'preparation_failed')
            self.assertGreaterEqual(state['elapsed_seconds'],0)
            before=(root/'output/preparation.json').read_bytes()
            with self.assertRaises(ValueError):v.prepare_case(Path(tmp)/'missing.zip',{},root)
            self.assertEqual((root/'output/preparation.json').read_bytes(),before)

    def test_missing_preflight_never_verifies_success(self):
        from tools.tests.test_formal_validation import FormalValidationTests
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); module,source,case,output,commands=FormalValidationTests().validation_fixture(root)
            def command(cmd,**kwargs):
                result=commands(cmd,**kwargs)
                if cmd[:2]==['docker','run']:
                    for name in ('preflight-status','python-version.txt','dpkg-deb-version.txt'):
                        (output/'artifacts'/name).unlink(missing_ok=True)
                return result
            env={'target_arch':'aarch64'}
            env_hash=v.digest((json.dumps(env,ensure_ascii=False,indent=2)+'\n').encode())
            candidate=v.tree_digest({'input/'+p:info for p,info in v.tree_state(source).items()})
            with patch.object(module.subprocess,'run',side_effect=command):
                result=v.validate_target(source,case,output,v.BuildMeter(root/'meter.json'),candidate,env_hash,environment=env)
            self.assertNotEqual(result['status'],'success')
            self.assertEqual(result['verification_status'],'unverified')
