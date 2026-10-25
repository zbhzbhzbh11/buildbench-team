import importlib.util
from pathlib import Path
import tempfile
import unittest


class FailureSceneTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('tools.evident_eval.failure_scene'),'failure export missing')
        from tools.evident_eval import failure_scene
        self.f=failure_scene
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)

    def test_D19_D20_trace_requires_actual_exec_and_working_directory(self):
        text='10 chroot("/build/root") = 0\n10 chdir("/src") = 0\n10 execve("/usr/bin/ld", ["ld", "one.o", "-o", "lib.so"], ["PATH=/usr/bin", "LANG=C"]) = 0\n10 exit_group(1) = ?\n'
        steps=self.f.parse_trace(text,'/')
        self.assertEqual(len(steps),1)
        self.assertEqual(steps[0]['argv'],['ld','one.o','-o','lib.so'])
        self.assertEqual(steps[0]['cwd'],'/src')
        self.assertEqual(steps[0]['root'],'/build/root')
        self.assertEqual(steps[0]['kind'],'link_failure')
        self.assertEqual(self.f.parse_trace('linker crashed; try ld one.o','/'),[])

    def test_D19_capture_precedes_cleanup_and_preserves_mode_and_input(self):
        root=self.root/'buildroot';(root/'src').mkdir(parents=True)
        (root/'src/one.o').write_bytes(b'object')
        (root/'lib').symlink_to('src',target_is_directory=True)
        step=dict(argv=['ld','one.o'],program='/usr/bin/ld',cwd='/src',root=str(root),kind='link_failure',context_complete=True,root_observed=True)
        r=self.f.export_scene(root,self.root/'out',[step],dict(origin='baseline',candidate_hash='a',case_id='c',build_id='b',environment='e',target='amd64'),10000)
        self.assertTrue((self.root/'out/rootfs/src/one.o').is_file())
        self.assertEqual(r['origin'],'baseline')
        self.assertEqual((root/'src/one.o').read_bytes(),b'object')

    def test_D28_export_quota_is_not_complete(self):
        root=self.root/'root';root.mkdir();(root/'large').write_bytes(b'X'*100)
        result=self.f.export_scene(root,self.root/'out',[dict(root=str(root),cwd='/',argv=['ld'],program='/usr/bin/ld',context_complete=True,root_observed=True)],dict(origin='candidate'),10)
        self.assertEqual(result['status'],'unavailable')
        self.assertEqual(result['reason'],'scene_quota_exceeded')

    def test_descriptor_tracking_requires_proven_null_input(self):
        tail='10 execve("/usr/bin/ld", ["ld"], ["PATH=/usr/bin"]) = 0\n10 exit_group(1) = ?\n'
        safe='10 open("/script", O_RDONLY) = 3\n10 fcntl(3, F_DUPFD, 10) = 10\n10 close(3) = 0\n10 fcntl(10, F_SETFD, FD_CLOEXEC) = 0\n'
        self.assertTrue(self.f.parse_trace(safe+tail,'/','null')[0]['context_complete'])
        for prefix in ('10 open("/input", O_RDONLY) = 3\n10 dup2(3, 0) = 0\n10 close(3) = 0\n',
                       '10 open("/input", O_RDONLY) = 3\n', '10 pipe([3, 4]) = 0\n'):
            self.assertFalse(self.f.parse_trace(prefix+tail,'/','null')[0]['context_complete'])

    def test_trace_sink_never_persists_unknown_environment_values(self):
        import subprocess,sys,json
        secret='synthetic-secret-value-DO-NOT-PERSIST'
        lines=['10 execve("/bin/false", ["false"], ["PATH=/usr/bin", "SECRET_TOKEN='+secret+'"]) = 0\n',
               '11 execve("/bin/false", ["false"], ["PATH=/usr/bin", "SECRET_TOKEN='+secret+'"] <unfinished ...>\n',
               '11 <... execve resumed>) = 0\n']
        path=self.root/'safe.log'
        subprocess.run([sys.executable,str(Path(self.f.__file__).with_name('trace_sink.py')),str(path)],input=''.join(lines),text=True,check=True)
        text=path.read_text()
        self.assertNotIn(secret,text);self.assertIn('SECRET_TOKEN=[not-retained]',text)
        steps=self.f.parse_trace(text+'10 exit_group(1) = ?\n','/')
        self.assertNotIn(secret,json.dumps(steps))

    def test_D27_trace_text_is_bounded_and_truncation_explicit(self):
        import subprocess,sys
        path=self.root/'bounded.log'
        subprocess.run([sys.executable,str(Path(self.f.__file__).with_name('trace_sink.py')),str(path),'4096'],
            input='10 chdir("/work") = 0\n'*1000,text=True,check=True)
        self.assertLessEqual(path.stat().st_size,4096)
        self.assertIn('trace_truncated_text_limit',path.read_text())


if __name__=='__main__':unittest.main()
