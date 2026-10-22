import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from contextlib import nullcontext
from src.common import AgentError
from src.direct_controller import specs
from src.runtime_config import RuntimeConfig


class HostedIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.token=self.root/'token';self.token.write_text('synthetic-platform-token')
        self.env={'BB_MODEL_BASE_URL':'http://127.0.0.1:12345/v1','BB_MODEL_NAME':'platform-alias','BB_MODEL_TOKEN_FILE':str(self.token)}

    def provider(self):
        from src.hosted_provider import HostedProvider
        return HostedProvider(self.env,tool_specs=specs())

    def reply(self,usage=None):
        return {'choices':[{'finish_reason':'tool_calls','message':{'role':'assistant','content':None,
            'reasoning_content':'preserved reasoning','tool_calls':[{'id':'fixture-call','type':'function',
            'function':{'name':'finish','arguments':'{}'}}]}}],
            'usage':usage if usage is not None else {'prompt_tokens':50,'completion_tokens':10}}

    def test_injected_profile_needs_no_personal_key_and_uses_platform_accounting(self):
        with patch.dict(os.environ,self.env,clear=True):cfg=RuntimeConfig.from_env()
        self.assertEqual(cfg.provider,'organizer');self.assertTrue(cfg.hosted)
        self.assertEqual(cfg.transport_retries,0)

    def test_partial_injection_cannot_fall_back_to_personal_provider(self):
        env={'BB_MODEL_NAME':'platform-alias','BB_AGENT_PROVIDER':'deepseek','BB_AGENT_ALLOW_NETWORK':'1','DEEPSEEK_API_KEY':'personal'}
        with patch.dict(os.environ,env,clear=True),self.assertRaises(AgentError):RuntimeConfig.from_env()

    def test_payload_contract_and_full_assistant_tool_history(self):
        p=self.provider();b=p.parse(self.reply());history=[];p.feedback(history,b,[{'finished':True}])
        body=json.loads(p.prepare('system',history,4096))
        self.assertEqual(body['n'],1);self.assertIs(body['store'],False)
        self.assertEqual(body['max_completion_tokens'],4096)
        self.assertEqual(body['messages'][1]['reasoning_content'],'preserved reasoning')
        self.assertEqual(body['messages'][2]['tool_call_id'],'fixture-call')

    def test_usage_or_incomplete_failure_never_executes_a_partial_edit(self):
        p=self.provider();reply=self.reply({})
        self.assertIsNotNone(p.parse(reply).error)
        reply=self.reply();reply['choices'][0]['finish_reason']='length'
        self.assertIsNotNone(p.parse(reply).error)

    def test_platform_ledger_has_no_one_yuan_gate_and_no_fake_cny_total(self):
        from src.platform_usage import PlatformLedger
        ledger=PlatformLedger(self.root/'usage.json')
        ident=ledger.reserve('organizer','case1',1000000,16000,0,0,'platform')
        ledger.settle(ident,{'prompt_tokens':1000000,'completion_tokens':100})
        self.assertIsNone(ledger.summary()['cost_cny'])
        self.assertEqual(ledger.summary()['attempts'],1)
        self.assertTrue(ledger.preview('organizer','case1',1000000,16000,0,0,'platform')['fits'])

    def test_platform_errors_cannot_be_automatically_retried(self):
        from src.providers import TransportError
        p=self.provider()
        with patch('src.providers.Provider.complete_prepared',side_effect=TransportError('model_http_502')):
            with self.assertRaises(TransportError) as raised:p.complete_prepared(p.prepare('s',[],4096))
        self.assertFalse(raised.exception.recoverable)

    def workspace(self):
        for name in ('input','work/repo/input','output'):(self.root/name).mkdir(parents=True)
        (self.root/'input/case.json').write_text(json.dumps({'case_id':'hosted-fixture','platform':{'target_arch':'arm64'}}))
        (self.root/'input/initial-build.log').write_bytes(b'value.c:1: error: bad value\n')
        (self.root/'work/repo/input/value.c').write_bytes(b'int value = 1;\n')

    def test_main_routes_platform_without_personal_money_and_reports_http_failure(self):
        from src.main import main
        from src.providers import TransportError
        self.workspace();env={**self.env,'BB_WORKSPACE':str(self.root),'BB_AGENT_MAX_CNY':'0'}
        with patch.dict(os.environ,env,clear=True),patch('src.deadline.Deadline.guard',return_value=nullcontext()), \
                patch('src.providers.Provider.complete_prepared',side_effect=TransportError('model_http_502')) as request:
            self.assertEqual(main(),1)
        self.assertEqual(request.call_count,1)
        result=json.loads((self.root/'output/agent-result.json').read_text())
        self.assertEqual(result['status'],'failed')
        usage=json.loads((self.root/'output/runtime-state/platform-usage.json').read_text())
        self.assertEqual(len(usage['records']),1)
        self.assertFalse((self.root/'output/runtime-state/budget-ledger.json').exists())

    def test_main_success_and_no_source_execution(self):
        from src.main import main
        from src.hosted_provider import HostedProvider
        self.workspace();envelope=self.reply()
        def complete(provider,body):return provider.parse(envelope)
        with patch.dict(os.environ,{**self.env,'BB_WORKSPACE':str(self.root)},clear=True), \
                patch('src.deadline.Deadline.guard',return_value=nullcontext()), \
                patch.object(HostedProvider,'complete_prepared',complete),patch('subprocess.Popen',side_effect=AssertionError('No builds in formal mode')):
            self.assertEqual(main(),0)
        self.assertEqual(json.loads((self.root/'output/agent-result.json').read_text())['status'],'completed')

    def test_invalid_message_is_a_failed_batch_without_parser_exception(self):
        reply=self.reply();reply['choices'][0]['message']=None
        self.assertIsNotNone(self.provider().parse(reply).error)

    def test_orphan_tool_history_is_rejected_before_http(self):
        with self.assertRaises(ValueError):self.provider().prepare('s',[{'role':'tool','tool_call_id':'unknown','content':'{}'}],4096)

    def test_restored_history_rejects_reused_response_call_id(self):
        p=self.provider();batch=p.parse(self.reply());history=[];p.feedback(history,batch,[{'finished':True}])
        restarted=self.provider();restarted.prepare('s',history,4096)
        self.assertIsNotNone(restarted.parse(self.reply()).error)

    def test_explicit_model_timeout_reaches_the_transport(self):
        from src.main import main
        from src.hosted_provider import HostedProvider
        self.workspace();seen=[];reply=self.reply()
        def complete(provider,body):
            seen.append(provider.timeout);return provider.parse(reply)
        with patch.dict(os.environ,{**self.env,'BB_WORKSPACE':str(self.root),'BB_AGENT_MODEL_TIMEOUT':'7'},clear=True), \
                patch('src.deadline.Deadline.guard',return_value=nullcontext()),patch.object(HostedProvider,'complete_prepared',complete):
            self.assertEqual(main(),0)
        self.assertLessEqual(seen[0],7)


if __name__=='__main__':unittest.main()
