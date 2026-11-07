"""Interleaved account-epoch fixtures: no provider, Agent or production state."""
from copy import deepcopy
from datetime import timedelta
import json
import os
import unittest

from tools import evidence_release_budget as budget
from tools.tests import test_evidence_parallel_budget as fixtures


@unittest.skipUnless(os.name == 'posix','native short authority transactions')
class ParallelAccountWaitTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.ParallelBudgetTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.now=[self.f.fixture.clock()];self.f.gate.clock=lambda:self.now[0]
        self.a,self.ca=self.f.claim(0,0);self.b,self.cb=self.f.claim(1,1)

    def probe(self,claim,worker):
        with self.f.lease(worker):return self.f.gate.begin_account_probe(parallel_claim=claim)

    def pause(self,claim,worker,probe,*,code='runner_account_network_timeout',retryable=True,seconds=60):
        directory=self.f.gate.root/'account-admission-events';directory.mkdir(mode=0o700,exist_ok=True)
        path=directory/(str(len(list(directory.iterdir())))+'.json')
        value=dict(schema='buildbench-account-admission-diagnostic-v1',code=code,retryable=retryable)
        path.write_bytes(budget.encoded(value));path.chmod(0o600)
        diagnostic=dict(code=code,retryable=retryable,retry_after_seconds=seconds,diagnostic_ref=self.f.ref(path))
        with self.f.lease(worker):
            return self.f.gate.record_account_wait(diagnostic,parallel_claim=claim,probe_id=probe['probe_id'])

    def fresh(self,**update):
        value=dict(source='authenticated_read_only_provider_api',currency='CNY',model=self.f.model,
            account_identity_sha256='e'*64,observed_at=self.now[0].isoformat(),
            pricing_valid_until=(self.now[0]+timedelta(hours=1)).isoformat(),cash_cny='100')
        value.update(update);return value

    def resume(self,probe,claim,worker,**update):
        with self.f.lease(worker):
            return self.f.gate.resume_account(probe['epoch'],self.fresh(**update),
                parallel_claim=claim,probe_id=probe['probe_id'])

    def test_account_gate_interfaces_exist(self):
        for name in ['begin_account_probe','record_account_wait','require_account_ready','resume_account']:
            self.assertTrue(callable(getattr(self.f.gate,name,None)),name)

    def test_failure_pauses_other_worker_reserve_and_late_old_success_cannot_clear(self):
        pa=self.probe(self.ca,self.f.workers[0]);pb=self.probe(self.cb,self.f.workers[1])
        waiting=self.pause(self.ca,self.f.workers[0],pa)
        financial=deepcopy(json.loads(self.f.gate.state_path.read_bytes())['runner_intents'])
        with self.assertRaises(budget.ReleaseBudgetBlocked):self.f.reserve(self.b,self.cb,self.f.workers[1])
        result=self.resume(pb,self.cb,self.f.workers[1])
        self.assertFalse(result['ready']);self.assertEqual(result['account_wait']['epoch'],waiting['epoch'])
        self.assertEqual(result['account_wait']['diagnostic_ref'],waiting['diagnostic_ref'])
        self.assertEqual(json.loads(self.f.gate.state_path.read_bytes())['runner_intents'],financial)

    def test_retry_after_blocks_probe_and_send_until_one_fresh_recovery(self):
        pa=self.probe(self.ca,self.f.workers[0]);self.resume(pa,self.ca,self.f.workers[0])
        intent=self.f.reserve(self.b,self.cb,self.f.workers[1])
        pa=self.probe(self.ca,self.f.workers[0]);waiting=self.pause(self.ca,self.f.workers[0],pa,seconds=1200)
        before=self.f.gate.state_path.read_bytes()
        with self.assertRaises(budget.ReleaseBudgetBlocked):self.probe(self.ca,self.f.workers[0])
        with self.f.lease(self.f.workers[1]):
            with self.assertRaises(budget.ReleaseBudgetBlocked):
                self.f.gate.mark_runner_sending(intent['id'],parallel_claim=self.cb)
        self.assertEqual(before,self.f.gate.state_path.read_bytes())
        self.now[0]+=timedelta(seconds=1200)
        fresh=self.probe(self.ca,self.f.workers[0])
        with self.assertRaises(budget.ReleaseBudgetBlocked):self.probe(self.cb,self.f.workers[1])
        fees=json.loads(self.f.gate.state_path.read_bytes())['runner_intents']
        result=self.resume(fresh,self.ca,self.f.workers[0])
        self.assertTrue(result['ready']);self.assertEqual(result['account_wait']['epoch'],waiting['epoch'])
        self.assertEqual(result['account_wait']['resume_observation']['probe_id'],fresh['probe_id'])
        self.assertEqual(json.loads(self.f.gate.state_path.read_bytes())['runner_intents'],fees)

    def test_permanent_auth_and_insufficient_balance_do_not_auto_probe(self):
        p=self.probe(self.ca,self.f.workers[0])
        self.pause(self.ca,self.f.workers[0],p,code='runner_account_authentication_failed',retryable=False,seconds=0)
        self.now[0]+=timedelta(days=1)
        with self.assertRaises(budget.ReleaseBudgetBlocked):self.probe(self.cb,self.f.workers[1])
        with self.f.lease(self.f.workers[1],observe_only=True):
            state=self.f.gate.snapshot()['parallel_account_wait']
            self.assertEqual(state['status'],'blocked');self.assertFalse(state['retryable'])

    def test_fresh_probe_cash_is_rechecked_under_the_same_lock(self):
        p=self.probe(self.ca,self.f.workers[0])
        result=self.resume(p,self.ca,self.f.workers[0],cash_cny='40')
        self.assertFalse(result['ready'])
        self.assertEqual(result['account_wait']['status'],'blocked')
        self.assertEqual(result['account_wait']['code'],'runner_account_insufficient_balance')
        with self.f.lease(observe_only=True):self.assertEqual(self.f.gate.runner_records(),{})

    def test_later_long_retry_hint_is_not_shortened_by_other_failure(self):
        a=self.probe(self.ca,self.f.workers[0]);b=self.probe(self.cb,self.f.workers[1])
        self.pause(self.ca,self.f.workers[0],a,seconds=1200)
        state=self.pause(self.cb,self.f.workers[1],b,seconds=60)
        self.assertEqual(state['epoch'],2)
        self.now[0]+=timedelta(seconds=1199)
        with self.assertRaises(budget.ReleaseBudgetBlocked):self.probe(self.ca,self.f.workers[0])

    def test_unused_probe_cleanup_does_not_clear_wait_or_advance_epoch(self):
        p=self.probe(self.ca,self.f.workers[0]);wait=self.pause(self.ca,self.f.workers[0],p)
        self.now[0]+=timedelta(seconds=60);p=self.probe(self.ca,self.f.workers[0])
        with self.f.lease(self.f.workers[0]):
            state=self.f.gate.cancel_account_probe(p['probe_id'],parallel_claim=self.ca)
            self.assertEqual(state['epoch'],wait['epoch']);self.assertEqual(state['status'],'waiting')
            self.assertEqual(state['next_probe_after'],wait['next_probe_after'])
            self.assertEqual(self.f.gate.cancel_account_probe(p['probe_id'],parallel_claim=self.ca),state)

    def test_already_sending_can_settle_after_pause_and_parent_death(self):
        intent=self.f.reserve(self.a,self.ca,self.f.workers[0])
        with self.f.lease(self.f.workers[0]):self.f.gate.mark_runner_sending(intent['id'],parallel_claim=self.ca)
        p=self.probe(self.cb,self.f.workers[1]);wait=self.pause(self.cb,self.f.workers[1],p)
        del self.f.live[self.f.scheduler['pid']]
        usage=dict(prompt_tokens=1000,completion_tokens=0,total_tokens=1000,
                   prompt_cache_hit_tokens=0,prompt_cache_miss_tokens=1000)
        with self.f.lease(self.f.workers[0]):self.f.gate.settle_runner(intent['id'],usage=usage,response_sha256='a'*64)
        with self.f.lease(self.f.workers[0],observe_only=True):
            snap=self.f.gate.snapshot();self.assertEqual(snap['runner_spent_cny'],'0.001')
            self.assertEqual(snap['parallel_account_wait']['epoch'],wait['epoch'])
            self.assertEqual(snap['parallel_account_wait']['status'],'waiting')

    def test_central_get_only_probe_is_reachable_without_a_worker_claim(self):
        p=self.probe(self.ca,self.f.workers[0]);wait=self.pause(self.ca,self.f.workers[0],p)
        self.now[0]+=timedelta(seconds=60)
        with self.f.lease():p=self.f.gate.begin_account_probe()
        with self.f.lease():result=self.f.gate.resume_account(p['epoch'],self.fresh(),probe_id=p['probe_id'])
        self.assertTrue(result['ready']);self.assertEqual(result['account_wait']['epoch'],wait['epoch'])
