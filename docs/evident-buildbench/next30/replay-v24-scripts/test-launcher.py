import concurrent.futures,os,pathlib,runpy,sys,unittest
from unittest.mock import patch
SCRIPT=pathlib.Path(os.environ.get('EVIDENT_REPLAY_LAUNCHER','/mnt/d/竞赛/build-bench/tmp/replay-v24-immutable-launch.py'))

class Pool:
    fail=True
    submissions=[]
    def __init__(self,**kwargs): type(self).submissions=[]
    def __enter__(self):return self
    def __exit__(self,*args):return False
    def submit(self,fn,item,revision):
        type(self).submissions.append(item['id'])
        future=concurrent.futures.Future()
        if self.fail:future.set_exception(RuntimeError('synthetic_worker_failure_no_build_executed'))
        else:future.set_result({'status':'synthetic_success'})
        return future

class ReplayLauncher(unittest.TestCase):
    def execute(self, fail):
        Pool.fail=fail
        with patch.object(sys,'argv',[str(SCRIPT),'obs-v2','sedlex']),patch('concurrent.futures.ThreadPoolExecutor',Pool):
            runpy.run_path(str(SCRIPT),run_name='__main__')

    def test_worker_exception_is_not_silently_accepted(self):
        with self.assertRaisesRegex(RuntimeError,'synthetic_worker_failure'):self.execute(True)

    def test_other_independent_jobs_are_queued_before_failure_propagates(self):
        with self.assertRaisesRegex(RuntimeError,'synthetic_worker_failure'):self.execute(True)
        self.assertEqual(len(Pool.submissions),2)

    def test_successful_workers_complete(self):
        self.execute(False);self.assertEqual(len(Pool.submissions),2)

if __name__=='__main__':unittest.main()
