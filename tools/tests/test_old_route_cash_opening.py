"""Net-cash opening fixtures: temporary Native authority, no provider/Agent."""
from copy import deepcopy
from datetime import timedelta
from decimal import Decimal
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from tools import old_route_authority as module
from tools.tests.test_old_route_authority import Fixture


@unittest.skipUnless(os.name=='posix','Temporary Native original file lock')
class CashOpeningTests(unittest.TestCase):
    def fixture(self,extra_headroom='.25'):
        f=Fixture(self);self.assertTrue(f.budget.root.is_relative_to(Path('/tmp')))
        state=json.loads(f.budget.state_path.read_bytes())
        usage=dict(prompt_tokens=1000000,completion_tokens=0,total_tokens=1000000,prompt_cache_hit_tokens=0,prompt_cache_miss_tokens=1000000)
        key=f.n.sha(b'opening-already-paid')
        state['runner_intents'][key]=dict(status='settled',reserve_cny='2.225152',actual_cny='1',usage=usage,response_sha256='a'*64)
        f.n.write_state(f.budget.state_path,state)
        with f.lease():fees,_,_=f.a._facts(state,f.body)
        snapshot=f.write('opening-native.json',state)
        settled={k:dict(row_sha256=f.n.sha(f.n.encoded(v)),actual_cny=v['actual_cny'])
            for k,v in state['runner_intents'].items() if v['status']=='settled'}
        index=f.write('opening-settled.json',dict(schema='buildbench-old-route-cash-opening-settled-index-v1',
            snapshot_sha256=snapshot['sha256'],rows=settled,runner_spent_cny=fees['runner_spent_cny']))
        holds=f.n.amount(fees['legacy_account_commitments_cny'])+f.n.amount(fees['runner_reserved_cny'])+f.n.amount(fees['release_reserved_cny'])
        cash=holds+f.n.RESERVE_CNY+Decimal(extra_headroom);balance=f.account(str(cash))
        bindings={k:deepcopy(f.body[k]) for k in ('group_id','experiment_id','config','freeze','authority_id','period_id',
            'authority_lock','native_authorization_sha256','successor_grant_sha256','account_identity_sha256','model',
            'native_writer','authority_module','authorization_evidence')}
        anchor=dict(schema='buildbench-old-route-cash-opening-v1',scope='net_balance_opening_with_full_unresolved_holds',
            explicit_human_authorization=True,**bindings,native_snapshot=snapshot,snapshot_observed_at=f.p.fixture.clock().isoformat(),
            runner_settled_index=index,opening_runner_spent_cny=fees['runner_spent_cny'],
            release_ledger=f.p.ref(f.budget.release_ledger),opening_release_spent_cny=fees['release_spent_cny'],
            opening_balance=f.write('opening-balance.json',balance),opening_net_cash_cny=str(cash),issued_at=f.p.fixture.clock().isoformat())
        f.body['cash_opening']=f.write('cash-opening.json',anchor);f.group=f.write('opening-group.json',f.body)
        f.a=module.Authority(f.budget,f.group,process_resolver=f.process)
        f.opening=anchor;f.opening_cash=cash;f.opening_holds=holds;f.opening_key=key
        f.register();return f

    def test_old_paid_spent_is_not_subtracted_again_from_net_cash(self):
        f=self.fixture();request,claim=f.claim(0);intent=f.p.intent(request)
        with f.lease(f.workers[0]):
            snapshot=f.a.snapshot(f.group,claim,fresh_account=f.account(str(f.opening_cash)))
            self.assertTrue(snapshot['cash_admission_known'])
            self.assertEqual(f.n.amount(snapshot['cash_effective_cny']),f.opening_cash)
            self.assertEqual(f.n.amount(snapshot['cash_commitments_cny']),f.opening_holds)
            self.assertGreater(f.n.amount(snapshot['fees']['total_cash_commitments_cny']),f.opening_holds)
            self.assertEqual(f.a.prepare_send(f.group,claim,request,intent,f.account(str(f.opening_cash)),600)['status'],'sending')

    def test_anchor_snapshot_without_fresh_account_does_not_claim_cash_admission(self):
        f=self.fixture()
        with f.lease():snapshot=f.a.snapshot()
        self.assertFalse(snapshot['cash_admission_known']);self.assertIsNone(snapshot['cash_effective_cny'])

    def test_fresh_lower_balance_wins_and_external_topup_cannot_expand_opening(self):
        f=self.fixture()
        with f.lease():
            lower=f.a.snapshot(fresh_account=f.account(str(f.opening_cash-Decimal('.1'))))
            higher=f.a.snapshot(fresh_account=f.account(str(f.opening_cash+100)))
        self.assertEqual(Decimal(lower['cash_effective_cny']),f.opening_cash-Decimal('.1'))
        self.assertEqual(Decimal(higher['cash_effective_cny']),f.opening_cash)

    def test_delayed_GET_is_bounded_by_new_spend_without_double_subtracting_reflected_spend(self):
        f=self.fixture();request,claim=f.claim(0);intent=f.p.intent(request);intent['input_token_upper_bound']=1000000
        with f.lease(f.workers[0]):f.a.prepare_send(f.group,claim,request,intent,f.account(str(f.opening_cash)),600)
        usage=dict(prompt_tokens=1000000,completion_tokens=0,total_tokens=1000000,prompt_cache_hit_tokens=0,prompt_cache_miss_tokens=1000000)
        with f.lease(f.workers[0],drain=True):f.a.settle(f.group,claim,intent['id'],usage,'b'*64)
        with f.lease():
            delayed=f.a.snapshot(fresh_account=f.account(str(f.opening_cash)))
            reflected=f.a.snapshot(fresh_account=f.account(str(f.opening_cash-1)))
        self.assertEqual(Decimal(delayed['cash_effective_cny']),f.opening_cash-1)
        self.assertEqual(delayed['cash_effective_cny'],reflected['cash_effective_cny'])
        self.assertEqual(Decimal(delayed['cash_commitments_cny']),f.opening_holds)
        request2,claim2=f.claim(1);before=f.budget.state_path.read_bytes()
        with f.lease(f.workers[1]),self.assertRaisesRegex(RuntimeError,'insufficient_cash'):
            f.a.prepare_send(f.group,claim2,request2,f.p.intent(request2),f.account(str(f.opening_cash)),600)
        self.assertEqual(before,f.budget.state_path.read_bytes())

    def test_separate_reserve_mark_counts_own_R_once_and_keeps_unknowns(self):
        f=self.fixture();request,claim=f.claim(0);intent=f.p.intent(request)
        with f.lease(f.workers[0]):
            f.a.reserve(f.group,claim,request,intent,f.account(str(f.opening_cash)),600)
            self.assertEqual(f.a.mark_sending(f.group,claim,intent['id'])['status'],'sending')
            snap=f.a.snapshot(f.group,claim,fresh_account=f.account(str(f.opening_cash)))
        self.assertEqual(Decimal(snap['cash_commitments_cny']),f.opening_holds+f.n.RESERVE_CNY)
        state=json.loads(f.budget.state_path.read_bytes())
        for old in f.body['old_unknowns']:
            self.assertEqual(state['runner_intents'][old['intent_id']],f.before['runner_intents'][old['intent_id']])

    def test_compact_path_audits_opening_old_rows_only_once(self):
        f=self.fixture();request,claim=f.claim(0)
        with f.lease(f.workers[0]),patch.object(f.a,'_validate_cash_opening',wraps=f.a._validate_cash_opening) as check:
            f.a.prepare_send(f.group,claim,request,f.p.intent(request),f.account(str(f.opening_cash)),600)
            self.assertEqual(check.call_count,1)

    def test_changed_old_settled_row_is_rejected_even_if_amount_and_usage_stay_valid(self):
        f=self.fixture();state=json.loads(f.budget.state_path.read_bytes());state['runner_intents'][f.opening_key]['response_sha256']='b'*64
        f.n.write_state(f.budget.state_path,state);before=f.budget.state_path.read_bytes()
        with f.lease(),self.assertRaisesRegex(RuntimeError,'original_settled_row_changed'):f.a.snapshot()
        self.assertEqual(before,f.budget.state_path.read_bytes())

    def test_invalid_anchor_binding_and_future_time_rejected_before_registration_or_spend(self):
        for changes in ({'model':{'model':'wrong'}},{'scope':'wrong'},{'explicit_human_authorization':False},
                        {'issued_at':'2099-01-01T00:00:00+00:00'}):
            with self.subTest(changes=changes):
                f=self.fixture();body=deepcopy(f.opening);body.update(changes)
                f.body['cash_opening']=f.write('invalid-anchor.json',body);f.group=f.write('invalid-anchor-group.json',f.body)
                f.a=module.Authority(f.budget,f.group,process_resolver=f.process);before=f.budget.state_path.read_bytes()
                with self.assertRaises(RuntimeError):
                    with f.lease():pass
                self.assertEqual(before,f.budget.state_path.read_bytes())

    def test_changed_anchor_hash_is_rejected(self):
        f=self.fixture();path=Path(f.body['cash_opening']['path']);body=json.loads(path.read_bytes());body['opening_net_cash_cny']='999'
        path.write_bytes(f.n.encoded(body));before=f.budget.state_path.read_bytes()
        with self.assertRaises(RuntimeError):
            with f.lease():pass
        self.assertEqual(before,f.budget.state_path.read_bytes())

    def test_legacy_group_without_anchor_keeps_original_cash_formula(self):
        f=Fixture(self);f.register();request,claim=f.claim(0)
        with f.lease(f.workers[0]):
            snap=f.a.snapshot(fresh_account=f.account())
            self.assertEqual(snap['cash_commitments_cny'],snap['fees']['total_cash_commitments_cny'])
            self.assertEqual(snap['cash_basis']['mode'],'legacy_conservative')
            self.assertEqual(snap['cash_effective_cny'],'100')
            f.a.prepare_send(f.group,claim,request,f.p.intent(request),f.account(),600)

    def test_full_unknown_holds_still_block_cash_when_not_covered(self):
        f=self.fixture();request,claim=f.claim(0);before=f.budget.state_path.read_bytes()
        cash=f.opening_holds+f.n.RESERVE_CNY-Decimal('.1')
        with f.lease(f.workers[0]),self.assertRaisesRegex(RuntimeError,'insufficient_cash'):
            f.a.prepare_send(f.group,claim,request,f.p.intent(request),f.account(str(cash)),600)
        self.assertEqual(before,f.budget.state_path.read_bytes())

    def test_all_old_and_new_spent_remain_inside_original200_cap(self):
        f=self.fixture(extra_headroom='1000')
        with f.lease():
            state=f.budget._state();fees,_,_=f.a._facts(state,f.body)
            usage=dict(prompt_tokens=1048576,completion_tokens=16000,total_tokens=1064576,prompt_cache_hit_tokens=0,prompt_cache_miss_tokens=1048576)
            charge=f.n._charge(usage,'off_peak');target=f.n.RESERVE_CNY/2
            for i in range(int((Decimal(fees['combined_remaining_cny'])-target)//charge)):
                state['runner_intents'][f.n.sha(('post-opening-cap-'+str(i)).encode())]=dict(status='settled',reserve_cny='2.225152',
                    actual_cny=f.n.money(charge),usage=usage,response_sha256='c'*64)
            f.n.write_state(f.budget.state_path,state)
        request,claim=f.claim(0);before=f.budget.state_path.read_bytes()
        with f.lease(f.workers[0]),self.assertRaisesRegex(RuntimeError,'shared_cap_exhausted'):
            f.a.prepare_send(f.group,claim,request,f.p.intent(request),f.account(str(f.opening_cash)),600)
        self.assertEqual(before,f.budget.state_path.read_bytes())

    def test_four_real_workers_compete_for_one_cash_slot_under_original_lock(self):
        from tools.tests import test_old_route_real_contention as contention
        f=self.fixture()
        results,state=contention.RealContentionTests().run_four(f,cash=str(f.opening_cash))
        self.assertEqual(sum(row['admitted'] for row in results),1)
        self.assertEqual(len({row['pid'] for row in results}),4)
        self.assertTrue(all(row.get('blocked_code')=='old_route_cash_reservations_wait' for row in results if not row['admitted']))


if __name__=='__main__':unittest.main()
