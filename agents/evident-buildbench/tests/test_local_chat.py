"""Local Chat wire compatibility with the original metering and retry loop."""
import json
import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from src.budget import Ledger, BudgetExceeded
from src.provider import provider_from_environment, IncompleteResponse
from src.official_provider import OfficialProvider

PROFILES = {
    'deepseek': ('https://api.deepseek.com/v1', 'deepseek-flash'),
    'longcat': ('https://api.longcat.chat/openai/v1', 'LongCat-2.0'),
    'novacode': ('https://ai.novacode.top/v1', 'gpt-5.6-luna'),
}

def reply(reason='tool_calls', usage=True):
    value = {'model':'fixture', 'choices':[{'finish_reason':reason, 'message':{
        'role':'assistant', 'content':None, 'tool_calls':[{'id':'call-1', 'type':'function',
        'function':{'name':'finish', 'arguments':'{"summary":"done"}'}}]}}]}
    if usage:
        value['usage'] = {'prompt_tokens':100, 'completion_tokens':10,
                         'prompt_tokens_details':{'cached_tokens':40}}
    return value

class LocalChatTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.token = self.root/'token'; self.token.write_text('offline-secret')
        self.count = 0

    def make(self, vendor='deepseek', **extra):
        self.count += 1
        base, model = PROFILES[vendor]
        env = {'BB_MODEL_PROVIDER':vendor, 'BB_MODEL_BASE_URL':base,
               'BB_MODEL_NAME':model, 'BB_MODEL_TOKEN_FILE':str(self.token), **extra}
        return provider_from_environment(Ledger(self.root/f'ledger-{self.count}.json', 30),
            self.root/f'wire-{self.count}', env)

    def call(self, provider):
        return provider.request([{'role':'user','content':'Finish.'}],
            [{'type':'function','name':'finish','parameters':{'type':'object'}}], 'fixture', 'finish')

    def test_dialects_and_native_tool_pairing(self):
        for vendor in PROFILES:
            with self.subTest(vendor=vendor):
                provider = self.make(vendor); requests = []
                provider.transport = lambda raw: (requests.append(json.loads(raw)) or reply())
                result = self.call(provider)
                body = requests[0]
                self.assertEqual(type(provider).__name__, 'LocalChatProvider')
                self.assertEqual(body['tool_choice'], {'type':'function','function':{'name':'finish'}})
                self.assertEqual(result['output'][0]['call_id'], 'call-1')
                self.assertEqual(result['usage']['input_tokens_details']['cached_tokens'], 40)
                self.assertFalse(body['stream']); self.assertFalse(body['parallel_tool_calls'])
                self.assertEqual(body['n'], 1)
                cap = 'max_completion_tokens' if vendor=='novacode' else 'max_tokens'
                self.assertEqual(body[cap], 16000)
                self.assertNotIn('max_output_tokens', body)
                self.assertNotIn('max_completion_tokens' if cap=='max_tokens' else 'max_tokens', body)
                if vendor=='longcat': self.assertEqual(body['thinking'], {'type':'disabled'})
                else: self.assertEqual(body['reasoning_effort'], 'none')
                history = [{'role':'user','content':'Finish.'}, *result['output'],
                           {'type':'function_call_output','call_id':'call-1','output':'ok'}]
                provider.request(history, [], 'roundtrip')
                self.assertEqual(requests[1]['messages'][-1]['tool_call_id'], 'call-1')

    def test_defaults_keep_provider_billing_and_retries(self):
        for vendor, retries, unpriced in [('deepseek',0,False),('longcat',0,False),('novacode',2,True)]:
            provider = self.make(vendor)
            self.assertEqual(provider.retries, retries)
            self.assertEqual(provider.usage_only, unpriced)
        self.assertTrue(self.make('deepseek', BB_MODEL_BILLING_MODE='usage_only').usage_only)
        with self.assertRaisesRegex(ValueError, 'pricing_required'):
            self.make('novacode', BB_MODEL_BILLING_MODE='metered')

    def test_official_without_explicit_local_profile_stays_official(self):
        base, model = PROFILES['deepseek']
        provider = provider_from_environment(Ledger(self.root/'official.json',30), self.root/'wire', {
            'BB_MODEL_BASE_URL':base, 'BB_MODEL_NAME':model, 'BB_MODEL_TOKEN_FILE':str(self.token),
            'EVIDENT_PROVIDER':'novacode', 'NOVACODE_TIMEOUT_RETRIES':'2'})
        self.assertIsInstance(provider, OfficialProvider)
        self.assertEqual(provider.retries, 0); self.assertTrue(provider.usage_only)
        with self.assertRaisesRegex(ValueError,'profile_mismatch'):
            self.make('deepseek', BB_MODEL_NAME='wrong-model')
        with self.assertRaises(ValueError): self.make('deepseek', BB_MODEL_TOKEN_FILE='')

    def test_cached_cost_and_truncated_response_settle_once(self):
        provider = self.make(); calls = []
        provider.transport = lambda raw: (calls.append(raw) or reply('length'))
        with self.assertRaises(IncompleteResponse): self.call(provider)
        record = provider.ledger.load()['records'][0]
        self.assertEqual(len(calls),1)
        self.assertAlmostEqual(float(record['cost_cny']), (60*2+40*.04+10*8)/1e6)

    def test_timeout_only_retry_keeps_unknown_attempts(self):
        provider = self.make('novacode'); calls = []
        def send(raw):
            calls.append(raw)
            if len(calls)<3: raise TimeoutError('offline timeout')
            return reply()
        provider.transport = send
        with patch('src.provider.time.sleep'):
            self.call(provider)
        self.assertEqual(len(calls),3)
        self.assertEqual(len(provider.ledger.load()['records']),3)
        for vendor in ('deepseek','longcat','novacode'):
            provider = self.make(vendor); attempts = []
            def fail(raw):
                attempts.append(raw); raise HTTPError(provider.endpoint,429,'fixture',{},None)
            provider.transport = fail
            with self.assertRaises(HTTPError): self.call(provider)
            self.assertEqual(len(attempts),1)

    def test_missing_usage_retains_reserve_and_budget_prevents_http(self):
        provider = self.make(); provider.transport = lambda raw: reply(usage=False)
        self.call(provider)
        self.assertGreater(provider.ledger.summary()['reserved_cny'],0)
        provider = self.make(); provider.ledger = Ledger(self.root/'empty.json',0)
        provider.transport = lambda raw: self.fail('over-budget HTTP')
        with self.assertRaises(BudgetExceeded): self.call(provider)

    def test_request_cap_and_deadline_checked_before_transport(self):
        provider = self.make(); provider.transport = lambda raw: self.fail('invalid HTTP')
        provider.max_output=32769
        with self.assertRaises(ValueError): self.call(provider)
        self.assertEqual(provider.ledger.summary()['http_calls'],0)

    def test_complete_over_limit_reply_warns_and_records_actual_usage_without_retry(self):
        for vendor in PROFILES:
            with self.subTest(vendor=vendor):
                provider=self.make(vendor);calls=[];response=reply()
                response['usage']['completion_tokens']=16001
                provider.transport=lambda raw:(calls.append(raw) or response)
                with self.assertLogs('src.local_chat',level='WARNING') as logs:
                    result=self.call(provider)
                self.assertEqual(result['output'][0]['name'],'finish')
                self.assertEqual(len(calls),1)
                records=provider.ledger.load()['records'];self.assertEqual(len(records),1)
                self.assertEqual(records[0]['usage']['output_tokens'],16001)
                if vendor=='novacode':self.assertIsNone(records[0]['cost_cny'])
                else:self.assertAlmostEqual(records[0]['cost_cny'],(60*2+40*.04+16001*8)/1e6)
                warnings=list(provider.trace.glob('*-warning.json'));self.assertEqual(len(warnings),1)
                warning=json.loads(warnings[0].read_text(encoding='utf-8'))
                self.assertEqual(warning['code'],'model_output_limit_ignored')
                self.assertEqual(warning['requested_output_tokens'],16000)
                self.assertEqual(warning['actual_output_tokens'],16001)
                self.assertEqual(warning['action'],'continue_complete_response')
                self.assertNotIn('offline-secret',warnings[0].read_text(encoding='utf-8'))
                self.assertEqual(len(logs.records),1)

    def test_complete_over_limit_text_is_preserved(self):
        provider=self.make('novacode');provider.max_output=1
        response=reply();response['choices'][0]={'finish_reason':'stop',
            'message':{'role':'assistant','content':'Complete response.'}}
        provider.transport=lambda raw:response
        with self.assertLogs('src.local_chat',level='WARNING'):
            result=provider.request([{'role':'user','content':'Explain.'}],[],'text-fixture')
        self.assertEqual(result['output'][0]['content'][0]['text'],'Complete response.')

    def test_within_limit_reply_has_no_warning(self):
        for count in (9,10):
            provider=self.make('novacode');provider.max_output=10
            response=reply();response['usage']['completion_tokens']=count
            provider.transport=lambda raw:response
            with self.assertNoLogs('src.local_chat',level='WARNING'):self.call(provider)
            self.assertEqual(list(provider.trace.glob('*-warning.json')),[])

    def test_truncation_refusal_and_invalid_format_still_fail_without_warning_or_retry(self):
        cases=[]
        truncated=reply('length');cases.append(('length',truncated,'response_output_limit'))
        refused=reply();refused['choices'][0]['message']['refusal']='fixture refusal'
        cases.append(('refusal',refused,'official_response_refusal'))
        malformed=reply();malformed['choices'][0]['message']['tool_calls'][0]['function']['arguments']={}
        cases.append(('arguments',malformed,'official_invalid_tool_calls'))
        choices=reply();choices['choices'].append(copy.deepcopy(choices['choices'][0]))
        cases.append(('choices',choices,'official_invalid_choices'))
        filtered=reply('content_filter');cases.append(('filter',filtered,'official_response_content_filter'))
        for label,response,code in cases:
            with self.subTest(case=label):
                provider=self.make('novacode');provider.max_output=1;calls=[]
                provider.transport=lambda raw:(calls.append(raw) or response)
                with self.assertNoLogs('src.local_chat',level='WARNING'):
                    with self.assertRaises(IncompleteResponse) as error:self.call(provider)
                self.assertEqual(error.exception.code,code)
                self.assertEqual(len(calls),1)
                self.assertEqual(provider.ledger.load()['records'][0]['usage']['output_tokens'],10)
                self.assertEqual(list(provider.trace.glob('*-warning.json')),[])

    def test_warning_file_failure_does_not_stop_valid_reply(self):
        provider=self.make('novacode');provider.max_output=1;provider.transport=lambda raw:reply()
        original=Path.write_text
        def fail_warning(path,*args,**kwargs):
            if path.name.endswith('-warning.json'):raise OSError('offline fixture: cannot write warning')
            return original(path,*args,**kwargs)
        with patch.object(Path,'write_text',fail_warning),self.assertLogs('src.local_chat',level='WARNING'):
            result=self.call(provider)
        self.assertEqual(result['output'][0]['name'],'finish')
        self.assertEqual(provider.ledger.summary()['http_calls'],1)
