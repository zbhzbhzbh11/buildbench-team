"""Trusted pre-target worker isolation, with deterministic threaded spawn."""
import inspect
import os
import select
from pathlib import Path
import tempfile
import threading
import time
import unittest

from tools.evident_eval.trace_capture import TraceSession
from tools.evident_eval.tests.test_failure_index import command,crash_parser,stuck_parser,StuckSink,ExitSink


class TraceWorkerPolicyTests(unittest.TestCase):
    def session(self,**kwargs):
        self.assertIn('worker_policy',inspect.signature(TraceSession).parameters,'explicit trusted worker policy absent')
        session=TraceSession('policy',worker_policy='trusted_pre_target',**kwargs)
        self.addCleanup(session.close)
        return session

    def test_single_thread_uses_local_fork_and_closes_parent_canary_fds(self):
        read,write=os.pipe()
        self.addCleanup(os.close,read)
        session=self.session(detail_sink=StuckSink())
        session.prepare()
        self.assertEqual(session.snapshot()['capture']['worker_method'],'fork')
        os.close(write)
        os.set_blocking(read,False)
        self.assertTrue(select.select([read],[],[],1)[0],'worker kept parent canary writer alive')
        self.assertEqual(os.read(read,1),b'','worker kept parent canary writer alive')
        session.consume_chunks([command(),b'10 +++ exited with 7 +++\n'])
        self.assertEqual(session.snapshot()['failures'][0]['exit_code'],7)

    def test_at_fork_callbacks_run_and_threaded_call_selects_spawn_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            marker=str(Path(tmp)/'fork')
            active=[True]
            def child():
                if active[0]:Path(marker).write_text('forked')
            os.register_at_fork(after_in_child=child)
            session=self.session();session.prepare()
            self.assertTrue(Path(marker).exists())
            active[0]=False;session.close()
        stop=threading.Event();thread=threading.Thread(target=stop.wait);thread.start()
        try:
            session=self.session();session.prepare()
            self.assertEqual(session.snapshot()['capture']['worker_method'],'spawn')
            stop.set();thread.join()
            session.consume_chunks([command(),b'10 +++ exited with 7 +++\n'])
            self.assertEqual(session.snapshot()['capture']['worker_method'],'spawn')
            self.assertEqual(session.snapshot()['failures'][0]['exit_code'],7)
        finally:stop.set();thread.join()

    def test_crashed_hanging_parser_and_sink_have_bounded_cancellation(self):
        for parser in (crash_parser,stuck_parser):
            for sink in (StuckSink(),ExitSink()):
                with self.subTest(parser=parser.__name__,sink=type(sink).__name__):
                    session=self.session(parser=parser,parser_timeout=.1,detail_sink=sink)
                    started=time.monotonic()
                    session.consume_chunks([command(),b'10 +++ exited with 7 +++\n'])
                    session.close()
                    self.assertLess(time.monotonic()-started,2)
                    result=session.snapshot()['capture']
                    self.assertIn(result['parser_status'],('failed','timeout'))
                    self.assertEqual(result['gap_records'],2)
                    self.assertFalse(session.parser_process.is_alive())
                    self.assertFalse(session.detail_process.is_alive())

    def test_default_remains_spawn_and_unknown_policy_rejected(self):
        session=self.session()
        with self.assertRaises(ValueError):TraceSession('bad',worker_policy='ambient')
        plain=TraceSession('default');self.addCleanup(plain.close);plain.prepare()
        self.assertEqual(plain.snapshot()['capture']['worker_method'],'spawn')
