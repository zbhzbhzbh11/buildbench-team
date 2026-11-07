from types import SimpleNamespace
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest

from tools.evident_eval.central_production import _probe_account, _Agent_overlap
from tools.evident_eval import central_production as core


class AccountFailure(RuntimeError):
    def __init__(self,retryable):self.retryable=retryable
    def as_dict(self):
        return dict(code='runner_same_account_balance_unavailable',wait_scope='shared_account',
            retryable=self.retryable,operation='balance',diagnostic_ref={'sha256':'a'*64})


class ProductionProbeTests(unittest.TestCase):
    def test_serial_limit_requires_matching_run_and_native_authorization(self):
        run=dict(execution_mode='serial',max_parallel_cases=1)
        proof=dict(execution_mode='serial',max_active_cases=1)
        self.assertEqual(core._execution_limit(run,proof),1)
        for changed in ({},dict(execution_mode='serial',max_active_cases=2)):
            with self.assertRaisesRegex(ValueError,'production_execution_limit'):
                core._execution_limit(run,changed)
        for changed in (dict(max_parallel_cases=1),dict(execution_mode='serial',max_parallel_cases=2)):
            with self.assertRaisesRegex(ValueError,'production_execution_limit'):
                core._execution_limit(changed,proof)
        self.assertEqual(core._execution_limit(dict(max_parallel_cases=2),{}),2)

    def test_retryable_native_wait_is_projected_without_stopping_scheduler(self):
        events=[]
        def failure():raise AccountFailure(True)
        result,pause=_probe_account(SimpleNamespace(probe_account_ready=failure),
            SimpleNamespace(refresh_account_projection=lambda:events.append('native')))
        self.assertIsNone(pause)
        self.assertEqual(result['state'],'waiting')
        self.assertEqual(events,['native'])

    def test_nonretryable_and_unstructured_failures_preserve_specific_pause(self):
        for error in (AccountFailure(False),ValueError('identity_changed')):
            def failure():raise error
            result,pause=_probe_account(SimpleNamespace(probe_account_ready=failure),
                SimpleNamespace(refresh_account_projection=lambda:None))
            self.assertEqual(result['state'],'blocked')
            self.assertIsNotNone(pause)
            self.assertEqual(pause['detail'],str(error))

    def test_fresh_success_is_not_a_model_request_or_new_authorization(self):
        actual=dict(state='ready',account=dict(cash_cny='7'))
        result,pause=_probe_account(SimpleNamespace(probe_account_ready=lambda:actual),
            SimpleNamespace(refresh_account_projection=lambda:self.fail('unexpected projection')))
        self.assertIs(result,actual)
        self.assertIsNone(pause)

    @unittest.skipUnless(os.name=='posix' and Path('/proc').is_dir(),'Linux process facts required')
    def test_overlap_requires_two_real_live_Agent_processes_and_excludes_zombie(self):
        from tools.evident_eval import case_catalog as c, case_batch as b
        from tools.evident_eval.central_coordinator import process_identity
        children={};processes=[]
        with tempfile.TemporaryDirectory() as folder:
            try:
                for slot in (0,1):
                    task=str(slot)*32;request=dict(task_id=task,case_id='inert-'+str(slot))
                    process=subprocess.Popen(['/bin/sleep','20'],start_new_session=True)
                    processes.append(process)
                    directory=Path(folder)/task
                    b.once(directory/'workspace/output/process-start-v2.json',dict(
                        **process_identity(process.pid),task_id=task,request_sha256=c.digest(request)))
                    children[task]=dict(job=dict(task_directory=str(directory)),
                        record=dict(request=request,case_id=request['case_id'],slot=slot))
                coordinator=SimpleNamespace(children=children)
                self.assertEqual(len(_Agent_overlap(coordinator)),2)
                processes[0].terminate()
                # WNOWAIT preserves the exited leader's PID/start ticks: this
                # must no longer count as simultaneous execution.
                os.waitid(os.P_PID,processes[0].pid,os.WEXITED|os.WNOWAIT)
                self.assertEqual(len(_Agent_overlap(coordinator)),1)
            finally:
                for process in processes:
                    if process.poll() is None:process.terminate()
                    process.wait(timeout=5)
