"""Cash reservation waits use only /tmp Native state or fake transport; no Agent."""
from copy import deepcopy
from datetime import timedelta
import json
import os
import unittest
from unittest.mock import patch

from tools import old_route_authority as a, old_route_gateway as g
from tools.tests.test_old_route_authority import Fixture
from tools.tests import test_old_route_gateway as gateway_fixtures


@unittest.skipUnless(os.name=='posix','Temporary Native lease')
class NativeCashWaitTests(unittest.TestCase):
    def fixture(self,status='sending'):
        f=Fixture(self);f.register();request,claim=f.claim(0);other,other_claim=f.claim(1);intent=f.p.intent(other)
        with f.lease(f.workers[1]):
            f.a.reserve(f.group,other_claim,other,intent,f.account(),600)
            if status!='reserved':f.a.mark_sending(f.group,other_claim,intent['id'])
            if status=='unknown':f.a.unknown(f.group,other_claim,intent['id'])
        with f.lease(f.workers[0]):
            snap=f.a.snapshot(f.group,claim)
        cash=f.n.amount(snap['cash_commitments_cny'])+f.n.RESERVE_CNY-f.n.amount('0.1')
        return f,request,claim,f.p.intent(request),cash,other_claim,intent

    def test_live_other_sending_hold_can_wait_before_any_current_identity_write(self):
        f,request,claim,intent,cash,_,_=self.fixture()
        before=f.budget.state_path.read_bytes()
        with f.lease(f.workers[0]):
            with self.assertRaises(a.AuthorityBlocked) as caught:
                f.a.prepare_send(f.group,claim,request,intent,f.account(str(cash)),600)
        self.assertEqual(caught.exception.code,'old_route_cash_reservations_wait')
        self.assertTrue(caught.exception.retryable)
        self.assertEqual(caught.exception.as_dict()['wait_scope'],'cash_commitments')
        self.assertEqual(f.budget.state_path.read_bytes(),before)
        self.assertNotIn(intent['id'],json.loads(before)['runner_intents'])

    def test_live_reserved_hold_can_also_wait_without_native_write(self):
        f,request,claim,intent,cash,_,_=self.fixture('reserved');before=f.budget.state_path.read_bytes()
        with f.lease(f.workers[0]):
            with self.assertRaises(a.AuthorityBlocked) as caught:
                f.a.prepare_send(f.group,claim,request,intent,f.account(str(cash)),600)
        self.assertEqual(caught.exception.code,'old_route_cash_reservations_wait')
        self.assertEqual(f.budget.state_path.read_bytes(),before)

    def test_dead_worker_hold_is_not_a_releasable_cash_wait(self):
        f,request,claim,intent,cash,_,_=self.fixture();f.p.live.pop(f.workers[1]['pid'])
        before=f.budget.state_path.read_bytes()
        with f.lease(f.workers[0]):
            with self.assertRaises(a.AuthorityBlocked) as caught:
                f.a.prepare_send(f.group,claim,request,intent,f.account(str(cash)),600)
        self.assertNotEqual(caught.exception.code,'old_route_cash_reservations_wait')
        self.assertEqual(f.budget.state_path.read_bytes(),before)

    def test_low200_cap_is_not_turned_into_cash_wait(self):
        f,request,claim,intent,cash,_,_=self.fixture()
        with f.lease(f.workers[0]):
            state=f.budget._state();fees,_,_=f.a._facts(state,f.body)
            usage=dict(prompt_tokens=1048576,completion_tokens=16000,total_tokens=1064576,
                prompt_cache_hit_tokens=0,prompt_cache_miss_tokens=1048576)
            charge=f.n._charge(usage,'off_peak');target=f.n.RESERVE_CNY/2
            for index in range(int((f.n.amount(fees['combined_remaining_cny'])-target)//charge)):
                state['runner_intents'][f.n.sha(('cash-wait-cap-'+str(index)).encode())]=dict(status='settled',
                    reserve_cny=f.n.money(f.n.RESERVE_CNY),actual_cny=f.n.money(charge),usage=usage,response_sha256='a'*64)
            f.n.write_state(f.budget.state_path,state)
            fees,_,_=f.a._facts(state,f.body)
            self.assertLess(f.n.amount(fees['combined_remaining_cny']),f.n.RESERVE_CNY)
            cash=f.n.amount(fees['total_cash_commitments_cny'])+f.n.RESERVE_CNY-f.n.amount('.1')
        before=f.budget.state_path.read_bytes()
        with f.lease(f.workers[0]):
            with self.assertRaises(a.AuthorityBlocked) as caught:
                f.a.prepare_send(f.group,claim,request,intent,f.account(str(cash)),600)
        self.assertNotEqual(caught.exception.code,'old_route_cash_reservations_wait')
        self.assertEqual(f.budget.state_path.read_bytes(),before)

    def test_unknown_or_real_shortage_never_becomes_cash_wait(self):
        for status in ('unknown','sending'):
            with self.subTest(status=status):
                f,request,claim,intent,cash,_,_=self.fixture(status)
                if status=='sending':cash-=f.n.RESERVE_CNY*2
                before=f.budget.state_path.read_bytes()
                with f.lease(f.workers[0]):
                    with self.assertRaises(a.AuthorityBlocked) as caught:
                        f.a.prepare_send(f.group,claim,request,intent,f.account(str(cash)),600)
                self.assertNotEqual(caught.exception.code,'old_route_cash_reservations_wait')
                self.assertEqual(f.budget.state_path.read_bytes(),before)


class GatewayCashWaitTests(unittest.TestCase):
    def setUp(self):
        self.base=gateway_fixtures.SendTests();self.base.setUp();self.addCleanup(self.base.doCleanups)
        self.obj=self.base.gateway();self.elapsed=0.;self.gets=[];self.attempts=[];self.sleeps=[]
        self.waiting=True;self.write_then_wait=False;self.mode='release';self.code='old_route_cash_reservations_wait'
        self.retryable=True;self.wait_scope='cash_commitments'
        self.obj._monotonic=lambda:self.elapsed
        self.obj._remaining_seconds=lambda:1200-self.elapsed
        def account(key):
            self.assertFalse(self.base.native.held);self.gets.append(self.elapsed);return self.base.account(key)
        self.obj._account_getter=account
        def history(group,claim,request):
            self.assertTrue(self.base.native.held)
            return {key:deepcopy(row) for key,row in self.base.native.rows.items()
                if row.get('intent',{}).get('stage_sha256')==g.digest(request)}
        def prepare(group,claim,request,intent,account,maximum):
            self.assertTrue(self.base.native.held);self.attempts.append(deepcopy(intent))
            if self.waiting:
                if self.write_then_wait:self.base.native.reserve(group,claim,request,intent,account,maximum)
                raise a.AuthorityBlocked(self.code,retryable=self.retryable,wait_scope=self.wait_scope)
            self.base.native.reserve(group,claim,request,intent,account,maximum)
            self.base.native.mark_sending(group,claim,intent['id'])
            return deepcopy(self.base.native.rows[intent['id']])
        self.base.native.request_history=history;self.base.native.prepare_send=prepare
        self.sleep_patch=patch.object(g.time,'sleep',self.sleep);self.sleep_patch.start();self.addCleanup(self.sleep_patch.stop)

    def sleep(self,seconds):
        self.assertFalse(self.base.native.held,'cash wait must release Native lease')
        self.assertGreater(seconds,0);self.sleeps.append(seconds);self.elapsed+=seconds
        self.base.now+=timedelta(seconds=seconds)
        if self.mode=='release':self.waiting=False
        if self.mode=='stop':self.base.native.stop=True

    def test_same_unfunded_payload_waits_then_fresh_get_and_only_one_POST(self):
        response=self.obj.handle_request(self.base.payload)
        self.assertEqual(response.status,200);self.assertEqual(len(self.base.posts),1)
        self.assertGreaterEqual(len(self.gets),2);self.assertTrue(self.sleeps)
        self.assertGreaterEqual(len(self.attempts),2)
        self.assertEqual(self.attempts[0],self.attempts[-1])
        self.assertEqual(len(self.base.native.rows),1)
        self.assertEqual(next(iter(self.base.native.rows.values()))['status'],'settled')

    def test_wait_is_bounded_by120_and_never_posts_on_exhaustion(self):
        self.mode='never'
        with self.assertRaises(g.OldRouteBlocked):self.obj.handle_request(self.base.payload)
        self.assertTrue(self.sleeps);self.assertLessEqual(self.elapsed,120)
        self.assertEqual(self.base.posts,[]);self.assertEqual(self.base.native.rows,{})

    def test_existing_current_identity_makes_exact_wait_error_nonretryable(self):
        self.write_then_wait=True
        with self.assertRaises(g.OldRouteBlocked):self.obj.handle_request(self.base.payload)
        self.assertEqual(len(self.attempts),1);self.assertEqual(self.sleeps,[]);self.assertEqual(self.base.posts,[])

    def test_other_failure_code_never_enters_cash_wait(self):
        self.code='old_route_insufficient_cash'
        with self.assertRaises(g.OldRouteBlocked):self.obj.handle_request(self.base.payload)
        self.assertEqual(len(self.attempts),1);self.assertEqual(self.sleeps,[]);self.assertEqual(self.base.posts,[])

    def test_wrong_scope_exact_code_never_waits(self):
        self.wait_scope='shared_account'
        with self.assertRaises(g.OldRouteBlocked):self.obj.handle_request(self.base.payload)
        self.assertEqual(self.sleeps,[]);self.assertEqual(self.base.posts,[])

    def test_nonretryable_exact_code_never_waits(self):
        self.retryable=False
        with self.assertRaises(g.OldRouteBlocked):self.obj.handle_request(self.base.payload)
        self.assertEqual(self.sleeps,[]);self.assertEqual(self.base.posts,[])

    def test_remaining_Agent_time_is_a_stricter_wait_bound_than120(self):
        self.mode='never';self.obj._remaining_seconds=lambda:3-self.elapsed
        with self.assertRaises(g.OldRouteBlocked):self.obj.handle_request(self.base.payload)
        self.assertTrue(self.sleeps);self.assertLessEqual(self.elapsed,3)
        self.assertEqual(self.base.posts,[]);self.assertEqual(self.base.native.rows,{})

    def test_STOP_during_wait_prevents_POST_and_preserves_unfunded_request(self):
        self.mode='stop'
        with self.assertRaises(g.OldRouteBlocked):self.obj.handle_request(self.base.payload)
        self.assertTrue(self.sleeps);self.assertEqual(self.base.posts,[]);self.assertEqual(self.base.native.rows,{})
        self.assertEqual(len(self.attempts),1)

    def test_expired_tariff_during_wait_prevents_POST(self):
        self.mode='never';until=self.base.now+timedelta(seconds=.01)
        self.obj._tariff=lambda:dict(valid_until=until.isoformat(),rates_cny_per_m=g.RATES)
        with self.assertRaises(g.OldRouteBlocked):self.obj.handle_request(self.base.payload)
        self.assertTrue(self.sleeps);self.assertEqual(self.base.posts,[]);self.assertEqual(self.base.native.rows,{})

    def test_transport_failure_after_wait_is_unknown_and_never_reposted(self):
        def send(*args):self.base.posts.append('entered');raise OSError('inert transport failure')
        self.obj.test_sender=send
        with self.assertRaises(g.OldRouteUncertain):self.obj.handle_request(self.base.payload)
        self.assertEqual(len(self.base.posts),1)
        self.assertEqual(next(iter(self.base.native.rows.values()))['status'],'unknown')
        self.assertEqual(len(self.attempts),2)

    def test_prior_settled_call_is_not_replayed_while_current_unfunded_call_waits(self):
        old=dict(status='settled',usage=dict(total_tokens=2),intent=dict(stage_sha256=g.digest(self.obj.request),
            payload_sha256='f'*64,request_key=1))
        self.base.native.rows['prior-paid']=deepcopy(old)
        self.obj.handle_request(self.base.payload)
        self.assertEqual(len(self.base.posts),1);self.assertEqual(self.base.native.rows['prior-paid'],old)
        self.assertEqual(len(self.base.native.rows),2);self.assertTrue(all(row['request_key']==2 for row in self.attempts))

    def test_existing_unknown_call_prevents_new_wait_or_POST(self):
        self.base.native.rows['prior-unknown']=dict(status='unknown',intent=dict(stage_sha256=g.digest(self.obj.request)))
        with self.assertRaises(g.OldRouteBlocked):self.obj.handle_request(self.base.payload)
        self.assertEqual(self.attempts,[]);self.assertEqual(self.sleeps,[]);self.assertEqual(self.base.posts,[])


if __name__=='__main__':unittest.main()
