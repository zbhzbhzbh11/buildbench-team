import json
import os
import pathlib
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from unittest.mock import patch

from tools.evident_eval.timed_budget import Budget, WorkExpired, RequestExpired
from tools.evident_eval.timed import supervise


class BudgetTests(unittest.TestCase):
    def test_fake_clock_cannot_reset_work_budget(self):
        now=[100.0];budget=Budget(100,1200,120,clock=lambda:now[0])
        self.assertEqual(budget.remaining(180),180)
        now[0]=1170;self.assertEqual(budget.remaining(180),10)
        now[0]=1180
        with self.assertRaises(WorkExpired):budget.remaining()
        self.assertFalse(issubclass(WorkExpired,Exception))

    @unittest.skipUnless(hasattr(signal,'setitimer'),'actual Linux wall clock')
    def test_complete_slow_response_and_retry_wait_are_bounded(self):
        budget=Budget(time.monotonic(),.30,.10)
        started=time.monotonic()
        with self.assertRaises(RequestExpired):
            with budget.guard(.04):time.sleep(.5)
        with self.assertRaises(WorkExpired):budget.sleep(.5)
        self.assertLess(time.monotonic()-started,.5)

    def test_expired_work_never_starts_tool(self):
        budget=Budget(0,20,2,clock=lambda:18)
        calls=[]
        with self.assertRaises(WorkExpired):budget.call(lambda:calls.append('started'))
        self.assertEqual(calls,[])

    def test_trickling_http_body_does_not_evade_complete_request_wall_limit(self):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_GET(self):
                self.send_response(200);self.end_headers()
                try:
                    for _ in range(100):self.wfile.write(b'x');self.wfile.flush();time.sleep(.01)
                except OSError:pass
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        started=time.monotonic();budget=Budget(started,2,.5)
        try:
            with self.assertRaises(RequestExpired):
                with budget.guard(.10):
                    with urllib.request.urlopen('http://127.0.0.1:'+str(server.server_port),timeout=.05) as response:response.read()
            self.assertLess(time.monotonic()-started,.4)
        finally:server.shutdown();server.server_close();thread.join()


@unittest.skipUnless(sys.platform=='linux','Linux process groups required')
class SupervisionTests(unittest.TestCase):
    def test_work_deadline_cancels_sleeping_descendant_and_saves_candidate(self):
        with tempfile.TemporaryDirectory() as directory:
            root=pathlib.Path(directory);script=root/'child.py'
            script.write_text('''import pathlib,sys,time,subprocess,json,os
from tools.evident_eval.timed_budget import Budget,WorkExpired
root=pathlib.Path(sys.argv[1]); started=float(sys.argv[2]);b=Budget(started,.6,.25)
(root/'candidate').write_text('whole file\\n')
child=None
try:
 with b.guard():
  child=subprocess.Popen([sys.executable,'-c','import time;time.sleep(20)'])
  (root/'pid').write_text(str(child.pid));child.wait()
except WorkExpired:
 (root/'saved').write_text('work_timeout')
''')
            env={**os.environ,'PYTHONPATH':str(pathlib.Path(__file__).resolve().parents[3])}
            result=supervise([sys.executable,str(script),str(root),'{started}'],root,total=.6,reserve=.25,cleanup=lambda:[],env=env)
            self.assertEqual((root/'candidate').read_text(),'whole file\n')
            self.assertTrue((root/'saved').exists())
            pid=int((root/'pid').read_text())
            self.assertFalse(pathlib.Path('/proc/'+str(pid)).exists())
            self.assertLess(result['agent_wall_seconds'],1.0)

    def test_total_watchdog_kills_an_agent_ignoring_work_signal(self):
        with tempfile.TemporaryDirectory() as directory:
            root=pathlib.Path(directory)
            result=supervise([sys.executable,'-c','import signal,time;signal.signal(signal.SIGUSR1,signal.SIG_IGN);time.sleep(20)'],root,total=.30,reserve=.10,cleanup=lambda:[])
            self.assertTrue(result['watchdog_timeout'])
            self.assertLess(result['agent_wall_seconds'],.8)

    def test_normal_exit_does_not_wait_for_deadline(self):
        with tempfile.TemporaryDirectory() as directory:
            result=supervise([sys.executable,'-c','print("complete")'],pathlib.Path(directory),total=3,reserve=1,cleanup=lambda:[])
            self.assertFalse(result['watchdog_timeout'])
            self.assertLess(result['agent_wall_seconds'],1)

    def test_cleanup_failure_cannot_leave_live_agent(self):
        with tempfile.TemporaryDirectory() as directory:
            root=pathlib.Path(directory)
            def broken():raise RuntimeError('synthetic cleanup failure')
            with self.assertRaisesRegex(RuntimeError,'synthetic cleanup'):
                supervise([sys.executable,'-c','import os,time,pathlib,sys;pathlib.Path(sys.argv[1]+"/agent-pid").write_text(str(os.getpid()));time.sleep(10)',str(root)],root,total=3,reserve=2.5,cleanup=broken)
            pid=int((root/'agent-pid').read_text())
            self.assertFalse(pathlib.Path('/proc/'+str(pid)).exists())
