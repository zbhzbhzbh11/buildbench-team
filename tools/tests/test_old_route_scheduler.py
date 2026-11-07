import json,os
from pathlib import Path
import subprocess,sys,tempfile,time,unittest

from tools import old_route_runner as m

class SimpleQueueTests(unittest.TestCase):
    def test_authorized_recovery_directory_preserves_old_attempt_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);old=root/'cases/case-a';old.mkdir(parents=True)
            (old/'worker-process-intent.json').write_text('original-proof')
            (old/'worker-exit.json').write_text('{}')
            recovery=old/'zero-dispatch-recovery'/'approved'
            calls=[]
            def command(cid,directory):
                calls.append((cid,directory));return [sys.executable,'-c','pass']
            result=m.dispatch(['case-a'],root,command,case_directories={'case-a':recovery},poll_seconds=.01)
            self.assertEqual(result['worker_starts'],1);self.assertEqual(calls,[('case-a',recovery)])
            self.assertEqual((old/'worker-process-intent.json').read_text(),'original-proof')
            result=m.dispatch(['case-a'],root,lambda *a:self.fail('recovery replay'),case_directories={'case-a':recovery})
            self.assertEqual(result['worker_starts'],0)
            with self.assertRaisesRegex(ValueError,'directory'):
                m.dispatch(['case-a'],root,command,case_directories={'case-a':root/'cases/case-b'})

    def test_four_actual_workers_overlap_and_fifth_waits_for_collection(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);script=root/'inert.py'
            barrier=root/'starts';barrier.mkdir()
            script.write_text('import json,sys,time\nfrom pathlib import Path\np=Path(sys.argv[1]);barrier=Path(sys.argv[2]);p.write_text(json.dumps({"start":time.monotonic()}));(barrier/p.parent.name).touch();deadline=time.monotonic()+10\nwhile len(list(barrier.iterdir()))<4:\n if time.monotonic()>deadline:raise RuntimeError("four-worker barrier not reached")\n time.sleep(.01)\ntime.sleep(.1);p.write_text(json.dumps({"start":json.loads(p.read_text())["start"],"end":time.monotonic()}))\n')
            cases=['case-'+str(i) for i in range(5)]
            result=m.dispatch(cases,root/'run',lambda cid,case:[sys.executable,str(script),str(case/'interval.json'),str(barrier)],poll_seconds=.02)
            self.assertEqual(result['worker_starts'],5)
            rows=[json.loads((root/'run/cases'/x/'interval.json').read_text()) for x in cases]
            self.assertLess(max(x['start'] for x in rows[:4]),min(x['end'] for x in rows[:4]))
            self.assertGreaterEqual(rows[4]['start'],min(x['end'] for x in rows[:4]))
            self.assertEqual(result['max_observed_workers'],4)
            again=m.dispatch(cases,root/'run',lambda *args:self.fail('restarted existing worker'),poll_seconds=.01)
            self.assertEqual(again['worker_starts'],0)

    def test_stop_drains_own_worker_and_preserves_unstarted_case(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);calls=[]
            def command(cid,case):calls.append(cid);return [sys.executable,'-c','import time;time.sleep(.15)']
            result=m.dispatch(['case-a','case-b'],root,command,max_workers=1,poll_seconds=.01,stop_requested=lambda:bool(calls))
            self.assertEqual(calls,['case-a']);self.assertEqual(result['worker_exits'],1)
            self.assertEqual(result['unclaimed'],['case-b'])
            self.assertFalse((root/'cases/case-b/worker-process-intent.json').exists())

    def test_unknown_spawn_window_and_duplicate_cases_never_relaunch(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);case=root/'cases/case-a';case.mkdir(parents=True)
            (case/'worker-process-intent.json').write_text('{}')
            result=m.dispatch(['case-a'],root,lambda *args:self.fail('unknown replay'))
            self.assertEqual(result['worker_starts'],0)
            self.assertEqual(result['preserved_unknown'],['case-a'])
            with self.assertRaisesRegex(ValueError,'unique'):
                m.dispatch(['case-b','case-b'],root,lambda *args:self.fail('duplicate'))

    def test_new_case_gate_refusal_drains_existing_worker(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            def command(cid,case):
                if cid=='case-b':raise ValueError('tariff cutoff')
                return [sys.executable,'-c','import time;time.sleep(.15)']
            result=m.dispatch(['case-a','case-b'],root,command,max_workers=2,poll_seconds=.01)
            self.assertEqual(result['worker_starts'],1);self.assertEqual(result['worker_exits'],1)
            self.assertTrue(result['stop_new_claims']);self.assertEqual(result['unclaimed'],['case-b'])

    def test_collection_stop_is_checked_before_same_loop_refill(self):
        with tempfile.TemporaryDirectory() as folder:
            stopped=[False];calls=[]
            def command(cid,case):calls.append(cid);return [sys.executable,'-c','pass']
            def collected(cid,record):stopped[0]=True
            result=m.dispatch(['case-a','case-b'],Path(folder),command,max_workers=1,poll_seconds=.01,
                stop_requested=lambda:stopped[0],on_exit=collected)
            self.assertEqual(calls,['case-a']);self.assertEqual(result['unclaimed'],['case-b'])

    def test_stop_is_checked_between_initial_worker_starts(self):
        with tempfile.TemporaryDirectory() as folder:
            calls=[]
            def command(cid,case):calls.append(cid);return [sys.executable,'-c','pass']
            result=m.dispatch(['case-a','case-b'],Path(folder),command,max_workers=4,poll_seconds=.01,
                stop_requested=lambda:bool(calls))
            self.assertEqual(calls,['case-a']);self.assertEqual(result['unclaimed'],['case-b'])

if __name__=='__main__':unittest.main()
