"""Two-slot native authority fixtures; no model, network or production state."""
from copy import deepcopy
from contextlib import contextmanager
import json
import multiprocessing
import os
from pathlib import Path
import unittest
import time
from unittest.mock import patch

from tools import evidence_release_budget as budget
from tools.tests import test_budget_cap_amendment as cap_fixtures
REAL_PROCESS_IDENTITY = budget.process_identity


@unittest.skipUnless(os.name == 'posix', 'native short authority transactions')
class ParallelBudgetTests(unittest.TestCase):
    def setUp(self):
        f = self.fixture = cap_fixtures.CapAmendmentTests()
        f.setUp(); self.addCleanup(f.doCleanups)
        f.prepare_cap()
        auth = json.loads(f.amendment.read_bytes())
        first_config = json.loads(Path(auth['freeze_set'][0]['path']).read_bytes())['config']
        period_path = Path(first_config['budget']['period_authorization']['path'])
        period = json.loads(period_path.read_bytes()); period['account_identity_sha256'] = 'e'*64
        period_path.write_bytes(budget.encoded(period)); period_ref = self.ref(period_path)
        self.ids = ['case-%03d' % n for n in range(200)]
        if getattr(self,'include_isolated',False):
            self.ids[0] = 'fixture-isolated'
        self.model = {'model': 'deepseek-flash', 'version': 'fixture'}
        self.agent_hash = 'd' * 64
        freezes = []
        for ordinal, old in enumerate(auth['freeze_set']):
            path = Path(old['path']); value = json.loads(path.read_bytes())
            cases = self.ids if ordinal == 0 else self.ids[:81] if ordinal == 1 else self.ids[81:]
            value['config'].update(model=self.model, agent={'zip': {'sha256': self.agent_hash}},
                                   cases=[{'case_id': cid, 'original_sha256': '1'*64} for cid in cases])
            value['config']['budget']['period_authorization'] = period_ref
            path.write_bytes(budget.encoded(value)); freezes.append(self.ref(path))
        auth['freeze_set'] = freezes
        state = json.loads(f.before); self.old_unknown = deepcopy(state['runner_intents'])
        state['runner_intents'] = {}  # Fresh synthetic fixture, not production recovery.
        budget.write_state(f.current.state_path, state); f.before = f.current.state_path.read_bytes()
        auth['prior_state_sha256'] = budget.sha(f.before)
        f.amendment.write_bytes(budget.encoded(auth)); f.amend()
        self.gate = f.current
        self.freeze = freezes[1]
        collection = self.write('collection.json', {'fixed_denominator': 200, 'fixed_case_ids': self.ids,
            'single_dispatcher_lock':str(f.root/'global.lock'),
            'partitions': [{'case_ids': self.ids[:81], 'freeze': freezes[1]},
                           {'case_ids': self.ids[81:], 'freeze': freezes[2]}]})
        source = self.write('source-proof.json', {'fixture': 'no production execution'})
        self.policy = self.write('parallel.json', dict(schema='buildbench-runner-parallel-admission-v1',
            scope='two_case_same_native_authority', explicit_human_authorization=True, max_slots=2,
            authority_id=budget.AUTHORITY_ID, period_id=budget.INCREMENTAL_PERIOD,
            authority_lock=str(self.gate.lock_path), successor_grant_sha256='b'*64,
            native_authorization_sha256=self.gate.identity['authorization_sha256'],
            effective_combined_cap_cny='200', budget_amendment=self.ref(f.amendment),
            collection=collection, freeze_set=freezes[1:], model=self.model, agent_zip_sha256=self.agent_hash,
            account_identity_sha256='e'*64,
            owner_recovery_allowed=True,
            native_writer=self.ref(Path(budget.__file__).resolve()), scheduler_module=source,
            gateway=source, code_review=source, authorization_evidence=source, issued_at=f.clock().isoformat()))
        self.scheduler = dict(pid=101, proc_start_ticks=10, boot_id='fixture-boot')
        self.scheduler['scheduler_id'] = budget.sha(budget.encoded(dict(
            authorization_sha256=self.policy['sha256'], **self.scheduler)))
        self.workers = [dict(pid=201, proc_start_ticks=20, boot_id='fixture-boot'),
                        dict(pid=202, proc_start_ticks=30, boot_id='fixture-boot')]
        self.actor = self.scheduler
        self.live = {p['pid']: {k:p[k] for k in ('pid','proc_start_ticks','boot_id')}
                     for p in [self.scheduler, *self.workers]}
        def process(pid=None):
            return deepcopy(self.live[self.actor['pid'] if pid is None else pid])
        override = patch.object(budget, 'process_identity', process, create=True)
        override.start(); self.addCleanup(override.stop)

    @staticmethod
    def ref(path):
        raw = path.read_bytes()
        return dict(path=str(path), bytes=len(raw), sha256=budget.sha(raw))

    def write(self, name, value):
        path = self.fixture.root/name; path.write_bytes(budget.encoded(value)); return self.ref(path)

    @contextmanager
    def lease(self, actor=None, gate=None, **kwargs):
        self.actor = actor or self.scheduler
        with (gate or self.gate).lease('runner200', successor_authorization_sha256='b'*64, **kwargs):
            yield gate or self.gate

    def request(self, index):
        config = json.loads(Path(self.freeze['path']).read_bytes())['config']
        request = dict(schema='buildbench-validation-stage-request-v1', experiment_id=config['experiment_id'],
            freeze_sha256=self.freeze['sha256'], case_id=self.ids[index], round=1, stage='agent',
            original_sha256='1'*64, input_candidate_sha256='1'*64, previous_candidate=None,
            feedback=None, history=[], agent_total_seconds=1200)
        request['task_id'] = budget.sha(budget.encoded(request))[:32]
        return request

    def intent(self, request, number=1):
        value = dict(period_id=budget.INCREMENTAL_PERIOD, scope='runner200', status='reserved',
            stage_sha256=budget.sha(budget.encoded(request)), request_key=number, payload_sha256=str(number)*64,
            input_token_upper_bound=1000, output_token_limit=16000, reservation_cny='2.225152', cost_cny=None)
        value['id'] = budget.sha(budget.encoded({k:value[k] for k in ('period_id','stage_sha256','request_key')}))
        return value

    def claim(self, slot, index):
        request = self.request(index)
        with self.lease():
            self.gate.bind_parallel_claims(self.policy, self.scheduler)
            claim = self.gate.claim_runner_stage(slot, request, self.workers[slot], scheduler_id=self.scheduler['scheduler_id'])
        return request, claim

    def reserve(self, request, claim, worker, *, cash='100', commitments=None):
        intent = self.intent(request)
        with self.lease(worker):
            self.gate.bind_parallel_claims(self.policy, self.scheduler)
            self.gate.reserve_runner(intent['id'], account_balance_cny=cash, max_seconds=600,
                unreflected_commitments_cny=commitments, intent=intent, stage_request=request, parallel_claim=claim)
        return intent

    def test_native_two_slot_interface_exists(self):
        for name in ['bind_parallel_claims', 'claim_runner_stage', 'validate_runner_claim', 'close_runner_stage']:
            self.assertTrue(callable(getattr(self.gate, name, None)), name)

    def test_two_claimed_reservations_keep_serial_halted_and_release_lock_between_calls(self):
        first, a = self.claim(0, 0); second, b = self.claim(1, 1)
        i = self.reserve(first, a, self.workers[0]); j = self.reserve(second, b, self.workers[1])
        with self.lease(observe_only=True):
            snap = self.gate.snapshot()
            self.assertEqual(set(snap['active_claimed_intent_ids']), {i['id'],j['id']})
            self.assertEqual(snap['unowned_open_intent_ids'], [])
            self.assertTrue(snap['halted'])  # Existing serial semantics must not be weakened.
            self.assertEqual(snap['runner_reserved_cny'], '4.450304')
        other = self.fixture.gate(self.gate.authorization_path)
        with self.lease(gate=other, observe_only=True):
            self.assertEqual(len(other.runner_records()), 2)  # No case/network-held lease.

    def test_two_slots_and_case_task_request_uniqueness_are_atomic(self):
        first, a = self.claim(0, 0)
        with self.lease():
            with self.assertRaises(budget.ReleaseBudgetBlocked):
                self.gate.claim_runner_stage(1, first, self.workers[1], scheduler_id=self.scheduler['scheduler_id'])
            with self.assertRaises(budget.ReleaseBudgetBlocked):
                self.gate.claim_runner_stage(0, self.request(1), self.workers[1], scheduler_id=self.scheduler['scheduler_id'])
            with self.assertRaises(budget.ReleaseBudgetBlocked):
                self.gate.claim_runner_stage(2, self.request(2), self.workers[1], scheduler_id=self.scheduler['scheduler_id'])
        self.assertTrue(a['sha256'])

    def test_stale_cash_snapshot_cannot_reserve_a_second_slot(self):
        first, a = self.claim(0, 0); second, b = self.claim(1, 1)
        self.reserve(first, a, self.workers[0], cash='43.451495')
        before = self.gate.state_path.read_bytes()
        with self.assertRaisesRegex(budget.ReleaseBudgetBlocked, 'insufficient'):
            self.reserve(second, b, self.workers[1], cash='43.451495')
        after=json.loads(self.gate.state_path.read_bytes());original=json.loads(before)
        self.assertEqual(after['runner_intents'],original['runner_intents'])
        self.assertEqual(after['parallel_admission']['account_wait']['status'],'blocked')
        self.assertEqual(after['parallel_admission']['account_wait']['code'],'runner_account_insufficient_balance')

    def test_cap200_allows_only_one_reservation_despite_large_shared_cash(self):
        state = json.loads(self.gate.state_path.read_bytes())
        usage = dict(prompt_tokens=1000000,completion_tokens=0,total_tokens=1000000,
                     prompt_cache_hit_tokens=0,prompt_cache_miss_tokens=1000000)
        state['runner_intents'] = {('%064x'%n):dict(status='settled',reserve_cny='2.225152',
            actual_cny='1',usage=usage,response_sha256='a'*64) for n in range(196)}
        budget.write_state(self.gate.state_path,state)
        first,a=self.claim(0,0);second,b=self.claim(1,1)
        self.reserve(first,a,self.workers[0],cash='1000')
        before=self.gate.state_path.read_bytes()
        with self.assertRaisesRegex(budget.ReleaseBudgetBlocked,'insufficient'):
            self.reserve(second,b,self.workers[1],cash='1000')
        self.assertEqual(before,self.gate.state_path.read_bytes())
        with self.lease(observe_only=True):
            self.assertEqual(self.gate.snapshot()['combined_remaining_cny'],'1.674848')

    def test_unknown_or_dead_worker_is_not_exempted_and_reservations_are_retained(self):
        first, a = self.claim(0, 0); second, b = self.claim(1, 1)
        intent = self.reserve(first, a, self.workers[0])
        with self.lease(self.workers[0]):
            self.gate.mark_runner_sending(intent['id'], parallel_claim=a)
            self.gate.mark_runner_unknown(intent['id'])
        before = self.gate.state_path.read_bytes()
        with self.assertRaisesRegex(budget.ReleaseBudgetBlocked, 'unresolved'):
            self.reserve(second, b, self.workers[1])
        self.assertEqual(before, self.gate.state_path.read_bytes())

    def test_foreign_worker_cannot_borrow_a_claim_or_mark_send(self):
        first, a = self.claim(0, 0); self.claim(1, 1)
        with self.assertRaises(budget.ReleaseBudgetBlocked):
            self.reserve(first, a, self.workers[1])
        intent = self.reserve(first, a, self.workers[0])
        with self.lease(self.workers[1]):
            with self.assertRaises(budget.ReleaseBudgetBlocked):
                self.gate.mark_runner_sending(intent['id'], parallel_claim=a)
        with self.lease(observe_only=True):
            self.assertEqual(self.gate.runner_records()[intent['id']]['status'], 'reserved')

    def test_dead_worker_and_stop_block_parallel_without_releasing_money(self):
        first, a = self.claim(0, 0); second, b = self.claim(1, 1)
        self.reserve(first, a, self.workers[0])
        del self.live[self.workers[0]['pid']]
        before = self.gate.state_path.read_bytes()
        with self.assertRaises(budget.ReleaseBudgetBlocked):
            self.reserve(second,b,self.workers[1])
        self.assertEqual(before,self.gate.state_path.read_bytes())
        self.live[self.workers[0]['pid']] = self.workers[0]
        stop = self.gate.root/'STOP'; stop.write_bytes(b'preserve stop')
        with self.lease(observe_only=True):
            self.assertFalse(self.gate.snapshot()['parallel_dispatch_allowed'])
        stop.unlink()

    def test_closing_requires_native_closed_stage_and_all_requests_terminal(self):
        request, claim = self.claim(0,0); intent = self.reserve(request,claim,self.workers[0])
        body = json.loads(Path(claim['path']).read_bytes())
        terminal = self.write('terminal.json',dict(schema='buildbench-central-worker-result-v1',claim_ref=claim,
            **{k:body[k] for k in ('case_id','task_id','request_sha256')},result={'state':'completed'}))
        with self.lease():
            with self.assertRaises(budget.ReleaseBudgetBlocked):
                self.gate.close_runner_stage(body['claim_id'],terminal)
        stage = self.gate.root/'runner-stages'/request['task_id']; stage.mkdir(parents=True)
        closed = dict(schema='evidence-release-runner-stage-v1',round=1,successor_grant_sha256='b'*64,
                      **{k:body[k] for k in ('case_id','task_id','request_sha256')})
        for name in ('stage.json','closed.json'):
            (stage/name).write_bytes(budget.encoded(closed))
        with self.lease(self.workers[0]):
            self.gate.cancel_runner(intent['id'])
        with self.lease():
            result = self.gate.close_runner_stage(body['claim_id'],terminal)
            self.assertEqual(result['status'],'closed')
            self.assertEqual(self.gate.close_runner_stage(body['claim_id'],terminal),result)
            self.assertIn(body['claim_id'],self.gate.snapshot()['parallel_claims'])

    def test_authorized_source_lineage_reads_original_cap_and_isolation_only(self):
        from tempfile import TemporaryDirectory
        from tools.tests.test_runner_unknown_isolation import IsolationTests
        directory = TemporaryDirectory(); self.addCleanup(directory.cleanup)
        current_source = Path(budget.__file__).resolve()
        prior = Path(directory.name)/'prior-native.py'; prior.write_bytes(current_source.read_bytes())
        upgraded = ParallelBudgetTests(); upgraded.include_isolated = True
        self.addCleanup(upgraded.doCleanups)
        with patch.object(budget,'__file__',str(prior)):
            upgraded.setUp()
            f = upgraded.fixture
            with patch.object(f,'prepare_cap',lambda:None), patch.object(f,'amend',lambda:None):
                IsolationTests.prepare_isolation(f)
                IsolationTests.isolate(f)
        before = json.loads(upgraded.gate.state_path.read_bytes())
        old_source = prior.read_bytes()
        value = json.loads(Path(upgraded.policy['path']).read_bytes())
        value['predecessor_native_writer'] = upgraded.ref(prior)
        value['native_writer'] = upgraded.ref(current_source)
        upgraded.policy = upgraded.write('parallel-upgrade.json',value)
        upgraded.scheduler['scheduler_id'] = budget.sha(budget.encoded(dict(
            authorization_sha256=upgraded.policy['sha256'], **{k:upgraded.scheduler[k]
                for k in ('pid','proc_start_ticks','boot_id')})))
        with upgraded.lease():
            upgraded.gate.bind_parallel_claims(upgraded.policy,upgraded.scheduler)
            snap = upgraded.gate.snapshot()
            self.assertEqual(snap['effective_combined_cap_cny'],'200')
            self.assertEqual(snap['quarantined_unknown_cny'],'2.225152')
            self.assertTrue(snap['parallel_dispatch_allowed'])
            with self.assertRaises(budget.ReleaseBudgetBlocked):
                upgraded.gate._cap_authorization(before['budget_cap_amendment']['authorization'],before)
            old_isolation = next(iter(before['runner_unknown_isolations'].values()))['authorization']
            with self.assertRaises(budget.ReleaseBudgetBlocked):
                upgraded.gate._isolation_authorization(old_isolation,before)
        after = json.loads(upgraded.gate.state_path.read_bytes())
        self.assertEqual({k:v for k,v in after.items() if k!='parallel_admission'},before)
        self.assertEqual(prior.read_bytes(),old_source)
        wrong = deepcopy(value); wrong['predecessor_native_writer'] = upgraded.ref(
            upgraded.fixture.root/'source-proof.json')
        bad_ref = upgraded.write('wrong-lineage.json',wrong)
        bad_scheduler = dict(upgraded.scheduler)
        bad_scheduler['scheduler_id'] = budget.sha(budget.encoded(dict(authorization_sha256=bad_ref['sha256'],
            **{k:bad_scheduler[k] for k in ('pid','proc_start_ticks','boot_id')})))
        unchanged = upgraded.gate.state_path.read_bytes()
        new_instance = upgraded.fixture.gate(upgraded.gate.authorization_path)
        with upgraded.lease(gate=new_instance,observe_only=True):
            with self.assertRaisesRegex(budget.ReleaseBudgetBlocked,'predecessor'):
                new_instance.bind_parallel_claims(bad_ref,bad_scheduler)
        self.assertEqual(unchanged,upgraded.gate.state_path.read_bytes())

    def test_real_process_fingerprint_and_reused_start_identity(self):
        identity = REAL_PROCESS_IDENTITY()
        self.assertEqual(identity['pid'],os.getpid())
        self.assertEqual(type(identity['proc_start_ticks']),int)
        self.assertTrue(identity['boot_id'])
        with self.assertRaises(budget.ReleaseBudgetBlocked):
            REAL_PROCESS_IDENTITY(999999999)
        altered=dict(self.workers[0],proc_start_ticks=999)
        with self.assertRaises(budget.ReleaseBudgetBlocked):
            self.gate._live_process(altered)

    def test_worker_attach_is_observe_only_and_serial_does_not_borrow_exemption(self):
        first,a=self.claim(0,0);second,b=self.claim(1,1)
        self.reserve(first,a,self.workers[0])
        before=self.gate.state_path.read_bytes()
        with self.lease(self.workers[1],observe_only=True):
            self.gate.bind_parallel_claims(self.policy,self.scheduler)
            checked=self.gate.validate_runner_claim(b,second)
            self.assertEqual(checked['case_id'],second['case_id'])
        self.assertEqual(before,self.gate.state_path.read_bytes())
        stop=self.gate.root/'STOP';stop.write_bytes(b'preserve stop')
        with self.lease(self.workers[1],observe_only=True):
            with self.assertRaisesRegex(budget.ReleaseBudgetBlocked,'stopped'):
                self.gate.validate_runner_claim(b,second)
        stop.unlink()
        with self.lease(self.workers[1]):
            request=self.request(2);intent=self.intent(request)
            with self.assertRaisesRegex(budget.ReleaseBudgetBlocked,'unresolved'):
                self.gate.reserve_runner(intent['id'],account_balance_cny='100',max_seconds=600,
                    intent=intent,stage_request=request)

    def test_unowned_sending_cannot_be_disguised_as_an_active_slot(self):
        first,a=self.claim(0,0);self.claim(1,1)
        old=self.intent(self.request(2))
        with self.lease():
            self.gate.reserve_runner(old['id'],account_balance_cny='100',max_seconds=600,
                intent=old,stage_request=self.request(2))
            self.gate.mark_runner_sending(old['id'])
            snap=self.gate.snapshot()
            self.assertEqual(snap['unowned_open_intent_ids'],[old['id']])
            self.assertFalse(snap['parallel_dispatch_allowed'])
        before=self.gate.state_path.read_bytes()
        with self.assertRaisesRegex(budget.ReleaseBudgetBlocked,'unresolved'):
            self.reserve(first,a,self.workers[0])
        self.assertEqual(before,self.gate.state_path.read_bytes())

    def test_real_two_process_cash_race_is_one_original_authority_transaction(self):
        context=multiprocessing.get_context('fork')
        processes=[];pipes=[]
        def worker(pipe):
            pipe.send('ready')
            request,claim=pipe.recv()
            gate=self.fixture.gate(self.gate.authorization_path)
            intent=self.intent(request)
            for attempt in range(100):
                try:
                    with gate.lease('runner200',successor_authorization_sha256='b'*64):
                        gate.bind_parallel_claims(self.policy,self.scheduler)
                        gate.reserve_runner(intent['id'],account_balance_cny='43.451495',max_seconds=600,
                            intent=intent,stage_request=request,parallel_claim=claim)
                    result='reserved';break
                except budget.ReleaseBudgetBlocked as error:
                    if 'held by another writer' in str(error):
                        time.sleep(0.01);continue
                    result=str(error);break
            else:result='fixture lock deadline'
            pipe.send(result);pipe.recv()  # Stay alive while the other worker checks all holds.
        try:
            with patch.object(budget,'process_identity',REAL_PROCESS_IDENTITY):
                self.scheduler=REAL_PROCESS_IDENTITY()
                self.scheduler['scheduler_id']=budget.sha(budget.encoded(dict(
                    authorization_sha256=self.policy['sha256'],**self.scheduler)))
                self.workers=[]
                for slot in range(2):
                    parent,child=context.Pipe();process=context.Process(target=worker,args=(child,))
                    process.start();processes.append(process);pipes.append(parent)
                    self.assertTrue(parent.poll(10));self.assertEqual(parent.recv(),'ready')
                    self.workers.append(REAL_PROCESS_IDENTITY(process.pid))
                one,a=self.claim(0,0);two,b=self.claim(1,1)
                pipes[0].send((one,a));pipes[1].send((two,b))
                results=[]
                for pipe in pipes:
                    self.assertTrue(pipe.poll(10));results.append(pipe.recv())
                self.assertEqual(results.count('reserved'),1,results)
                self.assertEqual(sum('insufficient' in r for r in results),1,results)
                with self.lease(observe_only=True):
                    self.assertEqual(self.gate.snapshot()['runner_reserved_cny'],'2.225152')
                for pipe in pipes:pipe.send('done')
        finally:
            for process in processes:
                process.join(2)
                if process.is_alive():process.terminate();process.join(2)
            for pipe in pipes:pipe.close()
