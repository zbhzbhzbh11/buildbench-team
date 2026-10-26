"""Isolated budget exhaustion must pause the batch without consuming laterR1."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from tools.evident_eval import website_r1 as r1
from tools.evident_eval.tests import test_r1_broker_gates as gate_tests


class FundingPauseTests(unittest.TestCase):
    def broker(self):
        helper=gate_tests.R1BrokerGateTests();self.addCleanup(helper.doCleanups)
        return helper.fixture()

    def test_known_budget_refusal_keeps_no_send_proof_without_ledger_mutation(self):
        broker,cfg,binding,kwargs,calls,path,response=self.broker()
        before=path.read_bytes()
        with patch.object(broker.ledger,'reserve',side_effect=ValueError('model_budget_insufficient')):
            with self.assertRaisesRegex(ValueError,'budget'):
                broker.reserve(dict(request_id='1',amount_cny='.2',stage='synthetic-case'))
        row=broker._state()['requests']['1']
        self.assertTrue(row.get('known_not_sent'));self.assertEqual(row.get('admission_error'),'model_budget_insufficient')
        with patch.object(broker.ledger,'reserve',side_effect=AssertionError('refused old request cannot restart')):
            with self.assertRaisesRegex(ValueError,'budget'):
                broker.reserve(dict(request_id='1',amount_cny='.2',stage='synthetic-case'))
        self.assertEqual(before,path.read_bytes());self.assertEqual(calls,[])

    def test_live_funding_headroom_counts_all_batch_holds(self):
        broker,cfg,binding,kwargs,calls,path,response=self.broker()
        ledger=broker.ledger;ledger.batch=dict(id='b'*64,limit_cny=100)
        initial=ledger.funding_headroom();self.assertGreater(float(initial['available_cny']),0)
        ledger.reserve(95,'synthetic-case')
        value=ledger.funding_headroom()
        self.assertEqual(float(value['batch_remaining_cny']),5)
        self.assertEqual(float(value['available_cny']),5)
        self.assertEqual(calls,[])

    def test_mid_case_budget_pause_preserves_later_slots(self):
        class Runtime:
            simulation=True
            def __init__(self):self.calls=[]
            def perform(self,request,directory):
                self.calls.append(request['case_id'])
                return dict(task_id=request['task_id'],case_id=request['case_id'],round=1,
                    binding=r1.c.digest(request),state='completed',delivery_status='agent_error',
                    model_request_states=['not_sent'],batch_pause_reason='model_budget_insufficient',
                    required_reservation_cny='.2',actual_Agent_executed=False)
        with tempfile.TemporaryDirectory() as folder:
            batch=r1.R1Batch.create(Path(folder)/'batch',['a','b','c'],simulation=True);runtime=Runtime()
            batch.run(runtime)
            self.assertEqual(runtime.calls,['a'])
            self.assertEqual(batch.state('a')['delivery_status'],'agent_error')
            self.assertEqual(batch.state('b')['delivery_status'],'not_started')
            self.assertFalse((batch.path('b')/'intent.json').exists())
            self.assertEqual(r1.c.read(batch.root/'batch-pause.json')['required_reservation_cny'],'.2')

    def test_unknown_fee_stops_before_next_case(self):
        class Runtime:
            simulation=True
            def perform(self,request,directory):
                return dict(task_id=request['task_id'],case_id=request['case_id'],round=1,
                    binding=r1.c.digest(request),state='completed',delivery_status='agent_error',
                    model_request_states=['unknown'])
        with tempfile.TemporaryDirectory() as folder:
            batch=r1.R1Batch.create(Path(folder)/'batch',['a','b'],simulation=True)
            batch.run(Runtime())
            self.assertEqual(batch.state('a')['delivery_status'],'runner_blocked')
            self.assertEqual(batch.state('b')['delivery_status'],'not_started')
            self.assertFalse((batch.path('b')/'intent.json').exists())

    def test_budget_pause_survives_a_receipt_write_failure(self):
        class Runtime:
            simulation=True
            def __init__(self):self.calls=[]
            def perform(self,request,directory):
                self.calls.append(request['case_id'])
                return dict(task_id=request['task_id'],case_id=request['case_id'],round=1,
                    binding=r1.c.digest(request),state='completed',delivery_status='agent_error',
                    model_request_states=['not_sent'],batch_pause_reason='model_budget_insufficient',
                    required_reservation_cny='.2',actual_Agent_executed=False)
        with tempfile.TemporaryDirectory() as folder:
            batch=r1.R1Batch.create(Path(folder)/'batch',['a','b','c'],simulation=True);runtime=Runtime()
            original=r1.b.once
            def fail_receipt(path,value):
                if Path(path).name=='receipt.json':raise PermissionError('isolated receipt-write fault')
                return original(path,value)
            with patch.object(r1.b,'once',side_effect=fail_receipt):batch.run(runtime)
            self.assertEqual(runtime.calls,['a'])
            self.assertFalse((batch.path('b')/'intent.json').exists())
            self.assertEqual(r1.c.read(batch.root/'batch-pause.json')['required_reservation_cny'],'.2')
