"""Request-local preview snapshots never authorize accounting or transport."""
from contextlib import contextmanager
from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO), str(REPO/'agent')]
from tools.tests import test_development_environment_resume_budget as fixture_module
from tools import development_round_contract as contracts
from src.budget import CaseBudget
from src.common import BudgetError, digest, write_json
from src.context_manager import ContextManager
from src.controller import SYSTEM
from src.providers import Provider
from src.request_planner import RequestPlanner
from src.tool_registry import specs

ARGS = ('deepseek','case1',1000,2048,2,8,'frozen conservative ceiling')


class DevelopmentPlanningViewTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixture_module.EnvironmentResumeBudgetTests('runTest')
        self.fixture.setUp();self.addCleanup(self.fixture.doCleanups)
        self.shared = self.fixture.shared
        ident,path = self.fixture.prepare_contract()
        self.fixture.register(path)
        self.validator = self.fixture.validator();self.validator.start();self.addCleanup(self.validator.stop)
        self.adapter = self.fixture.fixture.adapter(ident,'case1')
        self.root = self.fixture.root
        self.local_path = self.adapter.local.store.path

    def view(self):
        method = getattr(self.adapter,'planning_view',None)
        self.assertTrue(callable(method),'A planning view must perform only one authoritative read per plan.')
        return method()

    def bytes(self):
        return self.shared.store.path.read_bytes(),self.local_path.read_bytes()

    def fixture_send(self, input_bytes=100):
        ident=self.adapter.reserve(*ARGS[:2],input_bytes,*ARGS[3:])
        self.adapter.mark_sent(ident,body_sha256='c'*64,input_bytes=input_bytes)
        self.adapter.settle(ident,error='offline unknown transport',usage=None)
        return ident

    def test_many_preview_variants_share_one_read_and_write_nothing(self):
        before=self.bytes()
        expected=[self.adapter.preview(*ARGS[:2],size,output,*ARGS[4:]) for size,output in
            [(100,512),(1000,2048),(100000,4096),(2000,4608)]]
        with patch.object(self.shared,'_read',wraps=self.shared._read) as reads:
            with self.view() as view:
                actual=[view.preview(*ARGS[:2],size,output,*ARGS[4:]) for size,output in
                    [(100,512),(1000,2048),(100000,4096),(2000,4608)]]
                self.assertEqual(actual,expected)
                self.assertEqual(reads.call_count,1)
        self.assertEqual(self.bytes(),before)

    def test_view_exposes_no_mutation_or_authorization_methods_and_expires(self):
        with self.view() as view:
            for name in ('reserve','mark_sent','settle','summary','cancel_unsent'):
                self.assertFalse(hasattr(view,name),name)
            self.assertTrue(view.preview(*ARGS)['fits'])
        with self.assertRaisesRegex(BudgetError,'planning_view_expired'):
            view.preview(*ARGS)

    def test_exception_also_expires_the_view(self):
        view=None
        with self.assertRaisesRegex(RuntimeError,'offline_abort'):
            with self.view() as view:
                raise RuntimeError('offline_abort')
        with self.assertRaisesRegex(BudgetError,'planning_view_expired'):
            view.preview(*ARGS)

    def test_reserve_mark_sent_settle_each_recheck_current_documents(self):
        with self.view() as view:self.assertTrue(view.preview(*ARGS)['fits'])
        with patch.object(self.shared,'_read',wraps=self.shared._read) as reads:
            ident=self.adapter.reserve(*ARGS)
            self.assertEqual(reads.call_count,1)
            self.adapter.mark_sent(ident,body_sha256='c'*64,input_bytes=ARGS[2])
            self.assertEqual(reads.call_count,2)
            self.adapter.settle(ident,usage={'prompt_tokens':50,'completion_tokens':20})
            self.assertEqual(reads.call_count,3)

    def test_unknown_charge_is_not_refunded_by_preview_or_scope_exit(self):
        self.fixture_send(20000)
        before=self.bytes();old=self.adapter.summary()['local_budget']
        with self.view() as view:
            for _ in range(20):self.assertTrue(view.preview(*ARGS)['fits'])
        after=self.adapter.summary()['local_budget']
        self.assertEqual(after['records'],old['records'])
        self.assertEqual(after['unknown_reserved_cny'],old['unknown_reserved_cny'])
        self.assertEqual(self.bytes(),before)

    def test_unsettled_reservation_stays_reserved_and_blocks_preview(self):
        ident=self.adapter.reserve(*ARGS)
        before=self.bytes()
        with self.view() as view:
            result=view.preview(*ARGS)
            self.assertFalse(result['fits']);self.assertEqual(result['code'],'loop_unsettled_request')
        self.assertEqual(self.bytes(),before)
        self.adapter.cancel_unsent(ident)

    def test_proof_changed_after_snapshot_is_rejected_by_real_reserve(self):
        with self.view() as view:
            self.assertTrue(view.preview(*ARGS)['fits'])
            before=self.bytes()
            proof=json.loads(self.fixture.proof_path.read_text());proof['budget_nonce']='9'*32
            write_json(self.fixture.proof_path,proof)
            # The view remains an estimate of its original bytes, never a permit.
            self.assertTrue(view.preview(*ARGS)['fits'])
            with self.assertRaises(BudgetError):self.adapter.reserve(*ARGS)
            self.assertEqual(self.bytes(),before)

    def test_nonce_changed_after_snapshot_is_rejected_by_real_reserve(self):
        with self.view() as view:
            self.assertTrue(view.preview(*ARGS)['fits'])
            data=json.loads(self.shared.store.path.read_text());data['identity']['nonce']='9'*32
            write_json(self.shared.store.path,data);before=self.bytes()
            with self.assertRaises(BudgetError):self.adapter.reserve(*ARGS)
            self.assertEqual(self.bytes(),before)

    def test_sealed_prefix_deletion_after_snapshot_is_rejected(self):
        with self.view() as view:
            self.assertTrue(view.preview(*ARGS)['fits'])
            data=json.loads(self.shared.store.path.read_text());data['records'].clear()
            write_json(self.shared.store.path,data);before=self.bytes()
            with self.assertRaises(BudgetError):self.adapter.reserve(*ARGS)
            self.assertEqual(self.bytes(),before)

    def test_legitimate_concurrent_spending_invalidates_only_authorization(self):
        expensive=(*ARGS[:2],100000,4096,*ARGS[4:])
        with self.view() as view:
            self.assertTrue(view.preview(*expensive)['fits'])
            for _ in range(6):self.fixture_send(60000)
            before=self.bytes()
            self.assertTrue(view.preview(*expensive)['fits'])
            self.assertFalse(self.adapter.preview(*expensive)['fits'])
            with self.assertRaises(BudgetError):self.adapter.reserve(*expensive)
            self.assertEqual(self.bytes(),before)

    def test_local_budget_tightening_is_caught_by_actual_reserve(self):
        with self.view() as view:
            self.assertTrue(view.preview(*ARGS)['fits'])
            local=json.loads(self.local_path.read_text());local['limits']['max_cny']='0.001'
            write_json(self.local_path,local);before=self.bytes()
            with self.assertRaises(BudgetError):self.adapter.reserve(*ARGS)
            self.assertEqual(self.bytes(),before)

    def test_new_view_revalidates_modified_proof_instead_of_caching_passed(self):
        with self.view() as view:self.assertTrue(view.preview(*ARGS)['fits'])
        write_json(self.fixture.proof_path,{'corrupted':True})
        with self.assertRaises(BudgetError):
            with self.view():pass

    def test_preview_rejects_wrong_partition_stage_or_frozen_pricing(self):
        with self.view() as view:
            for args in [(ARGS[0],'smoke',*ARGS[2:]),(*ARGS[:4],3,*ARGS[5:]),
                         ('other-provider',*ARGS[1:]),(*ARGS[:-1],'changed pricing')]:
                with self.subTest(args=args),self.assertRaises(BudgetError):view.preview(*args)

    def planner_parts(self):
        provider=Provider('https://offline.invalid/v1','offline-key','offline-model',provider_id='deepseek',
            protocol='responses',mode='native',parameters={},tool_specs=specs())
        context=ContextManager({'allowed_prefix':'input','case':{'case_id':'synthetic'},
            'failure_summary':{'total_lines':1,'candidates':[{'line':1,'text':'unsupported interface'}]},
            'log_windows':[{'line_start':1,'text':'1: unsupported interface\n'}]},
            digest(b'unsupported interface\n'),{}, {'modified_paths':[]})
        return provider,context,CaseBudget()

    def plan(self,provider,context,budget):
        return RequestPlanner(4096).plan(provider,SYSTEM,context,budget,self.adapter,
            stage='case1',input_price=2,output_price=8,pricing_basis=ARGS[-1],remaining_calls=None)

    def test_actual_planner_normal_compression_and_finish_use_one_view(self):
        provider,context,budget=self.planner_parts();before=self.bytes()
        with patch.object(self.shared,'_read',wraps=self.shared._read) as reads:
            result=self.plan(provider,context,budget)
            self.assertIsNone(result.code);self.assertIsNotNone(result.body)
            self.assertIn('finish_capacity',result.metrics)
            self.assertEqual(reads.call_count,1)
        self.assertEqual(self.bytes(),before)

    def test_actual_planner_exception_closes_its_view(self):
        original=getattr(self.adapter,'planning_view',None)
        self.assertTrue(callable(original))
        seen=[]
        @contextmanager
        def watch():
            with original() as view:seen.append(view);yield view
        provider,context,budget=self.planner_parts()
        with patch.object(self.adapter,'planning_view',side_effect=watch),patch.object(provider,'prepare',
                side_effect=RuntimeError('offline_serialization_failure')):
            with self.assertRaisesRegex(RuntimeError,'offline_serialization_failure'):
                self.plan(provider,context,budget)
        self.assertEqual(len(seen),1)
        with self.assertRaisesRegex(BudgetError,'planning_view_expired'):seen[0].preview(*ARGS)


if __name__=='__main__':unittest.main()