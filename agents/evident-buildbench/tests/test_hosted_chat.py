import contextlib
import copy
import http.server
import io
import json
import os
import pathlib
import tempfile
import threading
import unittest
import urllib.error
from unittest.mock import patch

from src.provider import provider_from_environment, parse_response, IncompleteResponse


def chat_response(name='finish', arguments='{"summary":"done"}', finish='tool_calls'):
    return {'id':'response-1','model':'organizer-model','choices':[{'index':0,'finish_reason':finish,
        'message':{'role':'assistant','content':'checked','tool_calls':[{'id':'tool-1','type':'function',
        'function':{'name':name,'arguments':arguments}}]}}],
        'usage':{'prompt_tokens':20,'completion_tokens':8,'total_tokens':28}}


TOOLS=[{'type':'function','name':'finish','description':'Finish honestly',
        'parameters':{'type':'object','properties':{'summary':{'type':'string'}},'required':['summary'],'additionalProperties':False}}]


class HostedChat(unittest.TestCase):
    def test_stop_with_null_tool_calls_can_continue_with_original_message(self):
        first=chat_response();first['choices'][0].update(finish_reason='stop',message={'role':'assistant','content':'continue with tools','tool_calls':None})
        provider=self.provider();observed=[];responses=iter([first,chat_response()])
        def transport(raw):observed.append(json.loads(raw));return next(responses)
        items=[{'role':'user','content':'fixture'}]
        with patch.object(provider,'http',side_effect=transport):
            response=provider.request(items,TOOLS,'fixture')
            self.assertEqual(parse_response(response),[])
            provider.request(items+response['output']+[{'role':'user','content':'use a tool or finish'}],TOOLS,'fixture')
        self.assertEqual(observed[1]['messages'][-2],first['choices'][0]['message'])
        for invalid in ['',0,False,{}]:
            with self.subTest(invalid=invalid):
                broken=copy.deepcopy(first);broken['choices'][0]['message']['tool_calls']=invalid
                invalid_provider=self.provider()
                with patch.object(invalid_provider,'http',return_value=broken):
                    with self.assertRaisesRegex(ValueError,'hosted_tool_finish_mismatch'):
                        invalid_provider.request(items,TOOLS,'fixture')

    def test_original_assistant_extensions_survive_tool_roundtrip(self):
        first=chat_response();first['choices'][0]['message']['reasoning_content']='synthetic opaque continuation'
        original=copy.deepcopy(first['choices'][0]['message']);second=chat_response()
        second['choices'][0]['message']['tool_calls'][0]['id']='tool-2'
        provider=self.provider();observed=[];responses=iter([first,second])
        def transport(raw):observed.append(json.loads(raw));return next(responses)
        items=[{'role':'user','content':'fixture'}]
        with patch.object(provider,'http',side_effect=transport):
            response=provider.request(items,TOOLS,'fixture')
            self.assertEqual(response['output'][0]['message'],original)
            provider.request(items+response['output']+[{'type':'function_call_output','call_id':'tool-1','output':'{}'}],TOOLS,'fixture')
        self.assertEqual(observed[1]['messages'][-2],original)
        self.assertEqual(observed[1]['messages'][-1]['tool_call_id'],'tool-1')
        invalid=chat_response();invalid['choices'][0]['message']['reasoning_content']={'invalid':'type'}
        invalid_provider=self.provider()
        with patch.object(invalid_provider,'http',return_value=invalid):
            with self.assertRaisesRegex(ValueError,'hosted_invalid_reasoning_content'):
                invalid_provider.request(items,TOOLS,'fixture')

    def test_missing_usage_retains_safe_failure_code_and_stops(self):
        from src.hosted_chat import HostedModelError
        provider=self.provider();response=chat_response();response.pop('usage')
        with patch.object(provider,'http',return_value=response) as transport:
            with self.assertRaises(Exception):provider.request([{'role':'user','content':'fixture'}],TOOLS,'fixture')
            with self.assertRaises(Exception):provider.request([{'role':'user','content':'fixture'}],TOOLS,'fixture')
            self.assertEqual(transport.call_count,1)
        self.assertEqual(provider.summary()['last_error']['error_code'],'hosted_usage_unconfirmed')
        record=json.loads(next((self.root/'trace').glob('*.json')).read_text())
        self.assertEqual(record['error_code'],'hosted_usage_unconfirmed')
        self.assertEqual(str(HostedModelError('synthetic-hosted-secret')),'hosted_model_error')

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=pathlib.Path(self.temp.name);self.token=self.root/'run-token'
        self.token.write_text('synthetic-hosted-secret\n')
        self.env={'BB_MODEL_BASE_URL':'http://127.0.0.1:9999/v1','BB_MODEL_NAME':'organizer-model',
                  'BB_MODEL_TOKEN_FILE':str(self.token),'DEEPSEEK_API_KEY':'must-not-use-personal'}

    def provider(self):
        return provider_from_environment(None,self.root/'trace',self.env)

    def test_injected_configuration_wins_and_partial_injection_never_falls_back(self):
        provider=self.provider()
        self.assertEqual(type(provider).__name__,'HostedChatProvider')
        self.assertEqual(provider.endpoint,self.env['BB_MODEL_BASE_URL']+'/chat/completions')
        self.assertEqual(provider.model,'organizer-model')
        for key in ('BB_MODEL_BASE_URL','BB_MODEL_NAME','BB_MODEL_TOKEN_FILE'):
            env={k:v for k,v in self.env.items() if k!=key}
            with self.assertRaisesRegex(ValueError,'hosted_configuration_incomplete'):
                provider_from_environment(None,self.root/'trace',env)

    def test_real_local_http_preserves_chat_tool_pairing_and_supported_fields(self):
        observed=[]
        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_POST(self):
                observed.append({'path':self.path,'authorization':self.headers.get('Authorization'),
                                 'body':json.loads(self.rfile.read(int(self.headers['Content-Length'])))})
                response=chat_response();response['choices'][0]['message']['tool_calls'][0]['id']='tool-'+str(len(observed))
                body=json.dumps(response).encode();self.send_response(200)
                self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
        server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        self.addCleanup(server.server_close);self.addCleanup(server.shutdown)
        self.env['BB_MODEL_BASE_URL']='http://127.0.0.1:%d/v1'%server.server_port
        provider=self.provider();items=[{'role':'system','content':'rules'},{'role':'user','content':'case'}]
        first=provider.request(items,TOOLS,'fixture');calls=parse_response(first)
        self.assertEqual(calls[0]['call_id'],'tool-1')
        provider.request(items+first['output']+[{'type':'function_call_output','call_id':'tool-1','output':'{"success":true}'}],TOOLS,'fixture',force='finish')
        self.assertEqual(observed[0]['path'],'/v1/chat/completions')
        self.assertEqual(observed[0]['authorization'],'Bearer synthetic-hosted-secret')
        body=observed[0]['body'];self.assertEqual(body['model'],'organizer-model')
        self.assertFalse(body['store']);self.assertEqual(body['n'],1);self.assertFalse(body['stream'])
        self.assertFalse(body['parallel_tool_calls']);self.assertLessEqual(body['max_completion_tokens'],32768)
        self.assertEqual(body['tools'][0]['function']['parameters'],TOOLS[0]['parameters'])
        for field in ['input','max_output_tokens','max_tokens','reasoning','response_format','temperature']:
            self.assertNotIn(field,body)
        messages=observed[1]['body']['messages']
        self.assertEqual(messages[-2],chat_response()['choices'][0]['message'])
        self.assertEqual(messages[-1],{'role':'tool','tool_call_id':'tool-1','content':'{"success":true}'})
        self.assertEqual(observed[1]['body']['tool_choice'],{'type':'function','function':{'name':'finish'}})
        self.assertEqual(provider.summary()['http_calls'],2)
        self.assertIsNone(provider.summary()['cost_cny'])
        trace=''.join(p.read_text() for p in (self.root/'trace').glob('*'))
        self.assertNotIn('synthetic-hosted-secret',trace);self.assertNotIn('must-not-use-personal',trace)

    def test_truncation_http_errors_and_timeouts_do_not_retry_or_execute_partial_calls(self):
        for result in [chat_response(finish='length'),chat_response(finish='content_filter')]:
            provider=self.provider()
            with patch.object(provider,'http',return_value=result) as transport:
                with self.assertRaises(IncompleteResponse):provider.request([{'role':'user','content':'case'}],TOOLS,'fixture')
                self.assertEqual(transport.call_count,1)
        for status in [400,401,403,409,429,502,504]:
            provider=self.provider();error=urllib.error.HTTPError(provider.endpoint,status,'synthetic-hosted-secret',{},None)
            with patch.object(provider,'http',side_effect=error) as transport:
                with self.assertRaises(Exception):provider.request([{'role':'user','content':'case'}],TOOLS,'fixture')
                self.assertEqual(transport.call_count,1)
        provider=self.provider()
        with patch.object(provider,'http',side_effect=TimeoutError('synthetic-hosted-secret')) as transport:
            with self.assertRaises(Exception):provider.request([{'role':'user','content':'case'}],TOOLS,'fixture')
            self.assertEqual(transport.call_count,1)
        trace=''.join(p.read_text() for p in (self.root/'trace').glob('*'))
        self.assertNotIn('synthetic-hosted-secret',trace)

    def test_missing_usage_and_invalid_tool_pairing_are_not_complete_successes(self):
        missing=chat_response();missing.pop('usage')
        malformed=chat_response();malformed['choices'][0]['message']['tool_calls']*=2
        for result in [missing,malformed]:
            provider=self.provider()
            with patch.object(provider,'http',return_value=result):
                with self.assertRaises((ValueError,RuntimeError)):provider.request([{'role':'user','content':'case'}],TOOLS,'fixture')

    def test_credentials_and_request_limits_fail_before_http(self):
        self.token.write_text('')
        with self.assertRaisesRegex(ValueError,'hosted_credential_unavailable'):self.provider()
        self.token.write_text('synthetic-hosted-secret')
        provider=self.provider()
        with patch.object(provider,'http') as transport:
            with self.assertRaisesRegex(ValueError,'hosted_request_too_large'):
                provider.request([{'role':'user','content':'x'*(16*1024*1024)}],TOOLS,'fixture')
            transport.assert_not_called()

    def workspace(self):
        for name in ['input','work/repo','output']:(self.root/name).mkdir(parents=True)
        (self.root/'input/case.json').write_text(json.dumps({'case_id':'fixture','platform':{'source_arch':'aarch64','target_arch':'x86_64'}}))
        (self.root/'input/initial-build.log').write_text('error: fixture\n')
        (self.root/'work/repo/source').write_text('unchanged\n')

    def test_entrypoint_model_error_exits_nonzero_without_completed_or_personal_ledger(self):
        from src.main import main
        self.workspace();env={**self.env,'BB_WORKSPACE':str(self.root),'EVIDENT_LEDGER':str(self.root/'private-ledger')}
        from src.hosted_chat import HostedChatProvider
        with patch.dict(os.environ,env,clear=True),patch.object(HostedChatProvider,'http',side_effect=TimeoutError('synthetic-hosted-secret')),contextlib.redirect_stdout(io.StringIO()) as stdout:
            code=main()
        self.assertNotEqual(code,0)
        self.assertNotIn('synthetic-hosted-secret',stdout.getvalue())
        result=json.loads((self.root/'output/agent-result.json').read_text())
        self.assertNotEqual(result['status'],'completed')
        self.assertFalse((self.root/'private-ledger').exists());self.assertFalse((self.root/'output/model-ledger.json').exists())

    def test_entrypoint_real_finish_records_platform_usage_separately_from_cny(self):
        from src.main import main
        from src.hosted_chat import HostedChatProvider
        self.workspace()
        with patch.dict(os.environ,{**self.env,'BB_WORKSPACE':str(self.root)},clear=True),patch.object(HostedChatProvider,'http',return_value=chat_response()),contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(),0)
        result=json.loads((self.root/'output/agent-result.json').read_text());self.assertEqual(result['status'],'completed')
        details=json.loads((self.root/'output/case-result.json').read_text());self.assertEqual(details['model_access']['http_calls'],1)
        self.assertIsNone(details['model_access']['cost_cny']);self.assertNotIn('budget',details)

    def test_real_chat_entrypoint_reads_edits_and_finishes_through_existing_guards(self):
        from src.main import main
        self.workspace();observed=[]
        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_POST(self):
                request=json.loads(self.rfile.read(int(self.headers['Content-Length'])));observed.append(request)
                turn=len(observed)
                if turn==1:name,args='get_file_content_tool',{'file_path':'source'}
                elif turn==2:
                    previous=json.loads(request['messages'][-1]['content'])
                    name,args='modify_file_tool',{'file_path':'source','expected_hash':previous['sha256'],
                        'new_content':'synthetic repaired\n'}
                else:name,args='finish',{'summary':'candidate changed; independent build still required'}
                response=chat_response(name,json.dumps(args));response['choices'][0]['message']['tool_calls'][0]['id']='turn-'+str(turn)
                body=json.dumps(response).encode();self.send_response(200);self.send_header('Content-Length',str(len(body)))
                self.end_headers();self.wfile.write(body)
        server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        self.addCleanup(server.server_close);self.addCleanup(server.shutdown)
        env={**self.env,'BB_WORKSPACE':str(self.root),'BB_MODEL_BASE_URL':'http://127.0.0.1:%d/v1'%server.server_port}
        with patch.dict(os.environ,env,clear=True),contextlib.redirect_stdout(io.StringIO()):self.assertEqual(main(),0)
        self.assertEqual(len(observed),3)
        self.assertEqual((self.root/'work/repo/source').read_text(),'synthetic repaired\n')
        result=json.loads((self.root/'output/case-result.json').read_text())
        self.assertEqual(result['changed_paths'],['source']);self.assertEqual(result['build_status'],'unverified')
        self.assertEqual(result['model_access']['http_calls'],3)
