import os
import unittest
from unittest.mock import patch
from src.runtime_config import RuntimeConfig
from src.budget import CaseBudget
from src.common import BudgetError
from src.tests import test_direct_controller as fixture

class EffectiveRequestTests(unittest.TestCase):
    setUp = fixture.DirectTests.setUp
    run_script = fixture.DirectTests.run_script
    edit = fixture.DirectTests.edit

    def test_formal_loop_reaches_thirteenth_request_through_real_ledger(self):
        actions = [{'action':'read_file','path':'input/value.c','offset':i,'limit':1} for i in range(13)]
        report, provider, ledger = self.run_script(actions+[{'action':'finish'}],
            max_calls=24,max_attempts=24,tokens=480000)
        self.assertEqual(report['termination']['kind'],'model_finished')
        self.assertEqual(len(provider.bodies),14)
        self.assertEqual(ledger.summary()['attempts'],14)

    def test_explicit_total_limit_controls_stage_without_hidden_twenty_four_cap(self):
        from src.budget import Ledger
        ledger=Ledger(self.root/'stage-cap.json',max_cny=1,max_attempts=35)
        for _ in range(35):
            ident=ledger.reserve('deepseek','case1',1,1,2,8,'offline fixture')
            ledger.settle(ident,{'prompt_tokens':1,'completion_tokens':1})
        self.assertEqual(ledger.preview('deepseek','case1',1,1,2,8,'offline fixture')['code'],
                         'global_http_limit_exhausted')
        with self.assertRaises(BudgetError):
            ledger.reserve('deepseek','case1',1,1,2,8,'offline fixture')
        self.assertEqual(ledger.summary()['attempts'],35)

class ProfileTests(unittest.TestCase):
    def test_default_local_profile_supports_extended_repairs_without_money_cap(self):
        with patch.dict(os.environ, {'BB_AGENT_ALLOW_NETWORK':'1','BB_AGENT_PROVIDER':'deepseek',
            'DEEPSEEK_API_KEY':'synthetic','BB_AGENT_INPUT_CNY_PER_M':'2',
            'BB_AGENT_OUTPUT_CNY_PER_M':'8','BB_AGENT_PRICING_BASIS':'offline'}, clear=True):
            config = RuntimeConfig.from_env()
        self.assertEqual(config.max_attempts,120)
        self.assertIsNone(config.max_cny)

    def test_reserve_reports_call_limit_separately(self):
        budget = CaseBudget(max_calls=1)
        budget.reserve(1,1)
        with self.assertRaisesRegex(BudgetError,'case_http_limit_exhausted'):
            budget.reserve(1,1)

    def test_reserve_distinguishes_next_capacity_from_actual_exhaustion(self):
        budget = CaseBudget(token_limit=1000)
        with self.assertRaisesRegex(BudgetError,'next_request_reservation_insufficient'):
            budget.reserve(1000,1)
