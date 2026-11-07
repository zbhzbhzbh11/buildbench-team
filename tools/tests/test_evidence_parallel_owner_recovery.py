"""Owner recovery proofs on the original temporary native authority, no real Case work."""
from contextlib import contextmanager
from copy import deepcopy
from datetime import timedelta
import json
import multiprocessing
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from tools import evidence_release_budget as budget
from tools.tests import test_evidence_parallel_budget as fixtures


@unittest.skipUnless(os.name=='posix','native owner recovery')
class ParallelOwnerRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.ParallelBudgetTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.a,self.ca=self.f.claim(0,0);self.b,self.cb=self.f.claim(1,1)
        self.new=dict(pid=303,proc_start_ticks=40,boot_id='fixture-boot')
        self.f.live[303]=dict(self.new)
        self.new['scheduler_id']=budget.sha(budget.encoded(dict(authorization_sha256=self.f.policy['sha256'],**self.new)))
        def finished(identity):
            return self.f.live.get(identity['pid'])!={k:identity[k] for k in ('pid','proc_start_ticks','boot_id')}
        guard=patch.object(budget,'_process_finished',finished);guard.start();self.addCleanup(guard.stop)
        self.terminal={}
        for request,reference in [(self.a,self.ca),(self.b,self.cb)]:
            claim=json.loads(Path(reference['path']).read_bytes())
            stage=self.f.gate.root/'runner-stages'/request['task_id'];stage.mkdir(parents=True)
            closed=dict(schema='evidence-release-runner-stage-v1',round=1,successor_grant_sha256='b'*64,
                **{k:claim[k] for k in ('case_id','task_id','request_sha256')})
            for name in ('stage.json','closed.json'):(stage/name).write_bytes(budget.encoded(closed))
            self.terminal[claim['claim_id']]=self.f.write('terminal-'+claim['claim_id']+'.json',dict(
                schema='buildbench-central-worker-result-v1',claim_ref=reference,
                **{k:claim[k] for k in ('case_id','task_id','request_sha256')},result={'state':'completed'}))

    @contextmanager
    def owner_lock(self):
        import fcntl
        path=self.f.fixture.root/'global.lock'
        with path.open('a+b') as stream:
            fcntl.flock(stream.fileno(),fcntl.LOCK_EX)
            yield

    def proof(self,responses=None,**updates):
        state=json.loads(self.f.gate.state_path.read_bytes());policy=json.loads(Path(self.f.policy['path']).read_bytes())
        value=dict(schema='buildbench-runner-parallel-owner-recovery-v1',authorization=self.f.policy,
            prior_registration_sha256=budget.sha(budget.encoded(state['parallel_admission'])),
            old_scheduler=self.f.scheduler,new_scheduler=self.new,
            **{k:policy[k] for k in ('native_writer','scheduler_module','code_review')},
            global_lock=str(self.f.fixture.root/'global.lock'),terminal_evidence=self.terminal,
            response_receipts=responses or {},issued_at=self.f.fixture.clock().isoformat())
        value.update(updates)
        return self.f.write('recovery-'+str(len(list(self.f.fixture.root.glob('recovery-*'))))+'.json',value)

    def recover(self,proof):
        with self.f.lease(self.new):return self.f.gate.reconcile_parallel_owner(proof,self.new)

    def finish_old_processes(self):
        for process in [self.f.scheduler,*self.f.workers]:self.f.live.pop(process['pid'],None)

    def test_new_owner_observes_without_binding_and_live_workers_prevent_takeover(self):
        self.f.live.pop(self.f.scheduler['pid'])
        other=self.f.fixture.gate(self.f.gate.authorization_path)
        before=self.f.gate.state_path.read_bytes()
        with self.f.lease(self.new,gate=other,observe_only=True):
            observed=other.observe_parallel_registration(self.f.policy)
            self.assertEqual(observed['parallel_scheduler'],self.f.scheduler)
        with self.owner_lock():result=self.recover(self.proof())
        self.assertEqual(result['state'],'observe_only')
        self.assertEqual(before,self.f.gate.state_path.read_bytes())

    def test_verified_finished_claims_transfer_once_and_preserve_history(self):
        self.finish_old_processes();before=json.loads(self.f.gate.state_path.read_bytes())
        proof=self.proof()
        with self.assertRaises(budget.ReleaseBudgetBlocked):self.recover(proof)
        with self.owner_lock():result=self.recover(proof)
        snap=result['snapshot'];self.assertEqual(result['state'],'recovered')
        self.assertEqual(snap['parallel_scheduler'],self.new);self.assertEqual(snap['parallel_owner_epoch'],1)
        self.assertTrue(all(r['status']=='closed' for r in snap['parallel_claims'].values()))
        self.assertEqual(snap['parallel_scheduler_history'][0]['scheduler'],self.f.scheduler)
        self.assertEqual(json.loads(self.f.gate.state_path.read_bytes())['runner_intents'],before['runner_intents'])
        worker=dict(pid=304,proc_start_ticks=50,boot_id='fixture-boot');self.f.live[304]=worker
        with self.f.lease(self.new):
            self.f.gate.bind_parallel_claims(self.f.policy,self.new)
            self.assertTrue(self.f.gate.claim_runner_stage(0,self.f.request(2),worker,scheduler_id=self.new['scheduler_id']))
        with self.owner_lock():
            with self.assertRaises(budget.ReleaseBudgetBlocked):self.recover(proof)

    def test_unknown_without_response_proof_never_changes_owner_or_reserve(self):
        intent=self.f.reserve(self.a,self.ca,self.f.workers[0])
        with self.f.lease(self.f.workers[0]):
            self.f.gate.mark_runner_sending(intent['id'],parallel_claim=self.ca)
            self.f.gate.mark_runner_unknown(intent['id'])
        self.finish_old_processes();before=self.f.gate.state_path.read_bytes()
        with self.owner_lock():result=self.recover(self.proof())
        self.assertEqual(result['state'],'observe_only')
        self.assertEqual(before,self.f.gate.state_path.read_bytes())

    def test_durable_exact_response_can_settle_dead_worker_before_atomic_owner_transfer(self):
        intent=self.f.reserve(self.a,self.ca,self.f.workers[0])
        with self.f.lease(self.f.workers[0]):
            self.f.gate.mark_runner_sending(intent['id'],parallel_claim=self.ca)
            self.f.gate.mark_runner_unknown(intent['id'])
        row=json.loads(self.f.gate.state_path.read_bytes())['runner_intents'][intent['id']]
        path=self.f.gate.root/'runner-stages'/self.a['task_id']/intent['id']/'response-receipt.json'
        path.parent.mkdir(mode=0o700)
        value=dict(schema='evidence-release-runner-response-v1',intent_id=intent['id'],sent_at=row['sent_at'],
            completed_at=self.f.fixture.clock().isoformat(),payload_sha256=intent['payload_sha256'],response_sha256='a'*64,
            usage=dict(prompt_tokens=1000,completion_tokens=0,total_tokens=1000,prompt_cache_hit_tokens=0,prompt_cache_miss_tokens=1000))
        path.write_bytes(budget.encoded(value));path.chmod(0o600)
        self.finish_old_processes()
        with self.owner_lock():result=self.recover(self.proof({intent['id']:self.f.ref(path)}))
        self.assertEqual(result['state'],'recovered');self.assertEqual(result['snapshot']['runner_spent_cny'],'0.001')
        self.assertEqual(result['snapshot']['runner_reserved_cny'],'0')

    def test_takeover_preserves_account_epoch_and_new_owner_can_do_get_only_resume(self):
        now=[self.f.fixture.clock()];self.f.gate.clock=lambda:now[0]
        with self.f.lease(self.f.workers[0]):
            p=self.f.gate.begin_account_probe(parallel_claim=self.ca)
            wait=self.f.gate.record_account_wait(dict(code='runner_account_network_timeout',retryable=True,
                retry_after_seconds=60),parallel_claim=self.ca,probe_id=p['probe_id'])
        now[0]+=timedelta(seconds=60)
        with self.f.lease(self.f.workers[0]):self.f.gate.begin_account_probe(parallel_claim=self.ca)
        self.finish_old_processes()
        with self.owner_lock():result=self.recover(self.proof())
        current=result['snapshot']['parallel_account_wait']
        self.assertEqual(result['state'],'recovered');self.assertEqual(current['epoch'],wait['epoch'])
        self.assertEqual(current['status'],'waiting');self.assertEqual(current['probes'],{})
        self.assertTrue(current['retired_probes']);self.assertEqual(current['diagnostic_ref'],wait['diagnostic_ref'])
        with self.f.lease(self.new):p=self.f.gate.begin_account_probe()
        fresh=dict(source='authenticated_read_only_provider_api',currency='CNY',model=self.f.model,
            account_identity_sha256='e'*64,observed_at=now[0].isoformat(),
            pricing_valid_until=(now[0]+timedelta(hours=1)).isoformat(),cash_cny='100')
        with self.f.lease(self.new):resumed=self.f.gate.resume_account(p['epoch'],fresh,probe_id=p['probe_id'])
        self.assertTrue(resumed['ready']);self.assertEqual(resumed['account_wait']['epoch'],wait['epoch'])


@unittest.skipUnless(os.name=='posix','native process evidence')
class ProcessEvidenceTests(unittest.TestCase):
    def test_real_process_end_is_distinct_from_an_unreadable_live_identity(self):
        context=multiprocessing.get_context('fork');parent,child=context.Pipe()
        def idle(pipe):pipe.send('ready');pipe.recv()
        process=context.Process(target=idle,args=(child,));process.start()
        try:
            self.assertTrue(parent.poll(5));self.assertEqual(parent.recv(),'ready')
            identity=budget.process_identity(process.pid)
            self.assertFalse(budget._process_finished(identity))
            with patch.object(budget,'process_identity',side_effect=budget.ReleaseBudgetBlocked('unreadable')):
                self.assertFalse(budget._process_finished(identity))
            parent.send('done');process.join(5);self.assertFalse(process.is_alive())
            self.assertTrue(budget._process_finished(identity))
        finally:
            if process.is_alive():process.terminate();process.join(2)
            parent.close();child.close()
