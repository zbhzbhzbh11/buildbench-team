"""Two independent workers, mocked network, one native-authority lock and ledger."""
from contextlib import contextmanager, ExitStack
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tools import evidence_release_runner_gateway as g
from tools.tests import test_evidence_release_runner_gateway as old


def ref(path):
    raw=path.read_bytes();return dict(path=str(path),bytes=len(raw),sha256=g.sha(raw))


class Shared:
    def __init__(self,root):
        self.root=root;self.lock=threading.Lock();self.rows={};self.claims={};self.post_calls=[]
        self.cash=Decimal('64');self.balance_barrier=None;self.post_hook=lambda owner:None
        self.account_wait=dict(epoch=0,status='ready');self.probes={};self.probe_counter=0;self.due=False;self.balance_reads=0
        self.auth_path=root/'parallel.json';self.auth_path.write_text('{"fixture":"explicit parallel admission"}')
        self.reference=ref(self.auth_path);self.scheduler=dict(pid=123,proc_start_ticks=1,boot_id='boot')


class AccountWait(RuntimeError):
    def __init__(self,state):self.state=deepcopy(state);super().__init__('shared_account_wait')
    def as_dict(self):return dict(self.state.get('gate',{}),wait_scope='shared_account',epoch=self.state['epoch'])


class Native(old.Budget):
    def __init__(self,shared,worker):
        super().__init__(shared.root);self.shared=shared;self.rows=shared.rows;self.worker=worker
    @contextmanager
    def lease(self,owner,*,successor_authorization_sha256,observe_only=False,reconcile_only=False,drain_only=False):
        assert self.shared.lock.acquire(timeout=2),'native transaction was held across network'
        assert not self.held and owner=='runner200' and successor_authorization_sha256==self.handoff
        self.held=True;self.observe_only=observe_only
        try:
            if (self.root/'STOP').exists() and not (observe_only or drain_only):raise ValueError('STOP present')
            yield self
        finally:self.held=False;self.observe_only=False;self.shared.lock.release()
    def bind_parallel_claims(self,authorization_ref,scheduler_identity):
        assert self.held and authorization_ref==self.shared.reference and scheduler_identity==self.shared.scheduler
        if self.worker==self.shared.scheduler['pid']:self.central=True
    def validate_runner_claim(self,claim_ref,stage_request):
        assert self.held
        entries=[x for x in self.shared.claims.values() if x['claim_ref']==claim_ref]
        assert len(entries)==1
        entry=entries[0]
        if entry['status']!='active' or entry['stage_request']!=stage_request or entry['claim']['worker']['pid']!=self.worker:
            raise ValueError('parallel_claim_not_owned')
        return deepcopy(entry['claim'])
    def process_identity(self):return dict(pid=self.worker,proc_start_ticks=1,boot_id='boot')
    def snapshot(self):
        assert self.held
        active=[];unowned=[];unknown=[]
        for key,row in self.rows.items():
            if row['status']=='unknown':unknown.append(key)
            elif row['status'] in ('reserved','sending'):
                owned=any(e['status']=='active' and e['claim_ref']['sha256']==row.get('parallel_claim_sha256') for e in self.shared.claims.values())
                (active if owned else unowned).append(key)
        return dict(owner='runner200',halted=bool(active or unowned or unknown),parallel_authorization=self.shared.reference,
            parallel_scheduler=self.shared.scheduler,parallel_claims=deepcopy(self.shared.claims),active_claimed_intent_ids=active,
            unowned_open_intent_ids=unowned,blocking_unknown_intent_ids=unknown,parallel_account_wait=deepcopy(self.shared.account_wait),
            parallel_dispatch_allowed=not(unowned or unknown) and self.shared.account_wait['status']=='ready',
            parallel_blocking_reasons=(['unknown_or_unowned'] if unowned or unknown else [])+(['shared_account_wait'] if self.shared.account_wait['status']!='ready' else []))
    def reserve_runner(self,identity,*,parallel_claim=None,**kwargs):
        self.validate_runner_claim(parallel_claim,kwargs['stage_request']);self.require_account_ready(parallel_claim=parallel_claim)
        # Recompute all held and settled obligations in the same native transaction.
        pending=Decimal('39.021192')+sum((Decimal(x.get('actual_cny','0')) if x['status']=='settled' else Decimal(x['reserve_cny'])
            for x in self.rows.values() if x['status']!='canceled'),Decimal(0))
        if Decimal(str(kwargs['account_balance_cny']))<pending+g.RESERVE:raise ValueError('native_cash_race_rejected')
        super().reserve_runner(identity,**kwargs);self.rows[identity]['max_seconds']=kwargs['max_seconds'];self.rows[identity]['parallel_claim_sha256']=parallel_claim['sha256'];self.rows[identity]['parallel_claim']=deepcopy(parallel_claim)
    def mark_runner_sending(self,identity,*,parallel_claim=None):
        self.require_account_ready(parallel_claim=parallel_claim)
        assert self.rows[identity]['parallel_claim_sha256']==parallel_claim['sha256']
        super().mark_runner_sending(identity)

    def begin_account_probe(self,*,parallel_claim):
        assert self.held
        assert parallel_claim is not None or self.worker==self.shared.scheduler['pid'],'central_only'
        wait=self.shared.account_wait
        if wait['status']!='ready':
            if wait['status']!='waiting' or not self.shared.due:raise AccountWait(wait)
            wait['status']='probing'
        assert not any(x['worker']==self.worker for x in self.shared.probes.values())
        self.shared.probe_counter+=1;probe=dict(probe_id=str(self.shared.probe_counter),epoch=wait['epoch'],worker=self.worker,
            started_at=old.Gate._clock_gate(None).isoformat())
        self.shared.probes[probe['probe_id']]=probe
        return deepcopy(probe)
    def cancel_account_probe(self,probe_id,*,parallel_claim=None):
        assert self.held
        probe=self.shared.probes.get(probe_id)
        if probe is not None:
            assert probe['worker']==self.worker
            del self.shared.probes[probe_id]
            if self.shared.account_wait['status']=='probing':self.shared.account_wait['status']='waiting'
    def record_account_wait(self,diagnostic,*,parallel_claim,probe_id=None):
        assert self.held
        if probe_id:self.shared.probes.pop(probe_id,None)
        wait=dict(epoch=self.shared.account_wait['epoch']+1,status='waiting' if diagnostic['retryable'] else 'blocked',gate=deepcopy(diagnostic))
        self.shared.account_wait=wait;self.shared.due=False
        return deepcopy(wait)
    def require_account_ready(self,*,parallel_claim):
        assert self.held
        assert parallel_claim is not None or self.worker==self.shared.scheduler['pid'],'central_only'
        if self.shared.account_wait['status']!='ready':raise AccountWait(self.shared.account_wait)
        return deepcopy(self.shared.account_wait)
    def resume_account(self,expected_epoch,fresh_account,*,parallel_claim,probe_id):
        assert self.held
        probe=self.shared.probes.pop(probe_id)
        assert probe['worker']==self.worker and probe['epoch']==expected_epoch
        if expected_epoch!=self.shared.account_wait['epoch']:
            return dict(ready=False,status='stale_probe',account_wait=deepcopy(self.shared.account_wait))
        self.shared.account_wait=dict(epoch=expected_epoch,status='ready')
        return dict(ready=True,account_wait=deepcopy(self.shared.account_wait))


class Policy:
    def __init__(self,shared):self.reference=shared.reference;self.shared=shared
    def check_snapshot(self,snapshot,request,claim_ref):
        if snapshot.get('parallel_authorization')!=self.reference or not snapshot.get('parallel_dispatch_allowed'):
            raise ValueError('parallel_unknown_or_unowned_blocks')
        entries=[x for x in snapshot['parallel_claims'].values() if x['claim_ref']==claim_ref]
        if len(entries)!=1 or entries[0]['stage_request']!=request or entries[0]['status']!='active':raise ValueError('parallel_claim_binding')
        return set(snapshot['active_claimed_intent_ids'])


class Gate(old.Gate):
    def __init__(self,shared):super().__init__(shared.root);self.parallel_admission=Policy(shared)
    def totals(self,snapshot):
        rows={row['id']:row for row in snapshot['requests']}
        held=sum((Decimal(x['reservation_cny']) for x in rows.values() if x['status']!='settled'),Decimal(0))
        settled=sum((Decimal(x['cost_cny']) for x in rows.values() if x['status']=='settled'),Decimal(0))
        return dict(requests=rows,legacy_open_holds=Decimal('38.901192'),committed=held+settled,open_holds=held)
    def dispatch(self,request,key,payload_sha,authority_transaction,send_once,*,input_token_upper_bound,output_token_limit):
        identity=g.digest(dict(period_id='period',stage_sha256=g.digest(request),request_key=key))
        with authority_transaction as tx:
            snapshot=tx.snapshot();self.parallel_admission.check_snapshot(snapshot,request,tx.parallel_claim)
            totals=self.totals(snapshot)
            if identity in totals['requests']:raise ValueError('existing_intent_recovery_only')
            account=tx.account();pending=Decimal(account['unreflected_commitments_cny'])
            if Decimal(account['cash_cny'])<pending+g.RESERVE:raise ValueError('cash_race_rejected')
            intent=dict(id=identity,period_id='period',scope='runner200',status='reserved',stage_sha256=g.digest(request),
                request_key=key,payload_sha256=payload_sha,input_token_upper_bound=input_token_upper_bound,
                output_token_limit=output_token_limit,reservation_cny=str(g.RESERVE),cost_cny=None)
            tx.reserve(intent);tx.mark_sending(identity);tx.snapshot()
        # The tested contract is explicit: POST happens after the native lease exits.
        return send_once()


class ParallelGatewayTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(dir='/tmp' if os.name=='posix' else None);self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve();self.s=Shared(self.root)
        self.clock=lambda:datetime(2026,11,7,12,tzinfo=timezone(timedelta(hours=8)))
        self.requests=[];self.budgets=[];self.objects=[]
        guard=patch('socket.create_connection',side_effect=AssertionError('real network forbidden'));guard.start();self.addCleanup(guard.stop)
        for slot in (0,1):
            request=dict(experiment_id='runner',case_id='c'+str(slot),round=1,original_sha256=str(slot+1)*64,
                agent_total_seconds=1200,freeze_sha256='f'*64)
            request['task_id']=g.digest(request)[:32];self.requests.append(request)
            claim=dict(schema='buildbench-runner-stage-claim-v1',claim_id=str(slot)*64,slot=slot,scheduler_id='scheduler',
                authorization_sha256=self.s.reference['sha256'],experiment_id='runner',freeze_sha256='f'*64,
                case_id=request['case_id'],task_id=request['task_id'],request_sha256=g.digest(request),worker=dict(pid=slot+1,proc_start_ticks=1,boot_id='boot'))
            path=self.root/('claim-'+str(slot)+'.json');path.write_bytes(g.encoded(claim));claim_ref=ref(path)
            self.s.claims[claim['claim_id']]=dict(claim=claim,claim_ref=claim_ref,status='active',stage_request=request)
        for slot in (0,1):
            budget=Native(self.s,slot+1);self.budgets.append(budget)
            gate=Gate(self.s)
            config=dict(experiment_id='runner',allowed_roots=[str(self.root)],cases=[dict(case_id=r['case_id'],original_sha256=r['original_sha256']) for r in self.requests],
                model=dict(model='deepseek-flash'),hosted_rounds=dict(agent_env={}),model_time_gate=dict(case_margin_seconds=120))
            bridge=SimpleNamespace(_json_bytes=g.encoded,_parse_json=json.loads,ChatProxy=SimpleNamespace(
                _map_request=lambda owner,payload:dict(payload),_normalize_response=lambda response:response,_real_send=self.send))
            claim_ref=self.s.claims[str(slot)*64]['claim_ref']
            obj=g.RunnerGateway(config,gate,{},budget,bridge,lambda:'fixture-key',lambda:self.clock()+timedelta(hours=1),
                freeze_sha256='f'*64,clock=self.clock,loopback=self.loopback,balance_getter=self.balance,
                parallel_claim=claim_ref,parallel_scheduler=self.s.scheduler)
            self.objects.append(obj)
        self.payload=dict(model='deepseek-flash',messages=[dict(role='user',content='fixture')],max_tokens=16)
    @contextmanager
    def loopback(self,owner):
        owner._accepting=True;owner._token='loopback-fixture';owner.base_url='http://127.0.0.1:1'
        try:yield
        finally:owner._accepting=False
    def balance(self,owner,key):
        assert not owner._budget.held,'GET held native lease'
        self.s.balance_reads+=1
        if self.s.balance_barrier:self.s.balance_barrier.wait(timeout=3)
        return str(self.s.cash)
    def send(self,owner,payload,key,timeout):
        assert not owner._budget.held,'POST held native lease'
        self.s.post_calls.append(owner._stage['case_id']);self.s.post_hook(owner)
        usage=dict(prompt_tokens=20,completion_tokens=1,total_tokens=21,prompt_cache_hit_tokens=0,prompt_cache_miss_tokens=20)
        return SimpleNamespace(status=200,body=g.encoded(dict(id='fixture-response',model='deepseek-flash',usage=usage)),headers={})
    def start(self):
        stack=ExitStack();self.addCleanup(stack.close)
        for obj,request in zip(self.objects,self.requests):stack.enter_context(obj.session(request))
    def test_two_posts_overlap_and_native_lock_is_available_during_network(self):
        self.start();barrier=threading.Barrier(2);entered=threading.Event();release=threading.Event();errors=[]
        def overlap(owner):barrier.wait(timeout=3);entered.set();release.wait(3)
        self.s.post_hook=overlap
        def worker(obj):
            try:obj.handle_request(self.payload)
            except Exception as error:errors.append(error)
        threads=[threading.Thread(target=worker,args=(o,)) for o in self.objects]
        for t in threads:t.start()
        self.assertTrue(entered.wait(3));self.assertTrue(self.s.lock.acquire(blocking=False));self.s.lock.release()
        with self.objects[0]._lease(observe=True):
            snapshot=self.objects[0]._snapshot()
            self.assertTrue(snapshot['halted'])
            self.assertTrue(snapshot['parallel_dispatch_allowed'])
            self.assertEqual(len(snapshot['active_claimed_intent_ids']),2)
        release.set()
        for t in threads:t.join(3)
        self.assertEqual(errors,[]);self.assertEqual(len(self.s.post_calls),2)
        self.assertTrue(all(r['status']=='settled' for r in self.s.rows.values()))
    def test_one_case_serial_and_same_payload_never_replays(self):
        self.start();entered=threading.Event();release=threading.Event();errors=[]
        self.s.post_hook=lambda owner:(entered.set(),release.wait(3))
        def worker():
            try:self.objects[0].handle_request(self.payload)
            except Exception as e:errors.append(e)
        thread=threading.Thread(target=worker);thread.start();self.assertTrue(entered.wait(2))
        with self.assertRaisesRegex(ValueError,'serial_request'):self.objects[0].handle_request(self.payload)
        release.set();thread.join(3);self.assertEqual(errors,[])
        with self.assertRaises(ValueError):self.objects[0].handle_request(self.payload)
        self.assertEqual(len(self.s.post_calls),1)
    def test_unknown_keeps_full_hold_and_blocks_other_claim(self):
        self.start();self.s.post_hook=lambda owner:(_ for _ in ()).throw(TimeoutError('fixture lost response'))
        with self.assertRaises(g.DispatchUncertain):self.objects[0].handle_request(self.payload)
        self.assertEqual([r['status'] for r in self.s.rows.values()],['unknown'])
        with self.assertRaises(ValueError):self.objects[1].handle_request(self.payload)
        self.assertEqual(len(self.s.post_calls),1)
        self.assertEqual(next(iter(self.s.rows.values()))['reserve_cny'],str(g.RESERVE))
    def test_same_cash_observation_cannot_fund_two_competing_reservations(self):
        self.start();self.s.cash=Decimal('39.021192')+g.RESERVE+Decimal('0.1');self.s.balance_barrier=threading.Barrier(2)
        entered=threading.Event();release=threading.Event();failed=threading.Event();errors=[]
        self.s.post_hook=lambda owner:(entered.set(),release.wait(3))
        def worker(obj):
            try:obj.handle_request(self.payload)
            except Exception as e:errors.append(e);failed.set()
        threads=[threading.Thread(target=worker,args=(o,)) for o in self.objects]
        for t in threads:t.start()
        self.assertTrue(entered.wait(3));self.assertTrue(failed.wait(3));release.set()
        for t in threads:t.join(3)
        self.assertEqual(len(self.s.post_calls),1);self.assertEqual(len(errors),1)
        self.assertEqual(len(self.s.rows),1)
    def test_unowned_sending_is_not_globally_exempted(self):
        self.start()
        self.s.rows['unowned']=dict(status='sending',reserve_cny=str(g.RESERVE),intent=dict(id='unowned',
            period_id='period',scope='runner200',status='reserved',stage_sha256='a'*64,payload_sha256='b'*64,
            reservation_cny=str(g.RESERVE),cost_cny=None))
        self.assertFalse(self.objects[0].admit('c0')['allowed'])
        with self.assertRaises(ValueError):self.objects[0].handle_request(self.payload)
        self.assertEqual(self.s.post_calls,[])

    def test_claim_reference_hash_and_cross_stage_are_checked(self):
        original=self.s.claims['0'*64]['claim_ref']
        with self.assertRaisesRegex(ValueError,'reference_changed'):
            g._parallel_claim_body({**original,'sha256':'0'*64},[str(self.root)])
        with self.assertRaisesRegex(ValueError,'claim_stage_changed'):
            with self.objects[0].session(self.requests[1]):self.fail('cross-stage dispatch')
        self.assertEqual(self.s.post_calls,[])

    def test_expired_observation_after_sending_marker_is_unknown_without_post(self):
        self.start();obj=self.objects[0];now=[self.clock()]
        obj._clock=lambda:now[0];obj.request_gate._clock_gate=lambda:now[0]
        original=obj.request_gate.dispatch
        def delayed(*args,**kwargs):
            now[0]+=timedelta(seconds=61)
            return original(*args,**kwargs)
        obj.request_gate.dispatch=delayed
        with self.assertRaises(g.DispatchUncertain):obj.handle_request(self.payload)
        self.assertEqual(self.s.post_calls,[])
        self.assertEqual([row['status'] for row in self.s.rows.values()],['unknown'])

    def test_last_account_diagnostic_has_stage_identity_is_readonly_and_clears_after_success(self):
        self.start();obj=self.objects[0]
        obj._account_sleep=lambda delay:None
        obj._balance_getter=lambda owner,key:(_ for _ in ()).throw(TimeoutError('secret must not be saved'))
        with self.assertRaises(g.BalanceAdmissionError):obj.handle_request(self.payload)
        record=obj.last_account_admission
        self.assertEqual(record['gate']['code'],'runner_account_network_timeout')
        self.assertEqual(record['gate']['attempts'],3)
        self.assertEqual(record['task_id'],self.requests[0]['task_id'])
        self.assertEqual(record['request_sha256'],g.digest(self.requests[0]))
        record['gate']['code']='tampered'
        self.assertEqual(obj.last_account_admission['gate']['code'],'runner_account_network_timeout')
        diagnostics=list((self.root/'account-admission-events').glob('*.json'))
        obj._balance_getter=self.balance;self.s.due=True
        self.assertTrue(obj.admit('c0')['allowed'])
        self.assertIsNone(obj.last_account_admission)
        self.assertEqual(list((self.root/'account-admission-events').glob('*.json')),diagnostics)

    def test_native_account_wait_immediately_blocks_other_worker_before_another_get(self):
        self.start();a,b=self.objects;a._account_sleep=lambda delay:None
        a._balance_getter=lambda owner,key:(_ for _ in ()).throw(TimeoutError('temporary account outage'))
        with self.assertRaises(g.BalanceAdmissionError):a.handle_request(self.payload)
        self.assertEqual(self.s.account_wait['epoch'],1)
        before=self.s.balance_reads
        with self.assertRaises(AccountWait):b.handle_request(self.payload)
        self.assertEqual(self.s.balance_reads,before);self.assertEqual(self.s.post_calls,[])
        self.assertEqual(self.s.rows,{})

    def test_old_successful_get_cannot_clear_newer_shared_wait_epoch(self):
        self.start();a,b=self.objects;started=threading.Event();release=threading.Event();errors=[]
        def delayed(owner,key):started.set();release.wait(3);return '64'
        b._balance_getter=delayed
        def worker():
            try:b.handle_request(self.payload)
            except Exception as error:errors.append(error)
        thread=threading.Thread(target=worker);thread.start();self.assertTrue(started.wait(2))
        a._account_sleep=lambda delay:None;a._balance_getter=lambda owner,key:(_ for _ in ()).throw(TimeoutError('account unavailable'))
        with self.assertRaises(g.BalanceAdmissionError):a.handle_request(self.payload)
        release.set();thread.join(3)
        self.assertEqual(self.s.account_wait['epoch'],1);self.assertEqual(self.s.account_wait['status'],'waiting')
        self.assertEqual(len(errors),1);self.assertEqual(self.s.post_calls,[]);self.assertEqual(self.s.rows,{})

    def test_pause_after_durable_sending_allows_only_that_post_to_drain(self):
        self.start();obj=self.objects[0];original=obj.request_gate.dispatch
        def paused(request,key,payload_sha,tx,send_once,**kwargs):
            def pause_then_send():
                with self.objects[1]._lease():
                    self.budgets[1].record_account_wait(dict(code='runner_account_network_timeout',retryable=True),parallel_claim=self.objects[1]._parallel_claim)
                return send_once()
            return original(request,key,payload_sha,tx,pause_then_send,**kwargs)
        obj.request_gate.dispatch=paused
        response=obj.handle_request(self.payload)
        self.assertEqual(response.status,200)
        self.assertEqual([r['status'] for r in self.s.rows.values()],['settled'])
        self.assertEqual(self.s.account_wait['status'],'waiting')
        with self.assertRaises(AccountWait):self.objects[1].handle_request(self.payload)
        self.assertEqual(len(self.s.post_calls),1)

    def test_pause_between_fresh_get_and_reserve_prevents_any_post(self):
        self.start();obj=self.objects[0];original=obj.request_gate.dispatch
        def paused(*args,**kwargs):
            with self.objects[1]._lease():
                self.budgets[1].record_account_wait(dict(code='runner_account_network_timeout',retryable=True),parallel_claim=self.objects[1]._parallel_claim)
            return original(*args,**kwargs)
        obj.request_gate.dispatch=paused
        with self.assertRaises(AccountWait):obj.handle_request(self.payload)
        self.assertEqual(self.s.rows,{});self.assertEqual(self.s.post_calls,[])

    def test_permanent_account_failure_is_not_reprobed_or_recorded_twice(self):
        self.start();obj=self.objects[0]
        obj._balance_getter=lambda owner,key:(_ for _ in ()).throw(g.BalanceAdmissionError('runner_account_http_401'))
        with self.assertRaises(g.BalanceAdmissionError):obj.handle_request(self.payload)
        self.assertEqual(self.s.account_wait['status'],'blocked')
        self.s.due=True;before=self.s.balance_reads
        denied=self.objects[1].admit('c1')
        self.assertFalse(denied['allowed']);self.assertEqual(denied['epoch'],1)
        self.assertEqual(denied['code'],'runner_account_http_401')
        self.assertEqual(self.s.account_wait['epoch'],1);self.assertEqual(self.s.balance_reads,before)
        self.assertEqual(self.objects[1].last_account_admission['gate']['epoch'],1)

    def test_local_pricing_failure_consumes_only_its_get_probe(self):
        self.start();obj=self.objects[0];expiry=obj._pricing_valid_until
        def expired(owner,key):obj._pricing_valid_until=obj.request_gate._clock_gate;return '64'
        obj._balance_getter=expired
        with self.assertRaisesRegex(ValueError,'pricing_expired'):obj.handle_request(self.payload)
        self.assertEqual(self.s.probes,{})
        self.assertEqual(self.s.account_wait,dict(epoch=0,status='ready'))
        self.assertEqual(self.s.rows,{})
        obj._pricing_valid_until=expiry;obj._balance_getter=self.balance
        self.assertEqual(obj.handle_request(self.payload).status,200)

    def test_stop_during_post_success_settles_once_and_new_request_is_refused(self):
        self.start();obj=self.objects[0]
        self.s.post_hook=lambda owner:(self.root/'STOP').write_text('fixture STOP during already sent request')
        self.assertEqual(obj.handle_request(self.payload).status,200)
        self.assertEqual([row['status'] for row in self.s.rows.values()],['settled'])
        row=next(iter(self.s.rows.values()));directory=obj._stage_directory/row['intent']['id']
        self.assertTrue((directory/'response-receipt.json').is_file())
        with self.assertRaises(ValueError):obj.handle_request(dict(self.payload,messages=[dict(role='user',content='next')]))
        self.assertEqual(len(self.s.post_calls),1)

    def test_stop_during_failed_post_preserves_unknown_full_hold_without_retry(self):
        self.start();obj=self.objects[0]
        def lost(owner):
            (self.root/'STOP').write_text('fixture STOP during failed in-flight request')
            raise TimeoutError('synthetic lost response')
        self.s.post_hook=lost
        with self.assertRaises(g.DispatchUncertain):obj.handle_request(self.payload)
        self.assertEqual([row['status'] for row in self.s.rows.values()],['unknown'])
        self.assertEqual(next(iter(self.s.rows.values()))['reserve_cny'],str(g.RESERVE))
        self.assertEqual(len(self.s.post_calls),1)

    def test_native_contention_uses_monotonic_deadline_and_records_wait_after_release(self):
        obj=self.objects[0];original=obj._budget.lease;clock=[100.0];calls=[]
        obj._native_lease_clock=lambda:clock[0]
        obj._native_lease_sleep=lambda seconds:clock.__setitem__(0,clock[0]+seconds)
        @contextmanager
        def busy_then_rotate(*args,**kwargs):
            calls.append(1)
            if len(calls)<152:raise ValueError('budget lease held by another writer')
            with original(*args,**kwargs):yield
        obj._budget.lease=busy_then_rotate
        with obj._lease(observe=True):
            self.assertEqual(list((self.root/'native-lease-events').glob('*.json')),[])
        saved=obj.last_native_lease_wait
        self.assertGreaterEqual(saved['wait_seconds'],1.5);self.assertEqual(saved['attempts'],152)
        self.assertEqual(saved['outcome'],'acquired')
        self.assertTrue(Path(saved['diagnostic_ref']['path']).is_file())
        saved['attempts']=0;self.assertEqual(obj.last_native_lease_wait['attempts'],152)

    def test_native_lock_busy_stops_at_30_seconds_without_any_send_or_replay(self):
        obj=self.objects[0];clock=[0.0];calls=[]
        obj._native_lease_clock=lambda:clock[0]
        obj._native_lease_sleep=lambda seconds:clock.__setitem__(0,clock[0]+seconds)
        @contextmanager
        def busy(*args,**kwargs):
            calls.append(1);raise ValueError('budget lease held by another writer')
            yield
        obj._budget.lease=busy
        with self.assertRaisesRegex(ValueError,'budget lease held by another writer'):
            with obj._lease(observe=True):self.fail('busy lease entered')
        self.assertGreaterEqual(clock[0],30);self.assertLessEqual(clock[0],30.000001)
        self.assertEqual(obj.last_native_lease_wait['outcome'],'exhausted')
        self.assertEqual(obj.last_native_lease_wait['limit_seconds'],30)
        self.assertEqual(self.s.post_calls,[]);self.assertEqual(self.s.rows,{})

    def test_native_lease_timeout_cannot_exceed_production_30_second_bound(self):
        obj=self.objects[0]
        for value in (0,-1,30.001,float('inf'),True):
            with self.subTest(value=value),self.assertRaisesRegex(ValueError,'native_lease_wait_bound_invalid'):
                g.RunnerGateway(obj.config,obj.request_gate,{},obj._budget,obj._legacy,lambda:'fixture-key',obj._pricing_valid_until,
                    freeze_sha256='f'*64,loopback=self.loopback,parallel_claim=obj._parallel_claim,parallel_scheduler=self.s.scheduler,
                    native_lease_timeout_seconds=value)

    def test_native_stop_identity_or_unknown_errors_are_never_contention_retried(self):
        obj=self.objects[0];sleeps=[];obj._native_lease_sleep=sleeps.append
        for reason in ('shared budget STOP is present','parallel process ownership changed','parallel accounting remains unresolved'):
            calls=[]
            @contextmanager
            def refused(*args,**kwargs):
                calls.append(1);raise ValueError(reason)
                yield
            obj._budget.lease=refused
            with self.assertRaisesRegex(ValueError,reason):
                with obj._lease(observe=True):self.fail('refused lease entered')
            self.assertEqual(calls,[1]);self.assertEqual(sleeps,[])
        self.assertEqual(self.s.post_calls,[])

    def test_durable_send_does_not_reacquire_observe_lease_before_one_post(self):
        self.start();obj=self.objects[0];original=obj.request_gate.dispatch;native=obj._budget.lease;blocked=[]
        @contextmanager
        def no_post_marker_observe(*args,**kwargs):
            if kwargs.get('observe_only'):
                blocked.append(1);raise ValueError('budget lease held by another writer')
            with native(*args,**kwargs):yield
        clock=[0.0];obj._native_lease_clock=lambda:clock[0];obj._native_lease_sleep=lambda sec:clock.__setitem__(0,clock[0]+sec)
        def wrapped(request,key,payload_sha,tx,send_once,**kwargs):
            def boundary():
                obj._budget.lease=no_post_marker_observe
                try:return send_once()
                finally:obj._budget.lease=native
            return original(request,key,payload_sha,tx,boundary,**kwargs)
        obj.request_gate.dispatch=wrapped
        self.assertEqual(obj.handle_request(self.payload).status,200)
        self.assertEqual(blocked,[]);self.assertEqual(len(self.s.post_calls),1)
        directory=obj._stage_directory/next(iter(self.s.rows))
        self.assertTrue((directory/'send-ticket-v1.json').is_file())
        self.assertTrue((directory/'transport-entry-v1.json').is_file())

    def test_send_ticket_tamper_is_diagnosed_before_transport_and_keeps_full_hold(self):
        self.start();obj=self.objects[0];original=obj.request_gate.dispatch
        def wrapped(request,key,payload_sha,tx,send_once,**kwargs):
            def boundary():tx._send_ticket['payload_sha256']='0'*64;return send_once()
            return original(request,key,payload_sha,tx,boundary,**kwargs)
        obj.request_gate.dispatch=wrapped
        with self.assertRaises(g.DispatchUncertain) as caught:obj.handle_request(self.payload)
        self.assertIsNotNone(caught.exception.__cause__)
        self.assertEqual(self.s.post_calls,[]);self.assertEqual([r['status'] for r in self.s.rows.values()],['unknown'])
        directory=obj._stage_directory/next(iter(self.s.rows))
        records=[json.loads(p.read_bytes()) for p in directory.glob('send-failure-v1-*.json')]
        self.assertTrue(records);self.assertEqual(records[0]['phase'],'ticket_validation')
        self.assertIn('send_ticket',records[0]['exception']['message'])
        self.assertFalse((directory/'transport-entry-v1.json').exists())

    def test_transport_error_keeps_original_cause_and_redacted_stage_diagnostic(self):
        self.start();obj=self.objects[0]
        self.s.post_hook=lambda owner:(_ for _ in ()).throw(TimeoutError('fixture-key upstream timeout'))
        with self.assertRaises(g.DispatchUncertain) as caught:obj.handle_request(self.payload)
        self.assertIsInstance(caught.exception.original_error,TimeoutError)
        directory=obj._stage_directory/next(iter(self.s.rows))
        records=[json.loads(p.read_bytes()) for p in directory.glob('send-failure-v1-*.json')]
        self.assertTrue(records);self.assertEqual(records[0]['phase'],'transport')
        self.assertEqual(records[0]['exception']['type'],'TimeoutError')
        self.assertTrue(records[0]['exception']['traceback']);self.assertNotIn('fixture-key',json.dumps(records))
        self.assertEqual(len(self.s.post_calls),1);self.assertEqual([r['status'] for r in self.s.rows.values()],['unknown'])

    def test_final_gate_rejection_never_issues_a_consumable_ticket(self):
        self.start();obj=self.objects[0];original=obj.request_gate.dispatch;captured=[]
        def reject(request,key,payload_sha,tx,send_once,**kwargs):
            captured.append(tx);snapshot=tx.snapshot
            def final():
                value=snapshot()
                if tx._send_ticket_draft is not None:raise ValueError('incremental_send_intent_not_durable')
                return value
            tx.snapshot=final
            return original(request,key,payload_sha,tx,send_once,**kwargs)
        obj.request_gate.dispatch=reject
        with self.assertRaisesRegex(ValueError,'incremental_send_intent_not_durable'):obj.handle_request(self.payload)
        self.assertIsNone(captured[0]._send_ticket)
        with self.assertRaises(g.DispatchUncertain):captured[0].send()
        self.assertEqual(self.s.post_calls,[])

    def test_successful_native_exit_is_required_before_ticket_issuance(self):
        self.start();obj=self.objects[0];lease=obj._budget.lease;original=obj.request_gate.dispatch;captured=[]
        @contextmanager
        def fail_exit(*args,**kwargs):
            with lease(*args,**kwargs):yield
            if not kwargs.get('drain_only') and not kwargs.get('observe_only') and any(r['status']=='sending' for r in self.s.rows.values()):
                raise ValueError('runner_native_exit_failed')
        obj._budget.lease=fail_exit
        def capture(*args,**kwargs):captured.append(args[3]);return original(*args,**kwargs)
        obj.request_gate.dispatch=capture
        with self.assertRaisesRegex(ValueError,'runner_native_exit_failed'):obj.handle_request(self.payload)
        self.assertIsNone(captured[0]._send_ticket);self.assertEqual(self.s.post_calls,[])
        self.assertEqual([r['status'] for r in self.s.rows.values()],['unknown'])

    def test_forged_source_reference_rejected_even_with_recomputed_ticket_hash(self):
        self.start();obj=self.objects[0];original=obj.request_gate.dispatch
        def wrapped(request,key,payload_sha,tx,send_once,**kwargs):
            def boundary():
                tx._send_ticket['gateway_source']['sha256']='0'*64
                tx._send_ticket_sha256=g.digest(tx._send_ticket)
                return send_once()
            return original(request,key,payload_sha,tx,boundary,**kwargs)
        obj.request_gate.dispatch=wrapped
        with self.assertRaises(g.DispatchUncertain) as caught:obj.handle_request(self.payload)
        self.assertIn('source_changed',str(caught.exception.original_error));self.assertEqual(self.s.post_calls,[])

    def test_original_account_age_is_not_reset_and_failed_ticket_cannot_retry(self):
        obj=self.objects[0];now=[obj.request_gate._clock_gate()];obj._clock=lambda:now[0];obj.request_gate._clock_gate=lambda:now[0]
        self.start();original=obj.request_gate.dispatch;captured=[]
        def wrapped(request,key,payload_sha,tx,send_once,**kwargs):
            now[0]+=timedelta(seconds=57);captured.append(tx)
            def boundary():now[0]+=timedelta(seconds=4);return send_once()
            return original(request,key,payload_sha,tx,boundary,**kwargs)
        obj.request_gate.dispatch=wrapped
        with self.assertRaises(g.DispatchUncertain) as caught:obj.handle_request(self.payload)
        self.assertIn('observation_expired',str(caught.exception.original_error))
        now[0]-=timedelta(seconds=61)
        with self.assertRaisesRegex(ValueError,'already_consumed'):captured[0].send()
        self.assertEqual(self.s.post_calls,[]);self.assertEqual([r['status'] for r in self.s.rows.values()],['unknown'])

    def test_mapped_payload_changes_are_rejected(self):
        self.start();obj=self.objects[0];original=obj.request_gate.dispatch
        def wrapped(request,key,payload_sha,tx,send_once,**kwargs):
            def boundary():tx.mapped={**tx.mapped,'max_tokens':1};return send_once()
            return original(request,key,payload_sha,tx,boundary,**kwargs)
        obj.request_gate.dispatch=wrapped
        with self.assertRaises(g.DispatchUncertain):obj.handle_request(self.payload)
        self.assertEqual(self.s.post_calls,[])

    def test_concurrent_ticket_send_is_one_shot_and_default_trace_has_no_secret(self):
        self.start();obj=self.objects[0];original=obj.request_gate.dispatch;captured=[];errors=[]
        def wrapped(*args,**kwargs):captured.append(args[3]);return original(*args,**kwargs)
        obj.request_gate.dispatch=wrapped
        def concurrent(owner):
            def second():
                try:captured[0].send()
                except Exception as error:errors.append(error)
            thread=threading.Thread(target=second);thread.start();thread.join(2)
        self.s.post_hook=concurrent
        self.assertEqual(obj.handle_request(self.payload).status,200)
        self.assertEqual(len(self.s.post_calls),1);self.assertEqual(len(errors),1)
        self.assertIn('already_consumed',str(errors[0]))

    def test_ticket_persistence_error_is_redacted_and_never_enters_transport(self):
        import traceback as tb
        self.start();obj=self.objects[0];write=g._private_write
        def broken(path,raw):
            if path.name=='send-ticket-v1.json':raise OSError('Authorization: secret-fixture-private fixture-key')
            return write(path,raw)
        with patch.object(g,'_private_write',side_effect=broken):
            try:obj.handle_request(self.payload)
            except g.DispatchUncertain as error:
                self.assertIsInstance(error.original_error,OSError)
                formatted=tb.format_exc();self.assertNotIn('secret-fixture-private',formatted);self.assertNotIn('fixture-key',formatted)
            else:self.fail('ticket write failure accepted')
        directory=obj._stage_directory/next(iter(self.s.rows))
        self.assertEqual(self.s.post_calls,[]);self.assertFalse((directory/'transport-entry-v1.json').exists())
        diagnostics=[p.read_text() for p in directory.glob('send-failure-v1-*.json')]
        self.assertTrue(diagnostics);self.assertNotIn('secret-fixture-private',''.join(diagnostics))

    def test_send_ticket_cannot_be_used_by_a_forked_or_different_issuer(self):
        self.start();obj=self.objects[0];original=obj.request_gate.dispatch;pid=g.os.getpid()
        def wrapped(request,key,payload_sha,tx,send_once,**kwargs):
            def boundary():
                with patch.object(g.os,'getpid',return_value=pid+1):return send_once()
            return original(request,key,payload_sha,tx,boundary,**kwargs)
        obj.request_gate.dispatch=wrapped
        with self.assertRaises(g.DispatchUncertain) as caught:obj.handle_request(self.payload)
        self.assertIn('issuer_changed',str(caught.exception.original_error));self.assertEqual(self.s.post_calls,[])

    def test_slow_transport_boundary_write_rechecks_original_account_ttl_before_post(self):
        obj=self.objects[0];now=[obj.request_gate._clock_gate()];obj._clock=lambda:now[0];obj.request_gate._clock_gate=lambda:now[0]
        self.start();dispatch=obj.request_gate.dispatch;write=g._private_write
        def aged(*args,**kwargs):now[0]+=timedelta(seconds=57);return dispatch(*args,**kwargs)
        obj.request_gate.dispatch=aged
        def slow(path,raw):
            write(path,raw)
            if path.name=='transport-entry-v1.json':now[0]+=timedelta(seconds=4)
        with patch.object(g,'_private_write',side_effect=slow),self.assertRaises(g.DispatchUncertain):obj.handle_request(self.payload)
        self.assertEqual(self.s.post_calls,[]);self.assertEqual([r['status'] for r in self.s.rows.values()],['unknown'])

    def test_safe_looking_credential_is_redacted_even_from_safe_error_code(self):
        key='runner_secret_fixture';obj=self.objects[0];obj._credential_loader=lambda:key
        obj.request_gate.period['account_identity_sha256']=g.account_identity(key)
        self.start()
        class CredentialError(ValueError):code=key
        self.s.post_hook=lambda owner:(_ for _ in ()).throw(CredentialError(key))
        with self.assertRaises(g.DispatchUncertain):obj.handle_request(self.payload)
        directory=obj._stage_directory/next(iter(self.s.rows))
        self.assertNotIn(key,''.join(p.read_text() for p in directory.glob('send-failure-v1-*.json')))
        self.assertNotIn(key,json.dumps(obj.last_send_failure))

    def test_boundary_mutation_of_mapped_or_key_never_changes_bound_transport(self):
        self.start();obj=self.objects[0];dispatch=obj.request_gate.dispatch;write=g._private_write;captured=[]
        def capture(*args,**kwargs):captured.append(args[3]);return dispatch(*args,**kwargs)
        obj.request_gate.dispatch=capture
        def mutate(path,raw):
            write(path,raw)
            if path.name=='transport-entry-v1.json':
                captured[0].mapped={**captured[0].mapped,'max_tokens':1};captured[0]._key='another-account-key'
        with patch.object(g,'_private_write',side_effect=mutate),self.assertRaises(g.DispatchUncertain):obj.handle_request(self.payload)
        self.assertEqual(self.s.post_calls,[])

    def test_original_bound_key_is_redacted_after_transport_mutates_key(self):
        self.start();obj=self.objects[0];dispatch=obj.request_gate.dispatch;captured=[]
        def capture(*args,**kwargs):captured.append(args[3]);return dispatch(*args,**kwargs)
        obj.request_gate.dispatch=capture
        def reflect(owner,payload,key,timeout):
            captured[0]._key='changed-after-entry'
            return SimpleNamespace(status=500,body=('fixture-key runner_body').encode(),headers={})
        obj._legacy.ChatProxy._real_send=reflect
        with self.assertRaises(g.DispatchUncertain):obj.handle_request(self.payload)
        directory=obj._stage_directory/next(iter(self.s.rows))
        self.assertNotIn('fixture-key',(directory/'upstream-response.raw').read_text())
        self.assertNotIn('fixture-key',json.dumps(obj.last_send_failure))

    def test_shared_unknown_before_transaction_has_safe_handler_phase_diagnostic(self):
        self.start();a,b=self.objects
        self.s.post_hook=lambda owner:(_ for _ in ()).throw(TimeoutError('unconfirmed response'))
        with self.assertRaises(g.DispatchUncertain):a.handle_request(self.payload)
        with self.assertRaisesRegex(ValueError,'parallel_unknown_or_unowned_blocks'):b.handle_request(self.payload)
        record=b.last_send_failure
        self.assertEqual(record['status'],'failed');self.assertEqual(record['phase'],'handler_admission')
        self.assertEqual(record['exception']['code'],'parallel_unknown_or_unowned_blocks')
        self.assertFalse(record['entered_transport']);self.assertIsNone(record['intent_id'])
        self.assertTrue(Path(record['diagnostic_ref']['path']).is_file());self.assertEqual(len(self.s.post_calls),1)

    def test_diagnostic_write_failure_never_masks_original_transport_failure(self):
        self.start();obj=self.objects[0];write=g._private_write
        self.s.post_hook=lambda owner:(_ for _ in ()).throw(TimeoutError('unconfirmed response'))
        def broken(path,raw):
            if path.name.startswith('send-failure-v1-'):raise OSError('inert diagnostic failure')
            return write(path,raw)
        with patch.object(g,'_private_write',side_effect=broken),self.assertRaises(g.DispatchUncertain) as caught:obj.handle_request(self.payload)
        self.assertIsInstance(caught.exception.original_error,TimeoutError)
        self.assertTrue(obj.last_send_failure['diagnostic_write_failed']);self.assertEqual(len(self.s.post_calls),1)
        self.assertEqual([r['status'] for r in self.s.rows.values()],['unknown'])

    def probe_gateway(self,*,worker=None,policy=True):
        budget=Native(self.s,self.s.scheduler['pid'] if worker is None else worker)
        gate=Gate(self.s)
        if not policy:gate.parallel_admission=None
        return g.RunnerGateway(self.objects[0].config,gate,{},budget,self.objects[0]._legacy,lambda:'fixture-key',
            self.objects[0]._pricing_valid_until,freeze_sha256='f'*64,clock=self.clock,loopback=self.loopback,
            balance_getter=self.balance,parallel_scheduler=self.s.scheduler,probe_only=True)

    def test_central_probe_only_recovers_zero_slots_wait_without_secret_return(self):
        self.s.claims.clear();self.s.account_wait=dict(epoch=3,status='waiting',gate=dict(code='runner_account_network_timeout',retryable=True))
        self.s.due=True;obj=self.probe_gateway()
        result=obj.probe_account_ready()
        self.assertTrue(result['ready']);self.assertEqual(result['account_wait']['epoch'],3)
        self.assertEqual(result['account']['cash_cny'],'64')
        self.assertNotIn('fixture-key',json.dumps(result));self.assertEqual(self.s.rows,{})
        self.assertEqual(self.s.probes,{})

    def test_probe_only_cannot_admit_serve_or_send_any_paid_request(self):
        obj=self.probe_gateway();before=self.s.balance_reads
        with self.assertRaisesRegex(ValueError,'probe_only'):
            obj.admit('c0')
        with self.assertRaisesRegex(ValueError,'probe_only'):
            with obj.session(self.requests[0]):self.fail('session opened')
        with self.assertRaisesRegex(ValueError,'probe_only'):obj.handle_request(self.payload)
        self.assertEqual(self.s.balance_reads,before);self.assertEqual(self.s.post_calls,[])

    def test_probe_only_rejects_serial_or_worker_identity_and_worker_cannot_probe(self):
        with self.assertRaises(ValueError):self.probe_gateway(policy=False)
        with self.assertRaises((ValueError,AssertionError)):self.probe_gateway(worker=1)
        with self.assertRaisesRegex(ValueError,'probe_only'):self.objects[0].probe_account_ready()
        self.assertEqual(self.s.post_calls,[])

    def test_closed_or_unowned_claim_cannot_enter_new_session(self):
        self.s.claims['0'*64]['status']='closed'
        with self.assertRaises((ValueError,AssertionError)):
            with self.objects[0].session(self.requests[0]):self.fail('closed claim entered')
        self.assertEqual(self.s.post_calls,[])


if __name__=='__main__':unittest.main()
