import copy
import json
import io
import pathlib
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

from src.budget import Ledger
from src.controller import specs
from src.provider import IncompleteResponse, provider_from_environment
from src.runtime import TimeBudget


def chat(name='finish', arguments=None, identifier='call-1', text=None):
    message = {'role':'assistant', 'content':text}
    if name is not None:
        message['tool_calls'] = [{'id':identifier, 'type':'function', 'function':{
            'name':name, 'arguments':json.dumps(arguments if arguments is not None else {'summary':'offline fixture'})}}]
    return {'model':'official-alias', 'choices':[{'index':0, 'finish_reason':'tool_calls' if name else 'stop',
             'message':message}], 'usage':{'prompt_tokens':100, 'completion_tokens':20,
             'prompt_tokens_details':{'cached_tokens':40}}}


class OfficialProviderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        self.token = self.root/'token'; self.token.write_text('official-secret-fixture\n', encoding='utf-8')
        self.env = {'BB_MODEL_BASE_URL':'http://model-gateway:8000/v1',
                    'BB_MODEL_NAME':'Official-Alias-V1', 'BB_MODEL_TOKEN_FILE':str(self.token)}
        self.ledger = Ledger(self.root/'ledger.json', limit=.000001)

    def provider(self, **changes):
        return provider_from_environment(self.ledger, self.root/'wire', {**self.env, **changes})

    def test_injected_settings_take_priority_without_personal_fallback(self):
        p = self.provider(EVIDENT_PROVIDER='novacode', NOVACODE_API_KEY='personal-fixture',
                          NOVACODE_TIMEOUT_RETRIES='2')
        self.assertEqual(p.key, 'official-secret-fixture')
        self.assertEqual(p.model, 'Official-Alias-V1')
        self.assertEqual(p.endpoint, 'http://model-gateway:8000/v1/chat/completions')
        self.assertEqual(p.retries, 0)
        self.assertTrue(p.usage_only)

    def test_partial_or_empty_configuration_does_not_fall_back(self):
        for key in self.env:
            env = dict(self.env); env.pop(key)
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, 'official_configuration'):
                provider_from_environment(self.ledger, self.root/'wire',
                    {**env, 'DEEPSEEK_API_KEY':'must-not-use'})
            with self.subTest(empty=key), self.assertRaisesRegex(ValueError, 'official_configuration'):
                self.provider(**{key:''})
        with self.assertRaisesRegex(ValueError, 'official_configuration'):
            provider_from_environment(self.ledger, self.root/'wire', {'EVIDENT_PROVIDER':'official'})

    def test_base_url_validation_and_trailing_slash(self):
        self.assertEqual(self.provider(BB_MODEL_BASE_URL='https://gateway/prefix/v1/').endpoint,
                         'https://gateway/prefix/v1/chat/completions')
        for value in ('file:///v1','https://user:pass@gateway/v1','https://gateway/v1?token=x',
                      'https://gateway/v1#fragment','https://gateway/v1/chat/completions'):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'official_base_url'):
                self.provider(BB_MODEL_BASE_URL=value)

    def test_credential_errors_do_not_include_secret_or_path(self):
        for contents in ('', 'bad\ncredential'):
            self.token.write_text(contents, encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'official_credential'):
                self.provider()
        with self.assertRaisesRegex(ValueError, 'official_credential'):
            self.provider(BB_MODEL_TOKEN_FILE=str(self.root/'not-present'))

    def test_wire_contract_nested_tools_forcing_and_usage_only(self):
        p = self.provider(); seen=[]
        p.transport = lambda raw: seen.append(json.loads(raw)) or chat()
        result = p.request([{'role':'user','content':'修复 fixture'}], specs(), 'toy', force='finish')
        wire = seen[0]
        self.assertEqual(wire['model'], self.env['BB_MODEL_NAME'])
        self.assertEqual(wire['messages'][0]['content'], '修复 fixture')
        self.assertEqual(wire['max_completion_tokens'], 16000)
        self.assertFalse(wire['store']); self.assertFalse(wire['stream'])
        self.assertFalse(wire['parallel_tool_calls']); self.assertEqual(wire['n'], 1)
        self.assertEqual(wire['tool_choice'], {'type':'function','function':{'name':'finish'}})
        self.assertTrue(all(set(tool)=={'type','function'} for tool in wire['tools']))
        self.assertNotIn('input', wire); self.assertNotIn('reasoning', wire)
        self.assertNotIn('max_output_tokens', wire); self.assertNotIn('response_format', wire)
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['output'][0]['call_id'], 'call-1')
        self.assertEqual(result['usage']['input_tokens'], 100)
        record=self.ledger.load()['records'][0]
        self.assertEqual(record['status'], 'unpriced'); self.assertIsNone(record['cost_cny'])
        self.assertEqual(record['usage']['output_tokens'], 20)
        self.assertEqual(record['usage']['input_tokens_details']['cached_tokens'], 40)

    def test_tool_history_is_paired_without_mutating_internal_items(self):
        items=[{'role':'system','content':'fixture'}, {'role':'user','content':'fix'},
               {'type':'message','role':'assistant','content':[{'type':'output_text','text':'checking'}]},
               {'type':'function_call','call_id':'a','name':'read_log','arguments':'{"start":1,"end":2}'},
               {'type':'function_call','call_id':'b','name':'finish','arguments':'{"summary":"fixture"}'},
               {'type':'function_call_output','call_id':'a','output':'{"excerpt":"fixture"}'},
               {'type':'function_call_output','call_id':'b','output':'{"success":true}'},
               {'role':'user','content':'continue'}]
        original=copy.deepcopy(items); seen=[]; p=self.provider()
        p.transport=lambda raw: seen.append(json.loads(raw)) or chat()
        p.request(items,specs(),'toy')
        messages=seen[0]['messages']
        assistant=next(m for m in messages if m.get('tool_calls'))
        self.assertEqual(assistant['content'],'checking')
        self.assertEqual([c['id'] for c in assistant['tool_calls']],['a','b'])
        self.assertEqual([m['tool_call_id'] for m in messages if m['role']=='tool'],['a','b'])
        self.assertEqual(items,original)

    def test_plain_assistant_text_can_be_used_in_next_request(self):
        p=self.provider(); p.transport=lambda raw:chat(name=None,text='need evidence')
        first=p.request([{'role':'user','content':'fixture'}],specs(),'toy')
        seen=[]; p.transport=lambda raw:seen.append(json.loads(raw)) or chat()
        p.request([{'role':'user','content':'fixture'},*first['output']],specs(),'toy')
        self.assertIn({'role':'assistant','content':'need evidence'},seen[0]['messages'])

    def test_malformed_tool_argument_strings_are_returned_for_existing_recovery(self):
        response=chat(); response['choices'][0]['message']['tool_calls'][0]['function']['arguments']='{invalid'
        p=self.provider(); p.transport=lambda raw:response
        self.assertEqual(p.request([{'role':'user','content':'fixture'}],specs(),'toy')['output'][0]['arguments'],'{invalid')

    def test_bad_tool_history_is_rejected_before_accounting_or_http(self):
        for items in ([{'type':'function_call_output','call_id':'missing','output':'x'}],
                      [{'type':'function_call','call_id':'a','name':'finish','arguments':'{}'}],
                      [{'role':'user','content':'x'}, {'type':'function_call','call_id':'a','name':'finish','arguments':'{}'},
                       {'role':'user','content':'unpaired'}]):
            with self.subTest(items=items):
                p=self.provider(); sent=[]; p.transport=lambda raw:sent.append(raw) or chat()
                with self.assertRaises(ValueError):p.request(items,specs(),'toy')
                self.assertEqual(sent,[])
        self.assertEqual(self.ledger.summary()['http_calls'],0)

    def test_incomplete_refusal_and_missing_usage_stop_before_tool_execution(self):
        cases=[]
        length=chat(); length['choices'][0]['finish_reason']='length'; cases.append((length,'response_output_limit'))
        refusal=chat(); refusal['choices'][0]['message']['refusal']='refused'; cases.append((refusal,'official_response_refusal'))
        filtered=chat(); filtered['choices'][0]['finish_reason']='content_filter'; cases.append((filtered,'official_response_content_filter'))
        missing=chat(); missing.pop('usage'); cases.append((missing,'official_usage_unconfirmed'))
        duplicate=chat(); duplicate['choices'][0]['message']['tool_calls']*=2; cases.append((duplicate,'official_invalid_tool_calls'))
        mismatch=chat(); mismatch['choices'][0]['finish_reason']='stop'; cases.append((mismatch,'official_finish_reason_mismatch'))
        for response,code in cases:
            with self.subTest(code=code):
                p=self.provider(); sent=[]; p.transport=lambda raw:sent.append(raw) or response
                with self.assertRaises(IncompleteResponse) as raised:p.request([{'role':'user','content':'x'}],specs(),'toy')
                self.assertEqual(raised.exception.code,code)
                with self.assertRaises(ValueError):p.request([{'role':'user','content':'x'}],specs(),'toy')
                self.assertEqual(len(sent),1)

    def test_http_errors_and_timeout_are_never_retried_or_followed_by_new_call(self):
        for status in (400,401,403,409,429,502,504,None):
            with self.subTest(status=status):
                p=self.provider(); sent=[]
                def fail(raw):
                    sent.append(raw)
                    if status is None:raise TimeoutError('official-secret-fixture')
                    raise urllib.error.HTTPError(p.endpoint,status,'official-secret-fixture Authorization: Bearer leak',{},None)
                p.transport=fail
                with self.assertRaises(Exception):p.request([{'role':'user','content':'x'}],specs(),'toy')
                with self.assertRaises(ValueError):p.request([{'role':'user','content':'x'}],specs(),'toy')
                self.assertEqual(len(sent),1)
        logs=''.join(path.read_text(encoding='utf-8') for path in (self.root/'wire').glob('*'))
        self.assertNotIn('official-secret-fixture',logs)

    def test_utf8_size_limit_is_checked_before_ledger_and_transport(self):
        import src.official_provider as official
        p=self.provider(); captured=[]
        p.transport=lambda raw:captured.append(raw) or chat()
        items=[{'role':'user','content':'中'*20}]
        p.request(items,specs(),'toy'); size=len(captured[0])
        with patch.object(official,'MAX_REQUEST_BYTES',size):p.request(items,specs(),'toy')
        before=self.ledger.summary()['http_calls']
        with patch.object(official,'MAX_REQUEST_BYTES',size-1), self.assertRaisesRegex(ValueError,'official_payload_too_large'):
            p.request(items,specs(),'toy')
        self.assertEqual(self.ledger.summary()['http_calls'],before)
        self.assertEqual(len(captured),2)

    def test_output_limit_is_validated_and_bounded_by_official_maximum(self):
        for value in (0,-1,32769,True):
            p=self.provider(); p.max_output=value; sent=[]; p.transport=lambda raw:sent.append(raw) or chat()
            with self.assertRaises(ValueError):p.request([{'role':'user','content':'x'}],specs(),'toy')
            self.assertEqual(sent,[])

    def test_blocked_transport_uses_remaining_budget_and_stays_terminal(self):
        p=self.provider(); p.timeout=.02; entered=threading.Event(); release=threading.Event(); self.addCleanup(release.set)
        p.transport=lambda raw:(entered.set(),release.wait(1),chat())[-1]
        started=time.monotonic()
        with self.assertRaises(TimeoutError):p.request([{'role':'user','content':'x'}],specs(),'toy')
        self.assertLess(time.monotonic()-started,.5)
        with self.assertRaises(ValueError):p.request([{'role':'user','content':'x'}],specs(),'toy')
        self.assertEqual(self.ledger.summary()['http_calls'],1)

    def test_concurrent_request_is_rejected_without_another_http(self):
        p=self.provider(); entered=threading.Event(); release=threading.Event(); errors=[]
        self.addCleanup(release.set)
        p.transport=lambda raw:(entered.set(),release.wait(2),chat())[-1]
        def first():
            try:p.request([{'role':'user','content':'x'}],specs(),'toy')
            except Exception as exc:errors.append(exc)
        worker=threading.Thread(target=first); worker.start()
        try:
            self.assertTrue(entered.wait(1))
            with self.assertRaisesRegex(ValueError,'official_request_in_progress'):
                p.request([{'role':'user','content':'x'}],specs(),'toy')
        finally:release.set();worker.join(2)
        self.assertEqual(errors,[]);self.assertEqual(self.ledger.summary()['http_calls'],1)

    def test_request_deadline_respects_existing_time_budget(self):
        p=self.provider(); p.time_budget=TimeBudget(started=0,clock=lambda:1130)
        observed=[]
        p.transport=lambda raw:observed.append(p._request_timeout) or chat()
        p.request([{'role':'user','content':'x'}],specs(),'toy')
        self.assertEqual(observed,[10])

    def test_http_disables_all_redirects_and_ambient_proxies(self):
        p=self.provider(); original=urllib.request.build_opener; observed=[]
        class Response:
            def __enter__(inner):return inner
            def __exit__(inner,*args):return False
            def read(inner):return json.dumps(chat()).encode()
        def build(*handlers):
            opener=original(*handlers);observed.append(opener)
            opener.open=lambda *args,**kwargs:Response()
            return opener
        with patch('urllib.request.build_opener',side_effect=build):p.http(b'{}')
        opener=observed[0]
        proxy=next(h for h in opener.handlers if isinstance(h,urllib.request.ProxyHandler)) if any(
            isinstance(h,urllib.request.ProxyHandler) for h in opener.handlers) else None
        if proxy is not None:self.assertEqual(proxy.proxies,{})
        request=urllib.request.Request(p.endpoint,data=b'{}',headers={'Authorization':'Bearer fixture'})
        request.timeout=180
        with patch.object(opener,'open',side_effect=AssertionError('redirect must not send another request')):
            for status in (301,302,303,307,308):
                with self.subTest(status=status), self.assertRaises(urllib.error.HTTPError):
                    opener.error('http',request,io.BytesIO(),status,'Moved',{'location':'https://other.invalid/stolen'})


    def test_wire_traces_keep_metadata_without_prompt_response_or_error_text(self):
        sensitive='private-source-snippet-do-not-log'
        p=self.provider(); p.transport=lambda raw:chat(name=None,text=sensitive)
        p.request([{'role':'user','content':sensitive}],specs(),'toy')
        request=json.loads(next((self.root/'wire').glob('*-request.json')).read_text())
        self.assertEqual(request['message_count'],1)
        self.assertEqual(request['max_completion_tokens'],16000)
        p=self.provider()
        def fail(raw):raise TimeoutError(sensitive)
        p.transport=fail
        with self.assertRaises(TimeoutError):p.request([{'role':'user','content':'x'}],specs(),'toy')
        logs=''.join(path.read_text() for path in (self.root/'wire').glob('*'))
        self.assertNotIn(sensitive,logs)
        fact=json.loads(next((self.root/'wire').glob('*-error.json')).read_text())
        self.assertEqual(fact['type'],'TimeoutError')
        self.assertEqual(fact['retry_policy'],'never')

    def test_invalid_falsy_tool_calls_are_terminal_not_plain_completion(self):
        for value in ({},False,0,''):
            with self.subTest(value=value):
                response=chat(name=None,text='not a valid response')
                response['choices'][0]['message']['tool_calls']=value
                p=self.provider();sent=[]
                p.transport=lambda raw:sent.append(raw) or response
                with self.assertRaises(IncompleteResponse) as raised:
                    p.request([{'role':'user','content':'fixture'}],specs(),'toy')
                self.assertEqual(raised.exception.code,'official_invalid_tool_calls')
                with self.assertRaisesRegex(ValueError,'official_channel_stopped'):
                    p.request([{'role':'user','content':'fixture'}],specs(),'toy')
                self.assertEqual(len(sent),1)

if __name__=='__main__':unittest.main()
