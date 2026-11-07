"""STOP drains existing requests under real ownership; never grants dispatch."""
import json
import os
from pathlib import Path
import unittest

from tools import evidence_release_budget as budget
from tools.tests import test_evidence_parallel_budget as fixtures


@unittest.skipUnless(os.name=='posix','temporary native authorities')
class StopDrainTests(unittest.TestCase):
    def setUp(self):
        self.p=fixtures.ParallelBudgetTests();self.p.setUp();self.addCleanup(self.p.doCleanups)
        self.gate=self.p.gate;self.request,self.claim=self.p.claim(0,0)
        self.intent=self.p.reserve(self.request,self.claim,self.p.workers[0])
        self.stop=self.gate.root/'STOP'

    def sent_stop(self):
        with self.p.lease(self.p.workers[0]):
            self.gate.mark_runner_sending(self.intent['id'],parallel_claim=self.claim)
        self.stop.write_bytes(b'operator STOP must remain')

    def terminal(self):
        claim=json.loads(Path(self.claim['path']).read_bytes())
        stage=self.gate.root/'runner-stages'/self.request['task_id'];stage.mkdir(parents=True)
        closed=dict(schema='evidence-release-runner-stage-v1',round=1,successor_grant_sha256='b'*64,
                    **{k:claim[k] for k in ('case_id','task_id','request_sha256')})
        for name in ('stage.json','closed.json'):(stage/name).write_bytes(budget.encoded(closed))
        terminal=self.p.write('terminal.json',dict(schema='buildbench-central-worker-result-v1',claim_ref=self.claim,
            **{k:claim[k] for k in ('case_id','task_id','request_sha256')},result={'state':'completed'}))
        return claim['claim_id'],terminal

    def settle(self):
        self.gate.settle_runner(self.intent['id'],usage=dict(prompt_tokens=10,completion_tokens=0,total_tokens=10,
            prompt_cache_hit_tokens=0,prompt_cache_miss_tokens=10),response_sha256='a'*64)

    def test_STOP_existing_worker_settles_then_actual_scheduler_closes(self):
        self.sent_stop()
        with self.assertRaisesRegex(budget.ReleaseBudgetBlocked,'STOP'):
            with self.p.lease(self.p.workers[0]):pass
        with self.p.lease(self.p.workers[0],drain_only=True):self.settle()
        claim_id,terminal=self.terminal()
        before=self.gate.state_path.read_bytes()
        with self.p.lease(self.p.workers[0],drain_only=True):
            with self.assertRaises(budget.ReleaseBudgetBlocked):self.gate.close_runner_stage(claim_id,terminal)
        self.assertEqual(self.gate.state_path.read_bytes(),before)
        with self.p.lease(drain_only=True):
            self.assertEqual(self.gate.close_runner_stage(claim_id,terminal)['status'],'closed')
            self.assertFalse(self.gate.snapshot()['parallel_dispatch_allowed'])
            self.assertEqual(self.gate.runner_records()[self.intent['id']]['status'],'settled')
        self.assertEqual(self.stop.read_bytes(),b'operator STOP must remain')

    def test_STOP_unknown_retains_hold_and_cannot_close_or_borrow_worker_identity(self):
        self.sent_stop();before=self.gate.state_path.read_bytes()
        for actor in (self.p.scheduler,self.p.workers[1]):
            with self.p.lease(actor,drain_only=True):
                with self.assertRaises(budget.ReleaseBudgetBlocked):self.settle()
        self.assertEqual(self.gate.state_path.read_bytes(),before)
        with self.p.lease(self.p.workers[0],drain_only=True):self.gate.mark_runner_unknown(self.intent['id'])
        claim_id,terminal=self.terminal()
        with self.p.lease(drain_only=True):
            with self.assertRaisesRegex(budget.ReleaseBudgetBlocked,'unresolved'):
                self.gate.close_runner_stage(claim_id,terminal)
            self.assertEqual(self.gate.snapshot()['runner_reserved_cny'],'2.225152')
        self.assertTrue(self.stop.exists())

    def test_drain_cancels_existing_reservation_but_rejects_new_dispatch_and_admin_updates(self):
        self.stop.write_bytes(b'operator STOP must remain');before=self.gate.state_path.read_bytes()
        another=self.p.request(1);intent=self.p.intent(another)
        with self.p.lease(drain_only=True):
            denied=[lambda:self.gate.reserve_runner(intent['id'],account_balance_cny='100',max_seconds=600),
                    lambda:self.gate.mark_runner_sending(self.intent['id'],parallel_claim=self.claim),
                    lambda:self.gate.claim_runner_stage(1,another,self.p.workers[1],scheduler_id=self.p.scheduler['scheduler_id']),
                    lambda:self.gate.bind_parallel_claims(self.p.policy,self.p.scheduler),
                    lambda:self.gate.begin_account_probe(),
                    lambda:self.gate.amend_combined_cap(None,expected_authorization_sha256='a'*64,expected_state_sha256='b'*64),
                    lambda:self.gate.isolate_runner_unknown(None,expected_authorization_sha256='a'*64,expected_state_sha256='b'*64)]
            for call in denied:
                with self.assertRaisesRegex(budget.ReleaseBudgetBlocked,'drain'):call()
        self.assertEqual(self.gate.state_path.read_bytes(),before)
        with self.p.lease(self.p.workers[0],drain_only=True):self.gate.cancel_runner(self.intent['id'])
        with self.p.lease(observe_only=True):self.assertEqual(self.gate.runner_records()[self.intent['id']]['status'],'canceled')
        self.assertTrue(self.stop.exists())

    def test_drain_is_runner_only_and_mutually_exclusive_and_worker_can_finish_after_parent_death(self):
        for kwargs in (dict(observe_only=True),dict(reconcile_only=True)):
            with self.assertRaises(budget.ReleaseBudgetBlocked):
                with self.p.lease(drain_only=True,**kwargs):pass
        with self.assertRaises(budget.ReleaseBudgetBlocked):
            with self.gate.lease(budget.RELEASE_OWNER,drain_only=True):pass
        self.sent_stop();del self.p.live[self.p.scheduler['pid']]
        with self.p.lease(self.p.workers[0],drain_only=True):self.settle()
        with self.p.lease(self.p.workers[0],observe_only=True):
            self.assertEqual(self.gate.runner_records()[self.intent['id']]['status'],'settled')
        self.assertTrue(self.stop.exists())


if __name__=='__main__':unittest.main()
