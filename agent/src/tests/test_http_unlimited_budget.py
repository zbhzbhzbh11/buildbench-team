"""Explicit HTTP infinity keeps actual fee, Token and durable accounting caps."""
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from src.budget import BudgetError, CaseBudget, Ledger
from src.runtime_config import RuntimeConfig
from src.tests import test_runtime as runtime_fixture


class UnlimitedLedgerTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/'ledger.json'

    def unlimited(self, **values):
        return Ledger(self.path,max_attempts=None,provider_limits=None,stage_limits=None,**values)

    @staticmethod
    def reserve(ledger):
        return ledger.reserve('deepseek','case1',100,512,2,8,'offline fee ceiling')

    def test_null_caps_are_real_and_pass_12_30_and_90_without_reset(self):
        ledger=self.unlimited(max_cny=1)
        for _ in range(91):
            ledger.settle(self.reserve(ledger),{'input_tokens':1,'output_tokens':1})
        reopened=self.unlimited(max_cny=1).summary()
        self.assertEqual(reopened['attempts'],91)
        self.assertFalse(reopened['budget_exhausted'])
        for key in ('max_attempts','provider_limits','stage_limits'):
            self.assertIsNone(reopened['limits'][key])
        self.assertEqual(len(reopened['records']),91)

    def test_null_reopen_never_loosens_finite_or_legacy_caps(self):
        ledger=Ledger(self.path,max_attempts=2,provider_limits={'deepseek':2})
        ledger.settle(self.reserve(ledger),{'input_tokens':1,'output_tokens':1})
        reopened=self.unlimited()
        limits=reopened.summary()['limits']
        self.assertEqual(limits['max_attempts'],2)
        self.assertEqual(limits['provider_limits'],{'deepseek':2})
        self.assertNotIn('stage_limits',limits)
        reopened.settle(self.reserve(reopened),{'input_tokens':1,'output_tokens':1})
        with self.assertRaises(BudgetError): self.reserve(reopened)
        self.assertEqual(reopened.summary()['attempts'],2)

    def test_finite_stage_cap_intersects_unlimited_global_and_provider(self):
        ledger=Ledger(self.path,max_attempts=None,provider_limits=None,stage_limits={'case1':2})
        for _ in range(2): ledger.settle(self.reserve(ledger),{'input_tokens':1,'output_tokens':1})
        reopened=self.unlimited()
        self.assertEqual(reopened.summary()['limits']['stage_limits']['case1'],2)
        self.assertEqual(reopened.preview('deepseek','case1',100,512,2,8,'offline fee ceiling')['code'],
            'stage_http_limit_exhausted')
        with self.assertRaises(BudgetError): self.reserve(reopened)

    def test_explicit_per_provider_null_and_invalid_nullable_caps(self):
        ledger=Ledger(self.path,max_attempts=None,provider_limits={'deepseek':None},stage_limits=None)
        for _ in range(31): ledger.settle(self.reserve(ledger),{'input_tokens':1,'output_tokens':1})
        self.assertIsNone(ledger.summary()['limits']['provider_limits']['deepseek'])
        for values in ({'max_attempts':True},{'provider_limits':{'deepseek':True}},
                {'provider_limits':'unlimited'},{'stage_limits':{'case1':True}},{'stage_limits':{'case1':13}}):
            with self.subTest(values=values),self.assertRaises(ValueError):
                Ledger(self.path.parent/'invalid.json',**values)

    def test_unknown_fee_is_not_refunded_and_no_unsent_phantom_is_recorded(self):
        ledger=self.unlimited(max_cny=.005320)
        before=self.path.read_bytes()
        self.assertTrue(ledger.preview('deepseek','case1',100,512,2,8,'offline fee ceiling')['fits'])
        self.assertEqual(self.path.read_bytes(),before)
        cancelled=self.reserve(ledger); ledger.cancel_unsent(cancelled)
        self.assertEqual(ledger.summary()['attempts'],0)
        sent=self.reserve(ledger); ledger.settle(sent,usage={'input_tokens':1},error='timeout')
        summary=self.unlimited(max_cny=.005320).summary()
        self.assertEqual(summary['attempts'],1)
        self.assertEqual(summary['unknown_attempts'],1)
        self.assertAlmostEqual(summary['unknown_reserved_cny'],.005320)
        self.assertEqual(ledger.preview('deepseek','case1',100,512,2,8,'offline fee ceiling')['code'],'cost_budget_exhausted')
        with self.assertRaises(BudgetError): self.reserve(ledger)
        with self.assertRaises(BudgetError): ledger.cancel_unsent(sent)
        self.assertEqual(ledger.summary()['attempts'],1)

    def test_fee_and_token_hard_caps_and_case_restart_remain_finite(self):
        with self.assertRaises(ValueError): self.unlimited(max_cny=0)
        with self.assertRaises(ValueError): self.unlimited(max_cny=11)
        clock=lambda:1
        state=self.path.parent/'case.json'
        budget=CaseBudget(max_calls=1,state_path=state,clock=clock,wall_clock=clock)
        budget.settle(budget.reserve(1,1),{'input_tokens':1,'output_tokens':1})
        reopened=CaseBudget(max_calls=None,state_path=state,clock=clock,wall_clock=clock)
        self.assertEqual(reopened.summary()['max_calls'],1)
        self.assertEqual(reopened.preview(1,1)['code'],'case_http_limit_exhausted')
        unbounded=CaseBudget(max_calls=None,clock=clock)
        unbounded.settle(unbounded.reserve(1,1),{'input_tokens':80000,'output_tokens':0})
        with self.assertRaisesRegex(BudgetError,'token_budget_exhausted'): unbounded.check()
        self.assertEqual(unbounded.summary()['charged_tokens'],80000)


class UnlimitedEntrypointTests(unittest.TestCase):
    def setUp(self):
        self.fixture=runtime_fixture.RuntimeTests(methodName='runTest'); self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def env(self, **values):
        result={'BB_WORKSPACE':str(self.fixture.root),'BB_AGENT_ALLOW_NETWORK':'1',
            'BB_AGENT_PROVIDER':'deepseek','DEEPSEEK_API_KEY':'offline-key',
            'BB_AGENT_MAX_ATTEMPTS':'unlimited','BB_AGENT_INPUT_CNY_PER_M':'2',
            'BB_AGENT_OUTPUT_CNY_PER_M':'8','BB_AGENT_PRICING_BASIS':'offline fee ceiling',
            'BB_AGENT_MAX_CNY':'1','BB_AGENT_CHECKPOINT_ROUNDS':'30','BB_AGENT_RAG':'0'}
        result.update(values); return result

    def main(self, *, usage=None, **env):
        from src.main import main
        bodies=[]
        def transport(opener,request,timeout):
            body=json.loads(request.data); bodies.append(body)
            index=len(bodies)
            action={'path':'input/main.c','offset':index-1,'limit':1} if index<=13 else {'message':'Observed current source; build unverified'}
            name='read_file' if index<=13 else 'finish'
            envelope={'status':'completed','usage':usage or {'input_tokens':30,'output_tokens':20},
                'output':[{'type':'function_call','call_id':f'offline-{index}','name':name,'arguments':json.dumps(action)}]}
            return io.BytesIO(json.dumps(envelope).encode())
        with patch.dict(os.environ,self.env(**env),clear=True), patch('urllib.request.OpenerDirector.open',transport),redirect_stdout(io.StringIO()):
            self.assertEqual(main(),0)
        output=self.fixture.root/'output/runtime-state'
        return json.loads((output/'run-report.json').read_text()),bodies,output

    def test_unlimited_configuration_is_explicit_and_default_stays_12(self):
        with patch.dict(os.environ,self.env(),clear=True): self.assertIsNone(RuntimeConfig.from_env().max_attempts)
        with patch.dict(os.environ,self.env(BB_AGENT_MAX_ATTEMPTS='12'),clear=True):
            self.assertEqual(RuntimeConfig.from_env().max_attempts,12)
        for invalid in ('None','0','infinity','-1','31'):
            with self.subTest(invalid=invalid),patch.dict(os.environ,self.env(BB_AGENT_MAX_ATTEMPTS=invalid),clear=True):
                with self.assertRaises(Exception): RuntimeConfig.from_env()

    def test_real_main_native_parse_controller_wire_runs_past_12(self):
        report,bodies,output=self.main()
        self.assertEqual(report['termination']['kind'],'model_finished')
        self.assertEqual(len(bodies),14)
        self.assertEqual(report['http_attempts'],14)
        self.assertTrue(all(json.loads(body['input'][0]['content'])['budget']['remaining_calls'] is None for body in bodies))
        ledger=json.loads((output/'budget-ledger.json').read_text())
        self.assertEqual(len(ledger['records']),14)
        self.assertTrue(all(ledger['limits'][key] is None for key in ('max_attempts','provider_limits','stage_limits')))
        self.assertIsNone(json.loads((output/'case-budget.json').read_text())['max_calls'])
        self.assertLess(report['case_budget']['charged_tokens'],80000)

    def test_unlimited_main_still_stops_at_80000_known_tokens(self):
        report,bodies,output=self.main(usage={'input_tokens':79999,'output_tokens':1})
        self.assertEqual(len(bodies),1)
        self.assertEqual(report['case_budget']['charged_tokens'],80000)
        self.assertEqual(report['termination']['code'],'token_budget_exhausted')
        self.assertEqual(len(json.loads((output/'budget-ledger.json').read_text())['records']),1)

    def test_real_controller_uses_every_finite_cap_without_restoring_default_12(self):
        for name, ledger_limits, case_limit, count in (
                ('global',{'max_attempts':3},None,3),
                ('provider',{'provider_limits':{'deepseek':2}},None,2),
                ('stage',{'stage_limits':{'case1':4}},None,4),
                ('case',{},5,5)):
            with self.subTest(name=name):
                fixture=runtime_fixture.RuntimeTests(methodName='runTest');fixture.setUp()
                self.addCleanup(fixture.doCleanups);self.fixture=fixture
                output=fixture.root/'output/runtime-state';output.mkdir()
                Ledger(output/'budget-ledger.json',max_cny=1,
                    **{**dict(max_attempts=None,provider_limits=None,stage_limits=None),**ledger_limits})
                CaseBudget(max_calls=case_limit,state_path=output/'case-budget.json')
                report,bodies,_=self.main()
                self.assertEqual(len(bodies),count)
                self.assertEqual([json.loads(body['input'][0]['content'])['budget']['remaining_calls'] for body in bodies],
                    list(range(count,0,-1)))
                self.assertEqual([tool['name'] for tool in bodies[-1]['tools']],['finish'])
                self.assertEqual(report['termination']['kind'],'budget_exhausted')
                self.assertEqual(report['http_attempts'],count)
                self.assertEqual(len(json.loads((output/'budget-ledger.json').read_text())['records']),count)
                self.assertFalse(report['candidate']['modified_paths'])

    def test_unlimited_main_fee_one_rejects_before_transport_and_no_attempt(self):
        report,bodies,output=self.main(BB_AGENT_INPUT_CNY_PER_M='1000',BB_AGENT_OUTPUT_CNY_PER_M='1000')
        self.assertFalse(bodies)
        self.assertEqual(report['termination']['kind'],'budget_exhausted')
        self.assertFalse(json.loads((output/'budget-ledger.json').read_text())['records'])
        self.assertFalse(json.loads((output/'case-budget.json').read_text())['records'])


if __name__=='__main__': unittest.main()
