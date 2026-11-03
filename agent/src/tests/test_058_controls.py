"""Regressions for lost repair opportunities; synthetic, no model/build calls."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.common import AgentError
from src.direct_controller import specs
from src.error_coverage import ErrorCoverage
from src.failure_memory import FailureMemory
from src.providers import Provider
from src.budget import Ledger, CaseBudget


class Controls058Tests(unittest.TestCase):
    def test_replace_wrong_fields_returns_required_content_correction(self):
        p = Provider('https://api.deepseek.com', 'fixture', 'fixture', provider_id='deepseek',
                     protocol='responses', mode='native', parameters={}, tool_specs=specs())
        b = p.parse({'status':'completed','output':[{'type':'function_call','call_id':'x',
            'name':'apply_edits','arguments':json.dumps({'edits':[{'kind':'replace','path':'input/a.c',
            'new_text':'value','reason':'Fix observed mismatch'}]})}]})
        self.assertEqual(b.calls[0].error, 'invalid_tool_parameters')
        self.assertIn('content', b.calls[0].refusal['required_fields'])
        self.assertIsNone(b.calls[0].decision)

    def test_strict_optional_nulls_in_edit_alternative_normalize(self):
        p = Provider('https://ai.novacode.top/v1', 'fixture', 'gpt-5.6-luna', provider_id='openai',
                     protocol='responses', mode='native', parameters={'strict':True}, tool_specs=specs())
        b = p.parse({'status':'completed','output':[{'type':'function_call','call_id':'x',
            'name':'apply_edits','arguments':json.dumps({'edits':[{'kind':'replace','path':'input/a.c',
            'content':'value','expected_sha256':None,'reason':'Fix observed mismatch'}]})}]})
        self.assertIsNone(b.calls[0].error)
        self.assertNotIn('expected_sha256',b.calls[0].decision['edits'][0])

    def test_parameter_failures_never_block_a_corrected_repair_identity(self):
        m=FailureMemory()
        edit={'action':'apply_edits','edits':[{'kind':'replace','path':'input/a.c','reason':'fix'}]}
        for _ in range(4):m.observe(edit,{'ok':False,'error':'Unexpected edit field or missing reason',
            'rejection_category':'request','error_code':'invalid_edit_parameters'})
        m.guard_edit(edit)
        self.assertEqual(m.snapshot()['failure_categories']['request'],4)

    def test_actual_test_failures_are_obligations_without_unrelated_truncation(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/'log'
            p.write_text('Package versions: '+'x'*9000+'\n[ RUN      ] Geometry.Intersection\n'
                'value.c:24: Failure\nExpected equality\n[  FAILED  ] Geometry.Intersection\n',encoding='utf-8')
            c=ErrorCoverage(p)
            self.assertFalse(c.truncated)
            self.assertTrue(any(x['kind']=='test_failure' for x in c.items))
            self.assertTrue(any('Geometry.Intersection' in x['key'] for x in c.items))

    def test_large_error_inventory_is_pageable_not_silently_limited_to_128(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/'log'
            p.write_text(''.join('src/f%d.c:1: error: unique_%d\n'%(i,i) for i in range(180)))
            c=ErrorCoverage(p)
            self.assertEqual(len(c.items),180)

    def test_configured_attempts_work_past_hidden_stage_and_provider_caps(self):
        with tempfile.TemporaryDirectory() as t:
            ledger=Ledger(Path(t)/'ledger.json',max_cny=1,max_attempts=120,
                          provider_limits={'fixture':120})
            for _ in range(35):
                identity=ledger.reserve('fixture','case1',10,512,1,1,'synthetic ceiling')
                ledger.settle(identity,{'input_tokens':1,'output_tokens':1})
            self.assertEqual(ledger.summary()['attempts'],35)

    def test_explicit_large_time_token_budgets_and_restart_cannot_expand(self):
        with tempfile.TemporaryDirectory() as t:
            path=Path(t)/'budget.json'
            budget=CaseBudget(seconds=3600,token_limit=8000000,max_calls=120,state_path=path,clock=lambda:1000,wall_clock=lambda:1000)
            self.assertGreater(budget.remaining(),600)
            tightened=CaseBudget(seconds=7200,token_limit=16000000,max_calls=240,state_path=path,clock=lambda:1000,wall_clock=lambda:1000)
            self.assertEqual(tightened.summary()['token_limit'],8000000)

    def test_runtime_accepts_user_selected_limits_above_old_ceiling(self):
        from src.runtime_config import RuntimeConfig
        env={'BB_AGENT_ALLOW_NETWORK':'1','BB_AGENT_PROVIDER':'deepseek','DEEPSEEK_API_KEY':'fixture',
             'BB_AGENT_INPUT_CNY_PER_M':'1','BB_AGENT_OUTPUT_CNY_PER_M':'2','BB_AGENT_PRICING_BASIS':'fixture',
             'BB_AGENT_MAX_ATTEMPTS':'120','BB_AGENT_MAX_SECONDS':'3600','BB_AGENT_TOKEN_LIMIT':'8000000'}
        with patch.dict('os.environ',env,clear=True):
            c=RuntimeConfig.from_env()
        self.assertEqual(c.max_attempts,120)
        self.assertEqual(c.max_seconds,3600)

    def test_json_mode_receives_field_specific_correction_without_executing_invalid_edit(self):
        p=Provider('https://api.longcat.chat/openai/v1','fixture','fixture',provider_id='longcat',
            protocol='chat_completions',mode='json',parameters={},tool_specs=specs())
        raw=json.dumps({'action':'apply_edits','edits':[{'kind':'replace','path':'input/a.c',
            'new_text':'invalid payload','reason':'fix'}]})
        b=p.parse({'choices':[{'finish_reason':'stop','message':{'role':'assistant','content':raw}}]})
        self.assertFalse(b.calls)
        self.assertEqual(b.error,'invalid_tool_parameters')
        from src.direct_controller import batch_correction
        correction=batch_correction(b,False)
        self.assertIn('content',correction['required_fields'])
        history=[];p.feedback(history,b,[],correction=correction)
        self.assertIn('required_fields',history[-1]['content'])


if __name__=='__main__':unittest.main()
