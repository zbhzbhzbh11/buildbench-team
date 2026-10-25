"""Real synthetic Linux processes; no models or case builds."""
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from tools.evident_eval.diagnostic_runner import run_bounded


@unittest.skipUnless(os.name=='posix','requires intended Linux execution environment')
class ExecutorIntegration(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.limits=dict(output=self.root/'logs',quota_root=self.root,text_limit=4096,scene_limit=2*1024**2,seconds=.3)

    def test_D23_timeout_kills_child_and_bounds_pipe_collection(self):
        code="import subprocess,sys,time; p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(30)']);open('child.pid','w').write(str(p.pid));time.sleep(30)"
        started=time.monotonic()
        r=run_bounded([sys.executable,'-c',code],self.root,self.limits)
        self.assertEqual(r['status'],'timed_out');self.assertLess(time.monotonic()-started,3)
        pid=int((self.root/'child.pid').read_text())
        stat=Path('/proc')/str(pid)/'stat'
        self.assertTrue(not stat.exists() or stat.read_text().split()[2]=='Z')

    def test_D23_cancel(self):
        r=run_bounded([sys.executable,'-c','import time;time.sleep(30)'],self.root,self.limits,cancel=lambda:True)
        self.assertEqual(r['status'],'cancelled')

    def test_D27_large_binary_not_subject_to_text_limit(self):
        blob=self.root/'binary';blob.write_bytes(b'B'*20000)
        code="import sys;sys.stdout.write('a'*200000);sys.stderr.write('b'*200000)"
        r=run_bounded([sys.executable,'-c',code],self.root,dict(self.limits,seconds=3))
        self.assertTrue(r['truncated']);self.assertEqual((self.root/'logs/process.log').stat().st_size,4096)
        self.assertEqual(blob.stat().st_size,20000)

    def test_D28_growing_scene_stops(self):
        code="import time; f=open('growth','wb');\nwhile True: f.write(b'a'*65536);f.flush();time.sleep(.001)"
        r=run_bounded([sys.executable,'-c',code],self.root,dict(self.limits,seconds=3,scene_limit=100000))
        self.assertEqual(r['status'],'execution_failed')


if __name__=='__main__':unittest.main()
